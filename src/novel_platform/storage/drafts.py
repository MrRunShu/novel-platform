"""AI 给的建议，作者定下以前只存在这里：阶段卡、这一章写什么、转折点。一张卡同时只有一份，不占住这张卡。"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, ids, route
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Chapter, Draft

STAGE, CHAPTER, TURN = KINDS = ("stage", "chapter", "turn")


def put(s: Session, card_id: str, kind: str, body: dict, *, said: list[str] = (), stage_id: str | None = None) -> str:
    """换成这一份，返回它的 id；这张卡原来那一份丢掉。said 是作者的意见。
    stage_id 是已经定下的哪个阶段：kind 是 STAGE 时是要改的那一个，别的是这一章写在哪一个。"""
    if kind not in KINDS:
        raise InvalidInput("没有这一种建议")
    cardstore.card_row(s, card_id)
    if stage_id is not None and route.stage_card(s, stage_id) != card_id:
        raise NotFound("找不到这个阶段")
    s.execute(delete(Draft).where(Draft.card_id == card_id))
    row = Draft(id=ids.new_id(s), card_id=card_id, kind=kind, body=body, said=list(said), stage_id=stage_id)
    row.created = stamp()
    s.add(row)
    s.flush()
    return row.id


def of_card(s: Session, card_id: str) -> dict | None:
    """这张卡正等作者定的那一份 {id, card_id, kind, body, said, stage_id, created}；没有是 None。"""
    row = s.scalar(select(Draft).where(Draft.card_id == card_id))
    return row and _dict(row)


def waiting(s: Session) -> list[dict]:
    """全书正等作者定的，每项同 of_card，先提的在前。作者不要了的卡上的不算。"""
    rows = select(Draft).join(Card).where(Card.pending != cardstore.PENDING_REJECTED).order_by(Draft.created)
    return [_dict(x) for x in s.scalars(rows)]


def read(s: Session, draft_id: str) -> dict:
    """同 of_card，按它自己的 id 找；已经定过、换过的报 NotFound。"""
    return _dict(_row(s, draft_id))


def drop_outdated(s: Session) -> None:
    """阶段写完没写完变了（删章、撤销）以后，丢掉已经轮不到定的：阶段又没写完，下一张阶段卡就不该摆着；阶段写完了，就不再定下一章。"""
    for row in s.scalars(select(Draft)).all():
        stages = route.look(s, row.card_id).stages
        if stages and not (row.kind == STAGE and row.stage_id) and stages[-1]["ended"] != (row.kind == STAGE):
            s.delete(row)
    s.flush()


@contextmanager
def restoring(s: Session, entries: list[dict]) -> Iterator[None]:
    """倒着还原改动时包在外面，entries 见 restore.put_back：收尾的那一章因此没了，它的阶段又算没写完，和删章一样；过时的草稿丢掉。"""
    made = [e["key"]["id"].strip("'") for e in entries if e["tbl"] == "chapters" and e["op"] == "i"]
    closed = route.closed_by(s, made)
    yield
    s.expire_all()
    for chapter_id, stage_id in closed.items():
        if s.get(Chapter, chapter_id) is None:
            route.reopen_stage(s, stage_id)
    drop_outdated(s)


def _dict(row: Draft) -> dict:
    return {c.key: getattr(row, c.key) for c in Draft.__table__.columns}


def _row(s: Session, draft_id: str) -> Draft:
    row = s.get(Draft, ids.check_id(draft_id, "建议"))
    if row is None:
        raise NotFound("这份建议已经定过或换掉了")
    return row


def drop(s: Session, draft_id: str) -> None:
    """丢掉这一份。已经定过、换过的报 NotFound：同一份点了两下，第二下整个退回，不会定出两章。"""
    s.delete(_row(s, draft_id))
    s.flush()
