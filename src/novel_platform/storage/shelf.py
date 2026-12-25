"""故事的排列：卷和故事卡谁在前、谁在后，卡属于哪一卷。

书下面是一列，里面是卷和不属于任何卷的故事卡，两样东西共用一套 position（1..n）；卷里的卡在卷内另有一套 1..n。
这两套号只在本文件里改：建、删、挪、升格、撤销升格都从这里走，别处不写 Card.position、Volume.position、Card.volume_id。
两张表共用一套号没法用数据库约束保证，所以才收在一处。先后怎么读（谁在谁前面、全书第几章）在 timeline。
"""

import sqlite3
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import cardstore, chapterstore, checks, ids, marks, novels, proposals, timeline, volumestore
from novel_platform.storage.files import stamp, today
from novel_platform.storage.models import Card, Volume


def _column(s: Session, volume_id: str | None) -> list:
    """一列里的行，按先后。volume_id 是卷：这一卷的卡；None：书下那一列（卷和不属于任何卷的卡）。"""
    rows = list(s.scalars(select(Card).where(Card.volume_id == volume_id)))
    if volume_id is None:
        rows += s.scalars(select(Volume))
    return sorted(rows, key=lambda r: r.position)


def _close_gap(s: Session, volume_id: str | None) -> None:
    """一列里少了一项之后把号接上。"""
    s.flush()
    chapterstore.renumber(_column(s, volume_id))


def _insert(s: Session, row, volume_id: str | None, before_id: str | None) -> None:
    """把 row 排进这一列：before_id 是这一列里要排在它后面的那一项（卡或卷），None 排到最后。"""
    siblings = [r for r in _column(s, volume_id) if r is not row]
    at = len(siblings)
    if before_id is not None:
        at = next((i for i, r in enumerate(siblings) if r.id == before_id), None)
        if at is None:
            raise InvalidInput("要排在它前面的那一项不在这一列里")
    siblings.insert(at, row)
    chapterstore.renumber(siblings)


# ---- 读 ----


def story_order(root: Path, novel_id: str) -> list[dict]:
    """书下那一列，按故事的先后。卷是 {kind: "volume", id, name, cards: [卡]}，不属于任何卷的卡是 {kind: "card", **卡}；
    卡的形状同 cardstore.read_card。被拒绝的卡不在内。"""
    with novels.session(root, novel_id) as s:
        out = []
        for row in _column(s, None):
            if isinstance(row, Volume):
                cards = [cardstore.card_dict(c) for c in _column(s, row.id) if _shown(c)]
                out.append({"kind": "volume", "id": row.id, "name": row.name, "cards": cards})
            elif _shown(row):
                out.append({"kind": "card", **cardstore.card_dict(row)})
        return out


def _shown(card: Card) -> bool:
    return card.pending != cardstore.PENDING_REJECTED


# ---- 建和删 ----


def create_volume(root: Path, novel_id: str, name: str = "", *, before_id: str | None = None) -> str:
    """建一卷并返回卷 id：默认排在书下那一列的最后，before_id 是要排在它后面的那一项。"""
    name = checks.check_name(name, "卷名", volumestore.NAME_MAX)
    with novels.session(root, novel_id) as s:
        row = Volume(id=ids.new_id(s), position=0, name=name, created=today())
        s.add(row)
        _insert(s, row, None, before_id)
        return row.id


def add_card(
    root: Path,
    novel_id: str,
    card_id: str,
    body: str,
    *,
    volume_id: str | None = None,
    before_id: str | None = None,
    source: str = checks.AUTHOR_SOURCE,
    pending: str = cardstore.NO_PENDING,
) -> dict:
    """建一张故事卡，返回这张卡。volume_id 不给就不属于任何卷，直接排在书下；默认排在那一列的最后。"""
    cardstore.check_card_id(card_id)
    body = cardstore.check_body(body)
    checks.check_source(source)
    with novels.session(root, novel_id) as s:
        if volume_id is not None:
            volumestore.volume_row(s, volume_id)
        if s.get(Card, card_id) is not None:
            raise InvalidInput("这张故事卡已存在")
        card = Card(
            id=card_id,
            volume_id=volume_id,
            position=0,
            source=source,
            pending=pending,
            created=today(),
            body=body,
            updated_at=stamp(),
        )
        s.add(card)
        _insert(s, card, volume_id, before_id)
        return cardstore.card_dict(card)


