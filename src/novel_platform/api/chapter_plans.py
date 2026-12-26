"""分章的路由：开始、看方案、采纳、不要。停止用 POST jobs/{id}/stop，接着做用 POST jobs/{id}/resume，撤销整次用 POST changes/{id}/undo。"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from novel_platform.api.common import Svc
from novel_platform.planning import chapters
from novel_platform.storage import chapter_plans, checks, novels

router = APIRouter(prefix="/api/novels/{novel_id}/cards/{card_id}/chapter-plan")


class SplitIn(BaseModel):
    ask: str = Field("", max_length=checks.IDEA_MAX)  # 作者的意见，原话
    auto: bool = False  # 完全不问：做完直接生效


class RejectIn(BaseModel):
    reason: str = Field("", max_length=checks.IDEA_MAX)


@router.post("")
def split(novel_id: str, card_id: str, body: SplitIn, svc: Svc):
    """分章、重新分章；上次停在一半的接着做。马上返回这件活。"""
    return {"job": chapters.start(svc, novel_id, card_id, body.ask, body.auto)}


@router.get("")
def look(novel_id: str, card_id: str, svc: Svc):
    """没处理完的方案（形状见 chapter_plans.look）；没有是 null。"""
    with novels.session(svc.root, novel_id) as s:
        return chapter_plans.look(s, card_id)


@router.post("/accept")
def accept(novel_id: str, card_id: str, svc: Svc):
    return {"change_id": chapters.adopt(svc, novel_id, card_id)}


@router.post("/reject")
def reject(novel_id: str, card_id: str, body: RejectIn, svc: Svc):
    """不要这一份；原因带进下一次分章。"""
    svc.ensure_card_free(novel_id, card_id)
    with novels.session(svc.root, novel_id) as s:
        chapter_plans.drop(s, card_id, body.reason)
    return {"ok": True}
