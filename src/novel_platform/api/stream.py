"""流式路由：写章（SSE）、停止，聊天的发话、回答、开书按钮（SSE）、停止和历史。校验都在 write_chapter、ChatManager 里。"""

import json
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field, StringConstraints, field_validator

from novel_platform.errors import InvalidInput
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
    """事件字典 -> SSE 事件；客户端断线时关掉迭代器。写章据此立刻存盘、释放占位；聊天只是不再读事件，回复在后台照样跑完。"""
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


class PassedIn(BaseModel):
    """作者发这句话时被越过的一张待处理卡的灰色记录：只存进聊天记录给页面画，模型看不到。"""

    key: str = Field(max_length=100)
    title: str = Field(max_length=300)
    lines: list[Annotated[str, StringConstraints(max_length=2000)]] = Field(max_length=80)


class _PageIn(BaseModel):
    """这一次请求时作者面前的页面。"""

    page_scope: str = Field(max_length=_REF_MAX)  # world / volume:<卷id> / card:<卡id>；形状在 ChatManager 校验
    new_card_page: bool = False  # 范围是整卷，但作者在"新故事卡"页


class ChatIn(_PageIn):
    retry: bool = False  # 重试：从已经记下的这句话接着跑
    text: str = Field(min_length=1, max_length=4000)
    quote: QuoteIn | None = None
    modifier: ModifierIn | None = None
    notes: list[NoteIn] = Field(default_factory=list)
    passed: list[PassedIn] = Field(default_factory=list, max_length=30)

    @field_validator("text")
    @classmethod
    def _not_blank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("消息不能为空")
        return text


class AnswerIn(_PageIn):  # 恢复要重建 agent，工具随回答时的页面定
    answer: dict | str  # 问题卡的回答是对象，确认卡的是 "primary" / "secondary"；具体校验在 ChatManager.answer
    interrupt_id: str = Field(max_length=_REF_MAX)  # 答的是哪张卡（card 事件和历史里带的那个）

    @field_validator("answer")
    @classmethod
    def _not_huge(cls, answer: dict | str) -> dict | str:
        if len(json.dumps(answer, ensure_ascii=False)) > _ANSWER_MAX:
            raise ValueError(f"回答太长（上限 {_ANSWER_MAX} 字符）")
        return answer


def _start_chat(novel_id: str, session_id: str, body: ChatIn, request: Request) -> Iterator[dict]:
    """同写章：占位和校验在依赖里完成，失败走普通的 400/404。"""
    if len(body.notes) > _NOTES_MAX:  # 不用 Field(max_length)：它的报错是英文
        raise InvalidInput(f"批注和补充说明一次最多带 {_NOTES_MAX} 条（现在 {len(body.notes)} 条），请先删掉几条再发")
    quote = body.quote.model_dump() if body.quote else None
    modifier = body.modifier.model_dump() if body.modifier else None
    notes = [(n.label, n.text) for n in body.notes]
    return request.app.state.service.chat.send(
        novel_id,
        session_id,
        body.page_scope,
        body.text,
        quote=quote,
        modifier=modifier,
        notes=notes,
        passed=[p.model_dump() for p in body.passed],
        new_card_page=body.new_card_page,
        retry=body.retry,
    )


class StepIn(BaseModel):
    """固定步骤（开书、卷页的主线）里作者点的按钮。改稿（revise）不在这里：它带一句话，和普通发言走同一条路。"""

    move: Literal["save", "skip_step"]
    # 按钮在哪一页：world 或 volume:<卷id>；不给就是世界观（老前端照旧能用）。形状在 ChatManager 校验
    page_scope: str = Field("world", max_length=_REF_MAX)


def _start_step(novel_id: str, session_id: str, body: StepIn, request: Request) -> Iterator[dict]:
    return request.app.state.service.chat.step(novel_id, session_id, body.move, body.page_scope)


def _start_answer(novel_id: str, session_id: str, body: AnswerIn, request: Request) -> Iterator[dict]:
    return request.app.state.service.chat.answer(
        novel_id,
        session_id,
        body.page_scope,
        body.answer,
        new_card_page=body.new_card_page,
        interrupt_id=body.interrupt_id,
    )


@router_chat.post("", response_class=EventSourceResponse)
def send(events: Annotated[Iterator[dict], Depends(_start_chat)]):
    yield from _relay(events)


@router_chat.post("/step", response_class=EventSourceResponse)
def step(events: Annotated[Iterator[dict], Depends(_start_step)]):
    yield from _relay(events)


@router_chat.post("/answer", response_class=EventSourceResponse)
def answer(events: Annotated[Iterator[dict], Depends(_start_answer)]):
    yield from _relay(events)


@router_chat.post("/stop")
def stop_reply(novel_id: str, session_id: str, request: Request):
    return request.app.state.service.chat.stop(novel_id, session_id)


class TurnIn(BaseModel):
    uuid: str = Field(max_length=_REF_MAX)  # 作者的那一句（历史里带的那个）


@router_chat.post("/rewind")
def rewind(novel_id: str, session_id: str, body: TurnIn, request: Request):
    """退回到这一句之前。kept 是没退的 [{table, key, column, reason}]；还有 AI 的活在跑是 400。"""
    return {"kept": request.app.state.service.chat.rewind(novel_id, session_id, body.uuid)}


@router_chat.post("/fork")
def fork(novel_id: str, session_id: str, body: TurnIn, request: Request):
    """从这一句分叉，返回新对话。"""
    return request.app.state.service.chat.fork(novel_id, session_id, body.uuid)


@router_chat.get("")
def history(novel_id: str, session_id: str, request: Request, scope: str | None = None):
    # scope 是作者取历史时所在的页面：它的流程正停在看稿时，新对话里也要看得到这一版稿
    return request.app.state.service.chat.history(novel_id, session_id, page_scope=scope)
