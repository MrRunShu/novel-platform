"""作者说过、以后还要用的话：开书第一句、想要、不要、留着、想表达的道理。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import NotFound
from novel_platform.storage import ids
from novel_platform.storage.files import stamp
from novel_platform.storage.models import AuthorNote

FIRST, WANT, NO, KEEP, THEME = "first", "want", "no", "keep", "theme"
LABELS = {WANT: "想要", NO: "不要", THEME: "想表达", KEEP: "以后用"}  # 写给模型看时怎么叫：聊天、开书、卷纲都用这几个
ON, RAW, OLD = "on", "raw", "old"


def add(s: Session, kind: str, words: str, *, scope: str = "book", state: str = ON, origin: str = "said") -> AuthorNote:
    note = AuthorNote(
        id=ids.new_id(s), kind=kind, words=words, scope=scope, state=state, origin=origin, created=stamp()
    )
    s.add(note)
    return note


def _row(s: Session, note_id: str) -> AuthorNote:
    note = s.get(AuthorNote, ids.check_id(note_id, "要求"))
    if note is None:
        raise NotFound("找不到这条要求")
    return note


def words(s: Session, note_id: str) -> str:
    """他的原话。"""
    return _row(s, note_id).words


def rewrite(s: Session, note_id: str, rule: str) -> AuthorNote:
    """作者改了记成的那条规则；他的原话不动。"""
    note = _row(s, note_id)
    note.rule, note.state = rule, ON
    return note


def drop(s: Session, note_id: str) -> None:
    """作者自己拿掉的一条，不再算数。"""
    _row(s, note_id).state = OLD


def alive(s: Session, kind: str) -> list[AuthorNote]:
    """还算数的这一类，先说的在前；并进别的规则的不在内。"""
    query = select(AuthorNote).where(AuthorNote.kind == kind, AuthorNote.state != OLD)
    return list(s.scalars(query.order_by(AuthorNote.created, AuthorNote.id)))
