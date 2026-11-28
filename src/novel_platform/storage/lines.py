"""线与线上的记录的全部存取。

一条记录可以同时属于几条线（汇流），在每条线上各有一个种类（line_entries）；"线还没完"不存，
由记录算：有一条已确认的收束就是已收，否则没完（_is_open 只此一处）。待确认（pending）的线、记录
不计入任何数：没完、记录数、最近位置都只看已确认的记录。

对外一律是字典，不把 ORM 对象交给上层；root/novel_id 开头的函数各开一个事务，收 Session 的函数
（lines_of_person、chapter_label 等）给别的存储模块在自己的事务里用。
"""

from bisect import bisect_left
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import ids, novels, plan, proposals
from novel_platform.storage.files import stamp
from novel_platform.storage.models import (
    LINE_KINDS,
    Card,
    Chapter,
    Line,
    LineEntry,
    LineRecord,
    Person,
    Volume,
)

KINDS = LINE_KINDS
CLOSURE = KINDS[2]
PENDING = proposals.PENDING
NAME_MAX = 60
RECORD_TEXT_MAX = 2000
NOTE_MAX = 500
RETARGET_ONLY_RECORDS = "只有线上的记录能在采纳时改种类或移到别的线"
RECENT_NODES = 3  # 线库列表上细线画几个节点


# ---- 小工具 ----


def _is_open(kinds: list[str]) -> bool:
    """线是否没完：已确认的记录里没有收束。没有任何已确认记录的线也算没完。"""
    return CLOSURE not in kinds


def _line_row(s: Session, line_id) -> Line:
    ids.check_id(line_id, "线")
    row = s.get(Line, line_id)
    if row is None:
        raise NotFound("找不到这条线")
    return row


def _record_row(s: Session, record_id) -> LineRecord:
    ids.check_id(record_id, "记录")
    row = s.get(LineRecord, record_id)
    if row is None:
        raise NotFound("找不到这条记录")
    return row


def _check_kind(kind) -> str:
    if kind not in KINDS:
        raise InvalidInput(f"记录的种类只能是 {' / '.join(KINDS)}：{kind!r}")
    return kind


def _check_name(s: Session, name, *, own_id: str | None = None) -> str:
    name = plan.check_text(name, "线名", NAME_MAX)
    if not name:
        raise InvalidInput("线名不能为空")
    other = s.scalar(select(Line.id).where(Line.name == name))
    if other is not None and other != own_id:
        raise InvalidInput(f"已经有一条叫「{name}」的线")
    return name


# ---- 位置：章号、记录在全书里的先后 ----


def _chapter_keys(s: Session) -> list[tuple[int, int, int]]:
    """全书每一章的 (卷号, 卡号, 章号)，从小到大。待写章也算：作者看到的"第几章"就是在整本书的章里数。"""
    rows = s.execute(
        select(Volume.position, Card.position, Chapter.position)
        .select_from(Chapter)
        .join(Card, Chapter.card_id == Card.id)
        .join(Volume, Card.volume_id == Volume.id)
    ).all()
    return sorted(tuple(r) for r in rows)


def live_place(s: Session, card_id: str | None, chapter_id: str | None) -> tuple[int, int, int, str] | None:
    """(卷号, 卡号, 章号, 卡名)，取卡和章现在的位置；归属已经被删就是 None。只有卡还在时章号是 0。"""
    if chapter_id is not None:
        row = s.execute(
            select(Volume.position, Card.position, Chapter.position, Card.body)
            .select_from(Chapter)
            .join(Card, Chapter.card_id == Card.id)
            .join(Volume, Card.volume_id == Volume.id)
            .where(Chapter.id == chapter_id)
        ).first()
        if row:
            return row[0], row[1], row[2], plan.card_title(row[3])
    if card_id is not None:
        row = s.execute(
            select(Volume.position, Card.position, Card.body)
            .select_from(Card)
            .join(Volume, Card.volume_id == Volume.id)
            .where(Card.id == card_id)
        ).first()
        if row:
            return row[0], row[1], 0, plan.card_title(row[2])
    return None


