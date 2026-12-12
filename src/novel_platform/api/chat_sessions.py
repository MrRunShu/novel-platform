"""聊天对话列表的路由：列出、新建、改名、删除。校验在 ChatManager、Service、storage/chat_sessions.py 里做一次。
聊天本身（发话、回答、历史）在 api/stream.py。
"""

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from novel_platform.api.common import Svc
from novel_platform.storage import chat_sessions, transcript

router = APIRouter(prefix="/api/novels/{novel_id}/chat-sessions")


class SessionIn(BaseModel):
    deduce: bool = False  # 推演对话
    started_on: str  # 作者此刻所在的页面范围：world / volume:<卷id> / card:<卡id>


class TitleIn(BaseModel):
    title: str  # 空串由存储层拒绝（400）


@router.get("")
def list_sessions(novel_id: str, svc: Svc):
    return chat_sessions.list_sessions(svc.root, novel_id)


@router.get("/search")
def search_sessions(novel_id: str, q: Annotated[str, Query(max_length=200)], svc: Svc):
    """这本书列表里所有对话中说过 q 的每一句 [{session_id, title, uuid, role, text}]。"""
    titles = {s["id"]: s["title"] for s in chat_sessions.list_sessions(svc.root, novel_id)}
    return [{**hit, "title": titles[hit["session_id"]]} for hit in transcript.search(svc.root, novel_id, q, titles)]


@router.post("")
def create_session(novel_id: str, body: SessionIn, svc: Svc):
    return svc.chat.create_session(novel_id, deduce=body.deduce, started_on=body.started_on)


@router.put("/{session_id}")
def rename_session(novel_id: str, session_id: str, body: TitleIn, svc: Svc):
    chat_sessions.set_title(svc.root, novel_id, session_id, body.title)
    return chat_sessions.get(svc.root, novel_id, session_id)


@router.delete("/{session_id}")
def delete_session(novel_id: str, session_id: str, svc: Svc):
    svc.delete_chat_session(novel_id, session_id)
    return {"ok": True}
