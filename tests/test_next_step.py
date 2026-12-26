"""next_step：总览的建议位该引导去哪，用 storage 建真实目录。"""

import builders
import pytest
from conftest import fake_id

from novel_platform.next_step import NO_PLANNED_CHAPTERS, next_step
from novel_platform.storage import chapterstore, kinds, novels, shelf, volumestore


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "书")
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return builders.volume(tmp_path, nid)


def card_page(nid, card):
    return f"#/n/{nid}/card/{card}"


# ---- 总览 ----


def test_a_blank_book_points_at_the_world_page_until_there_is_a_setting_a_person_or_a_story(tmp_path, nid):
    world = {
        "text": "先定下世界观",
        "note": "先定下世界和主角，AI 写故事卡和章时才有依据",
        "stage": "handoff",
        "primary": {"label": "前往世界观", "action": "goto", "target": f"#/n/{nid}/node/world"},
    }
    assert next_step(tmp_path, nid) == world
    builders.entry(tmp_path, nid, kinds.PLACE)
    assert next_step(tmp_path, nid)["text"] == "新建第一张故事卡"
    other = novels.create(tmp_path, "有人物")
    builders.character(tmp_path, other)
    assert next_step(tmp_path, other)["text"] == "新建第一张故事卡"
    third = novels.create(tmp_path, "先写故事")
    builders.card(tmp_path, third)
    assert next_step(tmp_path, third)["text"] != "先定下世界观"


def test_overview_without_cards_goes_to_new_card(tmp_path, nid, vol):
    out = next_step(tmp_path, nid)
    assert out["text"] == "新增一张故事卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "新增故事卡", "action": "goto", "target": f"#/n/{nid}/card/new?volume={vol}"}


def _ready_card(tmp_path, nid, vol):
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 第一张卡\n正文", volume_id=vol)


def test_overview_card_with_a_planned_chapter_goes_to_write_the_first_chapter(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    builders.planned_chapter(tmp_path, nid, fake_id("aaa"), story="入席")
    out = next_step(tmp_path, nid)
    assert out["text"] == "写第一章：第一张卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{fake_id('aaa')}"}


def test_overview_card_without_planned_chapter_goes_to_the_card_page_instead_of_writing(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    out = next_step(tmp_path, nid)
    assert out["text"] == NO_PLANNED_CHAPTERS and out["stage"] == "handoff"
    assert out["primary"] == {"label": "去分章", "action": "goto", "target": card_page(nid, fake_id("aaa"))}


def test_overview_with_cards_continues_latest_modified_card(tmp_path, nid, vol, monkeypatch):
    for card_id, stamp in ((fake_id("aaa"), "01"), (fake_id("bbb"), "03"), (fake_id("ccc"), "02")):
        monkeypatch.setattr(shelf, "stamp", lambda stamp=stamp: f"2026-01-01T00:00:{stamp}.000000+00:00")
        shelf.add_card(tmp_path, nid, card_id, f"# 卡{card_id}\n正文", volume_id=vol)
    chapterstore.add_card_chapter(tmp_path, nid, fake_id("bbb"), "一", "正文")
    out = next_step(tmp_path, nid)
    assert out["text"] == f"继续写故事卡：卡{fake_id('bbb')}"
    assert out["stage"] == "loop" and out["note"] == ""  # 写作循环：前端不显示建议位
    assert out["primary"] == {"label": "继续创作", "action": "goto", "target": card_page(nid, fake_id("bbb"))}


def test_overview_only_looks_at_the_current_volume(tmp_path, nid, vol):
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 旧卡\n正文", volume_id=vol)
    last = shelf.create_volume(tmp_path, nid)
    assert next_step(tmp_path, nid)["primary"]["target"] == f"#/n/{nid}/card/new?volume={last}"


# ---- 书里没有卷 ----


def test_overview_without_volumes_or_cards_points_at_the_first_story_card(tmp_path, nid):
    builders.entry(tmp_path, nid, kinds.PLACE)
    out = next_step(tmp_path, nid)
    assert out["text"] == "新建第一张故事卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "新故事卡", "action": "goto", "target": f"#/n/{nid}/card/new"}
    assert volumestore.list_volumes(tmp_path, nid) == [] and shelf.story_order(tmp_path, nid) == []  # 渲染建议不建东西


def test_overview_with_a_card_outside_any_volume_writes_its_first_chapter_then_continues_it(tmp_path, nid):
    card = builders.card(tmp_path, nid, body="# 入山\n正文")
    assert next_step(tmp_path, nid)["primary"] == {
        "label": "去分章",
        "action": "goto",
        "target": card_page(nid, card),
    }
    builders.planned_chapter(tmp_path, nid, card, story="入席")
    out = next_step(tmp_path, nid)
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{card}"}
    builders.chapter(tmp_path, nid, card)
    out = next_step(tmp_path, nid)
    assert (out["text"], out["stage"], out["primary"]["target"]) == ("继续写故事卡：入山", "loop", card_page(nid, card))


def test_overview_follows_whatever_comes_last_in_the_story_a_volume_or_a_loose_card(tmp_path, nid):
    builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    assert next_step(tmp_path, nid)["primary"]["target"] == f"#/n/{nid}/card/new?volume={volume}"
    after = builders.card(tmp_path, nid, body="# 卷后的卡\n正文")
    assert next_step(tmp_path, nid)["primary"]["target"] == card_page(nid, after)


def add_idea(tmp_path, nid, name, volume, pending="new"):
    return builders.card(tmp_path, nid, volume, f"# {name}\n\n## 核心\n\n一个点子", source="ai", pending=pending)


def test_overview_with_only_a_suggested_card_without_chapters_goes_to_that_card(tmp_path, nid, vol):
    idea = add_idea(tmp_path, nid, "初到小镇", vol)
    out = next_step(tmp_path, nid)
    assert out["primary"] == {"label": "去分章", "action": "goto", "target": card_page(nid, idea)}
