"""作者定了这一章写什么：建一章、存下他点头的那段话、把几个点画到路线图上，马上开写。"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.outline import drafting
from novel_platform.outline.material import SEED, names_of
from novel_platform.storage import changes, chapterstore, drafts, ids, novels, refs, route
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import write_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service


@dataclass(frozen=True)
class Outline:
    """他点头的那段话 story、停在哪；synced 为假是他改过那段话，停在哪要重对。names、left 见 chapterstore.NEW_WORK。"""

    story: str
    stop: str
    synced: bool
    names: list[dict]
    left: str


def make_chapter(
    service: "Service",
    novel_id: str,
    found: dict,
    points: list[dict],
    outline: Outline,
    *,
    his: dict,
    goal: str | None = None,
) -> dict:
    """found 是定下的那份草稿，his 是它的 body 换上他改过的、挑好的，撤销时照它摆回来；goal 是他顺手改过的阶段目标。points 头一个是这一章主要写的，其余是插曲；每个是 next_chapter 的 Idea，
    转折点另有 turning、turn 阶段卡上写的那一句、choice 选了什么、effect 会怎样、options 没选的。
    ends_stage 只要有一条是真，写完这一章阶段就完了。有空着的一章就用它，没有才加。建章和点算一次改动，返回 {change_id, chapter_id, job 写这一章的活}。"""
    root, card_id = service.root, found["card_id"]
    record = changes.recording(root, novel_id, who="user", kind=changes.PLAN, target=refs.card_ref(card_id))
    with record as change, novels.session(root, novel_id) as s:
        drafts.drop(s, found["id"])
        stage = drafting.open_stage(s, card_id)
        ends_stage = any(x["ends_stage"] for x in points)
        if blank := chapterstore.blank(route.look(s, card_id).chapters):
            chapter_id = blank["id"]
            s.get_one(Chapter, chapter_id).ends_stage = ends_stage
        else:
            chapter_id = chapterstore.plan_chapter(s, card_id, source="ai", ends_stage=ends_stage)
        steps = [_add_point(s, stage["id"], x, aside=n > 0) for n, x in enumerate(points)]
        route.set_chapters(s, card_id, {chapter_id: steps})
        chapterstore.agree_story(
            s, chapter_id, outline.story, outline.stop, synced=outline.synced, names=outline.names, left=outline.left
        )
        cells = {"goal": goal} if goal else {}
        if points[0].get("turning"):
            turn = drafting.turn_of(stage, points[0]["turn"])
            cells["turns"] = [{**x, "chapter_id": chapter_id} if x is turn else x for x in stage["turns"]]
        route.edit_stage(s, stage["id"], cells, route.USER)
        drafts.remember(s, change.id, found, his)
        no = Timeline(s).number(chapter_id)  # 还没采纳的卡，章还没有号
        change.summary = f"定了第 {no} 章写什么" if no else "定了这一章写什么"
    items = [{"mode": "new", "chapter_id": chapter_id}]
    job = write_chapter.start_writing(service, novel_id, card_id, items)
    return {"change_id": change.id, "chapter_id": chapter_id, "job": job}


def _add_point(s: Session, stage_id: str, point: dict, *, aside: bool) -> str:
    cells = {"event": point["text"], "aside": aside, **{k: point[k] for k in ("kinds", "viewpoint", "advance")}}
    if point.get("turning"):
        cells |= {"turning": True, "choice": point["choice"], "result": point["effect"], "options": point["options"]}
    there = names_of(s, point["uses"])  # 提出来以后又删掉的，不登记
    recalls = [x for x in there if x.startswith(f"{SEED}:")]
    step_id = route.add_step(s, stage_id, cells | {"recalls": [ids.id_of(x) for x in recalls]}, route.USER)
    route.register(s, step_id, [], [x for x in there if x not in recalls])
    return step_id
