"""storage/units.py：故事单元的整体替换，以及章增删时的自动调整（和 plan 在同一事务里）。"""

import pytest
from conftest import fake_id
from sqlalchemy import select

from novel_platform.errors import InvalidInput
from novel_platform.storage import db, novels, plan, units
from novel_platform.storage.models import Chapter, Unit

CARD = fake_id("card")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def card(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", volume=vol)
    return CARD


def _chapters(tmp_path, nid, count):
    return [
        plan.add_planned_chapter(tmp_path, nid, CARD, volume=plan.first_volume(tmp_path, nid))["id"]
        for _ in range(count)
    ]


def _assign(tmp_path, nid, vol, chapter_ids, unit_ids):
    for chapter, unit in zip(chapter_ids, unit_ids):
        plan.update_chapter(tmp_path, nid, CARD, chapter, {"unit_id": unit}, volume=vol)


def _make_units(tmp_path, nid, names):
    with db.session(tmp_path, nid) as s:
        return [u.id for u in units.replace_units(s, CARD, [{"name": n} for n in names])]


def _unit_of(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return [c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == CARD).order_by(Chapter.position))]


def _names(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return [(u.position, u.name) for u in units.card_units(s, CARD)]


def test_replace_units_numbers_them_and_validates_each_field(tmp_path, nid, card):
    spec = {"name": "起", "phase": "起", "functions": ["开启这一卷"], "secondary": ["卖股份一行带过"], "lines": []}
    with db.session(tmp_path, nid) as s:
        rows = units.replace_units(s, CARD, [spec, {"name": "功能单元"}])
        assert [(u.position, u.phase, u.functions) for u in rows] == [(1, "起", ["开启这一卷"]), (2, "", [])]
        assert rows[0].secondary == ["卖股份一行带过"] and all(u.id for u in rows)
    for bad in ({"phase": "尾"}, {"functions": "x"}, {"secondary": [1]}, {"lines": "x"}, {"name": 3}, "x"):
        with pytest.raises(InvalidInput), db.session(tmp_path, nid) as s:
            units.replace_units(s, CARD, [bad])
    assert _names(tmp_path, nid) == [(1, "起"), (2, "功能单元")]  # 失败的替换不动原有单元


def test_replace_units_swaps_the_old_ones_and_chapters_lose_the_old_unit(tmp_path, nid, vol, card):
    chapters = _chapters(tmp_path, nid, 2)
    first = _make_units(tmp_path, nid, ["甲"])
    _assign(tmp_path, nid, vol, chapters, first * 2)
    _make_units(tmp_path, nid, ["乙", "丙"])
    assert _names(tmp_path, nid) == [(1, "乙"), (2, "丙")]
    assert _unit_of(tmp_path, nid) == [None, None]  # 外键置空，等调用方重新指单元


def test_new_chapter_joins_the_previous_chapters_unit(tmp_path, nid, vol, card):
    chapters = _chapters(tmp_path, nid, 2)
    u1, u2 = _make_units(tmp_path, nid, ["甲", "乙"])
    _assign(tmp_path, nid, vol, chapters, [u1, u2])
    _chapters(tmp_path, nid, 1)
    assert _unit_of(tmp_path, nid) == [u1, u2, u2]


def test_new_chapter_joins_the_first_unit_when_nothing_precedes_or_the_previous_has_none(tmp_path, nid, vol, card):
    u1, _ = _make_units(tmp_path, nid, ["甲", "乙"])
    [first] = _chapters(tmp_path, nid, 1)  # 卡里还没有章
    assert _unit_of(tmp_path, nid) == [u1]
    _assign(tmp_path, nid, vol, [first], [None])
    _chapters(tmp_path, nid, 1)  # 前一章没有单元
    assert _unit_of(tmp_path, nid) == [None, u1]


def test_cards_without_units_are_left_alone(tmp_path, nid, vol, card):
    chapters = _chapters(tmp_path, nid, 3)
    assert _unit_of(tmp_path, nid) == [None] * 3
    plan.delete_chapter(tmp_path, nid, vol, CARD, chapters[1])
    assert _unit_of(tmp_path, nid) == [None] * 2
    with db.session(tmp_path, nid) as s:
        assert units.card_units(s, CARD) == []


def test_deleting_the_last_chapter_of_a_unit_removes_the_unit_and_renumbers(tmp_path, nid, vol, card):
    chapters = _chapters(tmp_path, nid, 4)
    u1, u2, u3 = _make_units(tmp_path, nid, ["甲", "乙", "丙"])
    _assign(tmp_path, nid, vol, chapters, [u1, u2, u2, u3])
    plan.delete_chapter(tmp_path, nid, vol, CARD, chapters[1])  # 乙还有一章：单元留着
    assert _names(tmp_path, nid) == [(1, "甲"), (2, "乙"), (3, "丙")]
    plan.delete_chapter(tmp_path, nid, vol, CARD, chapters[2])  # 乙空了：单元没了，丙变第 2 个
    assert _names(tmp_path, nid) == [(1, "甲"), (2, "丙")]
    assert _unit_of(tmp_path, nid) == [u1, u3]


def test_a_chapter_written_without_a_plan_joins_the_unit_of_the_previous_chapter(tmp_path, nid, vol, card):
    chapters = _chapters(tmp_path, nid, 2)
    u1, u2 = _make_units(tmp_path, nid, ["甲", "乙"])
    _assign(tmp_path, nid, vol, chapters, [u1, u2])
    plan.add_card_chapter(tmp_path, nid, CARD, "新章", "正文", volume=vol)  # 直接写出来的章，不是"加一章"建的
    assert _unit_of(tmp_path, nid) == [u1, u2, u2]


def test_deleting_a_card_takes_its_units_along(tmp_path, nid, vol, card):
    _chapters(tmp_path, nid, 1)
    _make_units(tmp_path, nid, ["甲"])
    plan.delete_card(tmp_path, nid, CARD, volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Unit)).all() == []
