"""故事线。线上的点就是归它的那些步：线库、线卡、卷纲、总览都从步取，这里不另存一份。

一步主要归一条线（Step.line_id），还可以撞上、加入、引出别的线（step_lines）。完没完看记没记着在哪一步完的：推演写结果时说
“这条线到这里有了结果”就记上，作者也能自己标；那一步拿掉、重推了，这条线就又没完。
待确认的线（PENDING）和候选（CANDIDATE）还没真的开，读的人自己看 state。

收 Session 的函数在调用方的事务里做；要能撤的，由调用方包一次 changes.recording。
"""

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, line_records, novels, proposals, seeds
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.line_records import KEEP, add_record, node_note, set_entries  # noqa: F401 写后更新从这里取
from novel_platform.storage.models import (
    Card,
    Chapter,
    Character,
    Issue,
    Line,
    LineRecord,
    Seed,
    Step,
    StepChapter,
    StepLine,
    StepUse,
    Volume,
)
from novel_platform.storage.timeline import Timeline

PENDING = proposals.PENDING
CANDIDATE = "candidate"  # 留着以后用的：作者把一个问题留作故事线，开书时修好的矛盾
RELATIONS = {"hit": "撞上", "join": "加入", "spawn": "引出"}
NAME_MAX = 60
_COLOR_MAX = 20
ABSENT_NOTICE = 5  # 一条线隔了这么多章没出现就提醒
_FOR_UPDATE = ("is_main", "is_long", "is_reference", "main_impact", "planned_clash", "people_note")  # 只有写后更新在用
_HOMES = {"card": Card, "volume": Volume}  # 候选能用在哪里


# ---- 读 ----


@dataclass
class Point:
    """线上的一个点：归这条线的一步。order 是它在全书所有的步里排第几，跨线能比；n 是它在自己那张卡里第几步；
    chapters 是写在全书第几章到第几章，没分章是空的；relations 是它碰上的别的线 [{kind, line_id}]。"""

    step: Step
    order: int
    n: int
    chapters: list[int]
    at: tuple | None  # 最后写在哪，和 Timeline.written 比
    relations: list[dict] = field(default_factory=list)


def points(s: Session, order: Timeline) -> dict[str, list[Point]]:
    """{线 id: 它的点，按故事的先后}。一步只在主要归的那条线里出现一次。"""
    nth = {card_id: n for n, card_id in enumerate(order.card_ids)}
    formal = select(Step.id, Step.card_id, Step.position, Step.line_id).where(Step.draft_of.is_(None))
    rows = sorted(s.execute(formal), key=lambda x: (nth[x.card_id], x.position, x.id))
    mine = {x.id: x for x in s.scalars(select(Step).where(Step.id.in_([r.id for r in rows if r.line_id])))}
    chapters, relations = defaultdict(list), defaultdict(list)
    for step_id, chapter_id in s.execute(select(StepChapter.step_id, StepChapter.chapter_id)):
        chapters[step_id].append(chapter_id)
    for x in s.scalars(select(StepLine)):
        relations[x.step_id].append({"kind": x.kind, "line_id": x.line_id})
    out, in_card = defaultdict(list), defaultdict(int)
    for number, row in enumerate(rows, 1):
        in_card[row.card_id] += 1
        if row.line_id is None:
            continue
        here = [c for c in chapters[row.id] if order.number(c)]
        at = max((order.chapter(c).at for c in here), default=None)
        told = sorted(map(order.number, here))
        point = Point(mine[row.id], number, in_card[row.card_id], told, at, relations[row.id])
        out[row.line_id].append(point)
    return out


def people(s: Session) -> dict[str, set[str]]:
    """{线 id: 它的步用到的人物 id}。"""
    out = defaultdict(set)
    used = select(Step.line_id, StepUse.target).join(StepUse, StepUse.step_id == Step.id)
    for line_id, target in s.execute(used.where(Step.line_id.is_not(None), Step.draft_of.is_(None))):
        kind, _, person_id = target.partition(":")
        if kind == fields.PERSON:
            out[line_id].add(person_id)
    return out


def _summary(line: Line, mine: list[Point], written: list[tuple]) -> dict:
    """完没完、最后写到第几章、之后又写完了几章（完了的、还没写过的不提醒）。"""
    is_open = line.state == "" and line.end_step_id is None
    last = max((x.at for x in mine if x.at), default=None)
    return {
        "open": is_open,
        "last_chapter": max((n for x in mine for n in x.chapters), default=0),
        "absent_chapters": sum(at > last for at in written) if is_open and last else None,
        "absent_notice": ABSENT_NOTICE,
    }


def line_dict(row: Line) -> dict:
    cells = ("id", "name", "role", "serial", "color", "state", "end_step_id", "used_in", "created")
    return {k: getattr(row, k) for k in (*cells, *_FOR_UPDATE)}


