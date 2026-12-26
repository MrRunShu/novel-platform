"""待处理和下一步的路由。规矩在 inbox.py 和 next_step.py，这里只管页面的叫法。

下一步的 kind 对应的动作：answer 去看待处理、busy 等它做完、notes 照意见改（rework）、
world 开书（POST opening；停过的用 opening/resume）、first_card 和 next_card 新建故事卡、
push 出 card 那张开推卡（回答走 inbox/{id}/act）、plan 分章（chapter-plan）、write 写下一章（chapters/write）。
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from novel_platform import inbox, next_step
from novel_platform.api import opening_asks
from novel_platform.api.common import NonBlank, Svc
from novel_platform.api.opening import read_blueprint

router = APIRouter(prefix="/api/novels/{novel_id}")
_TEXT_MAX = 2000
_PACES = {"light": "轻松", "tense": "紧张"}  # 页面的叫法；开推卡上写好的 pace 原样带回来也行


class ActIn(BaseModel):
    """作者的回答，左边和聊天里同一种。origin 起的几格只有开推卡用。"""

    model_config = ConfigDict(extra="forbid")

    key: NonBlank
    text: str = Field("", max_length=_TEXT_MAX)
    reason: str = Field("", max_length=_TEXT_MAX)
    picks: list[str] | None = None  # 批量里勾上的；不带就是全部
    origin: str = Field("", max_length=_TEXT_MAX)
    ending: str = Field("", max_length=_TEXT_MAX)
    until: Literal["end", "steps"] = "end"
    steps: int | None = Field(None, ge=1)
    pace: Literal[("", *_PACES, *_PACES.values())] = ""
    mode: Literal["ask", "auto"] = "ask"


@router.get("/inbox")
def list_inbox(novel_id: str, svc: Svc, card: str | None = None):
    """等作者动手的每一件；card 给了只看这张故事卡的。形状见《接线对照》0.3。"""
    return [x | _shown(svc, novel_id, x) for x in inbox.listing(svc, novel_id, card)]


def _shown(svc: Svc, novel_id: str, item: dict) -> dict:
    """只有页面要看的几格。"""
    if item["type"] == "blend":
        return {"blend": read_blueprint(svc, novel_id)[0]["blend"]}
    if item["type"] == "question" and item["id"].startswith("open:"):
        return opening_asks.more(svc, novel_id, item["id"].partition(":")[2])
    return {}


@router.post("/inbox/{item_id}/act")
def act(novel_id: str, item_id: str, body: ActIn, svc: Svc):
    """回 {change_id} 或 {job}，都没有是 {}。答过的、过时的是 409。"""
    reply = inbox.Reply(
        **body.model_dump(include={"key", "text", "reason", "picks", "mode"}),
        opening=body.origin,
        endpoint=body.ending,
        pace=_PACES.get(body.pace, body.pace),
        steps=body.steps if body.until == "steps" else None,
    )
    return inbox.act(svc, novel_id, item_id, reply)


@router.get("/next")
def get_next(novel_id: str, svc: Svc, card: str | None = None, notes: bool = False):
    """接下来做什么。notes 是作者有没处理的意见。要推演时另带 card：只推演这一件的开推卡。
    能一路往下做时另带 relay：点「交给 AI」先给他看的确认卡，回答也走 inbox/{id}/act。"""
    step = next_step.look(svc, novel_id, card, notes=notes)
    if step["kind"] == "push":
        step["card"] = inbox.push_card(svc, novel_id, step["target"].partition(":")[2])
    if step["kind"] in ("push", "plan", "write"):
        step["relay"] = inbox.relay_card(svc, novel_id, step["target"].partition(":")[2])
    return step
