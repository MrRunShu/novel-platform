"""审核：审过哪几章、为什么审、现在该不该再审一次，和审出来要作者定的几条。

审核在不在跑、第几轮、改到哪一章记在那件活上（writing/reviewing.py），改过的几处在各章 work 的 rounds 里，这里都不存。
要作者定的话在问题表里，这里只记哪几条是这一次的；提议改图的几条只在这里（形状见 writing/route_ideas.py）。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import NotFound
from novel_platform.storage import cardstore, changes, chapterstore, ids, refs, route
from novel_platform.storage.files import stamp
from novel_platform.storage.models import ChangeLog, ChangeRecord, Chapter, Review
from novel_platform.storage.route import Route

STAGE, CARD, TURN, LONG, ASKED, OLD = "stage", "card", "turn", "long", "asked", "old"
WHY = {
    STAGE: "写完一个阶段",
    CARD: "整张卡写完",
    TURN: "写完转折点",
    LONG: "写得长了",
    ASKED: "你说要审",
    OLD: "升级以前写的",
}
UNREVIEWED_MOST = 10  # 连着这么多章没审过，就补审一次
OPINION = "review"  # 审出来要作者定的，在问题表里的种类
_CELLS = ("id", "card_id", "chapter_ids", "why", "ideas", "created")
# 存在 opinions 那一格里的：
#   items 要作者定的 [{issue_id, chapters 解决它要动哪几章, affects 会影响哪几章, revised 照他的话改过, failed 上次没改成是为什么}]
#   drafts 审的时候每一章是哪一稿 {章 id: 写它的那次改动，说不出是 None}，skipped 审着时重写了、没看的章 id
#   skills 用上了作者装的哪几个 Skill，done 审完了没有，finished 只有升级时补的有：那张卡那时已经写完
NOTES = {"items": [], "drafts": {}, "skipped": [], "skills": [], "done": False, "finished": False}


def add(s: Session, card_id: str, chapter_ids: list[str], why: str, review_id: str) -> None:
    row = Review(id=review_id, card_id=card_id, chapter_ids=chapter_ids, why=why, ideas=[], created=stamp())
    row.opinions = {**NOTES, "drafts": drafts_now(s, chapter_ids)}
    s.add(row)
    s.flush()


def _rows(s: Session, card_id: str | None = None) -> list[Review]:
    rows = select(Review).order_by(Review.created, Review.id)
    return list(s.scalars(rows.where(Review.card_id == card_id) if card_id else rows))


def _notes(row: Review) -> dict:
    """试用的那一版升过的书，这一格还是一串意见，没记是哪一稿：当成审完了、后来没重写过。"""
    if isinstance(row.opinions, list):
        return {**NOTES, "items": row.opinions, "done": True}
    return {**NOTES, **row.opinions}


def _dict(row: Review) -> dict:
    notes = _notes(row)
    return {k: getattr(row, k) for k in _CELLS} | {"opinions": notes.pop("items"), **notes}


def listing(s: Session, card_id: str | None = None) -> list[dict]:
    """真审过的每一次，先审的在前；不给卡是全书的。每项是表里的几格，和 NOTES 的几格（items 叫 opinions）。"""
    return [_dict(x) for x in _rows(s, card_id) if x.created]


def _row(s: Session, review_id: str) -> Review:
    row = s.get(Review, ids.check_id(review_id, "审核"))
    if row is None:
        raise NotFound("找不到这一次审核")
    return row


def read(s: Session, review_id: str) -> dict:
    return _dict(_row(s, review_id))


def put(s: Session, review_id: str, *, ideas: list[dict] | None = None, **notes) -> None:
    """整格换掉：ideas，和 NOTES 的几格（items 写成 opinions）。"""
    row = _row(s, review_id)
    if "opinions" in notes:
        notes["items"] = notes.pop("opinions")
    if ideas is not None:
        row.ideas = ideas
    if notes:
        row.opinions = {**_notes(row), **notes}
    s.flush()


def drop(s: Session, review_id: str) -> None:
    s.delete(_row(s, review_id))


def opinions(s: Session, card_id: str | None = None) -> dict[str, dict]:
    """{问题 id: 它那一条, 另有 review_id}。"""
    return {x["issue_id"]: {**x, "review_id": row["id"]} for row in listing(s, card_id) for x in row["opinions"]}


def change_opinion(s: Session, issue_id: str, **cells) -> None:
    """改一条意见的几格；不是审出来的什么都不做。"""
    if mine := opinions(s).get(issue_id):
        rows = read(s, mine["review_id"])["opinions"]
        put(s, mine["review_id"], opinions=[{**x, **cells} if x["issue_id"] == issue_id else x for x in rows])


# ---- 该不该审 ----


def drafts_now(s: Session, chapter_ids: list[str]) -> dict[str, str | None]:
    """这几章现在各是哪一稿：最近写它的那次改动。作者自己写的、改动记录清理掉了的是 None；
    只补做了写后更新、没动过正文的不算一稿。"""
    targets = {refs.chapter_ref(i): i for i in chapter_ids}
    wrote = select(ChangeRecord.target, ChangeRecord.id).where(
        ChangeRecord.kind == changes.WRITE, ChangeRecord.undone_by == "", ChangeRecord.target.in_(targets)
    )
    body = select(ChangeLog.seq).where(ChangeLog.change_id == ChangeRecord.id, ChangeLog.op == "f")
    found = {targets[target]: i for target, i in s.execute(wrote.where(body.exists()).order_by(ChangeRecord.created))}
    return {i: found.get(i) for i in chapter_ids}


def _seen(row: Review, now: dict[str, str | None]) -> set[str]:
    """这一次看过、后来没有重写的几章。now 见 drafts_now；现在是 None 的说不出重写过没有，当没重写。"""
    notes = _notes(row)
    return {
        i
        for i in row.chapter_ids
        if i not in notes["skipped"] and (not notes["drafts"] or now.get(i) is None or now[i] == notes["drafts"].get(i))
    }


def due(s: Session, card_id: str) -> dict | None:
    """现在该审的一段 {why, chapter_ids}；没有是 None。写完、变化也记完的章才审，重写过的算没审过。
    几样同时占着只给要紧的一样，审完再问一次。阶段的那次看过整段，里面的转折点不再单审。
    整张卡只审一遍：写完以后重写一章，只补审那一章，不为它把整张卡再看一次。"""
    found, rows = route.look(s, card_id), _rows(s, card_id)
    recorded, every = _recorded(s, card_id), [x["id"] for x in found.chapters]
    now = drafts_now(s, every)
    seen = {i for x in rows for i in _seen(x, now)}
    fresh = [i for i in every if i in recorded and i not in seen]
    for stage in found.stages:
        if span := _stage_left(found, stage, rows, recorded, now):
            return {"why": STAGE, "chapter_ids": span}
    whole = cardstore.card_row(s, card_id).finished and every and recorded.issuperset(every)
    if whole and not any((x.why == CARD or _notes(x)["finished"]) and {*x.chapter_ids}.issuperset(every) for x in rows):
        return {"why": CARD, "chapter_ids": every}
    turning = {i for x in found.steps if x["turning"] for i in x["chapter_ids"]}
    if last := next((n for n, i in reversed(list(enumerate(fresh, 1))) if i in turning), 0):
        return {"why": TURN, "chapter_ids": fresh[:last]}
    return {"why": LONG, "chapter_ids": fresh} if len(fresh) >= UNREVIEWED_MOST else None


def asked(s: Session, card_id: str, stage_id: str | None = None) -> list[str]:
    """作者让现在审一次，审哪几章。给了阶段就是那个阶段写完的几章，审过的也算；
    不给是还没审过的（断在半路的不算审过），都审过了就是最后写着的那个阶段。"""
    found, recorded = route.look(s, card_id), _recorded(s, card_id)
    written = [x for x in found.chapters if x["id"] in recorded]
    if stage_id is not None:
        return [x["id"] for x in written if x["stage_id"] == stage_id]
    now = drafts_now(s, [x["id"] for x in written])
    seen = {i for x in _rows(s, card_id) if not x.created or _notes(x)["done"] for i in _seen(x, now)}
    return [x["id"] for x in written if x["id"] not in seen] or [
        x["id"] for x in written if x["stage_id"] == written[-1]["stage_id"]
    ]


def before_upgrade(s: Session, card_id: str) -> list[str]:
    """升级以前写的、到现在还没审过也没重写过的几章。"""
    rows = _rows(s, card_id)
    now = drafts_now(s, [i for x in rows for i in x.chapter_ids])
    later = {i for x in rows if x.created and _notes(x)["done"] for i in x.chapter_ids}
    return [i for x in rows if not x.created for i in x.chapter_ids if i in _seen(x, now) and i not in later]


def _recorded(s: Session, card_id: str) -> set[str]:
    done = Chapter.status == chapterstore.DONE, Chapter.update_error == ""
    return set(s.scalars(select(Chapter.id).where(Chapter.card_id == card_id, *done)))


def _stage_left(found: Route, stage: dict, rows: list[Review], recorded: set[str], now: dict) -> list[str]:
    """这个阶段写完了，还没当成一个阶段审过的、审过以后重写了的几章；没有是空的。升级以前写的不审。"""
    mine = [x["id"] for x in found.chapters if x["stage_id"] == stage["id"]]
    if not stage["ended"] or not recorded.issuperset(mine):
        return []
    gone = {i for x in rows if x.why in (STAGE, CARD) or not x.created for i in _seen(x, now)}
    return [i for i in mine if i not in gone]
