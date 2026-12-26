"""推演的路由：开推、改走向、接着推、回答、中途说一句、现状、处理一个问题、建卡前的点子。
停止用 POST jobs/{id}/stop，进度从 jobs 的事件流看，撤销整次用 POST changes/{run_id}/undo。规矩都在 deduce 包里。"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from novel_platform import deduce, inbox
from novel_platform.api.common import NonBlank, Svc
from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.planning.world_text import world
from novel_platform.storage import deduction, novels, timeline
from novel_platform.world import build, sheet

router = APIRouter(prefix="/api/novels/{novel_id}")
_PUSH = "/cards/{card_id}/push"
_TEXT_MAX = 2000
Mode = Literal["ask", "auto"]


class PushIn(BaseModel):
    mode: Mode
    steps: int | None = Field(None, ge=1)  # 推几步就停；不给就推到终点
    opening: str | None = None
    endpoint: str | None = None
    pace: str | None = None


class RerouteIn(BaseModel):
    mode: Mode
    step_id: str
    choice: str = Field("", max_length=_TEXT_MAX)
    event: str = Field("", max_length=_TEXT_MAX)
    why: str = Field("", max_length=_TEXT_MAX)
    rejoin_id: str = ""


class ResumeIn(BaseModel):
    mode: Mode | None = None


class AnswerIn(BaseModel):
    question_id: str
    key: str
    text: str = Field("", max_length=_TEXT_MAX)
    reason: str = Field("", max_length=_TEXT_MAX)
    picks: list[str] | None = None


class SayIn(BaseModel):
    text: NonBlank = Field(max_length=_TEXT_MAX)


class IssueIn(BaseModel):
    key: Literal["fix", "line", "raise", "ignore"]
    text: str = Field("", max_length=_TEXT_MAX)
    mode: Mode = "ask"


class IdeasIn(BaseModel):
    volume_id: str | None = None
    before_id: str | None = None
    wish: str = Field("", max_length=_TEXT_MAX)
    given: list[str] = Field(default_factory=list, max_length=30)


@router.get(_PUSH)
def look(novel_id: str, card_id: str, svc: Svc):
    return deduce.look(svc, novel_id, card_id)


@router.post(_PUSH)
def start(novel_id: str, card_id: str, body: PushIn, svc: Svc):
    aims = body.model_dump(include={"opening", "endpoint", "pace"}, exclude_none=True)
    return {"job": deduce.start(svc, novel_id, card_id, mode=body.mode, steps=body.steps, aims=aims)}


_ASKED = {
    "opening": "这个故事开头，主角正碰上什么麻烦？",
    "endpoint": "写到什么事，这个故事就讲完了？",
    "pace": "节奏是轻松还是紧张？答案只写「轻松」或「紧张」",
}


@router.post(_PUSH + "/aims")
def draft_aims(novel_id: str, card_id: str, svc: Svc):
    """「交给 AI」时替作者把开推卡先填好：{origin, ending, pace}，卡上已经定了的照旧。只给他看、让他改，不写库。"""
    now = deduce.look(svc, novel_id, card_id)["aims"]
    need = [{"key": k, "title": title, "halves": [], "refused": []} for k, title in _ASKED.items() if not now[k]]
    if need:
        with novels.session(svc.root, novel_id) as s:
            before = timeline.Timeline(s).approved_before(card_id)
            told = joined(
                world(s, timeline.before_card(card_id), before=before).text,
                section("这一个故事讲什么", deduction.aims(s, card_id)["outline"]),
                section("已经定了的", "\n".join(f"- {_ASKED[k]}{now[k]}" for k in _ASKED if now[k])),
            )
            background = sheet.background(s, novel_id)
        model = svc.model_for(novel_id, Task.PLOT, "想起点和终点")
        now |= {k: options[0].text for k, options in build.answers(model, background, told, need).items()}
    pace = "tense" if "紧张" in now["pace"] else "light"
    return {"origin": now["opening"], "ending": now["endpoint"], "pace": pace}


@router.post(_PUSH + "/reroute")
def reroute(novel_id: str, card_id: str, body: RerouteIn, svc: Svc):
    return {"job": deduce.reroute(svc, novel_id, card_id, **body.model_dump())}


@router.get(_PUSH + "/preview")
def preview(novel_id: str, card_id: str, svc: Svc, step_id: str, rejoin_id: str = ""):
    """改走向之前先说清会连累谁；加一件事（event）不拿掉任何一步，不用看。"""
    return deduce.preview(svc.root, novel_id, card_id, step_id, rejoin_id)


@router.post(_PUSH + "/resume")
def resume(novel_id: str, card_id: str, body: ResumeIn, svc: Svc):
    return {"job": deduce.resume(svc, novel_id, card_id, mode=body.mode)}


@router.post(_PUSH + "/answer")
def answer(novel_id: str, card_id: str, body: AnswerIn, svc: Svc):
    given = deduce.Answer(**body.model_dump(exclude={"question_id"}))
    return {"job": deduce.answer(svc, novel_id, card_id, body.question_id, given)}


@router.post(_PUSH + "/say")
def say(novel_id: str, card_id: str, body: SayIn, svc: Svc):
    deduce.say(svc, novel_id, card_id, body.text)
    return {"ok": True}


@router.post("/issues/{issue_id}/act")
def act_on_issue(novel_id: str, issue_id: str, body: IssueIn, svc: Svc):
    """解决见 inbox.fix_issue，回 {job} 或 {change_id}；留作故事线、升档（建议说谁该升档时）、忽略当场做完，回 {change_id}。"""
    if body.key == "fix":
        return inbox.fix_issue(svc, novel_id, issue_id, mode=body.mode, wish=body.text)
    return {"change_id": deduce.settle_issue(svc.root, novel_id, issue_id, body.key, body.text)}


@router.post("/card-ideas")
def card_ideas(novel_id: str, body: IdeasIn, svc: Svc):
    return {"ideas": deduce.card_ideas(svc, novel_id, **body.model_dump())}
