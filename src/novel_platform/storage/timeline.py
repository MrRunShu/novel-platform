"""故事的先后：谁在谁前面、全书第几章。只读，全部由 shelf 排好的那一列现算，不存。

书下那一列（卷和不属于任何卷的卡）从头走到尾，遇到卷就把卷里的卡依次走完，这就是卡的先后；卡的章依次排下去就是全书的章。
全书章号只数算进书里的章：待写章也占号；被拒绝的卡、还没采纳的新建议卡不算（它们还不是书的一部分）。

"先后"在别的模块里一律用 Place.at 比，不自己拿卷、卡的 position 拼：卡可以不属于任何卷，拼出来的会漏掉它们。
"""

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import NotFound
from novel_platform.storage import cardstore, chapterstore, mdsections, novels
from novel_platform.storage.models import Card, Chapter, LineRecord, Seed, Volume

UNNAMED_VOLUME = "未命名的卷"
_UNCOUNTED = (cardstore.PENDING_NEW, cardstore.PENDING_REJECTED)


@dataclass(frozen=True)
class Place:
    """一件事在故事里的位置。

    at 是先后的键，只用来比大小：(n, 0) 是全书第 n 章；(n, 1) 是第 n 章之后、第 n+1 章之前
    （挂在卡上没挂在章上的、不占章号的章里的、章已经被删的）。
    chapter_no 是全书第几章；0 表示没有章号。章已经被删时是它被删前记下的章号。"""

    at: tuple[int, int]
    chapter_no: int
    card_id: str | None
    card_name: str
    volume_id: str | None
    volume_name: str  # 卷名；不属于任何卷、或卷还没起名是空串

    def label(self) -> str:
        """给人和模型看的一句："卷名·卡名·全书第 3 章"。没有卷、卷没起名就不写卷，没有章号就不写章。
        写明"全书"：卡页上的"第 N 章"是卡里第几章，两个数不能混。"""
        return "·".join(x for x in (self.volume_name, self.card_name, book_chapter_label(self.chapter_no)) if x)


def chapter_label(chapter_no: int) -> str:
    """ "第 N 章"（全书章号）；没有章号是空串。"""
    return f"第 {chapter_no} 章" if chapter_no else ""


def book_chapter_label(chapter_no: int) -> str:
    """ "全书第 N 章"：和卡里的"第 N 章"摆在一起看时用；没有章号是空串。"""
    return f"全书第 {chapter_no} 章" if chapter_no else ""


def volume_label(name: str) -> str:
    """要单独称呼一卷时怎么叫：只用名字，不写"第几卷"；没起名的叫"未命名的卷"。"""
    return name or UNNAMED_VOLUME


def precedes(place: Place | None, here: Place) -> bool:
    """place 严格在 here 之前。写章只能看到这一章之前发生的事，"之前"的口径只在这里。
    位置不明（None）的不算在前：调用方要把它当旧事就自己先判。"""
    return place is not None and place.at < here.at


