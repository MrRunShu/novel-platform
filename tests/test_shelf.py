"""storage/shelf.py：卷和故事卡的排列。书下的卡和卷共用一套号；建、删、挪、升格、撤销升格之后号都要恰好 1..n。"""

import sqlite3
from pathlib import Path

import builders
import pytest

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    cardstore,
    chapterstore,
    kinds,
    lines,
    novels,
    seeds,
    setting_fields,
    shelf,
    turns,
    volumestore,
)
from novel_platform.storage.models import Card, Volume


def _column(root, nid) -> list[tuple]:
    """书下那一列：(id, position)，按 position。直接读表，不经过被测的读法。"""
    conn = sqlite3.connect(Path(root) / nid / "book.db")
    try:
        rows = conn.execute(
            "SELECT id, position FROM volumes UNION ALL SELECT id, position FROM cards WHERE volume_id IS NULL"
        ).fetchall()
    finally:
        conn.close()
    return sorted(rows, key=lambda r: r[1])


def _inside(root, nid, volume_id) -> list[tuple]:
    conn = sqlite3.connect(Path(root) / nid / "book.db")
    try:
        return conn.execute(
            "SELECT id, position FROM cards WHERE volume_id = ? ORDER BY position", (volume_id,)
        ).fetchall()
    finally:
        conn.close()


def _ids(root, nid) -> list[str]:
    return [x["id"] for x in shelf.story_order(root, nid)]


def _numbered(rows) -> bool:
    return [position for _, position in rows] == list(range(1, len(rows) + 1))


def test_a_card_needs_no_volume_and_shares_one_numbering_with_volumes(tmp_path):
    nid = builders.book(tmp_path)

    a = builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid, "乙")
    c = builders.card(tmp_path, nid)
    inner = builders.card(tmp_path, nid, volume)

    assert _column(tmp_path, nid) == [(a, 1), (volume, 2), (c, 3)]
    assert _inside(tmp_path, nid, volume) == [(inner, 1)]
    assert cardstore.card_volume(tmp_path, nid, a) is None
    assert cardstore.card_volume(tmp_path, nid, inner) == volume


def test_story_order_lists_loose_cards_and_volumes_with_their_cards(tmp_path):
    nid = builders.book(tmp_path)
    a = builders.card(tmp_path, nid, body="# 甲\n卡纲")
    volume = builders.volume(tmp_path, nid, "乙")
    inner = builders.card(tmp_path, nid, volume, body="# 乙一\n卡纲")
    hidden = builders.card(tmp_path, nid, pending="rejected")

    order = shelf.story_order(tmp_path, nid)

    assert [(x["kind"], x["id"]) for x in order] == [("card", a), ("volume", volume)]
    assert order[0]["title"] == "甲" and order[0]["volume_id"] is None
    assert order[1]["name"] == "乙" and [c["id"] for c in order[1]["cards"]] == [inner]
    assert hidden not in _ids(tmp_path, nid)


def test_new_cards_and_volumes_can_be_placed_before_something(tmp_path):
    nid = builders.book(tmp_path)
    a = builders.card(tmp_path, nid)
    b = builders.card(tmp_path, nid)

    volume = shelf.create_volume(tmp_path, nid, before_id=b)
    first = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, first, "# 新\n卡纲", before_id=a)

    assert _column(tmp_path, nid) == [(first, 1), (a, 2), (volume, 3), (b, 4)]


def test_placing_before_something_in_another_column_is_refused_and_changes_nothing(tmp_path):
    nid = builders.book(tmp_path)
    volume = builders.volume(tmp_path, nid)
    inner = builders.card(tmp_path, nid, volume)
    before = _column(tmp_path, nid)

    with pytest.raises(InvalidInput):
        shelf.add_card(tmp_path, nid, cardstore.new_card_id(tmp_path, nid), "# 新\n卡纲", before_id=inner)

    assert _column(tmp_path, nid) == before


def test_adding_a_card_to_a_missing_volume_is_not_found(tmp_path):
    nid = builders.book(tmp_path)
    with pytest.raises(NotFound):
        builders.card(tmp_path, nid, "a" * 12)


