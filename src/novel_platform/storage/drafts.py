"""AI 给的建议，作者定下以前只存在这里：阶段卡、这一章写什么、转折点、开写前先给看的那段话。一张卡同时只有一份，不占住这张卡。"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, chapterstore, ids, route
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Chapter, Draft, SettledDraft, Stage

STAGE, CHAPTER, TURN, BRIEF = KINDS = ("stage", "chapter", "turn", "brief")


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
    """阶段写完没写完变了（删章、撤销）以后，丢掉已经轮不到定的：阶段又没写完，下一张阶段卡就不该摆着；阶段写完了，就不再定下一章。
    照着起草的那个阶段没了，这一章写什么、转折点也跟着没；一个阶段都没有时，能定的只有阶段卡。"""
    for row in s.scalars(select(Draft)).all():
        stages = route.look(s, row.card_id).stages
        if row.kind == STAGE and (row.stage_id or not stages):
            continue
        if not stages or stages[-1]["ended"] != (row.kind == STAGE) or row.stage_id not in (None, stages[-1]["id"]):
            s.delete(row)
    s.flush()


def remember(s: Session, change_id: str, found: dict, body: dict) -> None:
    """found 刚由 change_id 这次改动定下来、丢掉了；body 是它连他改过的。撤掉那次改动时摆回来，见 restoring。"""
    kept = {k: found[k] for k in ("id", "card_id", "kind", "said", "stage_id")}
    s.merge(SettledDraft(change_id=change_id, draft={**kept, "body": body}))
    s.flush()


def _bring_back(s: Session, found: dict) -> bool:
    """把定下过的一份摆回来。卡、阶段不在了的不摆；卡上已经有别的一份，不摆，返回假。"""
    card = s.get(Card, found["card_id"])
    if card is None or card.finished or (found["stage_id"] and s.get(Stage, found["stage_id"]) is None):
        return True
    if of_card(s, card.id):
        return False
    s.add(Draft(**found, created=stamp()))
    s.flush()
    return True


@contextmanager
def restoring(s: Session, entries: list[dict], *, again: bool = False) -> Iterator[list[str]]:
    """倒着还原改动时包在外面，entries、again 见 restore.put_back：收尾的那一章因此没了，它的阶段又算没写完，和删章一样；过时的草稿丢掉。
    撤掉的是「定下来」，那份草稿连他改过的摆回来，已经写出字的章不摆；恢复时再收掉。
    给出一张清单，还原完里面是哪几张卡因为摆着别的一份，没有摆回来。"""
    changed = list(dict.fromkeys(e["change_id"] for e in entries))  # 新的在前
    touched = [
        (e["change_id"], s.get(Chapter, e["key"]["id"].strip("'")))
        for e in entries
        if e["tbl"] == "chapters" and e["op"] != "f"
    ]
    written = {change_id for change_id, chapter in touched if chapter and chapter.status != chapterstore.PLANNED}
    settled = {x.change_id: x.draft for x in s.scalars(select(SettledDraft).where(SettledDraft.change_id.in_(changed)))}
    left: list[str] = []
    made = [e["key"]["id"].strip("'") for e in entries if e["tbl"] == "chapters" and e["op"] == "i"]
    closed = route.closed_by(s, made)
    yield left
    s.expire_all()
    for chapter_id, stage_id in closed.items():
        if s.get(Chapter, chapter_id) is None:
            route.reopen_stage(s, stage_id)
    drop_outdated(s)
    for found in (settled[x] for x in changed if x in settled):
        if again:
            s.execute(delete(Draft).where(Draft.id == found["id"]))
    for found in (settled[x] for x in changed if x in settled and x not in written and not again):
        if not _bring_back(s, found):
            left.append(found["card_id"])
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