class Timeline:
    """全书此刻的先后，读一次库算好。同一个事务里库变了要重新建一个。"""

    def __init__(self, s: Session) -> None:
        volumes = {v.id: v for v in s.scalars(select(Volume))}
        cards = list(s.scalars(select(Card)))
        cards.sort(key=lambda c: (volumes[c.volume_id].position, c.position) if c.volume_id else (c.position, 0))
        chapters: dict[str, list[tuple[str, str]]] = {c.id: [] for c in cards}
        for chapter_id, card_id, status in s.execute(
            select(Chapter.id, Chapter.card_id, Chapter.status).order_by(Chapter.position)
        ):
            chapters[card_id].append((chapter_id, status))
        self.card_ids: list[str] = [c.id for c in cards]  # 全部的卡，按先后（含待采纳、被拒绝的）
        self.approved: list[str] = [c.id for c in cards if c.pending == cardstore.NO_PENDING]
        self.chapters: list[tuple[str, str]] = []  # 占章号的章 (卡 id, 章 id)，下标加 1 就是全书章号
        self.written: list[tuple[int, int]] = []  # 写完的章的 at，从小到大
        self._cards: dict[str, tuple[str, str | None, str, int]] = {}  # 卡 id -> (卡名, 卷 id, 卷名, 前面有几章)
        self._chapters: dict[str, Place] = {}
        for card in cards:
            volume = volumes.get(card.volume_id)
            name, volume_name = mdsections.card_title(card.body), volume.name if volume else ""
            before = len(self.chapters)
            self._cards[card.id] = (name, card.volume_id, volume_name, before)
            for chapter_id, status in chapters[card.id]:
                if card.pending in _UNCOUNTED:
                    place = Place((before, 1), 0, card.id, name, card.volume_id, volume_name)
                else:
                    self.chapters.append((card.id, chapter_id))
                    number = len(self.chapters)
                    place = Place((number, 0), number, card.id, name, card.volume_id, volume_name)
                self._chapters[chapter_id] = place
                if status == chapterstore.DONE:
                    self.written.append(place.at)

    def chapter(self, chapter_id: str) -> Place | None:
        """这一章现在的位置；章不在了是 None。"""
        return self._chapters.get(chapter_id)

    def number(self, chapter_id: str) -> int:
        """全书第几章；章不在、或不占章号是 0。"""
        place = self._chapters.get(chapter_id)
        return place.chapter_no if place else 0

    def card(self, card_id: str) -> Place | None:
        """这张卡的位置（它第一章之前）；卡不在了是 None。"""
        if card_id not in self._cards:
            return None
        name, volume_id, volume_name, before = self._cards[card_id]
        return Place((before, 1), 0, card_id, name, volume_id, volume_name)

    def place(
        self, card_id: str | None, chapter_id: str | None, *, was_chapter: int = 0, was_card_name: str = ""
    ) -> Place | None:
        """挂在这张卡、这一章上的东西的位置。章还在就用章现在的位置；章不在了、但记过它当时是全书第几章
        （was_chapter 大于 0），排在那个章号原来的地方，卡还在就限制在这张卡的范围里；
        只挂着卡的排在卡的第一章之前。什么都对不上是 None（位置不明）。"""
        if chapter_id is not None and chapter_id in self._chapters:
            return self._chapters[chapter_id]
        card = self.card(card_id) if card_id is not None else None
        if not was_chapter:
            return card
        after = was_chapter - 1
        if card is None:
            return Place((after, 1), was_chapter, None, was_card_name, None, "")
        first = card.at[0]
        last = first + sum(1 for owner, _ in self.chapters if owner == card_id)
        return Place(
            (min(max(after, first), last), 1),
            was_chapter,
            card.card_id,
            card.card_name,
            card.volume_id,
            card.volume_name,
        )

    def approved_before(self, card_id: str) -> list[str]:
        """排在这张卡前面的、已认可的卡的 id，按先后；跨卷、跨书下的卡都算。卡不在了是全部已认可的卡。"""
        earlier = self.card_ids[: self.card_ids.index(card_id)] if card_id in self._cards else self.card_ids
        approved = set(self.approved)
        return [c for c in earlier if c in approved]


def remember_chapter_numbers(s: Session, chapter_ids: list[str]) -> None:
    """这些章马上要被删：在同一个事务里、删之前调。挂在它们上面的线记录和伏笔记下此刻的全书章号和卡名。
    创建时记的那个数可能早就过时了（前面加过章、插过卡），章一删就只能靠它排先后。"""
    if not chapter_ids:
        return
    order = Timeline(s)
    for model in (LineRecord, Seed):
        for row in s.scalars(select(model).where(model.chapter_id.in_(chapter_ids))):
            place = order.chapter(row.chapter_id)
            row.book_chapter, row.card_name = place.chapter_no, place.card_name


# ---- 开一个事务读一样东西的简便入口 ----


def chapter_place(root: Path, novel_id: str, chapter_id: str) -> Place:
    """这一章的位置；找不到这一章 NotFound。"""
    chapterstore.check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        place = Timeline(s).chapter(chapter_id)
    if place is None:
        raise NotFound("找不到这一章")
    return place


def chapter_numbers(root: Path, novel_id: str) -> dict[str, int]:
    """章 id -> 全书第几章，只含占章号的章。"""
    with novels.session(root, novel_id) as s:
        return {chapter_id: n for n, (_, chapter_id) in enumerate(Timeline(s).chapters, 1)}


def approved_cards_before(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """排在这张卡前面的、已认可（pending 为空）的卡，按故事的先后；形状同 cardstore.read_card。"""
    cardstore.check_card_id(card_id)
    with novels.session(root, novel_id) as s:
        return [cardstore.card_dict(s.get(Card, c)) for c in Timeline(s).approved_before(card_id)]