def test_deleting_a_loose_card_closes_the_gap_in_the_shared_column(tmp_path):
    nid = builders.book(tmp_path)
    a = builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    c = builders.card(tmp_path, nid)

    shelf.delete_card(tmp_path, nid, a)

    assert _column(tmp_path, nid) == [(volume, 1), (c, 2)]


def test_deleting_a_card_inside_a_volume_only_renumbers_that_volume(tmp_path):
    nid = builders.book(tmp_path)
    loose = builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    first, second = builders.card(tmp_path, nid, volume), builders.card(tmp_path, nid, volume)

    shelf.delete_card(tmp_path, nid, first)

    assert _inside(tmp_path, nid, volume) == [(second, 1)]
    assert _column(tmp_path, nid) == [(loose, 1), (volume, 2)]


def test_move_reorders_inside_a_column_and_between_columns(tmp_path):
    nid = builders.book(tmp_path)
    a, b = builders.card(tmp_path, nid), builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    inner = builders.card(tmp_path, nid, volume)

    shelf.move(tmp_path, nid, volume, before_id=a)
    assert _column(tmp_path, nid) == [(volume, 1), (a, 2), (b, 3)]

    shelf.move(tmp_path, nid, b, volume_id=volume, before_id=inner)
    assert _inside(tmp_path, nid, volume) == [(b, 1), (inner, 2)]
    assert _column(tmp_path, nid) == [(volume, 1), (a, 2)]

    shelf.move(tmp_path, nid, inner)  # 拿出卷，放到书下那一列的最后
    assert _inside(tmp_path, nid, volume) == [(b, 1)]
    assert _column(tmp_path, nid) == [(volume, 1), (a, 2), (inner, 3)]


def test_a_volume_cannot_be_moved_into_a_volume(tmp_path):
    nid = builders.book(tmp_path)
    one, two = builders.volume(tmp_path, nid), builders.volume(tmp_path, nid)
    with pytest.raises(InvalidInput):
        shelf.move(tmp_path, nid, one, volume_id=two)
    assert _column(tmp_path, nid) == [(one, 1), (two, 2)]


def _book_with_volume_a_and_cards_x_y(root):
    """卷 A（一张卡）、卡 X（两章）、卡 Y 排成一列。"""
    nid = builders.book(root)
    volume = builders.volume(root, nid, "A")
    builders.card(root, nid, volume)
    x = builders.card(root, nid, body="# X\n卡纲")
    y = builders.card(root, nid, body="# Y\n卡纲")
    chapters = [builders.chapter(root, nid, x, body="第一章正文。"), builders.planned_chapter(root, nid, x, story="逃")]
    return nid, volume, x, y, chapters


def _everything(root, nid) -> dict:
    """排列和内容的全貌：升格再撤销之后要一字不差。"""
    return {
        "order": shelf.story_order(root, nid),
        "chapters": {
            c: chapterstore.read_card_chapters(root, nid, c, statuses=chapterstore.CHAPTER_STATUSES)
            for c in _all_cards(root, nid)
        },
        "column": _column(root, nid),
    }


def _all_cards(root, nid) -> list[str]:
    with novels.session(root, nid) as s:
        return sorted(c.id for c in s.query(Card))


def test_promote_puts_the_new_volume_where_the_card_was_and_moves_nothing_else(tmp_path):
    nid, volume, x, y, chapters = _book_with_volume_a_and_cards_x_y(tmp_path)

    made = shelf.promote(tmp_path, nid, x, "新卷")

    assert _column(tmp_path, nid) == [(volume, 1), (made, 2), (y, 3)]
    assert _inside(tmp_path, nid, made) == [(x, 1)]
    assert volumestore.read_volume(tmp_path, nid, made)["name"] == "新卷"
    assert [
        c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, x, statuses=chapterstore.CHAPTER_STATUSES)
    ] == chapters


def test_demote_restores_exactly_what_was_there_before_the_promotion(tmp_path):
    nid, _, x, _, chapters = _book_with_volume_a_and_cards_x_y(tmp_path)
    before = _everything(tmp_path, nid)

    made = shelf.promote(tmp_path, nid, x, "新卷")
    assert _everything(tmp_path, nid) != before
    assert shelf.demote(tmp_path, nid, made, confirm=True) == x  # 卷名是作者起的，要先确认

    assert _everything(tmp_path, nid) == before
    assert (tmp_path / nid / "chapters" / f"{chapters[0]}.md").read_text(encoding="utf-8").endswith("第一章正文。")
    with pytest.raises(NotFound):
        volumestore.read_volume(tmp_path, nid, made)


