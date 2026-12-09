"""节拍表（beats 表）的存取：一卷里按顺序排的场景，每个场景一个节拍，可以挂线、挂伏笔。

节拍表是故事卡的上一层：作者先排场景，再把相邻的几个场景合成一张建议卡（compose_card）。
"这个节拍的卡已经写完"不存，由卡的章现算（is_card_done 只此一处）；"节拍有没有卡"看 card_id：
卡被拒绝时 cardplan.reject_card 把节拍的 card_id 置空（id 记在卡的 released_beats 上），撤销拒绝时再挂回。
AI 提的节拍以 state == "pending" 落库，采纳、拒绝走 /pending（storage/pending.py 按 PENDING_MODELS 分发到这里）。
聊天里 AI 一次改一批节拍走 edit_volume（一个事务），撤销靠 plan_undo 里存的改前整卷节拍（只存节拍自己的列和顺序）和改后快照（undo_edit）。
"卡已开写"（卡里有一章写过，聊天就不能动它的节拍）由 is_card_started 判断，和"卡写完"的 is_card_done 是两个口径。

对外一律是字典；校验都在这里的入口函数里做一次。
"""

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, changes, ids, lines, novels, plan, plan_undo, refs, seeds
from novel_platform.storage.files import stamp
from novel_platform.storage.models import LINE_KINDS, Beat, Card, Chapter, Line, Seed, Volume

PENDING_MODELS = (Beat,)  # 待确认的表；storage/pending.py 按 id 在这里找
TEXT_MAX = 200
TEXT_FIELDS = {
    "who": "谁",
    "place": "在什么地方",
    "goal": "场景目标",
    "conflict": "冲突",
    "outcome": "结果和价值的变化",
    "plant": "埋下什么",
    "why": "理由",
    "change": "主角变化",
    "note": "备注",
}
FIELDS = (*TEXT_FIELDS, "line_id", "kind", "close_seed_id")  # 作者、AI 能给的字段
TITLE_MAX = 20  # 合成的卡的标题：取第一个节拍的目标，最多这么多字
NOT_ADJACENT = "只能合并相邻的节拍"


def is_card_done(beat: Beat, card_chapters: list[str]) -> bool:
    """节拍所在的卡全部写完：卡有章，章的状态全是 done。card_chapters 是这张卡每一章的状态。
    只表示卡写完，不表示节拍并入了正文。待确认的节拍永远不算。口径可能要改，所以只在这一处。"""
    return beat.state == "" and bool(card_chapters) and all(status == plan.DONE for status in card_chapters)


def is_card_started(card_chapters: list[str]) -> bool:
    """卡已开写：卡有章，而且有一章写过（写到一半或写完，不只是计划）。开写的卡里的节拍，聊天里的 AI 不能改，撤销也不能动。"""
    return any(status != plan.PLANNED for status in card_chapters)


# ---- 校验 ----


def _checked(s: Session, current: dict, given: dict) -> dict:
    """current 是现有的值（新增时是空值），given 是这次要改的；返回校验过的整套字段。
    挂线必须有种类、不挂线种类必须空；把线改成不挂而没提种类时，种类跟着清空。"""
    unknown = sorted(set(given) - set(FIELDS))
    if unknown:
        raise InvalidInput(f"节拍没有这些字段：{'、'.join(unknown)}")
    if given.get("line_id", True) is None:
        given = {"kind": "", **given}
    merged = {**current, **given}
    out = {key: plan.check_text(merged[key], label, TEXT_MAX) for key, label in TEXT_FIELDS.items()}
    if not out["goal"]:
        raise InvalidInput("场景目标不能空")
    line_id, kind = merged["line_id"], merged["kind"]
    if line_id is None:
        if kind:
            raise InvalidInput("不挂线的节拍没有种类")
    else:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到这条线")
        if kind not in LINE_KINDS:
            raise InvalidInput(f"挂线的节拍要选种类：{' / '.join(LINE_KINDS)}")
    seed_id = merged["close_seed_id"]
    if seed_id is not None:
        ids.check_id(seed_id, "伏笔")
        seed = s.get(Seed, seed_id)
        if seed is None:
            raise NotFound("找不到这笔伏笔")
        if not seeds.is_planted(seed):
            raise InvalidInput("这笔伏笔还没埋下，不能收")
    return {**out, "line_id": line_id, "kind": kind if line_id else "", "close_seed_id": seed_id}