def precedes(place: tuple[int, int, int] | None, here: tuple[int, int, int]) -> bool:
    """(卷号, 卡号, 章号) 严格在 here 之前。写章只能看到这一章之前发生的事，"之前"的口径只在这里。
    位置不明（没有归属，快照也是 0）的不算在前：调用方要把它当旧事就自己先判 place 是否为空。"""
    return place is not None and place[0] > 0 and place < here


def chapter_label(s: Session, chapter_id: str) -> str:
    """ "第 N 章"：章在全书里的序号。写进状态、变化里的文字，章以后被删也还在。"""
    key = live_place(s, None, chapter_id)
    if key is None:
        raise NotFound("找不到这一章")
    return f"第 {bisect_left(_chapter_keys(s), key[:3]) + 1} 章"


def _place(s: Session, rec: LineRecord) -> tuple[int, int, int, str]:
    """记录的位置：活的优先，归属被删了用创建时存的快照；卡还在、章被删时章号取快照。"""
    live = live_place(s, rec.card_id, rec.chapter_id)
    if live is None:
        return rec.vol_no, rec.card_no, rec.chap_no, rec.card_name
    if live[2] == 0:
        return live[0], live[1], rec.chap_no, live[3]
    return live


def _sort_key(s: Session, rec: LineRecord) -> tuple:
    return (*_place(s, rec)[:3], rec.created)


# ---- 字典 ----


def _line_dict(row: Line) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "role": row.role,
        "serial": row.serial,
        "state": row.state,
        "opened_by_record": row.opened_by_record,
        "created": row.created,
    }


def _entries_of(s: Session, record_ids: list[str]) -> dict[str, list[dict]]:
    """记录 id -> [{line_id, line_name, kind}]，按线的颜色序号排。"""
    out: dict[str, list[dict]] = {r: [] for r in record_ids}
    rows = s.execute(
        select(LineEntry.record_id, LineEntry.line_id, Line.name, LineEntry.kind)
        .join(Line, Line.id == LineEntry.line_id)
        .where(LineEntry.record_id.in_(record_ids))
        .order_by(Line.serial)
    )
    for record_id, line_id, name, kind in rows:
        out[record_id].append({"line_id": line_id, "line_name": name, "kind": kind})
    return out


def place_label(vol_no: int, card_name: str, chap_no: int) -> str:
    """ "第 1 卷·卡名·第 3 章"；没有归属（vol_no 为 0）是空串，卡还在、没有章号时不写章。"""
    if not vol_no:
        return ""
    return "·".join([f"第 {vol_no} 卷", card_name, *([f"第 {chap_no} 章"] if chap_no else [])])


def _record_dict(s: Session, rec: LineRecord, entries: list[dict]) -> dict:
    vol_no, card_no, chap_no, card_name = _place(s, rec)
    return {
        "id": rec.id,
        "text": rec.text,
        "note": rec.note,
        "start": rec.start,
        "end": rec.end,
        "state": rec.state,
        "card_id": rec.card_id,
        "chapter_id": rec.chapter_id,
        "chapter_gone": rec.chapter_id is None and rec.chap_no > 0,  # 记过章、章后来被删了
        "vol_no": vol_no,
        "card_no": card_no,
        "chap_no": chap_no,
        "card_name": card_name,
        "label": place_label(vol_no, card_name, chap_no),
        "entries": entries,
    }