def test_demote_keeps_the_card_and_its_chapter_rows_and_files(tmp_path):
    """撤销升格是把卡从卷上摘下来再删卷：卡和章不能被当成卷的附属一起删掉。"""
    nid, _, x, _, chapters = _book_with_volume_a_and_cards_x_y(tmp_path)
    made = shelf.promote(tmp_path, nid, x)

    shelf.demote(tmp_path, nid, made)

    assert cardstore.read_card(tmp_path, nid, x)["volume_id"] is None
    assert [chapterstore.read_chapter(tmp_path, nid, c)["id"] for c in chapters] == chapters
    assert (tmp_path / nid / "chapters" / f"{chapters[0]}.md").is_file()


@pytest.mark.parametrize("extra_cards", [0, 2], ids=["empty-volume", "three-cards"])
def test_demote_is_only_allowed_with_exactly_one_card(tmp_path, extra_cards):
    nid = builders.book(tmp_path)
    volume = builders.volume(tmp_path, nid)
    if extra_cards:
        for _ in range(extra_cards + 1):
            builders.card(tmp_path, nid, volume)
    before = (_column(tmp_path, nid), _inside(tmp_path, nid, volume))

    with pytest.raises(InvalidInput, match="恰好一张"):
        shelf.demote(tmp_path, nid, volume)

    assert (_column(tmp_path, nid), _inside(tmp_path, nid, volume)) == before


def test_a_card_already_in_a_volume_cannot_be_promoted(tmp_path):
    nid = builders.book(tmp_path)
    volume = builders.volume(tmp_path, nid)
    inner = builders.card(tmp_path, nid, volume)
    with pytest.raises(InvalidInput, match="已经在一卷里"):
        shelf.promote(tmp_path, nid, inner)
    assert _column(tmp_path, nid) == [(volume, 1)]


def test_delete_volume_removes_its_cards_chapters_and_files_but_keeps_people_lines_and_settings(tmp_path):
    nid = builders.book(tmp_path)
    keep = builders.card(tmp_path, nid)
    kept_chapter = builders.chapter(tmp_path, nid, keep)
    volume = builders.volume(tmp_path, nid, "要删的卷")
    volumestore.write_outline(tmp_path, nid, volume, "## 核心\n卷纲")
    gone_cards = [builders.card(tmp_path, nid, volume), builders.card(tmp_path, nid, volume)]
    gone_chapters = [builders.chapter(tmp_path, nid, gone_cards[0]), builders.chapter(tmp_path, nid, gone_cards[1])]
    after = builders.card(tmp_path, nid)
    who = builders.person(tmp_path, nid, "林默")
    line = builders.line(tmp_path, nid, "求生")
    record = lines.add_record(tmp_path, nid, line, "他推开门", chapter_id=gone_chapters[0])
    seed = builders.seed(tmp_path, nid)
    law = builders.entry(tmp_path, nid, kinds.LAW, "灵气", intro="稀薄")

    assert sorted(shelf.delete_volume(tmp_path, nid, volume)) == sorted(gone_chapters)

    assert _column(tmp_path, nid) == [(keep, 1), (after, 2)]
    with novels.session(tmp_path, nid) as s:
        assert s.get(Volume, volume) is None
        assert [s.get(Card, c) for c in gone_cards] == [None, None]
    for chapter_id in gone_chapters:
        assert not (tmp_path / nid / "chapters" / f"{chapter_id}.md").exists()
    assert (tmp_path / nid / "chapters" / f"{kept_chapter}.md").is_file()
    with novels.session(tmp_path, nid) as s:
        assert setting_fields.names(s, {f"person:{who}", law}) == {f"person:{who}": "林默", law: "灵气"}
    [kept_record] = lines.read_line(tmp_path, nid, line)["records"]
    assert kept_record["id"] == record["id"] and kept_record["chapter_gone"]
    assert [x["id"] for x in seeds.list_seeds(tmp_path, nid)] == [seed]


