"""开始分章的路由。方案的样子、采用、不要都在待处理里（POST inbox/{id}/act）；停止用 POST jobs/{id}/stop，撤销整次用 POST changes/{id}/undo。"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from novel_platform.api.common import TEXT_MAX, Svc
from novel_platform.planning import chapters

router = APIRouter(prefix="/api/novels/{novel_id}/cards/{card_id}/chapter-plan")


class SplitIn(BaseModel):
    ask: str = Field("", max_length=TEXT_MAX)  # 作者的意见，原话
    auto: bool = False  # 完全不问：做完直接生效


@router.post("")
def split(novel_id: str, card_id: str, body: SplitIn, svc: Svc):
    """分章、重新分章；上次停在一半的接着做。马上返回这件活。"""
    return {"job": chapters.start(svc, novel_id, card_id, body.ask, body.auto)}
