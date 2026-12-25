"""开书走过的步在库里的读写。每一步是什么、谁先谁后在 world 包。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.models import Form, OpeningStep


def read(s: Session) -> dict[str, dict]:
    return {row.key: row.result for row in s.scalars(select(OpeningStep))}


def put(s: Session, key: str, result: dict) -> None:
    s.merge(OpeningStep(key=key, result=result))


def clear(s: Session) -> None:
    """整个开书从头来：走过的步和问过的表单都不要了。"""
    for row in s.scalars(select(OpeningStep)):
        if form := s.get(Form, row.result.get("form_id", "")):
            s.delete(form)
        s.delete(row)
    s.flush()