def _row(s: Session, beat_id) -> Beat:
    ids.check_id(beat_id, "节拍")
    row = s.get(Beat, beat_id)
    if row is None:
        raise NotFound("找不到这个节拍")
    return row


def _in_volume(s: Session, volume: str) -> list[Beat]:
    return list(s.scalars(select(Beat).where(Beat.volume_id == volume).order_by(Beat.position)))


def _renumber(s: Session, volume: str) -> None:
    s.flush()
    for position, row in enumerate(_in_volume(s, volume), 1):
        row.position = position


# ---- 读 ----


def _dicts(s: Session, rows: list[Beat]) -> list[dict]:
    line_by = {x.id: x for x in s.scalars(select(Line).where(Line.id.in_({r.line_id for r in rows if r.line_id})))}
    seed_by = {
        x.id: x for x in s.scalars(select(Seed).where(Seed.id.in_({r.close_seed_id for r in rows if r.close_seed_id})))
    }
    card_by = {c.id: c for c in s.scalars(select(Card).where(Card.id.in_({r.card_id for r in rows if r.card_id})))}
    statuses: dict[str, list[str]] = {}
    for card_id, status in s.execute(select(Chapter.card_id, Chapter.status).where(Chapter.card_id.in_(list(card_by)))):
        statuses.setdefault(card_id, []).append(status)
    out = []
    for r in rows:
        line, seed, card = line_by.get(r.line_id), seed_by.get(r.close_seed_id), card_by.get(r.card_id)
        out.append(
            {
                "id": r.id,
                "position": r.position,
                "who": r.who,
                "place": r.place,
                "line": {"id": line.id, "name": line.name, "serial": line.serial} if line else None,
                "kind": r.kind if line else "",
                "goal": r.goal,
                "conflict": r.conflict,
                "outcome": r.outcome,
                "plant": r.plant,
                "why": r.why,
                "change": r.change,
                "note": r.note,
                "close_seed": {"id": seed.id, "what": seed.what} if seed else None,
                "state": r.state,
                "card": (
                    {"id": card.id, "title": plan.card_title(card.body), "pending": card.pending, "status": card.status}
                    if card
                    else None
                ),
                "card_done": is_card_done(r, statuses.get(r.card_id, [])) if card else False,
                "card_started": is_card_started(statuses.get(r.card_id, [])) if card else False,
                "created": r.created,
            }
        )
    return out


def list_beats(root: Path, novel_id: str, volume: str) -> list[dict]:
    """这一卷的节拍，按 position。每项：id、position、who、place、line {id,name,serial}|None、kind、goal、conflict、outcome、
    plant、why、change、note、close_seed {id,what}|None、state、card {id,title,pending,status}|None、card_done、
    card_started（卡里有一章写过，见 is_card_started）、created。"""
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        return _dicts(s, _in_volume(s, volume))


def planned_on_line(root: Path, novel_id: str, line_id: str) -> list[dict]:
    """挂在这条线上、还没写成正文的节拍（线页面的「计划中」）：已确认、所在卡没写完（is_card_done 为假）。
    待采纳的不算：is_card_done 对它们永远是假，不先排除就会把作者没采纳的提议当成计划。
    按卷号、节拍顺序排；每项是 list_beats 的样子再加 volume {id, position, name}。"""
    with novels.session(root, novel_id) as s:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到这条线")
        rows = s.execute(
            select(Beat, Volume)
            .join(Volume, Beat.volume_id == Volume.id)
            .where(Beat.line_id == line_id, Beat.state == "")
            .order_by(Volume.position, Beat.position)
        ).all()
        volume_of = {beat.id: {"id": v.id, "position": v.position, "name": v.name} for beat, v in rows}
        return [
            {**item, "volume": volume_of[item["id"]]}
            for item in _dicts(s, [beat for beat, _ in rows])
            if not item["card_done"]
        ]


# ---- 增删改 ----


def _append(s: Session, volume: str, fields: dict, state: str) -> Beat:
    """在事务里校验并加一个节拍在这一卷的末尾（add_beat、add_mainline 共用）。卷在不在由调用方先查。"""
    current = {key: "" for key in TEXT_FIELDS} | {"line_id": None, "kind": "", "close_seed_id": None}
    last = s.scalar(select(func.max(Beat.position)).where(Beat.volume_id == volume)) or 0
    row = Beat(
        id=ids.new_id(s),
        volume_id=volume,
        position=last + 1,
        state=state,
        created=stamp(),
        **_checked(s, current, fields),
    )
    s.add(row)
    s.flush()
    return row