def _summaries(s: Session, lines: list[Line]) -> dict[str, dict]:
    """线 id -> {open, record_count, last_place, recent_kinds}。"没完"、记录数、最近位置、最近三条节点的算法只在这里：
    只看已确认的记录；recent_kinds 是最近三条记录在这条线上的种类，从早到晚。"""
    rows = s.execute(
        select(LineEntry.line_id, LineEntry.kind, LineRecord)
        .join(LineRecord, LineRecord.id == LineEntry.record_id)
        .where(LineEntry.line_id.in_([r.id for r in lines]), LineRecord.state == "")
    ).all()
    kinds: dict[str, list[str]] = {r.id: [] for r in lines}
    timeline: dict[str, list[tuple[tuple, str]]] = {r.id: [] for r in lines}
    latest: dict[str, tuple[tuple, LineRecord]] = {}
    count: dict[str, int] = {r.id: 0 for r in lines}
    for line_id, kind, rec in rows:
        kinds[line_id].append(kind)
        count[line_id] += 1
        key = _sort_key(s, rec)
        timeline[line_id].append((key, kind))
        if line_id not in latest or key > latest[line_id][0]:
            latest[line_id] = (key, rec)
    out = {}
    for line in lines:
        place = _place(s, latest[line.id][1])[:3] if line.id in latest else None
        out[line.id] = {
            "open": line.state == "" and _is_open(kinds[line.id]),
            "record_count": count[line.id],
            "last_place": dict(zip(("vol_no", "card_no", "chap_no"), place)) if place else None,
            "recent_kinds": [k for _, k in sorted(timeline[line.id])[-RECENT_NODES:]],
        }
    return out


def _chapter_line_people(s: Session) -> dict[str, set[str]]:
    """线 id -> 人物 id 集合：人物出现在某章的"需要的设定"里，且这一章涉及这条线。线和人物互查共用这一次扫描。"""
    out: dict[str, set[str]] = {}
    for needs, lines in s.execute(select(Chapter.needs, Chapter.lines)):
        people = {n.partition(":")[2] for n in needs if n.startswith("person:")}
        for item in lines:
            out.setdefault(item["line_id"], set()).update(people)
    return out


def line_ids_by_person(s: Session) -> dict[str, list[str]]:
    """人物 id -> 相关的已确认的线 id（按颜色序号）。派系列表上每个人物的线色点。"""
    serial = dict(s.execute(select(Line.id, Line.serial).where(Line.state == "")).all())
    out: dict[str, list[str]] = {}
    for line_id, people in _chapter_line_people(s).items():
        if line_id in serial:
            for person_id in people:
                out.setdefault(person_id, []).append(line_id)
    return {p: sorted(found, key=serial.__getitem__) for p, found in out.items()}


def lines_of_person(s: Session, person_id: str) -> list[dict]:
    """某个人物相关的已确认的线（线库栏那样的紧凑信息）。"""
    wanted = [line_id for line_id, people in _chapter_line_people(s).items() if person_id in people]
    rows = list(s.scalars(select(Line).where(Line.id.in_(wanted), Line.state == "").order_by(Line.serial)))
    summary = _summaries(s, rows)
    return [{**_line_dict(r), "open": summary[r.id]["open"]} for r in rows]


# ---- 读 ----


def list_lines(root: Path, novel_id: str) -> list[dict]:
    """全部的线（含待确认的新线候选，看 state），按颜色序号排。每条带记录数、最近位置、是否没完、相关人物。"""
    with novels.session(root, novel_id) as s:
        rows = list(s.scalars(select(Line).order_by(Line.serial)))
        summary = _summaries(s, rows)
        related = _chapter_line_people(s)
        names = dict(s.execute(select(Person.id, Person.name)).all())
        return [
            {
                **_line_dict(r),
                **summary[r.id],
                "people": [{"id": p, "name": names[p]} for p in sorted(related.get(r.id, ())) if p in names],
            }
            for r in rows
        ]


def pending_count(root: Path, novel_id: str) -> int:
    """待确认的新线候选有几条（全书）。"""
    with novels.session(root, novel_id) as s:
        return s.scalar(select(func.count()).select_from(Line).where(Line.state == "pending")) or 0


