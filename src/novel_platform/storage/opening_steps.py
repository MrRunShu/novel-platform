"""开书走过的步在库里的读写。每一步是什么、谁先谁后在 world 包。"""

from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.models import Form, OpeningStep


def read(s: Session) -> dict[str, dict]:
    return {row.key: row.result for row in s.scalars(select(OpeningStep))}


def put(s: Session, key: str, result: dict) -> None:
    s.merge(OpeningStep(key=key, result=result))


def clear(s: Session, keys: Collection[str]) -> None:
    """这几步当没走过，问过的表单也不要了。"""
    for row in list(s.scalars(select(OpeningStep).where(OpeningStep.key.in_(keys)))):
        if form := s.get(Form, row.result.get("form_id", "")):
            s.delete(form)
        s.delete(row)
    s.flush()
