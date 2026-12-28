"""故事的先后：谁在谁前面、全书第几章。全部由 shelf 排好的那一列现算，不存；只在章被删时写一笔它上面的事接在谁后面（let_go）。

书下那一列（卷和不属于任何卷的卡）从头走到尾，遇到卷就把卷里的卡依次走完，这就是卡的先后；卡的章依次排下去就是全书的章。
全书章号只数算进书里的章：待写章也占号；被拒绝的卡、还没采纳的新建议卡不算（它们还不是书的一部分）。

"先后"在别的模块里一律用 Place.at 比，不自己拿卷、卡的 position 拼：卡可以不属于任何卷，拼出来的会漏掉它们。
"""

import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import NotFound
from novel_platform.storage import cardstore, chapterstore, ids, mdsections, novels
from novel_platform.storage.models import Card, Chapter, Seed, SettingChange, Volume

_BOOK = "book"
_UNCOUNTED = (cardstore.PENDING_NEW, cardstore.PENDING_REJECTED)


@dataclass(frozen=True)
class Place:
    """一件事在故事里的位置。

    at 是先后的键，只用来比大小。chapter_no 是全书第几章，0 表示没有章号。
    gone 为真的原来挂的那一章已经删了，它排在两章之间：chapter_no 是它前面那一章的号，0 就是全书开头。"""

    at: tuple[int, int, int]
    chapter_no: int
    card_id: str | None
    card_name: str
    volume_id: str | None
    volume_name: str  # 卷名；不属于任何卷、或卷还没起名是空串
    gone: bool = False

    def label(self) -> str:
        """给人和模型看的一句："卷名·卡名·全书第 3 章"。没有卷、卷没起名就不写卷，没有章号就不写章。
        写明"全书"：卡页上的"第 N 章"是卡里第几章，两个数不能混。"""
        chapter = book_chapter_label(self.chapter_no)
        if self.gone:
            chapter = f"{chapter}之后（原来那一章已删）" if chapter else "全书开头（原来那一章已删）"
        return "·".join(x for x in (self.volume_name, self.card_name, chapter) if x)


def book_chapter_label(chapter_no: int) -> str:
    """ "全书第 N 章"；没有章号是空串。"""
    return f"全书第 {chapter_no} 章" if chapter_no else ""


@dataclass(frozen=True)
class Moment:
    """问设定“那时候是什么样”时的那时候。只用下面两个常量、三个函数造：写某一章之前、写完它之后是两种问法，
    不让调用方自己加一减一。"""

    kind: str
    chapter_id: str | None = None
    card_id: str | None = None


OPENING = Moment("opening")  # 故事开场，第 1 章还没开始
LATEST = Moment("latest")  # 到目前写到的最后，不截断


def before_chapter(chapter_id: str) -> Moment:
    """这一章开始之前。"""
    return Moment("before", chapter_id)


def after_chapter(chapter_id: str) -> Moment:
    """这一章结束之后。"""
    return Moment("after", chapter_id)


def so_far(s: Session) -> Moment:
    """到现在为止：最后一章之后；一章都没有就是开场。和 LATEST 不同，它说得清是哪一章，能给 AI 用。"""
    chapters = Timeline(s).chapters
    return after_chapter(chapters[-1][1]) if chapters else OPENING


def before_card(card_id: str) -> Moment:
    """这张卡开头：前面的卡写完的章里发生的都算，自己的一件都不算。卡里还没有章也能问。"""
    return Moment("before", card_id=card_id)


