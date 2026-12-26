"""剧情路线图的路由：看，和作者亲手加、改、删一步。每次写入算一次改动，能撤。"""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from novel_platform.api.common import Svc
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, changes, issues, novels, refs, route

router = APIRouter(prefix="/api/novels/{novel_id}/cards/{card_id}")


class StepIn(BaseModel):
    """作者能写的几格，内容由 route 校验；没给的不动。"""

    model_config = ConfigDict(extra="forbid")

    event: str | None = None
    choice: str | None = None
    done: bool | None = None
    result: str | None = None
    situation: str | None = None  # 结果带出来的新情况
    situation_good: bool | None = None
    natural_ok: bool | None = None  # 被判成自然后果的变故，他说就这样


class SettingIn(BaseModel):
    ref: str


@router.get("/route")
def read_route(novel_id: str, card_id: str, svc: Svc):
    """这张卡的剧情路线图：阶段、步、章，受影响的步和原因，最后各人手里有什么，还没处理的问题。
    drafts 是梗概展开好、还没采纳的 {stages, steps}，每个阶段的 draft_of 是写梗概的那一张。"""
    with novels.session(svc.root, novel_id) as s:
        found, drafts = route.read(s, card_id), route.read_drafts(s, card_id)
        problems = issues.unsolved(s, card_id)
    return {
        "stages": found.stages,
        "steps": found.steps,
        "chapters": found.chapters,
        "drafts": drafts,
        "affected": found.affected(),
        "holdings": found.holdings(len(found.steps)),
        "issues": problems,
        "added": [{"ref": x, "name": found.name(x)} for x in found.added if x in found.settings],
    }


@router.post("/settings")
def add_setting(novel_id: str, card_id: str, body: SettingIn, svc: Svc):
    """手加一条相关设定：写这张卡的每一章都带上。"""
    with _editing(svc, novel_id, card_id, "加了一条相关设定") as change, novels.session(svc.root, novel_id) as s:
        if body.ref not in route.read(s, card_id).settings:
            raise InvalidInput("世界观里没有这一条")
        card = cardstore.card_row(s, card_id)
        card.settings = list(dict.fromkeys([*card.settings, body.ref]))
    return {"change_id": change.id}


def _editing(svc, novel_id: str, card_id: str, summary: str):
    svc.ensure_card_free(novel_id, card_id)
    return changes.recording(svc.root, novel_id, who="user", summary=summary, target=refs.card_ref(card_id))


@router.post("/steps")
def add_step(novel_id: str, card_id: str, body: StepIn, svc: Svc):
    """在路线图最后加一步；还没有阶段就先建一个没名字的。"""
    with _editing(svc, novel_id, card_id, "加了一步剧情") as change, novels.session(svc.root, novel_id) as s:
        stages = route.read(s, card_id).stages
        stage_id = stages[-1]["id"] if stages else route.add_stage(s, card_id, {}, route.USER)
        step_id = route.add_step(s, stage_id, body.model_dump(exclude_unset=True), route.USER)
    return {"id": step_id, "change_id": change.id}


@router.put("/steps/{step_id}")
def edit_step(novel_id: str, card_id: str, step_id: str, body: StepIn, svc: Svc):
    """正式的、草稿里的都行。"""
    with _editing(svc, novel_id, card_id, "改了一步剧情") as change, novels.session(svc.root, novel_id) as s:
        if route.step_card(s, step_id) != card_id:
            raise NotFound("找不到这一步")
        route.edit_step(s, step_id, body.model_dump(exclude_unset=True), route.USER)
    return {"change_id": change.id}


@router.delete("/steps/{step_id}")
def delete_step(novel_id: str, card_id: str, step_id: str, svc: Svc):
    with _editing(svc, novel_id, card_id, "删了一步剧情") as change, novels.session(svc.root, novel_id) as s:
        route.read(s, card_id).step(step_id)
        route.cut(s, step_id, step_id)
    return {"change_id": change.id}
