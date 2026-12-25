"""推演的路由：开推、改走向、接着推、回答、中途说一句、现状、路线图、处理一个问题、建卡前的点子。
停止用 POST jobs/{id}/stop，进度从 jobs 的事件流看，撤销整次用 POST changes/{run_id}/undo。规矩都在 deduce 包里。"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from novel_platform import deduce
from novel_platform.api.common import NonBlank, Svc
from novel_platform.storage import issues, novels, route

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
    key: Literal["fix", "line", "ignore"]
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


@router.get("/cards/{card_id}/route")
def read_route(novel_id: str, card_id: str, svc: Svc):
    """这张卡的剧情路线图：阶段、步、章，受影响的步和原因，最后各人手里有什么，还没处理的问题。"""
    with novels.session(svc.root, novel_id) as s:
        found = route.read(s, card_id)
        problems = issues.unsolved(s, card_id)
    return {
        "stages": found.stages,
        "steps": found.steps,
        "chapters": found.chapters,
        "affected": found.affected(),
        "holdings": found.holdings(len(found.steps)),
        "issues": problems,
    }


@router.post("/issues/{issue_id}/act")
def act_on_issue(novel_id: str, issue_id: str, body: IssueIn, svc: Svc):
    """解决是重新推演那一步，回 {job}；留作故事线、忽略当场做完，回 {change_id}。"""
    if body.key == "fix":
        return {"job": deduce.solve(svc, novel_id, issue_id, mode=body.mode, wish=body.text)}
    return {"change_id": deduce.settle_issue(svc.root, novel_id, issue_id, body.key, body.text)}


@router.post("/card-ideas")
def card_ideas(novel_id: str, body: IdeasIn, svc: Svc):
    return {"ideas": deduce.card_ideas(svc, novel_id, **body.model_dump())}
