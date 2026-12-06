"""聊天对话列表的路由：列出、新建、改名、删除。校验在 ChatManager、Service、storage/chat_sessions.py 里做一次。
聊天本身（发话、回答、历史）在 api/stream.py。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform.api.common import Svc
from novel_platform.storage import chat_sessions

router = APIRouter(prefix="/api/novels/{novel_id}/chat-sessions")


class SessionIn(BaseModel):
    deduce: bool = False  # 推演对话
    started_on: str  # 作者此刻所在的页面范围：world / volume:<卷id> / card:<卡id>


class TitleIn(BaseModel):
    title: str  # 空串由存储层拒绝（400）


@router.get("")
def list_sessions(novel_id: str, svc: Svc):
    return chat_sessions.list_sessions(svc.root, novel_id)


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
