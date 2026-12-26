"""照作者意见改好的几段正文，等他定要不要。不放在后台活的结果里：这张卡再开始一件活，上一件的结果就清掉了。
采用过、不要了、那几章没了才拿掉。改法和 result 的形状在 writing/rework.py。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.files import stamp
from novel_platform.storage.models import Rework


def keep(s: Session, rework_id: str, card_id: str, notes: list[dict], result: dict) -> None:
    """rework_id 是改它的那件活的 id，notes 是作者的意见。"""
    s.add(Rework(id=rework_id, card_id=card_id, notes=notes, result=result, created=stamp()))


def waiting(s: Session) -> list[dict]:
    """全书的 [{id, card_id, notes, result}]，先改好的在前。"""
    rows = s.scalars(select(Rework).order_by(Rework.created))
    return [{k: getattr(x, k) for k in ("id", "card_id", "notes", "result")} for x in rows]


def update(s: Session, rework_id: str, result: dict) -> None:
    """他定了一部分，留下的换成 result。"""
    s.get_one(Rework, rework_id).result = result


def drop(s: Session, rework_id: str) -> None:
    if row := s.get(Rework, rework_id):
        s.delete(row)


def drop_for_chapters(s: Session, chapter_ids: list[str]) -> None:
    """这几章没了：改到它们的整份都用不上了。"""
    for row in s.scalars(select(Rework)):
        if any(x["chapter_id"] in chapter_ids for x in (*row.result["edits"], *row.result["others"])):
            s.delete(row)
