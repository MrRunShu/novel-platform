"""审核：审过哪几章、为什么审、现在该不该再审一次，和审出来要作者定的几条。

审核在不在跑、第几轮、改到哪一章记在那件活上（writing/reviewing.py），改过的几处在各章 work 的 rounds 里，这里都不存。
要作者定的话在问题表里，这里只记哪几条是这一次的；提议改图的几条只在这里（形状见 writing/route_ideas.py）。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import NotFound
from novel_platform.storage import cardstore, chapterstore, ids, route
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, Review
from novel_platform.storage.route import Route

STAGE, CARD, TURN, LONG, ASKED = "stage", "card", "turn", "long", "asked"
WHY = {STAGE: "写完一个阶段", CARD: "整张卡写完", TURN: "写完转折点", LONG: "写得长了", ASKED: "你说要审"}
UNREVIEWED_MOST = 10  # 连着这么多章没审过，就补审一次
OPINION = "review"  # 审出来要作者定的，在问题表里的种类
_CELLS = ("id", "card_id", "chapter_ids", "why", "opinions", "ideas", "created")


def add(s: Session, card_id: str, chapter_ids: list[str], why: str, review_id: str) -> None:
    s.add(
        Review(id=review_id, card_id=card_id, chapter_ids=chapter_ids, why=why, opinions=[], ideas=[], created=stamp())
    )
    s.flush()


def _rows(s: Session, card_id: str | None = None) -> list[Review]:
    rows = select(Review).order_by(Review.created, Review.id)
    return list(s.scalars(rows.where(Review.card_id == card_id) if card_id else rows))


def _dict(row: Review) -> dict:
    return {k: getattr(row, k) for k in _CELLS}


def listing(s: Session, card_id: str | None = None) -> list[dict]:
    """真审过的每一次，先审的在前；不给卡是全书的。"""
    return [_dict(x) for x in _rows(s, card_id) if x.created]


def _row(s: Session, review_id: str) -> Review:
    row = s.get(Review, ids.check_id(review_id, "审核"))
    if row is None:
        raise NotFound("找不到这一次审核")
    return row


def read(s: Session, review_id: str) -> dict:
    return _dict(_row(s, review_id))


def put(s: Session, review_id: str, **cells) -> None:
    """整格换掉 opinions 或 ideas。"""
    row = _row(s, review_id)
    for name, value in cells.items():
        setattr(row, name, value)
    s.flush()


def opinions(s: Session, card_id: str | None = None) -> dict[str, dict]:
    """{问题 id: 它那一条, 另有 review_id}。"""
    return {x["issue_id"]: {**x, "review_id": row["id"]} for row in listing(s, card_id) for x in row["opinions"]}


# ---- 该不该审 ----


def due(s: Session, card_id: str) -> dict | None:
    """现在该审的一段 {why, chapter_ids}；没有是 None。写完、变化也记完的章才审。
    几样同时占着只给要紧的一样，审完再问一次。阶段的那次看过整段，里面的转折点不再单审。"""
    found, rows = route.look(s, card_id), _rows(s, card_id)
    recorded = _recorded(s, card_id)
    seen = {i for x in rows for i in x.chapter_ids}
    fresh = [x["id"] for x in found.chapters if x["id"] in recorded and x["id"] not in seen]
    if span := next(filter(None, (_stage_left(found, x, rows, recorded) for x in found.stages)), None):
        return {"why": STAGE, "chapter_ids": span}
    every = [x["id"] for x in found.chapters]
    whole = cardstore.card_row(s, card_id).finished and every and recorded.issuperset(every)
    if whole and not any(x.why == CARD and {*x.chapter_ids}.issuperset(every) for x in rows):
        return {"why": CARD, "chapter_ids": every}
    turning = {i for x in found.steps if x["turning"] for i in x["chapter_ids"]}
    if last := next((n for n, i in reversed(list(enumerate(fresh, 1))) if i in turning), 0):
        return {"why": TURN, "chapter_ids": fresh[:last]}
    return {"why": LONG, "chapter_ids": fresh} if len(fresh) >= UNREVIEWED_MOST else None


def asked(s: Session, card_id: str) -> list[str]:
    """作者让现在审一次，审哪几章：还没审过的；都审过了就是最后写着的那个阶段。"""
    found, recorded = route.look(s, card_id), _recorded(s, card_id)
    seen = {i for x in _rows(s, card_id) for i in x.chapter_ids}
    written = [x for x in found.chapters if x["id"] in recorded]
    return [x["id"] for x in written if x["id"] not in seen] or [
        x["id"] for x in written if x["stage_id"] == written[-1]["stage_id"]
    ]


def _recorded(s: Session, card_id: str) -> set[str]:
    done = Chapter.status == chapterstore.DONE, Chapter.update_error == ""
    return set(s.scalars(select(Chapter.id).where(Chapter.card_id == card_id, *done)))


def _stage_left(found: Route, stage: dict, rows: list[Review], recorded: set[str]) -> list[str]:
    """这个阶段写完了，还没当成一个阶段审过的几章；没有是空的。升级以前写的不审。"""
    mine = [x["id"] for x in found.chapters if x["stage_id"] == stage["id"]]
    if not stage["ended"] or not recorded.issuperset(mine):
        return []
    gone = {i for x in rows if x.why in (STAGE, CARD) or not x.created for i in x.chapter_ids}
    return [i for i in mine if i not in gone]
