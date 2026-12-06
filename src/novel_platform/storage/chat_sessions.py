"""聊天对话（chat_sessions 表）的存取：只管对话的元数据；消息在 chat.db 的检查点里，由 ChatManager 管。

对外一律是字典。title 空串表示还没起名：自动起名只填空的，作者手动改名不能改成空串。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import ids, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import ChatSession

TITLE_MAX = 40


def _dict(row: ChatSession) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "deduce": row.deduce,
        "started_on": row.started_on,
        "created": row.created,
        "last_used": row.last_used,
    }


def _row(s: Session, session_id: str) -> ChatSession:
    ids.check_id(session_id, "对话")
    row = s.get(ChatSession, session_id)
    if row is None:
        raise NotFound("找不到这个对话")
    return row


def list_sessions(root: Path, novel_id: str) -> list[dict]:
    """最近用过的在前。"""
    with novels.session(root, novel_id) as s:
        rows = s.scalars(select(ChatSession).order_by(ChatSession.last_used.desc(), ChatSession.id)).all()
        return [_dict(r) for r in rows]


def create(root: Path, novel_id: str, *, deduce: bool, started_on: str) -> dict:
    with novels.session(root, novel_id) as s:
        now = stamp()
        row = ChatSession(id=ids.new_id(s), title="", deduce=deduce, started_on=started_on, created=now, last_used=now)
        s.add(row)
        s.flush()
        return _dict(row)


def get(root: Path, novel_id: str, session_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return _dict(_row(s, session_id))


def set_title(root: Path, novel_id: str, session_id: str, title: str, *, only_if_empty: bool = False) -> bool:
    """改名；返回有没有改。only_if_empty（自动起名用）：已经有名字就不动，返回 False。
    手动改名（默认）不能给空串或过长的名字。"""
    title = title.strip() if isinstance(title, str) else ""
    if not title:
        raise InvalidInput("名字不能是空的")
    if len(title) > TITLE_MAX:
        raise InvalidInput(f"名字最多 {TITLE_MAX} 个字")
    with novels.session(root, novel_id) as s:
        row = _row(s, session_id)
        if only_if_empty and row.title:
            return False
        row.title = title
        return True


def touch(root: Path, novel_id: str, session_id: str) -> None:
    with novels.session(root, novel_id) as s:
        _row(s, session_id).last_used = stamp()


def delete(root: Path, novel_id: str, session_id: str) -> None:
    with novels.session(root, novel_id) as s:
        s.delete(_row(s, session_id))