def list_lines(root: Path, novel_id: str) -> list[dict]:
    """全部的线（待确认的、候选也在内，看 state），先建的在前：line_dict 的几格，加完没完、最后一章、几章没出现。"""
    with novels.session(root, novel_id) as s:
        order = Timeline(s)
        found = points(s, order)
        rows = s.scalars(select(Line).order_by(Line.serial))
        return [{**line_dict(x), **_summary(x, found[x.id], order.written)} for x in rows]


def read_line(root: Path, novel_id: str, line_id: str) -> dict:
    """一条线：list_lines 的一项，加 steps 它的点 [{n, event, choice, result, chapters}]；records 只给写后更新。"""
    with novels.session(root, novel_id) as s:
        row, order = line_row(s, line_id), Timeline(s)
        mine = points(s, order)[line_id]
        steps = [
            {**{k: getattr(x.step, k) for k in ("event", "choice", "result")}, "n": x.n, "chapters": x.chapters}
            for x in mine
        ]
        records = line_records.of_line(s, order, line_id)
        return {**line_dict(row), **_summary(row, mine, order.written), "steps": steps, "records": records}


def by_person(s: Session) -> dict[str, list[dict]]:
    """{人物 id: 相关的、已确认的线 [{id, name, open, last_chapter}]}。"""
    order = Timeline(s)
    found, related, out = points(s, order), people(s), defaultdict(list)
    for line in s.scalars(select(Line).where(Line.state == "").order_by(Line.serial)):
        told = _summary(line, found[line.id], order.written)
        shown = {"id": line.id, "name": line.name, **{k: told[k] for k in ("open", "last_chapter")}}
        for person_id in related[line.id]:
            out[person_id].append(shown)
    return out


def names_of(s: Session, person_ids: set[str]) -> list[str]:
    rows = s.execute(select(Character.name).where(Character.id.in_(person_ids)).order_by(Character.created))
    return [name for (name,) in rows]


# ---- 建、改 ----


def line_row(s: Session, line_id: str) -> Line:
    row = s.get(Line, ids.check_id(line_id, "线"))
    if row is None:
        raise NotFound("找不到这条线")
    return row


def _step_row(s: Session, step_id: str) -> Step:
    row = s.get(Step, ids.check_id(step_id, "一步"))
    if row is None or row.draft_of:
        raise NotFound("找不到这一步")
    return row


def _check_name(s: Session, name, *, own_id: str | None = None) -> str:
    name = checks.check_text(name, "线名", NAME_MAX)
    if not name:
        raise InvalidInput("线名不能为空")
    other = s.scalar(select(Line.id).where(Line.name == name))
    if other is not None and other != own_id:
        raise InvalidInput(f"已经有一条叫「{name}」的线")
    return name


def new_line(
    s: Session, novel_id: str, name: str, role: str = "", *, state: str = "", color: str = "", **for_update
) -> Line:
    """加一条线。role 是它最终要到哪里。颜色序号取书上的计数器再加一，删线不回退，所以颜色不会换人。"""
    if state not in ("", PENDING, CANDIDATE):
        raise InvalidInput(f"线的状态只能是空、{PENDING} 或 {CANDIDATE}")
    book = novels.get_book(s, novel_id)
    row = Line(id=ids.new_id(s), name=_check_name(s, name), state=state, created=stamp(), **for_update)
    book.line_serial += 1
    row.serial = book.line_serial
    s.add(row)
    s.flush()
    edit(s, row.id, role=role, color=color)
    return row


def create_line(root: Path, novel_id: str, name: str, role: str = "", **more) -> dict:
    with novels.session(root, novel_id) as s:
        return line_dict(new_line(s, novel_id, name, role, **more))


def edit(
    s: Session, line_id: str, *, name: str | None = None, role: str | None = None, color: str | None = None
) -> None:
    """改名、介绍、颜色，没给的不动。"""
    row = line_row(s, line_id)
    if name is not None:
        row.name = _check_name(s, name, own_id=line_id)
    if role is not None:
        row.role = checks.check_text(role, "线的介绍", checks.TEXT_MAX)
    if color is not None:
        row.color = checks.check_name(color, "颜色", _COLOR_MAX)
    s.flush()


def remove(s: Session, line_id: str) -> None:
    """删线。它的步、伏笔留着，只是不再归它。"""
    proposals.remove_line(s, line_row(s, line_id))


def merge(s: Session, from_id: str, into_id: str) -> None:
    """并入：from 的步、伏笔、别处对它的指向都改到 into，然后 from 消失。into 还没完的，合起来也算没完。"""
    if from_id == into_id:
        raise InvalidInput("不能把一条线并入它自己")
    source = line_row(s, from_id)
    line_row(s, into_id)
    for model in (Step, Seed, Issue):
        s.execute(update(model).where(model.line_id == from_id).values(line_id=into_id))
    s.flush()
    there = set(s.scalars(select(StepLine.step_id).where(StepLine.line_id == into_id)))
    there |= set(s.scalars(select(Step.id).where(Step.line_id == into_id)))  # 一步不能碰上它自己归的线
    for row in s.scalars(select(StepLine).where(StepLine.line_id == from_id)):
        if row.step_id not in there:
            s.add(StepLine(step_id=row.step_id, line_id=into_id, kind=row.kind))
        s.delete(row)
    own = select(Step.id).where(Step.line_id == into_id)
    s.execute(delete(StepLine).where(StepLine.line_id == into_id, StepLine.step_id.in_(own)))
    line_records.move(s, from_id, into_id)
    proposals.remap_refs(s, from_id, into_id)
    proposals.remove_line(s, source)


