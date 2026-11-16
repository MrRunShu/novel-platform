"""作者标记表 author_marks 的读写，全部在调用方给的 Session 里做，所以能和别的改动同属一个事务。
标记怎么算（段落切分、对位）是 changes 的事；这里只存取，并给删除操作一个清理入口。
"""

from collections.abc import Iterable

from sqlalchemy import delete
from sqlalchemy.orm import Session

from novel_platform.storage.models import AuthorMarks


def get(s: Session, ref: str) -> list[dict] | None:
    """没有记录返回 None（和空列表不同：空列表是"记录过，没有段落"）。"""
    row = s.get(AuthorMarks, ref)
    return None if row is None else row.marks


def put(s: Session, ref: str, marks: list[dict]) -> None:
    row = s.get(AuthorMarks, ref)
    if row is None:
        s.add(AuthorMarks(ref=ref, marks=marks))
    else:
        row.marks = marks


def drop(s: Session, refs: Iterable[str]) -> None:
    """没有记录的 ref 不算错。删对象（卡、章、设定、派系、人物）时，在删对象的同一个事务里调。"""
    s.execute(delete(AuthorMarks).where(AuthorMarks.ref.in_(list(refs))))