def test_promote_demote_and_delete_volume_each_leave_the_column_numbered_1_to_n(tmp_path):
    nid = builders.book(tmp_path)
    cards = [builders.card(tmp_path, nid) for _ in range(4)]

    first = shelf.promote(tmp_path, nid, cards[1])
    assert _numbered(_column(tmp_path, nid))
    second = shelf.promote(tmp_path, nid, cards[3])
    shelf.demote(tmp_path, nid, first)
    assert _numbered(_column(tmp_path, nid))
    shelf.delete_volume(tmp_path, nid, second)

    assert _column(tmp_path, nid) == [(cards[0], 1), (cards[1], 2), (cards[2], 3)]


def test_rewinding_an_ai_turn_renumbers_loose_cards_and_volumes_together(tmp_path):
    """退回时的重排：卷和书下的卡合起来排，不是各排各的 1..n。"""
    nid = builders.book(tmp_path)
    a = builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    inner = builders.card(tmp_path, nid, volume)
    b = builders.card(tmp_path, nid)

    with turns.during("s1", "t1"):
        made = cardstore.new_card_id(tmp_path, nid)
        shelf.add_card(tmp_path, nid, made, "# AI 建的\n卡纲", before_id=volume, source="ai", pending="new")
        shelf.delete_card(tmp_path, nid, a)
    assert _column(tmp_path, nid) == [(made, 1), (volume, 2), (b, 3)]

    turns.rewind(tmp_path, nid, ["t1"])

    assert _column(tmp_path, nid) == [(a, 1), (volume, 2), (b, 3)]
    assert _inside(tmp_path, nid, volume) == [(inner, 1)]


# ---- 撤销升格：会丢东西要先确认；藏着的被拒卡不算数 ----


@pytest.mark.parametrize(
    "fill, lost",
    [
        (lambda root, nid, vol: volumestore.write_outline(root, nid, vol, "## 核心\n卷纲"), "卷纲"),
        (lambda root, nid, vol: volumestore.set_volume_console(root, nid, vol, {"tone": "压抑"}), "基调"),
        (lambda root, nid, vol: volumestore.set_volume_console(root, nid, vol, {"idea": "想写成悬疑"}), "想法"),
        (
            lambda root, nid, vol: volumestore.set_volume_console(
                root, nid, vol, {"line_ids": [builders.line(root, nid, "求生")]}
            ),
            "涉及的线",
        ),
    ],
    ids=["outline", "tone", "idea", "lines"],
)
def test_demote_refuses_to_throw_away_what_the_volume_holds_unless_confirmed(tmp_path, fill, lost):
    nid = builders.book(tmp_path)
    card = builders.card(tmp_path, nid)
    volume = shelf.promote(tmp_path, nid, card)
    fill(tmp_path, nid, volume)

    with pytest.raises(InvalidInput, match=lost):
        shelf.demote(tmp_path, nid, volume)
    assert _column(tmp_path, nid) == [(volume, 1)] and _inside(tmp_path, nid, volume) == [(card, 1)]

    assert shelf.demote(tmp_path, nid, volume, confirm=True) == card
    assert _column(tmp_path, nid) == [(card, 1)]


def test_demote_counts_only_visible_cards_and_takes_hidden_rejected_ones_back_to_the_shelf_after_it(tmp_path):
    nid = builders.book(tmp_path)
    first = builders.card(tmp_path, nid)
    card = builders.card(tmp_path, nid)
    last = builders.card(tmp_path, nid)
    volume = shelf.promote(tmp_path, nid, card)
    hidden = builders.card(tmp_path, nid, volume, source="ai", pending="rejected")

    assert shelf.demote(tmp_path, nid, volume) == card  # 藏着的那张不算第二张

    assert _column(tmp_path, nid) == [(first, 1), (card, 2), (hidden, 3), (last, 4)]
    assert cardstore.read_card(tmp_path, nid, hidden)["pending"] == "rejected"  # 还是藏着的，撤销拒绝找得回来
    assert [x["id"] for x in shelf.story_order(tmp_path, nid)] == [first, card, last]