def add_beat(root: Path, novel_id: str, volume: str, fields: dict, *, state: str = "") -> dict:
    """加一个节拍在这一卷的末尾。作者手写的 state 是空串（已确认），AI 提的传 "pending"。"""
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        return _dicts(s, [_append(s, volume, fields, state)])[0]


def add_mainline(root: Path, novel_id: str, volume: str, nodes: list[dict], line: dict | None) -> dict:
    """把这一卷的主线节点一次存下（一个事务：有一个节点被拒，线和节拍都不写，重试不会重复）。
    书里已有已确认的主线就往它上面加；没有就用 line {name, role} 新建一条主线。每个节点按顺序成为这一卷已确认的节拍，挂主线。
    存完把这一卷记为主线做完；已经做完的卷再存会被拒（防重复提交）。返回 {"line": {id,name,serial}, "beats": [节拍字典…]}。"""
    with novels.session(root, novel_id) as s:
        row = plan.volume_row(s, volume)
        if row.mainline_done:
            raise InvalidInput("这一卷的主线已经存过了")
        main = s.scalar(select(Line).where(Line.is_main, Line.state == ""))
        if main is None:
            if not line:
                raise InvalidInput("书里还没有主线，要先给主线起名")
            main = lines.new_line(s, novel_id, line.get("name"), line.get("role", ""), is_main=True)
        added = [_append(s, volume, {**node, "line_id": main.id}, "") for node in nodes]
        row.mainline_done = True
        return {"line": {"id": main.id, "name": main.name, "serial": main.serial}, "beats": _dicts(s, added)}


def edit_beat(root: Path, novel_id: str, beat_id: str, fields: dict) -> None:
    """改节拍：只改给了的字段。"""
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        current = {key: getattr(row, key) for key in FIELDS} | {
            "kind": row.kind if row.line_id else ""
        }  # 线被删后种类是残留
        for key, value in _checked(s, current, fields).items():
            setattr(row, key, value)


def delete_beat(root: Path, novel_id: str, beat_id: str) -> None:
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        volume = row.volume_id
        s.delete(row)
        _renumber(s, volume)


def move_beat(root: Path, novel_id: str, beat_id: str, delta: int) -> None:
    """上移（-1）、下移（1）一格，只在同一组里动：同一张卡的节拍是一组，没有卡的节拍是一组。已经在边上就不动、不报错。"""
    if delta not in (-1, 1):
        raise InvalidInput("delta 只能是 -1 或 1")
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        rows = _in_volume(s, row.volume_id)
        members = [r for r in rows if r.card_id == row.card_id]
        there = members.index(row) + delta
        if 0 <= there < len(members):
            other = members[there]
            row.position, other.position = other.position, row.position


# ---- 聊天里 AI 一次改一批（一个事务），撤销靠整份快照 ----

OPS = ("edit", "delete", "move", "add")
_COLUMNS = (
    "id",
    *TEXT_FIELDS,
    "line_id",
    "kind",
    "close_seed_id",
    "card_id",
    "created",
)  # 撤销快照只存节拍自己的这几列


def _started_cards(s: Session, card_ids: set) -> set:
    """这些卡里已开写的（is_card_started）。"""
    statuses: dict[str, list[str]] = {}
    for card_id, status in s.execute(select(Chapter.card_id, Chapter.status).where(Chapter.card_id.in_(card_ids))):
        statuses.setdefault(card_id, []).append(status)
    return {card_id for card_id, got in statuses.items() if is_card_started(got)}


def _columns(row: Beat) -> dict:
    return {key: getattr(row, key) for key in _COLUMNS}


def _snapshot(s: Session, volume: str, skip: frozenset | set = frozenset()) -> list[dict]:
    """这一卷已确认的节拍，按顺序，每项只有节拍自己的列（_COLUMNS）；比较时不看编号（顺序由列表顺序表示）。
    不放卡的状态、线名、伏笔原文：作者写别的章、采纳建议卡、改线名都不该挡撤销。
    待确认的不进来，skip 里的（改的时候还是待确认、之后才被采纳的）也不进来：作者之后采纳、拒绝别的提议，不挡撤销。"""
    s.flush()
    return [_columns(r) for r in _in_volume(s, volume) if r.state == "" and r.id not in skip]


