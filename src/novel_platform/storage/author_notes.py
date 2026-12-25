"""作者说过、以后还要用的话：开书第一句、想要、不要、留着、想表达的道理。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import ids
from novel_platform.storage.files import stamp
from novel_platform.storage.models import AuthorNote

FIRST, WANT, NO, KEEP, THEME = "first", "want", "no", "keep", "theme"
ON, RAW, OLD = "on", "raw", "old"


def add(s: Session, kind: str, words: str, *, scope: str = "book", state: str = ON, origin: str = "said") -> AuthorNote:
    note = AuthorNote(
        id=ids.new_id(s), kind=kind, words=words, scope=scope, state=state, origin=origin, created=stamp()
    )
    s.add(note)
    return note


def alive(s: Session, kind: str) -> list[AuthorNote]:
    """还算数的这一类，先说的在前；并进别的规则的不在内。"""
    query = select(AuthorNote).where(AuthorNote.kind == kind, AuthorNote.state != OLD)
    return list(s.scalars(query.order_by(AuthorNote.created, AuthorNote.id)))