def read_line(root: Path, novel_id: str, line_id: str) -> dict:
    """一条线和它的全部记录（含待确认的，看 state），按卷、卡、章的先后排。
    gap 是和前一条已确认记录之间隔了几章（第一条、待确认的记录是 None）；also_in 是同一条记录在别的线上的种类；
    opened_by 是开启这条线的那条记录所在的别的线 [{line_id, line_name, kind}]（不是被开启的线为 None），
    opens 是这条线上的记录开启的新线 [{id, name, serial, state, record_id}]。"""
    with novels.session(root, novel_id) as s:
        line = _line_row(s, line_id)
        summary = _summaries(s, [line])[line.id]
        recs = list(
            s.scalars(
                select(LineRecord)
                .join(LineEntry, LineEntry.record_id == LineRecord.id)
                .where(LineEntry.line_id == line_id)
            )
        )
        recs.sort(key=lambda r: _sort_key(s, r))
        entries = _entries_of(s, [r.id for r in recs])
        keys = _chapter_keys(s)
        opener = None
        if line.opened_by_record:
            opener = [
                e for e in _entries_of(s, [line.opened_by_record])[line.opened_by_record] if e["line_id"] != line_id
            ]
        out, previous = [], None
        for rec in recs:
            mine = next(e for e in entries[rec.id] if e["line_id"] == line_id)
            item = {
                **_record_dict(s, rec, entries[rec.id]),
                "kind": mine["kind"],
                "also_in": [e for e in entries[rec.id] if e["line_id"] != line_id],
                "gap": None,
            }
            here = bisect_left(keys, _place(s, rec)[:3])
            if rec.state == "":
                if previous is not None:
                    item["gap"] = max(0, here - previous - 1)
                previous = here
            out.append(item)
        opens = s.execute(
            select(Line.id, Line.name, Line.serial, Line.state, Line.opened_by_record)
            .where(Line.opened_by_record.in_([r.id for r in recs]))
            .order_by(Line.serial)
        ).all()
        return {
            **_line_dict(line),
            **summary,
            "opened_by": opener,
            "opens": [dict(zip(("id", "name", "serial", "state", "record_id"), row)) for row in opens],
            "records": out,
        }


def lines_before_chapter(root: Path, novel_id: str, chapter_id: str, uses: list[dict]) -> list[dict]:
    """写章要看的线：uses 是这一章计划里的 [{line_id, kind, note}]。每条线给 {name, kind, note, records}，
    records 只含位置严格在这一章之前（precedes）的已确认记录，位置不明的手动记录不发（{kind, text, vol_no, card_no, chap_no, card_name}）。
    线的"作用"是它最终要到哪里，不返回：写章不能知道终点。待确认的线、已被删的线不给；这一章自己的和之后的记录也不给。"""
    with novels.session(root, novel_id) as s:
        place = live_place(s, None, chapter_id)
    if place is None:
        raise NotFound("找不到这一章")
    out = []
    for use in uses:
        try:
            line = read_line(root, novel_id, use["line_id"])
        except NotFound:
            continue
        if line["state"] != "":
            continue
        earlier = [
            {k: r[k] for k in ("kind", "text", "vol_no", "card_no", "chap_no", "card_name")}
            for r in line["records"]
            if r["state"] == "" and precedes((r["vol_no"], r["card_no"], r["chap_no"]), place[:3])
        ]
        out.append({"name": line["name"], "kind": use["kind"], "note": use["note"], "records": earlier})
    return out


def resolve_uses(root: Path, novel_id: str, uses: list[dict]) -> list[dict]:
    """章计划里的 [{line_id, kind, note}] -> 界面要显示的 [{line_id, name, serial, kind, note, state}]，顺序不变；
    线已经被删的跳过。state 为空是已确认的线，pending 是待确认的新线候选。"""
    with novels.session(root, novel_id) as s:
        rows = {r.id: r for r in s.scalars(select(Line).where(Line.id.in_([u["line_id"] for u in uses])))}
    return [
        {
            "line_id": u["line_id"],
            "name": rows[u["line_id"]].name,
            "serial": rows[u["line_id"]].serial,
            "kind": u["kind"],
            "note": u["note"],
            "state": rows[u["line_id"]].state,
        }
        for u in uses
        if u["line_id"] in rows
    ]


