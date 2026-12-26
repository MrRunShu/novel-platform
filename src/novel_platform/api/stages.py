"""阶段卡的路由：调分界、改字、梗概展开成草稿、采纳、重推一个阶段。规矩在 planning/stages.py 和 deduce。

改的都回 {change_id}；要在后台接着做的回 {job}，停止、进度用现成的 jobs 接口。
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from novel_platform import deduce
from novel_platform.api.common import NonBlank, Svc
from novel_platform.errors import InvalidInput
from novel_platform.planning import stages
from novel_platform.storage import changes, ids, novels, route

router = APIRouter(prefix="/api/novels/{novel_id}")
_STAGE = "/stages/{stage_id}"
_TEXT_MAX = 5000
Mode = Literal["ask", "auto"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PremiseIn(_Body):
    premise: NonBlank = Field(max_length=_TEXT_MAX)


class ExpandIn(_Body):
    premise: str = Field("", max_length=_TEXT_MAX)  # 新写的一段；再展开一次可以不给
    stage_id: str = ""  # 再展开哪一张
    ask: str = Field("", max_length=_TEXT_MAX)  # 这次的要求


class StageIn(_Body):
    """没给的不动；长度由存储校验。"""

    name: str | None = None
    intro: str | None = None
    lead_in: str | None = None  # 清空就是自然过去
    premise: str | None = None
    est_chapters: int | None = None


class RangeIn(_Body):
    first: int  # 第几步到第几步
    last: int


class GroupIn(_Body):
    step_ids: list[str] = Field(min_length=1)  # 连着的几步，按先后


class SplitIn(_Body):
    step_id: str  # 从这一步起另起一张


class ModeIn(_Body):
    mode: Mode = "ask"


class RepushIn(ModeIn):
    keep_lead: bool = True  # 从「中间的事」开始


class LeadIn(ModeIn):
    key: Literal["step", "repush", "note"]


def _card(svc, novel_id: str, stage_id: str) -> str:
    with novels.session(svc.root, novel_id) as s:
        return route.stage_card(s, stage_id)


# ---- 梗概和草稿 ----


@router.post("/cards/{card_id}/stages")
def save_premise(novel_id: str, card_id: str, body: PremiseIn, svc: Svc):
    """只存一段梗概。"""
    return stages.save_premise(svc, novel_id, card_id, body.premise)


@router.post("/cards/{card_id}/stages/expand")
def expand(novel_id: str, card_id: str, body: ExpandIn, svc: Svc):
    """存梗概和展开一次做完，失败了什么都不留。"""
    job = stages.expand(svc, novel_id, card_id, premise=body.premise, stage_id=body.stage_id, wish=body.ask)
    return {"job": job}


@router.post(_STAGE + "/draft/accept")
def accept_draft(novel_id: str, stage_id: str, body: ModeIn, svc: Svc):
    """stage_id 是写梗概的那一张。采纳以后在后台登记每一步让什么变了。"""
    return {"job": deduce.adopt(svc, novel_id, stage_id, mode=body.mode)}


@router.delete(_STAGE + "/draft")
def drop_draft(novel_id: str, stage_id: str, svc: Svc):
    return {"change_id": stages.drop_draft(svc, novel_id, stage_id)}


# ---- 一张阶段卡 ----


@router.put(_STAGE)
def edit(novel_id: str, stage_id: str, body: StageIn, svc: Svc):
    """正式的、草稿的都行。lead_in 改过以后，步里找不到这件事，待处理里会多一问。"""
    return {"change_id": stages.edit(svc, novel_id, stage_id, body.model_dump(exclude_unset=True))}


@router.post(_STAGE + "/confirm")
def confirm(novel_id: str, stage_id: str, svc: Svc):
    return {"change_id": stages.confirm(svc, novel_id, stage_id)}


@router.post(_STAGE + "/settle")
def settle(novel_id: str, stage_id: str, svc: Svc):
    """这一段里受影响的步，作者看过说没关系。"""
    card_id = _card(svc, novel_id, stage_id)
    target = ids.make_ref("card", card_id)
    with changes.editing(svc.root, novel_id, by_author=True, summary="看过了受影响的步", target=target) as (s, change):
        route.settle(s, [x["id"] for x in route.read(s, card_id).steps_in(stage_id)])
    return {"change_id": change.id}


@router.delete(_STAGE)
def remove(novel_id: str, stage_id: str, svc: Svc):
    """只能删还没有步的。"""
    return {"change_id": stages.remove(svc, novel_id, stage_id)}


@router.post(_STAGE + "/repush")
def repush(novel_id: str, stage_id: str, body: RepushIn, svc: Svc):
    return {"job": deduce.repush_stage(svc, novel_id, stage_id, mode=body.mode, keep_lead=body.keep_lead)}


@router.post(_STAGE + "/lead-in")
def settle_lead_in(novel_id: str, stage_id: str, body: LeadIn, svc: Svc):
    """回答「剧情里还没有这件事，怎么办」。"""
    return stages.settle(svc, novel_id, stage_id, body.key, mode=body.mode)


# ---- 调分界：回 {change_id, job}，job 是 AI 重写名称的那件小活 ----


@router.post(_STAGE + "/range")
def set_range(novel_id: str, stage_id: str, body: RangeIn, svc: Svc):
    def act(s):
        steps = {x["n"]: x["id"] for x in route.read(s, card_id).steps}
        if not {body.first, body.last} <= steps.keys():
            raise InvalidInput(f"步号要在 1 到 {len(steps)} 之间")
        route.set_range(s, stage_id, steps[body.first], steps[body.last])

    card_id = _card(svc, novel_id, stage_id)
    return stages.adjust(svc, novel_id, card_id, "调整了阶段的范围", act)


@router.post(_STAGE + "/merge")
def merge(novel_id: str, stage_id: str, svc: Svc):
    """并进前一张。"""
    card_id = _card(svc, novel_id, stage_id)
    return stages.adjust(svc, novel_id, card_id, "合并了两个阶段", lambda s: route.merge(s, stage_id))


@router.post("/cards/{card_id}/stages/split")
def split(novel_id: str, card_id: str, body: SplitIn, svc: Svc):
    return stages.adjust(svc, novel_id, card_id, "拆开了一个阶段", lambda s: route.split(s, body.step_id))


@router.post("/cards/{card_id}/stages/group")
def group(novel_id: str, card_id: str, body: GroupIn, svc: Svc):
    first, last = body.step_ids[0], body.step_ids[-1]
    return stages.adjust(svc, novel_id, card_id, "几步归成了一个阶段", lambda s: route.group(s, first, last))