def _contiguous(order: list[Beat], card_id: str) -> bool:
    at = [n for n, r in enumerate(order) if r.card_id == card_id]
    return not at or at[-1] - at[0] + 1 == len(at)


def edit_volume(root: Path, novel_id: str, volume: str, ops: list[dict], summary: str) -> dict:
    """在一个事务里按顺序做完一批对这一卷节拍的改动；任何一条不合格整批不写（抛 InvalidInput / NotFound）。
    ops 每项（线、伏笔已经是 id）：{"op": "edit", "beat": id, "fields": {...}}、{"op": "delete", "beat": id}、
    {"op": "move", "beat": id, "after": id | "start" | "end"}、{"op": "add", "after": id | "start" | "end", "fields": {...}}。
    能动的只有这一卷已确认、所在卡没开写的节拍；新加、挪动的要排在最后一个开写的卡的节拍之后；
    这一批碰到的卡（被动的节拍所在的卡、落点前后节拍所在的卡）改前连续的，改后仍要连续。字段校验同 _checked。
    成功后记一条改动（ref 是这一卷的卷纲，summary 前加「节拍表：」），在 plan_undo 存撤销要的东西：
    old 是改前整卷全部节拍（含待确认）的列、position、state，按顺序；new 是改后已确认节拍的快照；waiting 是改后还待确认的 id。
    返回 {"change_id", "done": [{"op", "before": 节拍字典|None, "after": 节拍字典|None}], "beats": 改后的 list_beats}。"""
    if not isinstance(ops, list) or not ops:
        raise InvalidInput("至少要有一条改动")
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        order = _in_volume(s, volume)
        original = list(order)
        old = [{**_columns(r), "position": r.position, "state": r.state} for r in order]
        number = {r.id: r.position for r in order}  # 报错里的「第 N 个」：改前的编号，和节拍表页面一致
        started = _started_cards(s, {r.card_id for r in order if r.card_id})
        removed: set[str] = set()
        placed: list[Beat] = []  # 被加、被挪的（之后又被删的会拿掉）
        touched: set[str] = set()  # 这一批碰到的卡
        done: list[tuple[str, dict | None, Beat | None]] = []

        def editable(beat_id) -> Beat:
            ids.check_id(beat_id, "节拍")
            if beat_id in removed:
                raise InvalidInput(f"第 {number[beat_id]} 个节拍在这一批里已经删了")
            row = s.get(Beat, beat_id)
            if row is None or row.volume_id != volume:
                raise NotFound("这一卷里没有这个节拍")
            if row.state:
                raise InvalidInput(f"第 {number[beat_id]} 个节拍还在等作者采纳，请他在节拍表里采纳或拒绝")
            if row.card_id in started:
                raise InvalidInput(f"第 {number[beat_id]} 个节拍所在的故事卡已经开始写了，它的节拍不能改")
            if row.card_id:
                touched.add(row.card_id)
            return row

        def landing(after) -> int:
            """落点在 order 里的下标（after 是节拍 id、"start" 或 "end"）；顺带把落点前后节拍的卡记进 touched。"""
            if after in ("start", "end"):
                at = 0 if after == "start" else len(order)
            else:
                ids.check_id(after, "节拍")
                if after in removed:
                    raise InvalidInput(f"第 {number[after]} 个节拍在这一批里已经删了")
                found = [n for n, r in enumerate(order) if r.id == after]
                if not found:
                    raise NotFound("要放在它后面的节拍不在这一卷里")
                at = found[0] + 1
            touched.update(r.card_id for r in order[max(at - 1, 0) : at + 1] if r.card_id)
            return at

        def fields_of(op: dict) -> dict:
            fields = op.get("fields")
            if not isinstance(fields, dict):
                raise InvalidInput("fields 要是一组栏和值")
            return fields

        for op in ops:
            kind = op.get("op") if isinstance(op, dict) else None
            if kind not in OPS:
                raise InvalidInput(f"不认识的改动：{kind}，只能是 {' / '.join(OPS)}")
            if kind != "add" and "beat" not in op:
                raise InvalidInput(f"{kind} 要写改哪个节拍（beat）")
            if kind == "edit":
                row = editable(op["beat"])
                before = _dicts(s, [row])[0]
                current = {key: getattr(row, key) for key in FIELDS} | {"kind": row.kind if row.line_id else ""}
                for key, value in _checked(s, current, fields_of(op)).items():
                    setattr(row, key, value)
                done.append((kind, before, row))
            elif kind == "delete":
                row = editable(op["beat"])
                done.append((kind, _dicts(s, [row])[0], None))
                order.remove(row)
                if row in placed:
                    placed.remove(row)
                removed.add(row.id)
                s.delete(row)
            elif kind == "move":
                row = editable(op["beat"])
                if op.get("after") == row.id:
                    raise InvalidInput(f"第 {number[row.id]} 个节拍不能挪到它自己后面")
                before = _dicts(s, [row])[0]
                order.remove(row)
                order.insert(landing(op.get("after")), row)
                if row not in placed:
                    placed.append(row)
                done.append((kind, before, row))
            else:
                at = landing(op.get("after"))
                row = _append(s, volume, fields_of(op), "")
                order.insert(at, row)
                placed.append(row)
                done.append((kind, None, row))
        last_started = max((n for n, r in enumerate(order) if r.card_id in started), default=-1)
        if any(order.index(r) <= last_started for r in placed):
            raise InvalidInput("新加或挪动的节拍不能排到已经开始写的故事卡的节拍前面")
        for card_id in touched:
            if _contiguous(original, card_id) and not _contiguous(order, card_id):
                raise InvalidInput("这一批会把同一张故事卡的节拍拆开，同一张卡的节拍要挨在一起")
        for position, row in enumerate(order, 1):
            row.position = position
        _renumber(s, volume)
        new = _snapshot(s, volume)
        result_done = [
            {"op": kind, "before": before, "after": _dicts(s, [row])[0] if row is not None else None}
            for kind, before, row in done
        ]
        listed = _dicts(s, _in_volume(s, volume))
        waiting = [r["id"] for r in listed if r["state"]]
    change_id = changes.append_log(root, novel_id, refs.outline_ref(volume), "ai", f"节拍表：{summary}")
    plan_undo.add(novel_id, change_id, [{"volume": volume, "old": old, "new": new, "waiting": waiting}])
    return {"change_id": change_id, "done": result_done, "beats": listed}