# ---- 线的增删改 ----


def _require_closure(s: Session, record_id: str) -> None:
    """开启新线的记录必须在某条线上是收束：只有收束的余波才能开新线。"""
    _record_row(s, record_id)
    if CLOSURE not in [e["kind"] for e in _entries_of(s, [record_id])[record_id]]:
        raise InvalidInput("只有收束这一类记录才能开启新线")


def new_line(
    s: Session, novel_id: str, name: str, role: str = "", *, state: str = "", opened_by_record: str | None = None
) -> Line:
    """在事务里加一条线（规划落笔建候选线和 create_line 共用）。颜色序号取书上的计数器再加一，删线不回退，所以颜色不会换人。
    opened_by_record 是开启它的那条记录，必须过 _require_closure。"""
    if state not in ("", PENDING):
        raise InvalidInput(f"线的状态只能是空或 {PENDING}")
    name = _check_name(s, name)
    role = plan.check_text(role, "线的作用", plan.TEXT_MAX)
    if opened_by_record is not None:
        _require_closure(s, opened_by_record)
    book = novels.get_book(s, novel_id)
    book.line_serial += 1
    row = Line(
        id=ids.new_id(s),
        name=name,
        role=role,
        serial=book.line_serial,
        state=state,
        opened_by_record=opened_by_record,
        created=stamp(),
    )
    s.add(row)
    s.flush()
    return row


def create_line(
    root: Path, novel_id: str, name: str, role: str = "", *, state: str = "", opened_by_record: str | None = None
) -> dict:
    with novels.session(root, novel_id) as s:
        return _line_dict(new_line(s, novel_id, name, role, state=state, opened_by_record=opened_by_record))


def edit_line(root: Path, novel_id: str, line_id: str, *, name: str | None = None, role: str | None = None) -> None:
    """改线名、作用；没给的不动。"""
    with novels.session(root, novel_id) as s:
        row = _line_row(s, line_id)
        if name is not None:
            row.name = _check_name(s, name, own_id=line_id)
        if role is not None:
            row.role = plan.check_text(role, "线的作用", plan.TEXT_MAX)


def delete_line(root: Path, novel_id: str, line_id: str) -> None:
    with novels.session(root, novel_id) as s:
        proposals.remove_line(s, _line_row(s, line_id))


def merge_lines(root: Path, novel_id: str, from_id: str, into_id: str) -> None:
    """并入：from 线的记录全部挪到 into 线（同一条记录已在 into 上就保留 into 上的种类），章、单元、卡、卷里对 from 线的
    引用改指 into 线（已经指着 into 的就并成一项），然后 from 线消失。"""
    if from_id == into_id:
        raise InvalidInput("不能把一条线并入它自己")
    with novels.session(root, novel_id) as s:
        source, target = _line_row(s, from_id), _line_row(s, into_id)
        already = set(s.scalars(select(LineEntry.record_id).where(LineEntry.line_id == into_id)))
        moved = s.execute(select(LineEntry.record_id, LineEntry.kind).where(LineEntry.line_id == from_id)).all()
        s.execute(delete(LineEntry).where(LineEntry.line_id == from_id))
        s.add_all(LineEntry(record_id=r, line_id=target.id, kind=k) for r, k in moved if r not in already)
        s.flush()  # 记录已经挪走，_remove_line 不会再把它们当"只属于被并的线"删掉
        proposals.remap_refs(s, proposals.LINE_REFS, from_id, into_id)
        proposals.remove_line(s, source)


# ---- 记录 ----


def _check_span(start, end) -> None:
    if start is None and end is None:
        return
    ok = all(isinstance(v, int) and not isinstance(v, bool) for v in (start, end))
    if not (ok and 0 <= start < end):
        raise InvalidInput("原文位置要成对给出：起点和终点是整数，起点小于终点")


