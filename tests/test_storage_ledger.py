"""storage/ledger.py：信息账本（谁在哪一章知道了哪件事）。有已确认的参照线才启用；规划时登记，写完后只对照。"""

import builders
import pytest
from conftest import fake_id
from sqlalchemy import select

from novel_platform.storage import db, ids, ledger, lines, novels, shelf
from novel_platform.storage.models import Fact, Knowing

CARD = fake_id("abc")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    return novel_id


@pytest.fixture
def chapters(tmp_path, nid):
    """一张卡，三个待写章；返回章 id 列表。"""
    shelf.add_card(tmp_path, nid, CARD, "# 入山\n正文")
    return [builders.planned_chapter(tmp_path, nid, CARD, story=f"功能{n}") for n in (1, 2, 3)]


@pytest.fixture
def truth(tmp_path, nid):
    return lines.create_line(tmp_path, nid, "真相", "调包案的真相", is_reference=True)["id"]


def test_ledger_is_off_without_a_confirmed_reference_line(tmp_path, nid, chapters):
    builders.knowings(tmp_path, nid, [("账本被调包", "读者", chapters[0])])
    assert ledger.enabled(tmp_path, nid) is False
    assert ledger.list_ledger(tmp_path, nid) == {"facts": []}
    lines.create_line(tmp_path, nid, "普通线", "作用")
    lines.create_line(tmp_path, nid, "待批参照线", "作用", state=lines.PENDING, is_reference=True)
    assert ledger.enabled(tmp_path, nid) is False  # 普通线、待确认的参照线都不算
    lines.create_line(tmp_path, nid, "真相", "作用", is_reference=True)
    assert ledger.enabled(tmp_path, nid) is True


def test_ledger_lists_facts_in_creation_order_with_each_persons_chapter_in_chapter_order(
    tmp_path, nid, chapters, truth
):
    builders.knowings(
        tmp_path,
        nid,
        [("掌柜是内鬼", "读者", chapters[2]), ("账本被调包", "罗兰", chapters[1]), ("账本被调包", "读者", chapters[0])],
    )
    got = ledger.list_ledger(tmp_path, nid)["facts"]
    assert [f["text"] for f in got] == ["掌柜是内鬼", "账本被调包"]  # 先建的事实在前
    assert [(k["who"], k["chapter_id"], k["done"]) for k in got[1]["knowings"]] == [
        ("读者", chapters[0], False),
        ("罗兰", chapters[1], False),
    ]
    assert got[1]["knowings"][0]["chapter_label"] == "入山·全书第 1 章"


def test_ledger_mark_done_only_confirms_the_same_fact_person_and_chapter(tmp_path, nid, chapters, truth):
    builders.knowings(
        tmp_path,
        nid,
        [("账本被调包", "读者", chapters[0]), ("账本被调包", "罗兰", chapters[1]), ("掌柜是内鬼", "读者", chapters[0])],
    )
    with db.session(tmp_path, nid) as s:
        ledger.mark_done(
            s,
            chapters[0],
            [
                {"fact": "账本被调包", "who": "读者"},
                {"fact": "账本被调包", "who": "罗兰"},
                {"fact": "没登记的", "who": "读者"},
            ],
        )
    done = {(f["text"], k["who"]): k["done"] for f in ledger.list_ledger(tmp_path, nid)["facts"] for k in f["knowings"]}
    assert done == {("账本被调包", "读者"): True, ("账本被调包", "罗兰"): False, ("掌柜是内鬼", "读者"): False}


def test_ledger_entries_go_with_the_chapter_when_the_card_is_deleted(tmp_path, nid, chapters, truth):
    builders.knowings(tmp_path, nid, [("甲", "读者", chapters[0]), ("甲", "罗兰", chapters[1])])
    shelf.delete_card(tmp_path, nid, CARD)
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Knowing.id)).first() is None
    assert ledger.list_ledger(tmp_path, nid) == {"facts": []}  # 事实还在表里，但没有条目指着就不列


def test_ledger_ids_share_the_id_space_so_a_new_object_never_reuses_them(tmp_path, nid, chapters, truth):
    builders.knowings(tmp_path, nid, [("甲", "读者", chapters[0])])
    with db.session(tmp_path, nid) as s:
        assert not ids.is_free(s, fake_id("f0")) and not ids.is_free(s, fake_id("k0"))


def test_planned_for_chapter_is_one_chapters_unconfirmed_entries_and_none_when_the_ledger_is_off(
    tmp_path, nid, chapters
):
    builders.knowings(
        tmp_path, nid, [("甲", "读者", chapters[0]), ("乙", "读者", chapters[0]), ("甲", "罗兰", chapters[1])]
    )
    assert ledger.planned_for_chapter(tmp_path, nid, chapters[0]) is None
    lines.create_line(tmp_path, nid, "真相", "作用", is_reference=True)
    assert ledger.planned_for_chapter(tmp_path, nid, chapters[0]) == [
        {"fact": "甲", "who": "读者"},
        {"fact": "乙", "who": "读者"},
    ]
    with db.session(tmp_path, nid) as s:
        ledger.mark_done(s, chapters[0], [{"fact": "甲", "who": "读者"}])
    assert ledger.planned_for_chapter(tmp_path, nid, chapters[0]) == [{"fact": "乙", "who": "读者"}]
    assert ledger.planned_for_chapter(tmp_path, nid, chapters[2]) == []


def test_two_knowings_of_the_same_fact_and_person_are_refused_by_the_database(tmp_path, nid, chapters):
    from sqlalchemy.exc import IntegrityError

    builders.knowings(tmp_path, nid, [("甲", "读者", chapters[0])])
    with pytest.raises(IntegrityError), db.session(tmp_path, nid) as s:
        fact_id = s.scalar(select(Fact.id))
        s.add(Knowing(id=fake_id("dup"), fact_id=fact_id, who="读者", chapter_id=chapters[1]))
