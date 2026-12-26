"""推演记录，和开推前要定的几样：起点、终点、节奏。推出来的步在 route，占位和停止在 jobs，怎么推在 deduce 包。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import cardstore, checks, lines, mdsections, proposals
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Deduction, Line, Step

ASK, AUTO = MODES = ("ask", "auto")
PACES = ("轻松", "紧张")
_AIMS = {"opening": "起点", "endpoint": "终点", "pace": "节奏"}


# ---- 开推前要定的 ----


def aims(s: Session, card_id: str) -> dict:
    """{name, outline 卡纲, opening, endpoint, pace, recap}，没填的是空串。"""
    card = cardstore.card_row(s, card_id)
    cells = {k: getattr(card, k) for k in (*_AIMS, "recap")}
    return {"name": mdsections.card_title(card.body), "outline": mdsections.core_text(card.body), **cells}


def set_aims(s: Session, card_id: str, given: dict) -> None:
    """作者定的起点、终点、节奏，给了哪样改哪样。"""
    card = cardstore.card_row(s, card_id)
    if given.get("pace") and given["pace"] not in PACES:
        raise InvalidInput(f"节奏只能是{'、'.join(PACES)}")
    for key, text in given.items():
        setattr(card, key, checks.check_text(text, _AIMS[key], checks.TEXT_MAX))
        checks.touch(card, key)
    s.flush()


def set_recap(s: Session, card_id: str, text: str) -> None:
    cardstore.card_row(s, card_id).recap = text


# ---- 推演记录 ----


def create(s: Session, run_id: str, card_id: str, mode: str, progress: dict) -> None:
    check_mode(mode)
    s.add(Deduction(id=run_id, card_id=card_id, mode=mode, progress=progress, said=[], created=stamp()))
    s.flush()


def check_mode(mode: str) -> None:
    if mode not in MODES:
        raise InvalidInput("没有这种推演方式")


def row(s: Session, run_id: str) -> Deduction:
    """给 deduce 包在自己的事务里读和改。JSON 的几格要整个换掉才存得进去。"""
    return s.get_one(Deduction, run_id)


def runs(s: Session, card_id: str) -> list[Deduction]:
    """这张卡推演过的每一次，新的在前，撤掉的也在内。"""
    cardstore.card_row(s, card_id)
    mine = select(Deduction).where(Deduction.card_id == card_id)
    return list(s.scalars(mine.order_by(Deduction.created.desc())))


def let_go(s: Session, card_id: str) -> None:
    """这张卡马上要被删：它带出来、还没点头的新线跟着没；别的卡的步也在用的留着。"""
    proposed = {x for run in runs(s, card_id) for x in run.progress["lines"]}
    proposed |= {line_id for line_id, home in proposals.cards_of_lines(s).items() if home == card_id}
    elsewhere = select(Step.line_id).where(Step.card_id != card_id, Step.line_id.is_not(None))
    for line in s.scalars(select(Line).where(Line.id.in_(proposed), Line.state == lines.PENDING)):
        if line.id not in set(s.scalars(elsewhere)):
            s.delete(line)


def earlier_cards(s: Session, card_ids: list[str]) -> list[dict]:
    """这几张卡讲了什么 [{name, story, endpoint}]：推完写过梗概的用梗概，没有的用卡纲。"""
    out = []
    for card in (s.get(Card, i) for i in card_ids):
        story = card.recap or mdsections.core_text(card.body)
        out.append({"name": mdsections.card_title(card.body), "story": story, "endpoint": card.endpoint})
    return out