def add_record(
    root: Path,
    novel_id: str,
    line_id: str,
    kind: str,
    text: str,
    note: str = "",
    *,
    card_id: str | None = None,
    chapter_id: str | None = None,
    start: int | None = None,
    end: int | None = None,
    state: str = "",
) -> dict:
    """在一条线上加一条记录，同时把当时的卷、卡、章位置存成快照。给了章就以章所属的卡为准。"""
    if state not in ("", PENDING):
        raise InvalidInput(f"记录的状态只能是空或 {PENDING}")
    _check_kind(kind)
    _check_span(start, end)
    with novels.session(root, novel_id) as s:
        _line_row(s, line_id)
        text = plan.check_text(text, "记录的原文", RECORD_TEXT_MAX)
        if not text:
            raise InvalidInput("记录的原文不能为空")
        if chapter_id is not None:
            chapter = s.get(Chapter, ids.check_id(chapter_id, "章"))
            if chapter is None:
                raise NotFound("找不到这一章")
            if card_id not in (None, chapter.card_id):
                raise InvalidInput("这一章不属于给定的故事卡")
            card_id = chapter.card_id
        elif card_id is not None and s.get(Card, ids.check_id(card_id, "故事卡")) is None:
            raise NotFound("找不到这张故事卡")
        place = live_place(s, card_id, chapter_id)
        vol_no, card_no, chap_no, card_name = place or (0, 0, 0, "")
        rec = LineRecord(
            id=ids.new_id(s),
            card_id=card_id,
            chapter_id=chapter_id,
            text=text,
            note=plan.check_text(note, "记录的说明", NOTE_MAX),
            start=start,
            end=end,
            state=state,
            created=stamp(),
            vol_no=vol_no,
            card_no=card_no,
            chap_no=chap_no,
            card_name=card_name,
        )
        s.add(rec)
        s.flush()
        s.add(LineEntry(record_id=rec.id, line_id=line_id, kind=kind))
        s.flush()
        return _record_dict(s, rec, _entries_of(s, [rec.id])[rec.id])


def set_entries(root: Path, novel_id: str, record_id: str, entries: list[tuple[str, str]]) -> None:
    """记录整体属于哪些线、各是什么种类。汇流（多一条线）、移到别的线、改种类、开启新线里新线上的那一条，都是它。
    至少要留一条：不属于任何线的记录没有意义，要删用 delete_record。"""
    if not entries:
        raise InvalidInput("一条记录至少要属于一条线")
    line_ids = [line_id for line_id, _ in entries]
    if len(set(line_ids)) != len(line_ids):
        raise InvalidInput("同一条记录在同一条线上只能有一个种类")
    with novels.session(root, novel_id) as s:
        _record_row(s, record_id)
        for line_id, kind in entries:
            _line_row(s, line_id)
            _check_kind(kind)
        s.execute(delete(LineEntry).where(LineEntry.record_id == record_id))
        s.add_all(LineEntry(record_id=record_id, line_id=line_id, kind=kind) for line_id, kind in entries)


def spawn_line(
    root: Path, novel_id: str, record_id: str, *, name: str | None = None, role: str = "", line_id: str | None = None
) -> dict:
    """收束记录开启一条线：给 name（和作用）就新建，给 line_id 就用已有的线。这条记录在这条线上记为伏笔，
    线的 opened_by_record 指向它（已有的线本来就有出处就不改）。返回这条线。一个事务。"""
    if (name is None) == (line_id is None):
        raise InvalidInput("开启新线要给新线的名字，或给一条已有的线，二选一")
    with novels.session(root, novel_id) as s:
        if line_id is None:
            line = new_line(s, novel_id, name, role, opened_by_record=record_id)  # 它会查收束
        else:
            _require_closure(s, record_id)
            line = _line_row(s, line_id)
            if s.get(LineEntry, (record_id, line_id)) is not None:
                raise InvalidInput("这条记录已经在这条线上了")
            line.opened_by_record = line.opened_by_record or record_id
        s.add(LineEntry(record_id=record_id, line_id=line.id, kind=KINDS[0]))
        s.flush()
        return _line_dict(line)