def _undo_refusal(s: Session, entry: dict) -> str | None:
    """这次批量改还能不能撤：不能就返回给作者看的原因（undo_edit、can_undo_edit 共用）。「第 n 个」是改前的编号。
    先看撤销要动的已确认节拍（被删的要插回、被改的要改回）：挂的线、伏笔、卡还在不在，卡现在有没有开写；
    再看节拍表在这之后有没有被改过（只比节拍自己的列）。"""
    current = {r.id: r for r in _in_volume(s, entry["volume"])}
    for item in entry["old"]:
        if item["state"]:
            continue  # 改的时候还待确认的：撤销不动它的内容
        row = current.get(item["id"])
        if row is not None and _columns(row) == {key: item[key] for key in _COLUMNS}:
            continue  # 撤销不改它
        n = item["position"]
        if row is None:
            if item["line_id"] and s.get(Line, item["line_id"]) is None:
                return f"第 {n} 个节拍挂的线已经被删了，不能撤销"
            if item["close_seed_id"] and s.get(Seed, item["close_seed_id"]) is None:
                return f"第 {n} 个节拍回收的伏笔已经被删了，不能撤销"
            if item["card_id"] and s.get(Card, item["card_id"]) is None:
                return f"第 {n} 个节拍所在的故事卡已经被删了，不能撤销"
        if item["card_id"] and _started_cards(s, {item["card_id"]}):
            return f"第 {n} 个节拍所在的故事卡已经开始写了，不能撤销"
    if _snapshot(s, entry["volume"], set(entry["waiting"])) != entry["new"]:
        return "节拍表在这之后又被改过，不能直接撤销"
    return None


def can_undo_edit(root: Path, novel_id: str, change_id: str) -> bool:
    """聊天里那行「已改」还能不能撤（刷新页面后决定给不给撤销按钮）。"""
    entries = plan_undo.get(novel_id, change_id)
    if entries is None:
        return False
    with novels.session(root, novel_id) as s:
        return _undo_refusal(s, entries[0]) is None


