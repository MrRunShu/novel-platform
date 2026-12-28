"""聊天的流式路由：发话、回答（SSE）、停止和历史。校验都在 ChatManager 里。"""

from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, field_validator

from novel_platform.api.common import Svc
from novel_platform.errors import InvalidInput

router_chat = APIRouter(prefix="/api/novels/{novel_id}/chat/{session_id}")


def _relay(events: Iterator[dict]) -> Iterator[ServerSentEvent]:
    """事件字典 -> SSE 事件；客户端断线时关掉迭代器：只是不再读事件，回复在后台照样跑完。"""
    try:
        for event in events:
            yield ServerSentEvent(event=event["event"], data=event["data"])
    finally:
        events.close()


_REF_MAX = 200
_NOTES_MAX = 10


class QuoteIn(BaseModel):
    ref: str = Field(max_length=_REF_MAX)
    text: str = Field(max_length=8000)


class ModifierIn(BaseModel):
    ref: str = Field(max_length=_REF_MAX)


class NoteIn(BaseModel):
    """补充说明：作者随这条消息附上的几句话（比如拒绝建议卡时说的原因），只对这一条有效，服务端不存。"""

    label: str = Field(max_length=100)
    text: str = Field(min_length=1, max_length=2000)


class _PageIn(BaseModel):
    """这一次请求时作者面前的页面。"""

    page_scope: str = Field(
        max_length=_REF_MAX
    )  # world / lines / volume:<卷id> / card:<卡id>；形状在 chat/page.py 校验


class ChatIn(_PageIn):
    retry: bool = False  # 重试：从已经记下的这句话接着跑
    text: str = Field(min_length=1, max_length=4000)
    quote: QuoteIn | None = None
    modifier: ModifierIn | None = None
    notes: list[NoteIn] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)  # 打「/」指定的几个 Skill 的 id，只管这一句；停用、删掉的是 400

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("消息不能为空")
        return text


class AnswerIn(_PageIn):
    """对停着的那张问题卡的回答，和待处理是同一种；具体校验在 ChatManager.answer。"""

    id: str = Field(max_length=_REF_MAX)  # 答的是哪张卡（card 事件和历史里带的那个）
    key: str = Field(max_length=_REF_MAX)  # 选项的 key、own 或 skip
    text: str = Field("", max_length=4000)


def _start_chat(novel_id: str, session_id: str, body: ChatIn, svc: Svc) -> Iterator[dict]:
    """放在依赖里：占位和校验失败在开始流之前就抛出，走普通的 400/404；进了流函数再抛，页面只会看到空的 200。"""
    if len(body.notes) > _NOTES_MAX:  # 不用 Field(max_length)：它的报错是英文
        raise InvalidInput(f"批注和补充说明一次最多带 {_NOTES_MAX} 条（现在 {len(body.notes)} 条），请先删掉几条再发")
    quote = body.quote.model_dump() if body.quote else None
    modifier = body.modifier.model_dump() if body.modifier else None
    notes = [(n.label, n.text) for n in body.notes]
    return svc.chat.send(
        novel_id,
        session_id,
        body.page_scope,
        body.text,
        quote=quote,
        modifier=modifier,
        notes=notes,
        retry=body.retry,
        skills=body.skills,
    )


class RespondIn(_PageIn):
    """作者在页面上做完了哪件事；review_id 只有 review 要给。"""

    why: Literal["requirements", "review", "settings"]
    review_id: str = Field("", max_length=_REF_MAX)


def _start_respond(novel_id: str, session_id: str, body: RespondIn, svc: Svc) -> Iterator[dict]:
    events = svc.chat.respond(novel_id, session_id, body.page_scope, body.why, body.review_id)
    if events is None:
        raise HTTPException(204)  # 没有可说的：不开流，页面当没事
    return events


def _start_answer(novel_id: str, session_id: str, body: AnswerIn, svc: Svc) -> Iterator[dict]:
    return svc.chat.answer(novel_id, session_id, body.page_scope, card_id=body.id, key=body.key, text=body.text)


@router_chat.post("", response_class=EventSourceResponse)
def send(events: Annotated[Iterator[dict], Depends(_start_chat)]):
    yield from _relay(events)


@router_chat.post("/answer", response_class=EventSourceResponse)
def answer(events: Annotated[Iterator[dict], Depends(_start_answer)]):
    yield from _relay(events)


@router_chat.post("/respond", response_class=EventSourceResponse)
def respond(events: Annotated[Iterator[dict], Depends(_start_respond)]):
    """AI 就作者刚在页面上做的事主动回一次。没有可说的是 204；正在回话、有大活在跑、停着一张问题卡是 409。"""
    yield from _relay(events)


@router_chat.post("/stop")
def stop_reply(novel_id: str, session_id: str, svc: Svc):
    return svc.chat.stop(novel_id, session_id)


@router_chat.post("/compact")
def compact(novel_id: str, session_id: str, svc: Svc):
    """现在就把较早的对话压缩成摘要，返回压缩后的用量。"""
    return svc.chat.compact(novel_id, session_id)


class TurnIn(BaseModel):
    uuid: str = Field(max_length=_REF_MAX)  # 作者的那一句（历史里带的那个）


@router_chat.post("/rewind")
def rewind(novel_id: str, session_id: str, body: TurnIn, svc: Svc):
    """退回到这一句之前。kept 是没退的 [{table, key, column, reason}]；还有 AI 的活在跑是 409。"""
    return {"kept": svc.chat.rewind(novel_id, session_id, body.uuid)}


@router_chat.post("/fork")
def fork(novel_id: str, session_id: str, body: TurnIn, svc: Svc):
    """从这一句分叉，返回新对话。"""
    return svc.chat.fork(novel_id, session_id, body.uuid)


@router_chat.get("")
def history(novel_id: str, session_id: str, svc: Svc):
    return svc.chat.history(novel_id, session_id)