class Timeline:
    """全书此刻的先后，读一次库算好。同一个事务里库变了要重新建一个。

    先后的键是 (全书里排到第几个章, 第几张卡, 次序)。章的次序是 0，紧跟在它后面的、挂着的章已删的事依次是 1、2……；
    一张卡的开头排在前一张卡最后一章的后面、自己第一章的前面。"""

    def __init__(self, s: Session) -> None:
        volumes = {v.id: v for v in s.scalars(select(Volume))}
        cards = list(s.execute(select(Card.id, Card.volume_id, Card.position, Card.pending, Card.body)))
        cards.sort(key=lambda c: (volumes[c.volume_id].position, c.position) if c.volume_id else (c.position, 0))
        chapters: dict[str, list[tuple[str, str]]] = {c.id: [] for c in cards}
        self._unrecorded: dict[str, str] = {}  # 卡 id -> 头一个写完了、变化没记上的章
        for chapter_id, card_id, status, error in s.execute(
            select(Chapter.id, Chapter.card_id, Chapter.status, Chapter.update_error).order_by(Chapter.position)
        ):
            chapters[card_id].append((chapter_id, status))
            if status == chapterstore.DONE and error:
                self._unrecorded.setdefault(card_id, chapter_id)
        self.card_ids: list[str] = [c.id for c in cards]  # 全部的卡，按先后（含待采纳、被拒绝的）
        self.approved: list[str] = [c.id for c in cards if c.pending == cardstore.NO_PENDING]
        self.chapters: list[tuple[str, str]] = []  # 占章号的章 (卡 id, 章 id)，下标加 1 就是全书章号
        self.written: list[tuple[int, int, int]] = []  # 写完的章的 at，从小到大
        self._cards: dict[str, Place] = {}  # 卡 id -> 这张卡的开头
        self._chapters: dict[str, Place] = {}
        # 章已删的事能接在哪些地方后面，按先后：{"book" 全书开头、"card:<id>" 卡的开头、"chapter:<id>" 章: 那里的位置}
        self._anchors: dict[str, Place] = {_BOOK: Place((0, -1, 0), 0, None, "", None, "", gone=True)}
        rank = 0
        for nth, card in enumerate(cards):
            volume = volumes.get(card.volume_id)
            where = (card.id, mdsections.card_title(card.body), card.volume_id, volume.name if volume else "")
            self._cards[card.id] = Place((rank, nth, 0), 0, *where)
            self._anchors[ids.make_ref("card", card.id)] = Place((rank, nth, 0), len(self.chapters), *where, gone=True)
            for chapter_id, status in chapters[card.id]:
                rank += 1
                counted = card.pending not in _UNCOUNTED
                if counted:
                    self.chapters.append((card.id, chapter_id))
                at, number = (rank, nth, 0), len(self.chapters)
                self._chapters[chapter_id] = Place(at, number if counted else 0, *where)
                self._anchors[ids.make_ref("chapter", chapter_id)] = Place(at, number, *where, gone=True)
                if status == chapterstore.DONE:
                    self.written.append(at)

    def chapter(self, chapter_id: str) -> Place | None:
        """这一章现在的位置；章不在了是 None。"""
        return self._chapters.get(chapter_id)

    def number(self, chapter_id: str) -> int:
        """全书第几章；章不在、或不占章号是 0。"""
        place = self._chapters.get(chapter_id)
        return place.chapter_no if place else 0

    def next_no(self, card_id: str, blank: dict | None = None) -> int:
        """在这张卡里定下一章，是全书第几章：有空着的一章（chapterstore.blank）就是它，没有就加在最后。
        还没采纳的卡开写就算采纳，所以也照全书的号。"""
        if blank and (no := self.number(blank["id"])):
            return no
        until = {*self.card_ids[: self.card_ids.index(card_id) + 1]}
        return sum(card in until for card, _ in self.chapters) + 1

    def unrecorded(self, card_id: str) -> str:
        """这张卡里写完了、人物和设定的变化却没记上的头一章的 id；没有是空串。"""
        return self._unrecorded.get(card_id, "")

    def shown(self, chapter: dict) -> int:
        """给作者看时说它是第几章：全书的号；还不能给号的，说是这张卡的第几章。chapter 要有 id、position。"""
        return self.number(chapter["id"]) or chapter["position"]

    def place(self, card_id: str | None, chapter_id: str | None) -> Place | None:
        """挂在这一章上、或只挂在这张卡上（排在卡的第一章之前）的东西的位置；都对不上是 None（位置不明）。"""
        return self._chapters.get(chapter_id) or self._cards.get(card_id)

    def place_of(self, row: Seed | SettingChange) -> Place | None:
        """这一行说的事的位置：章还在就是章现在的位置，章删了看它接在哪后面。"""
        if row.chapter_id is None and row.lost_order:
            anchor = self._anchors[row.lost_after]
            return replace(anchor, at=(*anchor.at[:2], row.lost_order))
        return self.chapter(row.chapter_id)

    def until(self, moment: Moment) -> tuple[int, ...]:
        """到那时候为止：at 小于返回值的事都已经发生。"""
        if moment == LATEST:
            return (sys.maxsize,)
        if moment == OPENING:
            return (0, -1)
        place = self.place(moment.card_id, moment.chapter_id)
        if place is None:
            raise NotFound("找不到这张故事卡" if moment.card_id else "找不到这一章")
        return place.at if moment.kind == "before" else (*place.at[:2], 1)

    def approved_before(self, card_id: str) -> list[str]:
        """排在这张卡前面的、已认可的卡的 id，按先后；跨卷、跨书下的卡都算。卡不在了是全部已认可的卡。"""
        earlier = self.card_ids[: self.card_ids.index(card_id)] if card_id in self._cards else self.card_ids
        approved = set(self.approved)
        return [c for c in earlier if c in approved]


