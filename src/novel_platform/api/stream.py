"""流式路由：写章（SSE）、停止，聊天的发话、回答（SSE）和历史。校验都在 write_chapter、ChatManager 里。"""

import json
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, field_validator

from novel_platform.writing.write_chapter import MODES, write_chapter

router_stream = APIRouter(prefix="/api/novels/{novel_id}/volumes/{volume}/cards/{card_id}/chapters")
router_chat = APIRouter(prefix="/api/novels/{novel_id}/chat/{session_id}")


class WriteIn(BaseModel):
    mode: Literal[tuple(MODES)]
    chapter_id: str | None = None  # continue、rewrite 要写的章；new 不给。形状由 plan 校验
    idea: str = Field("", max_length=2000)


def _start_write(novel_id: str, volume: str, card_id: str, body: WriteIn, request: Request) -> Iterator[dict]:
    """放在依赖里：校验失败在开始流之前就抛出，走普通的错误处理（400/404）；进了流函数再抛，客户端只会看到空的 200。"""
    return write_chapter(
        request.app.state.service, novel_id, volume, card_id, mode=body.mode, chapter_id=body.chapter_id, idea=body.idea
    )


def _relay(events: Iterator[dict]) -> Iterator[ServerSentEvent]:
    """事件字典 -> SSE 事件；客户端断线时关掉迭代器，让生产方立刻存盘、释放占位。"""
    try:
        for event in events:
            yield ServerSentEvent(event=event["event"], data=event["data"])
    finally:
        events.close()


@router_stream.post("/write", response_class=EventSourceResponse)
def write(events: Annotated[Iterator[dict], Depends(_start_write)]):
    yield from _relay(events)


@router_stream.post("/stop")
def stop(novel_id: str, volume: str, card_id: str, request: Request):
    request.app.state.service.writers.stop((novel_id, volume, card_id))
    return {"ok": True}


class DiscardIn(BaseModel):
    chapter_id: str


@router_stream.post("/discard")
def discard(novel_id: str, volume: str, card_id: str, body: DiscardIn, request: Request):
    """停止并丢弃正在写（或写到一半）的这一章；返回做了什么：deleted / restored / kept。"""
    action = request.app.state.service.discard_chapter(novel_id, volume, card_id, body.chapter_id)
    return {"ok": True, "action": action}


_REF_MAX = 200
_ANSWER_MAX = 20000  # 序列化后的字符数：问题卡的回答再长也长不到这里


class QuoteIn(BaseModel):
    ref: str = Field(max_length=_REF_MAX)
    text: str = Field(max_length=8000)


class ModifierIn(BaseModel):
    ref: str = Field(max_length=_REF_MAX)


class NoteIn(BaseModel):
    """补充说明：作者随这条消息附上的几句话（比如拒绝建议卡时说的原因），只对这一条有效，服务端不存。"""

    label: str = Field(max_length=100)
    text: str = Field(min_length=1, max_length=2000)


class ChatIn(BaseModel):
    page_scope: str = Field(
        max_length=_REF_MAX
    )  # 这一次发话时作者在哪个页面：world / volume:<卷id> / card:<卡id>；形状在 ChatManager 校验
    text: str = Field(min_length=1, max_length=4000)
    quote: QuoteIn | None = None
    modifier: ModifierIn | None = None
    notes: list[NoteIn] = Field(default_factory=list, max_length=10)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("消息不能为空")
        return text


class AnswerIn(BaseModel):
    page_scope: str = Field(max_length=_REF_MAX)  # 回答时作者所在的页面：恢复要重建 agent，工具随页面定
    answer: dict | str  # 问题卡的回答是对象，确认卡的是 "primary" / "secondary"；具体校验在 ChatManager.answer

    @field_validator("answer")
    @classmethod
    def _not_huge(cls, answer: dict | str) -> dict | str:
        if len(json.dumps(answer, ensure_ascii=False)) > _ANSWER_MAX:
            raise ValueError(f"回答太长（上限 {_ANSWER_MAX} 字符）")
        return answer


def _start_chat(novel_id: str, session_id: str, body: ChatIn, request: Request) -> Iterator[dict]:
    """同写章：占位和校验在依赖里完成，失败走普通的 400/404。"""
    quote = body.quote.model_dump() if body.quote else None
    modifier = body.modifier.model_dump() if body.modifier else None
    notes = [(n.label, n.text) for n in body.notes]
    return request.app.state.service.chat.send(
        novel_id, session_id, body.page_scope, body.text, quote=quote, modifier=modifier, notes=notes
    )


def _start_answer(novel_id: str, session_id: str, body: AnswerIn, request: Request) -> Iterator[dict]:
    return request.app.state.service.chat.answer(novel_id, session_id, body.page_scope, body.answer)


@router_chat.post("", response_class=EventSourceResponse)
def send(events: Annotated[Iterator[dict], Depends(_start_chat)]):
    yield from _relay(events)


@router_chat.post("/answer", response_class=EventSourceResponse)
def answer(events: Annotated[Iterator[dict], Depends(_start_answer)]):
    yield from _relay(events)


@router_chat.get("")
def history(novel_id: str, session_id: str, request: Request):
    return request.app.state.service.chat.history(novel_id, session_id)