# ---- 步归哪条线、碰上哪条线 ----


def relate(s: Session, step_id: str, line_id: str, kind: str) -> None:
    """这一步还碰上了另一条线；同一条线再说一次就是改成现在这种。"""
    if kind not in RELATIONS:
        raise InvalidInput(f"只能是{'、'.join(RELATIONS.values())}")
    step = _step_row(s, step_id)
    line_row(s, line_id)
    if step.line_id == line_id:
        raise InvalidInput("这一步本来就归这条线")
    row = s.get(StepLine, (step_id, line_id)) or StepLine(step_id=step_id, line_id=line_id)
    row.kind = kind
    s.add(row)
    s.flush()


def unrelate(s: Session, step_id: str, line_id: str) -> None:
    if row := s.get(StepLine, (step_id, line_id)):
        s.delete(row)
        s.flush()


def end(s: Session, line_id: str, step_id: str) -> None:
    """这条线到这一步完了。"""
    if _step_row(s, step_id).line_id != line_id:
        raise InvalidInput("请选一步归这条线的")
    line_row(s, line_id).end_step_id = step_id
    s.flush()


def reopen(s: Session, line_id: str) -> None:
    line_row(s, line_id).end_step_id = None
    s.flush()


# ---- 待确认的、候选 ----


def use(s: Session, line_id: str, where: str) -> None:
    """用这条候选：变成正式的线，记下用在哪一卷、哪张卡（引用）。"""
    row = line_row(s, line_id)
    if row.state != CANDIDATE:
        raise InvalidInput("这一条不是候选")
    kind, _, obj_id = where.partition(":")
    if kind not in _HOMES or s.get(_HOMES[kind], obj_id) is None:
        raise NotFound("要说明用在哪一卷或哪张故事卡")
    row.state, row.used_in = "", where
    s.flush()


def _waiting(s: Session, obj_id: str) -> Line | LineRecord:
    ids.check_id(obj_id, "待确认的项")
    row = s.get(Line, obj_id) or s.get(LineRecord, obj_id)
    if row is None:
        raise NotFound("找不到这一项")
    if row.state != PENDING:
        raise InvalidInput("这一项不是待确认的")
    return row


def accept(root: Path, novel_id: str, obj_id: str) -> None:
    """采纳待确认的线，或写后更新摘的一条记录。"""
    with novels.session(root, novel_id) as s:
        row = _waiting(s, obj_id)
        row.state = ""
        if isinstance(row, LineRecord):
            _settle_record(s, row)


def _settle_record(s: Session, rec: LineRecord) -> None:
    """记录说收了一笔伏笔、收了这条线的，记到伏笔和线自己身上。"""
    for entry in line_records.entries_of(s, rec.id):
        if entry.closes_seed_id and rec.chapter_id:
            seeds.close(s, entry.closes_seed_id, rec.chapter_id)
        if entry.closes_line:
            here = select(Step).join(StepChapter).where(StepChapter.chapter_id == rec.chapter_id)
            last = s.scalars(here.where(Step.line_id == entry.line_id).order_by(Step.position.desc())).first()
            if last:
                end(s, entry.line_id, last.id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """不要：整个删掉。"""
    with novels.session(root, novel_id) as s:
        row = _waiting(s, obj_id)
        if isinstance(row, Line):
            proposals.remove_line(s, row)
        else:
            s.delete(row)


def waiting_from(s: Session, order: Timeline) -> dict[str, str]:
    """{待确认的线、候选的 id: 从哪里来的}：推演到哪一步提的，或哪个问题留下的。"""
    out = {}
    for line_id, mine in points(s, order).items():
        first = mine[0]
        card = order.place(first.step.card_id, None)
        out[line_id] = f"来源：「{card.card_name}」第 {first.n} 步"
    asked = select(Issue.line_id, func.min(Issue.chapter_id)).where(Issue.line_id.is_not(None)).group_by(Issue.line_id)
    for line_id, chapter_id in s.execute(asked):
        n = order.number(chapter_id) if chapter_id else 0
        out.setdefault(line_id, f"来源：第 {n} 章的审核问题" if n else "来源：审核问题")
    return out


def written(s: Session, order: Timeline) -> set[int]:
    """写完的是全书第几章。"""
    done = set(s.scalars(select(Chapter.id).where(Chapter.status == "done")))
    return {n for n, (_, chapter_id) in enumerate(order.chapters, 1) if chapter_id in done}