def delete_record(root: Path, novel_id: str, record_id: str, *, line_id: str | None = None) -> None:
    """删记录（它的位置标记一起没，正文不动）。给了 line_id 且记录还在别的线上时，只把它从这条线上拿掉。"""
    with novels.session(root, novel_id) as s:
        _record_row(s, record_id)
        if line_id is not None:
            _line_row(s, line_id)
            others = s.scalar(
                select(LineEntry.line_id).where(LineEntry.record_id == record_id, LineEntry.line_id != line_id).limit(1)
            )
            if others is not None:
                s.execute(delete(LineEntry).where(LineEntry.record_id == record_id, LineEntry.line_id == line_id))
                return
        s.execute(delete(LineRecord).where(LineRecord.id == record_id))


# ---- 章页里的标记：记录原文在章正文里的位置 ----

SPAN_OK, SPAN_RELOCATED, SPAN_STALE = "ok", "relocated", "stale"


def _trim_span(body: str, start: int, end: int) -> tuple[int, int]:
    """范围收缩到去掉首尾空白（记录原文入库时就是 strip 过的）；全是空白时返回 start == end。"""
    piece = body[start:end]
    lead = len(piece) - len(piece.lstrip())
    return start + lead, start + lead + len(piece.strip())


def resolve_span(body: str, text: str, start: int | None, end: int | None) -> tuple[int | None, int | None, str]:
    """记录的位置现在还对不对：位置只在入库时存一次，之后正文可能被手改。返回 (起点, 终点, 状态)。
    位置上的字和记录原文一样 → ok；对不上就在整章里找原文，恰有一处 → relocated（按新位置，不写库）；
    找不到或不止一处 → stale，位置给 None。多处宁可不画也不错画，所以不挑一处猜。"""
    text = text.strip()
    if not text:
        return None, None, SPAN_STALE
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(body):
        first, last = _trim_span(body, start, end)
        if body[first:last] == text:
            return first, last, SPAN_OK
    found = body.find(text)
    if found >= 0 and body.find(text, found + 1) < 0:
        return found, found + len(text), SPAN_RELOCATED
    return None, None, SPAN_STALE


def chapter_marks(root: Path, novel_id: str, chapter_id: str, body: str) -> list[dict]:
    """这一章里已确认的线记录（线也已确认），每条记录在每条线上各一项，按线的颜色序号、再按记录先后排。
    body 是章正文（不含标题行），由调用方读好传进来，正文文件只读一次；没有正文就没有标记。"""
    if not body.strip():
        return []
    with novels.session(root, novel_id) as s:
        rows = s.execute(
            select(LineRecord, LineEntry.line_id, Line.name, Line.serial, LineEntry.kind)
            .join(LineEntry, LineEntry.record_id == LineRecord.id)
            .join(Line, Line.id == LineEntry.line_id)
            .where(LineRecord.chapter_id == chapter_id, LineRecord.state == "", Line.state == "")
            .order_by(Line.serial, LineRecord.created, LineRecord.id)
        ).all()
        out = []
        for rec, line_id, name, serial, kind in rows:
            start, end, status = resolve_span(body, rec.text, rec.start, rec.end)
            out.append(
                {
                    "record_id": rec.id,
                    "line_id": line_id,
                    "line_name": name,
                    "serial": serial,
                    "kind": kind,
                    "text": rec.text,
                    "start": start,
                    "end": end,
                    "status": status,
                }
            )
        return out