def _drop_card(s: Session, card: Card) -> list[str]:
    """在调用方的事务里删一张卡和挂在它名下的东西，返回它的章 id（章的行由外键级联删，正文文件归调用方提交后删）。
    删之前先让挂在这些章上的线记录、已埋的伏笔记下此刻的全书章号：章没了以后它们靠这个数排先后。"""
    chapter_ids = [c.id for c in card.chapters]
    timeline.remember_chapter_numbers(s, chapter_ids)
    marks.drop(s, [ids.make_ref("card", card.id), *(ids.make_ref("chapter", i) for i in chapter_ids)])
    proposals.drop_proposals(s, chapter_ids, card.id)
    proposals.drop_for_chapters(s, chapter_ids)
    proposals.drop_candidates(s, list(card.candidate_lines), owner_card_id=card.id)
    s.delete(card)
    return chapter_ids


def delete_card(root: Path, novel_id: str, card_id: str) -> list[str]:
    """连这张卡下的章一起删：章只属于这张卡，留下来没有任何入口能读到。库里的删除（卡、章、看过记录、
    卡和章的作者标记、卡和章上的待确认项和候选线）在一个事务里，提交之后才删章文件；文件删不掉只留孤儿文件，不影响数据。
    返回被删的章 id，给调用方清撤销仓库。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        volume_id = card.volume_id
        chapter_ids = _drop_card(s, card)
        _close_gap(s, volume_id)
    chapterstore.remove_chapter_files(root, novel_id, chapter_ids)
    return chapter_ids


def delete_volume(root: Path, novel_id: str, volume_id: str) -> list[str]:
    """删一卷，连它的卷纲、故事卡、章和正文文件；人物、线、设定、伏笔留着（线上的记录只是失去归属）。
    返回被删的章 id。卡要逐张删：卡名下的待确认项、作者标记不靠外键清。"""
    with novels.session(root, novel_id) as s:
        volume = volumestore.volume_row(s, volume_id)
        chapter_ids = [i for card in _column(s, volume_id) for i in _drop_card(s, card)]
        s.flush()
        marks.drop(s, [ids.make_ref("outline", volume_id)])
        s.delete(volume)
        _close_gap(s, None)
    chapterstore.remove_chapter_files(root, novel_id, chapter_ids)
    return chapter_ids


# ---- 挪 ----


def move(
    root: Path, novel_id: str, item_id: str, *, volume_id: str | None = None, before_id: str | None = None
) -> None:
    """把一张卡或一卷挪个位置。volume_id 是挪进哪一卷（只对卡有意义），None 是书下那一列；
    before_id 是那一列里要排在它后面的那一项，None 排到最后。"""
    ids.check_id(item_id, "故事卡或卷")
    with novels.session(root, novel_id) as s:
        row = s.get(Volume, item_id)
        if row is not None:
            if volume_id is not None:
                raise InvalidInput("卷不能放进另一卷里")
            _insert(s, row, None, before_id)
            return
        card = cardstore.card_row(s, item_id)
        if volume_id is not None:
            volumestore.volume_row(s, volume_id)
        left = card.volume_id
        card.volume_id = volume_id
        _insert(s, card, volume_id, before_id)
        if left != volume_id:
            _close_gap(s, left)


# ---- 升格 ----


def promote(root: Path, novel_id: str, card_id: str, name: str = "") -> str:
    """把一张不属于任何卷的故事卡升格成卷，返回新卷的 id：新卷占这张卡在书下那一列的位置，卡成为卷里的第一张，
    别的卡和卷都不动。卡自己的内容和章不变。"""
    name = checks.check_name(name, "卷名", volumestore.NAME_MAX)
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        if card.volume_id is not None:
            raise InvalidInput("这张故事卡已经在一卷里，不能再升格")
        if not _shown(card):
            raise InvalidInput("这张故事卡已经被拒绝了，先撤销拒绝")
        volume = Volume(id=ids.new_id(s), position=card.position, name=name, created=today())
        s.add(volume)
        s.flush()  # 卷的行先落库，卡才能指向它
        card.volume_id, card.position = volume.id, 1
        return volume.id


# 撤销升格时会跟着卷一起没了的格子：列名 -> 给作者看的叫法
_VOLUME_CELLS = {"outline": "卷纲", "tone": "基调", "idea": "想法", "line_ids": "涉及的线"}


def demote(root: Path, novel_id: str, volume_id: str, *, confirm: bool = False) -> str:
    """撤销升格，返回那张卡的 id：卡回到书下那一列、占卷原来的位置，卷删掉。卡和它的章都留着。
    只在卷里恰好一张看得见的卡时允许：有第二张，就说不清谁该占这个位置。被拒绝后藏起来的卡不算数，
    它们跟着回到书下，排在那张卡后面（撤销拒绝还找得回来）。
    卷自己的卷纲、基调、想法、涉及的线会随卷删掉、找不回来：有一格不空就拒绝并说明会丢什么，confirm 为真才照做。"""
    with novels.session(root, novel_id) as s:
        volume = volumestore.volume_row(s, volume_id)
        inside = _column(s, volume_id)
        shown = [c for c in inside if _shown(c)]
        if len(shown) != 1:
            raise InvalidInput(f"这一卷里有 {len(shown)} 张故事卡，只有恰好一张时才能撤销升格")
        filled = [label for column, label in _VOLUME_CELLS.items() if getattr(volume, column)]
        if filled and not confirm:
            raise InvalidInput(f"撤销升格会删掉这一卷的{'、'.join(filled)}，删了找不回来。确定要撤销，请再确认一次")
        moved = [shown[0], *(c for c in inside if not _shown(c))]
        column = _column(s, None)
        at = column.index(volume)
        for card in moved:
            card.volume_id = None
        s.flush()  # 卡先离开卷：外键不许删还有卡的卷
        marks.drop(s, [ids.make_ref("outline", volume_id)])
        s.delete(volume)
        chapterstore.renumber([*column[:at], *moved, *column[at + 1 :]])
        return shown[0].id


# ---- 退回之后重排（turns 用，直接在它的连接上做） ----


def renumber_after_rewind(conn: sqlite3.Connection, restored: set[str]) -> None:
    """退回把删掉的行插回来、把新建的行删掉以后，号会重、会断：把书下那一列和每一卷里的卡各自重排成 1..n。
    原来的先后不变；同号时 restored 里的（刚插回来的行的 id）排前面，它本来就在那个位置，其余按建的先后（rowid）。"""
    top = [
        *conn.execute("SELECT 'volumes', id, position, rowid FROM volumes"),
        *conn.execute("SELECT 'cards', id, position, rowid FROM cards WHERE volume_id IS NULL"),
    ]
    columns = [top]
    for (volume_id,) in conn.execute("SELECT id FROM volumes").fetchall():
        inside = "SELECT 'cards', id, position, rowid FROM cards WHERE volume_id = ?"
        columns.append(conn.execute(inside, (volume_id,)).fetchall())
    for rows in columns:
        rows.sort(key=lambda r: (r[2], r[1] not in restored, r[0], r[3]))
        for position, (table, row_id, old, _rowid) in enumerate(rows, 1):
            if old != position:
                conn.execute(f"UPDATE {table} SET position = ? WHERE id = ?", (position, row_id))
