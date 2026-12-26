"""推演的路由：现状、替他填开推卡、改走向、建卡前的点子。开推、回答、接着推、处理问题都走 POST inbox/{id}/act。
停止用 POST jobs/{id}/stop，进度从 jobs 的事件流看，撤销整次用 POST changes/{run_id}/undo。规矩都在 deduce 包里。"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from novel_platform import deduce
from novel_platform.api.common import TEXT_MAX, Mode, Svc

router = APIRouter(prefix="/api/novels/{novel_id}")
_PUSH = "/cards/{card_id}/push"


class RerouteIn(BaseModel):
    mode: Mode
    step_id: str
    choice: str = Field("", max_length=TEXT_MAX)
    event: str = Field("", max_length=TEXT_MAX)
    why: str = Field("", max_length=TEXT_MAX)
    rejoin_id: str = ""


class IdeasIn(BaseModel):
    volume_id: str | None = None
    before_id: str | None = None
    wish: str = Field("", max_length=TEXT_MAX)
    given: list[str] = Field(default_factory=list, max_length=30)


@router.get(_PUSH)
def look(novel_id: str, card_id: str, svc: Svc):
    return deduce.look(svc, novel_id, card_id)


@router.post(_PUSH + "/aims")
def draft_aims(novel_id: str, card_id: str, svc: Svc):
    """「交给 AI」时替作者把开推卡先填好，形状照开推卡：{origin, ending, pace}。只给他看、让他改，不写库。"""
    now = deduce.draft_aims(svc, novel_id, card_id)
    pace = "tense" if "紧张" in now["pace"] else "light"
    return {"origin": now["opening"], "ending": now["endpoint"], "pace": pace}


@router.post(_PUSH + "/reroute")
def reroute(novel_id: str, card_id: str, body: RerouteIn, svc: Svc):
    return {"job": deduce.reroute(svc, novel_id, card_id, **body.model_dump())}


@router.get(_PUSH + "/preview")
def preview(novel_id: str, card_id: str, svc: Svc, step_id: str, rejoin_id: str = ""):
    """改走向之前先说清会连累谁；加一件事（event）不拿掉任何一步，不用看。"""
    return deduce.preview(svc.root, novel_id, card_id, step_id, rejoin_id)


@router.post("/card-ideas")
def card_ideas(novel_id: str, body: IdeasIn, svc: Svc):
    return {"ideas": deduce.card_ideas(svc, novel_id, **body.model_dump())}
