"""线库的路由：故事线、伏笔，和待确认的收下、不要。线上的点就是剧情路线图的步，这里只改步归哪条线。

每次写入算作者的一次改动，回 {change_id}，能撤。
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select

from novel_platform.api.common import Body, NonBlank, Svc
from novel_platform.errors import InvalidInput
from novel_platform.storage import changes, ids, lines, mdsections, novels, page_edits, pending, route, seeds
from novel_platform.storage.changelog import ByHand
from novel_platform.storage.models import Card, Line, Seed
from novel_platform.storage.timeline import Timeline

router = APIRouter(prefix="/api/novels/{novel_id}")
Kind = Literal[tuple(lines.RELATIONS)]


class LineIn(Body):
    name: NonBlank
    intro: str = ""  # 这条线最终要到哪里
    color: str = ""  # 不给就按先后配一个
    step_ids: list[str] = Field(default_factory=list)  # 建好以后这几步就归它
    spawn_from: str = ""  # 从哪一步引出来的


class LineEditIn(Body):
    name: NonBlank | None = None
    intro: str | None = None
    color: str | None = None


class MergeIn(Body):
    into: str


class EndIn(Body):
    step_id: str


class UseIn(Body):
    where: str  # card:… 或 volume:…


class AssignIn(Body):
    step_ids: list[str]
    line_id: str | None  # null 是不归任何线


class RelationIn(Body):
    kind: Kind
    line_id: str


class SeedIn(Body):
    text: NonBlank
    chapter_no: int  # 全书第几章，要写完了的
    line_id: str | None = None


class SeedEditIn(Body):
    """没给的不动；line_id 给 null 是不挂线。"""

    text: NonBlank | None = None
    chapter_no: int | None = None
    line_id: str | None = None


class CloseIn(Body):
    chapter_no: int  # 还没写的章也行，算打算收在那里
    text: str = ""


def _editing(svc, novel_id: str, summary: str, by_hand: ByHand):
    return changes.editing(svc.root, novel_id, by_author=True, summary=summary, by_hand=by_hand)


# ---- 看 ----


@router.get("/lines")
def read_lines(novel_id: str, svc: Svc):
    """线库整页：lines 正式的线和它的步，pending 待确认的，candidates 留着以后用的，seeds 伏笔，cards 故事卡，progress 写到哪了。"""
    with novels.session(svc.root, novel_id) as s:
        order = Timeline(s)
        found, people, marks = lines.points(s, order), lines.people(s), seeds.of_lines(s)
        rows, source = list(s.scalars(select(Line).order_by(Line.serial))), lines.waiting_from(s, order)
        waiting = [{**_line(x), "source": source.get(x.id, ""), "state": x.state} for x in rows if x.state]
        return {
            "lines": [
                {
                    **_line(x),
                    "seeds": marks.get(x.id, []),
                    "people": lines.names_of(s, people[x.id]),
                    "steps": [_point(p) for p in found[x.id]],
                }
                for x in rows
                if not x.state
            ],
            "pending": [x for x in waiting if x["state"] == lines.PENDING],
            "candidates": [x for x in waiting if x["state"] == lines.CANDIDATE],
            "seeds": seeds.board(s, order),
            "cards": [_card(s, order, x) for x in order.approved],
            "progress": _progress(lines.written(s, order)),
        }


def _line(row: Line) -> dict:
    cells = ("id", "name", "serial", "color", "end_step_id", "used_in")
    return {**{k: getattr(row, k) for k in cells}, "intro": row.role, "closed": row.end_step_id is not None}


def _point(x: lines.Point) -> dict:
    """没推出结果的 result 是 null，没分章的 chapters 是 null。"""
    step = x.step
    tone = {True: "good", False: "bad", None: None}[step.situation_good]
    result = {"ok": step.done, "text": step.result, "tone": tone, "extra": step.situation}
    return {
        "id": step.id,
        "order": x.order,
        "n": x.n,
        "card_id": step.card_id,
        "chapters": [x.chapters[0], x.chapters[-1]] if x.chapters else None,
        "event": step.event,
        "choice": step.choice,
        "result": None if step.done is None else result,
        "relations": x.relations,
    }


def _card(s, order: Timeline, card_id: str) -> dict:
    body = s.get(Card, card_id).body
    mine = [n for n, (owner, _) in enumerate(order.chapters, 1) if owner == card_id]
    told = {"id": card_id, "name": mdsections.card_title(body), "premise": mdsections.core_preview(body)}
    return {**told, "chapters": [mine[0], mine[-1]] if mine else None}


def _progress(written: set[int]) -> dict:
    ranges: list[list[int]] = []
    for n in sorted(written):
        if ranges and ranges[-1][1] == n - 1:
            ranges[-1][1] = n
        else:
            ranges.append([n, n])
    return {"last": max(written, default=0), "ranges": ranges}


# ---- 线 ----


@router.post("/lines")
def create_line(novel_id: str, body: LineIn, svc: Svc):
    by_hand = page_edits.told()
    with _editing(svc, novel_id, f"新建了故事线「{body.name}」", by_hand) as (s, change):
        row = lines.new_line(s, novel_id, body.name, body.intro, color=body.color)
        change.target = by_hand.about = f"line:{row.id}"
        route.assign_line(s, body.step_ids, row.id)
        if body.spawn_from:
            lines.relate(s, body.spawn_from, row.id, "spawn")
        line_id = row.id
    return {"id": line_id, "change_id": change.id}


@router.put("/lines/{line_id}")
def edit_line(novel_id: str, line_id: str, body: LineEditIn, svc: Svc):
    recolored = body.name is None and body.intro is None
    by_hand = page_edits.direct(f"line:{line_id}#color") if recolored else page_edits.told(f"line:{line_id}")
    with _editing(svc, novel_id, "改了一条故事线", by_hand) as (s, change):
        lines.edit(s, line_id, name=body.name, role=body.intro, color=body.color)
    return {"change_id": change.id}


@router.delete("/lines/{line_id}")
def delete_line(novel_id: str, line_id: str, svc: Svc):
    """线没了，它的步和伏笔留着。"""
    with _editing(svc, novel_id, "删了一条故事线", page_edits.told(f"line:{line_id}")) as (s, change):
        change.summary = f"删了故事线「{lines.line_row(s, line_id).name}」"
        lines.remove(s, line_id)
    return {"change_id": change.id}


@router.post("/lines/{line_id}/merge")
def merge_line(novel_id: str, line_id: str, body: MergeIn, svc: Svc):
    """并进另一条：步和伏笔都跟过去，这条消失。"""
    with _editing(svc, novel_id, "合并了两条故事线", page_edits.told(f"line:{line_id}")) as (s, change):
        lines.merge(s, line_id, body.into)
    return {"change_id": change.id}


@router.post("/lines/{line_id}/end")
def end_line(novel_id: str, line_id: str, body: EndIn, svc: Svc):
    with _editing(svc, novel_id, "标了一条故事线完结", page_edits.told(f"line:{line_id}")) as (s, change):
        lines.end(s, line_id, body.step_id)
    return {"change_id": change.id}


@router.delete("/lines/{line_id}/end")
def reopen_line(novel_id: str, line_id: str, svc: Svc):
    with _editing(svc, novel_id, "故事线改回进行中", page_edits.told(f"line:{line_id}")) as (s, change):
        lines.reopen(s, line_id)
    return {"change_id": change.id}


@router.post("/lines/{line_id}/use")
def use_line(novel_id: str, line_id: str, body: UseIn, svc: Svc):
    """用这条候选，记下用在哪里。"""
    with _editing(svc, novel_id, "用了一条故事线候选", page_edits.told(f"line:{line_id}")) as (s, change):
        lines.use(s, line_id, body.where)
    return {"change_id": change.id}


@router.post("/steps/line")
def assign_line(novel_id: str, body: AssignIn, svc: Svc):
    by_hand = page_edits.direct(f"step:{next(iter(body.step_ids), '')}#line")
    with _editing(svc, novel_id, "改了几步归哪条故事线", by_hand) as (s, change):
        if body.line_id is not None:
            lines.line_row(s, body.line_id)
        route.assign_line(s, body.step_ids, body.line_id)
    return {"change_id": change.id}


@router.put("/steps/{step_id}/lines")
def relate(novel_id: str, step_id: str, body: RelationIn, svc: Svc):
    """这一步还撞上、加入、引出了哪条线。"""
    with _editing(svc, novel_id, "加了一处故事线的关联", page_edits.told(f"step:{step_id}")) as (s, change):
        lines.relate(s, step_id, body.line_id, body.kind)
    return {"change_id": change.id}


@router.delete("/steps/{step_id}/lines/{line_id}")
def unrelate(novel_id: str, step_id: str, line_id: str, svc: Svc):
    with _editing(svc, novel_id, "去掉了一处故事线的关联", page_edits.told(f"step:{step_id}")) as (s, change):
        lines.unrelate(s, step_id, line_id)
    return {"change_id": change.id}


# ---- 伏笔 ----


def _chapter_at(s, chapter_no: int) -> str:
    chapters = Timeline(s).chapters
    if not 1 <= chapter_no <= len(chapters):
        raise InvalidInput(f"没有第 {chapter_no} 章")
    return chapters[chapter_no - 1][1]


@router.post("/seeds")
def create_seed(novel_id: str, body: SeedIn, svc: Svc):
    by_hand = page_edits.told()
    with _editing(svc, novel_id, "记了一笔伏笔", by_hand) as (s, change):
        seed_id = seeds.add(s, body.text, _chapter_at(s, body.chapter_no), body.line_id)
        by_hand.about = f"seed:{seed_id}"
    return {"id": seed_id, "change_id": change.id}


@router.put("/seeds/{seed_id}")
def edit_seed(novel_id: str, seed_id: str, body: SeedEditIn, svc: Svc):
    by_hand = page_edits.told(f"seed:{seed_id}")
    with _editing(svc, novel_id, "改了一笔伏笔", by_hand) as (s, change):
        cells = {"line_id": body.line_id} if "line_id" in body.model_fields_set else {}
        cells |= {"what": body.text} if body.text else {}
        cells |= {"chapter_id": _chapter_at(s, body.chapter_no)} if body.chapter_no is not None else {}
        now = s.get(Seed, seed_id)
        if now and {k for k, v in cells.items() if getattr(now, k) != v} == {"line_id"}:  # 页面总是几格一起带来
            by_hand.kind, by_hand.about = page_edits.DIRECT, f"seed:{seed_id}#line"
        seeds.edit(s, seed_id, **cells)
    return {"change_id": change.id}


@router.delete("/seeds/{seed_id}")
def delete_seed(novel_id: str, seed_id: str, svc: Svc):
    with _editing(svc, novel_id, "删了一笔伏笔", page_edits.told(f"seed:{seed_id}")) as (s, change):
        seeds.remove(s, seed_id)
    return {"change_id": change.id}


@router.post("/seeds/{seed_id}/close")
def close_seed(novel_id: str, seed_id: str, body: CloseIn, svc: Svc):
    with _editing(svc, novel_id, "记下伏笔收在哪里", page_edits.told(f"seed:{seed_id}")) as (s, change):
        seeds.close(s, seed_id, _chapter_at(s, body.chapter_no), body.text)
    return {"change_id": change.id}


@router.delete("/seeds/{seed_id}/close")
def reopen_seed(novel_id: str, seed_id: str, svc: Svc):
    with _editing(svc, novel_id, "伏笔改回没收", page_edits.told(f"seed:{seed_id}")) as (s, change):
        seeds.reopen(s, seed_id)
    return {"change_id": change.id}


# ---- 待确认的：线、写后更新摘的记录、设定共用 ----


@router.post("/pending/{obj_id}/accept")
def accept_pending(novel_id: str, obj_id: str, svc: Svc):
    by_hand = page_edits.decided(page_edits.SETTINGS)
    with changes.recording(svc.root, novel_id, who="user", summary="确认了 AI 写的 1 处", by_hand=by_hand) as change:
        pending.accept(svc.root, novel_id, obj_id)
    return {"id": obj_id, "change_id": change.id}


@router.post("/pending/{obj_id}/reject")
def reject_pending(novel_id: str, obj_id: str, svc: Svc):
    by_hand = page_edits.told(ids.make_ref(page_edits.REFUSED, obj_id))
    with changes.recording(svc.root, novel_id, who="user", summary="忽略了 AI 写的 1 处", by_hand=by_hand) as change:
        pending.reject(svc.root, novel_id, obj_id)
    return {"change_id": change.id}
