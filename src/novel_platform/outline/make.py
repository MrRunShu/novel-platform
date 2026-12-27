"""作者定了这一章写什么：建一章、把几个点画到路线图上，马上开写。"""

from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.outline import drafting
from novel_platform.outline.material import SEED, names_of
from novel_platform.storage import changes, chapterstore, drafts, ids, novels, refs, route, seeds
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import write_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service


def make_chapter(
    service: "Service", novel_id: str, found: dict, points: list[dict], *, goal: str | None = None
) -> dict:
    """found 是定下的那份草稿，goal 是他顺手改过的阶段目标。points 头一个是这一章主要写的，其余是插曲；每个是 next_chapter 的 Idea，
    转折点另有 turning、choice 选了什么、effect 会怎样、options 没选的。
    建章和点算一次改动，返回 {change_id, chapter_id, job 写这一章的活}。"""
    root, card_id = service.root, found["card_id"]
    record = changes.recording(root, novel_id, who="user", kind=changes.PLAN, target=refs.card_ref(card_id))
    with record as change, novels.session(root, novel_id) as s:
        drafts.drop(s, found["id"])
        stage = drafting.open_stage(s, card_id)
        ends_stage = any(x["ends_stage"] for x in points)
        chapter_id = chapterstore.plan_chapter(s, card_id, source="ai", ends_stage=ends_stage)
        steps = [_add_point(s, stage["id"], x, aside=n > 0) for n, x in enumerate(points)]
        route.set_chapters(s, card_id, {chapter_id: steps})
        cells = {"goal": goal} if goal else {}
        if points[0].get("turning") and (turn := drafting.next_turn(stage)):
            cells["turns"] = [{**x, "chapter_id": chapter_id} if x is turn else x for x in stage["turns"]]
        route.edit_stage(s, stage["id"], cells, route.USER)
        no = Timeline(s).number(chapter_id)  # 还没采纳的卡，章还没有号
        change.summary = f"定了第 {no} 章写什么" if no else "定了这一章写什么"
    items = [{"mode": "new", "chapter_id": chapter_id}]
    job = write_chapter.start_writing(service, novel_id, card_id, items)
    return {"change_id": change.id, "chapter_id": chapter_id, "job": job}


def _add_point(s: Session, stage_id: str, point: dict, *, aside: bool) -> str:
    cells = {"event": point["text"], "aside": aside, **{k: point[k] for k in ("kinds", "viewpoint", "advance")}}
    if point.get("turning"):
        cells |= {"turning": True, "choice": point["choice"], "result": point["effect"], "options": point["options"]}
    step_id = route.add_step(s, stage_id, cells, route.USER)
    there = names_of(s, point["uses"])  # 提出来以后又删掉的，不登记
    mark = f"{SEED}:"
    route.register(s, step_id, [], [x for x in there if not x.startswith(mark)])
    seeds.set_on_step(s, step_id, [], [ids.id_of(x) for x in there if x.startswith(mark)])
    return step_id