def set_span(root: Path, novel_id: str, record_id: str, start, end) -> dict:
    """作者在章页改了记录的范围：位置和原文（范围内的字）一起改，记录在几条线上都跟着变。只有写完的章能改。
    读正文和写库紧挨着做，不另加锁：写章期间页面本来就不显示标记。"""
    with novels.session(root, novel_id) as s:
        chapter_id = _record_row(s, record_id).chapter_id
    if chapter_id is None:
        raise InvalidInput("这条记录没有归属的章，改不了范围")
    chapter = plan.read_chapter(root, novel_id, chapter_id)
    if chapter["status"] != plan.DONE:
        raise InvalidInput("这一章还没写完，写完后才能改范围")
    body = chapter["body"]
    if start is None or end is None:
        raise InvalidInput("要给出范围的起点和终点")
    _check_span(start, end)
    if end > len(body):
        raise InvalidInput("范围超出了这一章的正文")
    first, last = _trim_span(body, start, end)
    if first == last:
        raise InvalidInput("范围不能全是空白")
    if last - first > RECORD_TEXT_MAX:
        raise InvalidInput(f"一条记录的原文最长 {RECORD_TEXT_MAX} 字，选的范围太长了")
    with novels.session(root, novel_id) as s:
        rec = _record_row(s, record_id)
        rec.start, rec.end, rec.text = first, last, body[first:last]
    return {"start": first, "end": last, "text": body[first:last]}


# ---- 待确认 ----


def pending_row(s: Session, obj_id: str, models: tuple):
    """在给定的几张表里按 id 找一行待确认的东西（id 全书唯一，所以不用另外告诉是哪张表）。"""
    ids.check_id(obj_id, "待确认的项")
    row = next((r for r in (s.get(m, obj_id) for m in models) if r is not None), None)
    if row is None:
        raise NotFound("找不到这一项")
    if row.state != PENDING:
        raise InvalidInput("这一项不是待确认的")
    return row


def _retarget(s: Session, rec: LineRecord, kind: str | None, line_id: str | None) -> None:
    """采纳时顺手改记录的种类或所在的线。记录在几条线上就说不清改哪一条，要求先整理成一条。"""
    entries = list(s.scalars(select(LineEntry).where(LineEntry.record_id == rec.id)))
    if len(entries) != 1:
        raise InvalidInput("这条记录在几条线上，请先整理再采纳")
    if kind is not None:
        _check_kind(kind)
    if line_id is not None:
        _line_row(s, line_id)
    s.execute(
        update(LineEntry)
        .where(LineEntry.record_id == rec.id)
        .values(kind=kind or entries[0].kind, line_id=line_id or entries[0].line_id)
    )


def accept(root: Path, novel_id: str, obj_id: str, *, kind: str | None = None, line_id: str | None = None) -> None:
    """采纳待确认的线或记录：变成正式的。kind、line_id 只对记录有用：采纳时改种类或移到别的线。
    采纳的是规划建的新线候选时，同一事务里把它挂到用到它的卡上（proposals.attach_accepted_line）。"""
    with novels.session(root, novel_id) as s:
        row = pending_row(s, obj_id, (Line, LineRecord))
        if kind is not None or line_id is not None:
            if not isinstance(row, LineRecord):
                raise InvalidInput(RETARGET_ONLY_RECORDS)
            _retarget(s, row, kind, line_id)
        row.state = ""
        if isinstance(row, Line):
            s.flush()
            proposals.attach_accepted_line(s, row, _card_fingerprint)


def _card_fingerprint(card: Card) -> str:
    return plan.planning_fingerprint(
        body=card.body,
        idea=card.idea,
        questions=card.questions,
        attached_lines=card.attached_lines,
        people=card.people,
    )


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝待确认的线或记录：整个删掉。拒绝候选线要清引用，和删线是同一条路。"""
    with novels.session(root, novel_id) as s:
        row = pending_row(s, obj_id, (Line, LineRecord))
        if isinstance(row, Line):
            proposals.remove_line(s, row)
        else:
            s.execute(delete(LineRecord).where(LineRecord.id == obj_id))