def undo_edit(root: Path, novel_id: str, change_id: str) -> str:
    """撤销一次 edit_volume：已确认节拍的列还原成改前（被删的按原 id、原 created 重建，新加的删掉）；
    顺序按改前整卷全部节拍（含待确认）的顺序，改前没有的节拍排在最后、彼此保持现在的顺序。
    改的时候还待确认的节拍只排顺序、不动内容（之后被采纳、拒绝都照现在的）。检查和还原在同一个事务里。返回卷 id。"""
    entries = plan_undo.get(novel_id, change_id)
    if entries is None:
        raise NotFound("找不到这次改动，只有这次启动之后改的才能撤销")
    entry = entries[0]
    volume = entry["volume"]
    with novels.session(root, novel_id) as s:
        refusal = _undo_refusal(s, entry)
        if refusal:
            raise InvalidInput(refusal)
        rows = {r.id: r for r in _in_volume(s, volume)}
        confirmed_before = {item["id"] for item in entry["old"] if not item["state"]}
        for item in entry["new"]:
            if item["id"] not in confirmed_before:
                s.delete(rows.pop(item["id"]))
        ordered = []
        for item in entry["old"]:
            row = rows.pop(item["id"], None)
            if not item["state"]:
                if row is None:
                    row = Beat(volume_id=volume, position=0)
                    s.add(row)
                for key in _COLUMNS:
                    setattr(row, key, item[key])
                row.state = ""
            if row is not None:
                ordered.append(row)
        rest = sorted(rows.values(), key=lambda r: r.position)  # 改前没有的（之后作者加的、AI 新提的）
        for position, row in enumerate([*ordered, *rest], 1):
            row.position = position
        _renumber(s, volume)
    plan_undo.remove(novel_id, change_id)
    changes.append_log(root, novel_id, refs.outline_ref(volume), "user", "撤销了对这一卷节拍表的改动")
    return volume


# ---- 合成建议卡 ----


def _idea_text(chosen: list[Beat]) -> str:
    rows = []
    for n, beat in enumerate(chosen, 1):
        parts = [f"{TEXT_FIELDS[key]}：{getattr(beat, key)}" for key in TEXT_FIELDS if getattr(beat, key)]
        rows.append(f"{n}. " + "；".join(parts))
    return "\n".join(rows)


def compose_card(root: Path, novel_id: str, volume: str, beat_ids: list[str]) -> str:
    """把相邻的几个节拍合成一张建议卡，返回新卡 id。至少两个、都在这一卷、都还没有卡、都已确认，
    而且在这一卷的节拍序列里连续（中间不能夹别的节拍）。先校验，再建卡，再给节拍记卡 id；
    建卡后发现有节拍被删了：把新卡拒绝掉，抛 InvalidInput，不留没人认领的卡。"""
    wanted = list(dict.fromkeys(beat_ids))
    if len(wanted) < 2:
        raise InvalidInput("至少选两个节拍")
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        everything = _in_volume(s, volume)
        for beat_id in wanted:
            ids.check_id(beat_id, "节拍")
        chosen = [b for b in everything if b.id in wanted]
        if len(chosen) != len(wanted):
            raise InvalidInput("有节拍不在这一卷里")
        if any(b.state for b in chosen):
            raise InvalidInput("待确认的节拍要先采纳")
        if any(b.card_id for b in chosen):
            raise InvalidInput("有节拍已经合成过卡")
        first = everything.index(chosen[0])
        if everything[first : first + len(chosen)] != chosen:
            raise InvalidInput(NOT_ADJACENT)
        title = chosen[0].goal[:TITLE_MAX]
        body = plan.idea_card_body(title, _idea_text(chosen))
    card = plan.add_card(
        root, novel_id, plan.new_card_id(root, novel_id), "", body, source="ai", pending=plan.PENDING_NEW, volume=volume
    )
    with novels.session(root, novel_id) as s:
        rows = [s.get(Beat, beat_id) for beat_id in wanted]
        if all(rows):
            for row in rows:
                row.card_id = card["id"]
            return card["id"]
    cardplan.reject_card(root, novel_id, card["id"], volume=volume)  # 校验之后有节拍被删了：不留没人认领的建议卡
    raise InvalidInput("有节拍已经被删了，请刷新后重选")


# ---- 待确认（storage/pending.py 按 PENDING_MODELS 分发到这里）----


def accept(root: Path, novel_id: str, obj_id: str) -> None:
    with novels.session(root, novel_id) as s:
        lines.pending_row(s, obj_id, PENDING_MODELS).state = ""


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝：删掉这个节拍。"""
    with novels.session(root, novel_id) as s:
        row = lines.pending_row(s, obj_id, PENDING_MODELS)
        volume = row.volume_id
        s.delete(row)
        _renumber(s, volume)