def let_go(s: Session, chapter_ids: list[str], card_id: str | None = None) -> None:
    """这些章（和这张卡）马上要被删：在同一个事务里、删之前调。挂在上面的事改成接在前一个还在的地方后面
    （同一张卡里的前一章、卡的开头，卡也要删就再往前），原来已经接在这里的跟着往前挪，彼此的先后不变。
    记的是接在谁后面而不是第几章：以后前面插章、挪卡、再删几章，它都跟着走。"""
    if not chapter_ids and card_id is None:
        return
    going = {ids.make_ref("chapter", c) for c in chapter_ids}
    if card_id is not None:
        going.add(ids.make_ref("card", card_id))
    hanging, lost = defaultdict(list), defaultdict(list)
    for model in _ANCHORED:
        for row in s.scalars(select(model).where((model.lost_order > 0) | model.chapter_id.in_(chapter_ids))):
            if row.chapter_id is not None:
                hanging[ids.make_ref("chapter", row.chapter_id)].append(row)
            else:
                lost[row.lost_after].append(row)
    kept = _BOOK
    for anchor in Timeline(s)._anchors:
        if anchor not in going:
            kept = anchor
            continue
        last = max((row.lost_order for row in lost[kept]), default=0) + 1
        moving = [(row, last) for row in hanging[anchor]] + [(row, last + row.lost_order) for row in lost[anchor]]
        for row, order in moving:
            row.lost_after, row.lost_order = kept, order
            lost[kept].append(row)


_ANCHORED = (Seed, SettingChange)


@contextmanager
def anchored(s: Session, tables: set[str]) -> Iterator[None]:
    """倒着还原改动时包在外面，tables 是动到哪几张表。恢复一次“删掉某章”，它上面的事会接回当时的前一章后面，
    而那一章可能后来也删了：接的地方没了的，照还原之前的先后，改接在前一个还在的地方后面。"""
    if not tables & {m.__tablename__ for m in (Chapter, Card, *_ANCHORED)}:
        yield
        return
    before = Timeline(s)
    was = {row.id: place.at for m in _ANCHORED for row in s.scalars(select(m)) if (place := before.place_of(row))}
    yield
    s.expire_all()
    there = Timeline(s)._anchors
    lost = [row for m in _ANCHORED for row in s.scalars(select(m).where(m.chapter_id.is_(None), m.lost_order > 0))]
    stray = [row for row in lost if row.lost_after not in there]
    for row in sorted(stray, key=lambda r: was.get(r.id, (0, 0, 0))):
        at = was.get(row.id, (0, 0, 0))
        row.lost_after = [a for a, place in before._anchors.items() if a in there and place.at <= at][-1]
        row.lost_order = 1 + max(
            (x.lost_order for x in lost if x is not row and x.lost_after == row.lost_after), default=0
        )
    s.flush()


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


def written_before(root: Path, novel_id: str, chapter_id: str) -> tuple[dict | None, Iterable[dict]]:
    """故事里排在这一章前面、写完了的章：(上一章, 更早的，从近到远)，不管在不在卷里；形状同 chapterstore.read_card_chapters。
    没有上一章是 None。别的卡只算已认可的。更早的用到哪一章才读到哪张卡：只要上一章的，不用读整本书。"""
    chapters = written_until(root, novel_id, before_chapter(chapter_id))
    return next(chapters, None), chapters


def written_until(root: Path, novel_id: str, moment: Moment) -> Iterator[dict]:
    """到 before_chapter、after_chapter、before_card 说的那时候为止写完了的章，从近到远；每项多一格 card_id，别的见 written_before。"""

    def written(card_id: str, before_id: str | None = None) -> Iterator[dict]:
        chapters = chapterstore.read_card_chapters(root, novel_id, card_id, before_id=before_id)
        return ({**x, "card_id": card_id} for x in reversed(chapters) if x["status"] == chapterstore.DONE)

    card_id = moment.card_id
    if moment.chapter_id:
        here = chapterstore.read_chapter(root, novel_id, moment.chapter_id)
        card_id = here["card_id"]
        if moment.kind == "after" and here["status"] == chapterstore.DONE:
            yield here
        yield from written(card_id, moment.chapter_id)
    for card in reversed(approved_cards_before(root, novel_id, card_id)):
        yield from written(card["id"])


def approved_cards_before(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """排在这张卡前面的、已认可（pending 为空）的卡，按故事的先后；形状同 cardstore.read_card。"""
    cardstore.check_card_id(card_id)
    with novels.session(root, novel_id) as s:
        return [cardstore.card_dict(s.get(Card, c)) for c in Timeline(s).approved_before(card_id)]
