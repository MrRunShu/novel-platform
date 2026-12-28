"""定阶段卡、定这一章的路由。起草是后台活，做好以后是待处理里的一件（idea），
定下、重来、丢掉都走 POST inbox/{id}/act；停止、进度用现成的 jobs 接口。规矩在 outline 包。"""

from typing import Literal

from fastapi import APIRouter
from pydantic import Field

from novel_platform import outline
from novel_platform.api.common import TEXT_MAX, Body, Svc
from novel_platform.outline import newcomers
from novel_platform.storage import drafts
from novel_platform.writing import ending

router = APIRouter(prefix="/api/novels/{novel_id}")


class WishIn(Body):
    wish: str = Field("", max_length=TEXT_MAX)  # 作者的一句意见


class OutlineIn(WishIn):
    kind: Literal[drafts.STAGE, drafts.CHAPTER, drafts.BRIEF]  # 转折点是定这一章时选上的，不单独起草
    box: dict = Field(
        default_factory=dict
    )  # 定这一章的空框里他写的 {own, goal, turn…}，形状见 outline/next_chapter.py 的 Chosen


@router.post("/cards/{card_id}/outline")
def draft(novel_id: str, card_id: str, body: OutlineIn, svc: Svc):
    """起草下一张阶段卡、这一章写什么的三条建议，摆着同一种的照 wish 重来；brief 是他在空框里写好了，往下走。"""
    if body.kind == drafts.BRIEF:
        return {"job": outline.begin(svc, novel_id, card_id, body.box)["job"]}
    if body.kind == drafts.STAGE:  # 头一张以前，先看梗概里有没有书里没有的人和东西
        return {"job": newcomers.first_stage(svc, novel_id, card_id, body.wish)}
    return {"job": outline.draft(svc, novel_id, card_id, body.kind, body.wish, edits=body.box or None)}


@router.post("/cards/{card_id}/newcomers")
def look_for_newcomers(novel_id: str, card_id: str, svc: Svc):
    """现在就看一遍梗概里有没有书里没有的人和东西。认出来的在待处理里（new:…）。"""
    return {"job": newcomers.look_at_card(svc, novel_id, card_id)}


@router.get("/cards/{card_id}/box")
def box(novel_id: str, card_id: str, svc: Svc):
    """定这一章的空框：第几章、眼下的阶段、还没写的转折点、先替他填好的字。不问模型。"""
    return outline.box(svc, novel_id, card_id)


@router.post("/stages/{stage_id}/turn")
def another_turn(novel_id: str, stage_id: str, body: WishIn, svc: Svc):
    """给已经定下的阶段再提一个转折点，他点头才加上。这张卡正摆着别的草稿时是 409。"""
    return {"job": outline.another_turn(svc, novel_id, stage_id=stage_id, wish=body.wish)}


@router.post("/stages/{stage_id}/end")
def end_stage(novel_id: str, stage_id: str, svc: Svc):
    """这个阶段到这里结束，回 {change_id, job}：job 是连读这个阶段的活，不用读是 None。"""
    return ending.end_stage(svc, novel_id, stage_id)
