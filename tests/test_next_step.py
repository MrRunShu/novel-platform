"""next_step：总览的规则和各站记完时的确认卡，用 storage 建真实目录。"""

import json
from pathlib import Path

import builders
import pytest
from conftest import fake_id

from novel_platform.next_step import NO_PLANNED_CHAPTERS, next_step, world_done_card, world_steps_done
from novel_platform.storage import chapterstore, docs, novels, shelf, state, volumestore

STEPS = [
    {"id": "s1", "title": "故事核", "docs": ["总纲"]},
    {"id": "s2", "title": "角色", "docs": ["主角卡"]},
]
CATS = {"总纲": "故事基础", "主角卡": "故事基础"}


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


def test_overview_world_not_covered_points_at_first_missing_step(tmp_path, nid):
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out == {
        "text": "补完世界观的下一步：故事核",
        "note": "还差 2 站，世界观就写完了",
        "stage": "handoff",
        "primary": {"label": "补完这一站", "action": "goto", "target": f"#/n/{nid}/node/world"},
    }
    state.mark_world_done(tmp_path, nid, "s1")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "补完世界观的下一步：角色" and out["note"] == "还差 1 站，世界观就写完了"
    state.mark_world_done(tmp_path, nid, "s2")
    assert "世界观" not in next_step(tmp_path, nid, STEPS, CATS)["text"]


# 真实的世界观指导文件：五站对应的设定各不相同，"未分配"的两站要看人物
_GUIDE = json.loads(
    (Path(__file__).resolve().parents[1] / "src" / "novel_platform" / "prompts" / "worldbuild_guide.json").read_text(
        encoding="utf-8"
    )
)
REAL_STEPS = [{"id": s["id"], "title": s["title"], "docs": s["docs"]} for s in _GUIDE["steps"]]
REAL_CATS = {d["name"]: d["category"] for d in _GUIDE["docs"]}


def real_next(tmp_path, nid):
    return next_step(tmp_path, nid, REAL_STEPS, REAL_CATS)


def done_ids(tmp_path, nid):
    return world_steps_done(tmp_path, nid, REAL_STEPS, REAL_CATS)


def write_text(tmp_path, nid, name, text):
    docs.write_doc(tmp_path, nid, docs.find_by_name(tmp_path, nid, name, REAL_CATS)["id"], text)


def add_person_in(tmp_path, nid, faction):
    docs.add_person(tmp_path, nid, faction["id"], {"name": "某人", "tags": [], "body": "一个人"})


def test_overview_blank_book_has_no_world_step_done_and_points_at_the_first(tmp_path, nid):
    assert done_ids(tmp_path, nid) == set()
    assert real_next(tmp_path, nid)["text"] == "补完世界观的下一步：故事核"


def test_overview_only_outline_written_counts_only_core(tmp_path, nid):
    write_text(tmp_path, nid, "大纲", "卖点一句话：西幻商店")
    assert done_ids(tmp_path, nid) == {"core"}
    out = real_next(tmp_path, nid)
    assert out["text"] == "补完世界观的下一步：角色骨架与反派" and out["note"] == "还差 4 站，世界观就写完了"


def test_overview_hand_written_settings_and_a_person_finish_the_world(tmp_path, nid):
    write_text(tmp_path, nid, "大纲", "卖点一句话：西幻商店")
    write_text(tmp_path, nid, "故事引擎", "爽点来源：经营升级")
    write_text(tmp_path, nid, "世界观", "贝克兰德：大城")
    write_text(tmp_path, nid, "能力与规则", "力量来自神明")
    add_person_in(tmp_path, nid, docs.create_faction(tmp_path, nid, "一方", REAL_CATS))  # 不是"未分配"
    assert done_ids(tmp_path, nid) == {s["id"] for s in REAL_STEPS}
    assert "世界观" not in real_next(tmp_path, nid)["text"]
    assert real_next(tmp_path, nid)["stage"] == "handoff"  # 接着是第一张故事卡


def test_overview_a_step_recorded_by_the_flow_counts_without_any_content(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "world")
    assert done_ids(tmp_path, nid) == {"world"}


def test_overview_only_a_person_in_any_faction_finishes_cast_and_power(tmp_path, nid):
    add_person_in(tmp_path, nid, docs.create_faction(tmp_path, nid, "一方", REAL_CATS))
    assert done_ids(tmp_path, nid) == {"cast", "power"}


def test_overview_a_faction_without_people_does_not_finish_cast(tmp_path, nid):
    docs.create_faction(tmp_path, nid, "一方", REAL_CATS)
    assert done_ids(tmp_path, nid) == set()


def test_overview_world_done_order_does_not_matter_only_coverage(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "s2")  # 只做了第二站：下一步仍是第一个没做的
    assert next_step(tmp_path, nid, STEPS, CATS)["text"] == "补完世界观的下一步：故事核"


def test_overview_without_outline_goes_to_current_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "该立这一卷的卷纲了"
    assert out["stage"] == "handoff"
    assert out["primary"] == {"label": "立卷纲", "action": "goto", "target": f"#/n/{nid}/volume/{vol}"}

    last = shelf.create_volume(tmp_path, nid)  # 当前卷是最后一卷：第一卷有卷纲也要看最后一卷
    volumestore.write_outline(tmp_path, nid, vol, "卷一的卷纲")
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == f"#/n/{nid}/volume/{last}"


def test_overview_outline_with_only_a_title_counts_as_no_outline(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "# 卷纲\n")  # 和总览的"有内容"同一个判断：只有标题行不算
    assert next_step(tmp_path, nid, STEPS, CATS)["text"] == "该立这一卷的卷纲了"


def test_overview_without_cards_goes_to_new_card(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "新增一张故事卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "新增故事卡", "action": "goto", "target": f"#/n/{nid}/card/new?volume={vol}"}


def _ready_card(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 第一张卡\n正文", volume_id=vol)


def test_overview_card_with_a_planned_chapter_goes_to_write_the_first_chapter(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    chapterstore.add_planned_chapter(tmp_path, nid, fake_id("aaa"), task="入席")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "写第一章：第一张卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{fake_id('aaa')}"}


def test_overview_card_without_planned_chapter_goes_to_the_card_page_instead_of_writing(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == NO_PLANNED_CHAPTERS and out["stage"] == "handoff"
    assert out["primary"] == {"label": "去加一章", "action": "goto", "target": card_page(nid, fake_id("aaa"))}


def test_the_guide_sentence_is_the_agreed_wording():
    assert NO_PLANNED_CHAPTERS == (
        '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。'
    )


def test_overview_with_cards_continues_latest_modified_card(tmp_path, nid, vol, monkeypatch):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")
    for card_id, stamp in ((fake_id("aaa"), "01"), (fake_id("bbb"), "03"), (fake_id("ccc"), "02")):
        monkeypatch.setattr(shelf, "stamp", lambda stamp=stamp: f"2026-01-01T00:00:{stamp}.000000+00:00")
        shelf.add_card(tmp_path, nid, card_id, f"# 卡{card_id}\n正文", volume_id=vol)
    chapterstore.add_card_chapter(tmp_path, nid, fake_id("bbb"), "一", "正文")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == f"继续写故事卡：卡{fake_id('bbb')}"
    assert out["stage"] == "loop" and out["note"] == ""  # 写作循环：前端不显示建议位
    assert out["primary"] == {"label": "继续创作", "action": "goto", "target": card_page(nid, fake_id("bbb"))}


def test_overview_only_looks_at_the_current_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 旧卡\n正文", volume_id=vol)
    last = shelf.create_volume(tmp_path, nid)
    volumestore.write_outline(tmp_path, nid, last, "卷二纲")
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == f"#/n/{nid}/card/new?volume={last}"


# ---- 书里没有卷 ----


def _world_done(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])


def test_overview_without_volumes_or_cards_points_at_the_first_story_card(tmp_path, nid):
    _world_done(tmp_path, nid)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "新建第一张故事卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "新故事卡", "action": "goto", "target": f"#/n/{nid}/card/new"}
    assert volumestore.list_volumes(tmp_path, nid) == [] and shelf.story_order(tmp_path, nid) == []  # 渲染建议不建东西


def test_overview_with_a_card_outside_any_volume_writes_its_first_chapter_then_continues_it(tmp_path, nid):
    _world_done(tmp_path, nid)
    card = builders.card(tmp_path, nid, body="# 入山\n正文")
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"] == {
        "label": "去加一章",
        "action": "goto",
        "target": card_page(nid, card),
    }
    builders.planned_chapter(tmp_path, nid, card, task="入席")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{card}"}
    builders.chapter(tmp_path, nid, card)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert (out["text"], out["stage"], out["primary"]["target"]) == ("继续写故事卡：入山", "loop", card_page(nid, card))


def test_overview_follows_whatever_comes_last_in_the_story_a_volume_or_a_loose_card(tmp_path, nid):
    _world_done(tmp_path, nid)
    builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    assert (
        next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == f"#/n/{nid}/volume/{volume}"
    )  # 最后是卷：先立卷纲
    after = builders.card(tmp_path, nid, body="# 卷后的卡\n正文")
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == card_page(nid, after)


def test_overview_world_not_done_still_points_at_the_world_page_without_volumes(tmp_path, nid):
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == f"#/n/{nid}/node/world"


# ---- 各站记完 ----


def test_world_done_card_without_any_story_card_offers_the_first_one(tmp_path, nid):
    assert world_done_card(tmp_path, nid) == {
        "text": "世界观补完了，现在新建第一张故事卡吗？",
        "primary": {"label": "新故事卡", "action": "goto", "target": f"#/n/{nid}/card/new"},
        "secondary": {"label": "再看看", "action": "dismiss"},
    }


def test_world_done_card_goes_to_whatever_comes_last_in_the_story(tmp_path, nid):
    card = builders.card(tmp_path, nid)
    assert world_done_card(tmp_path, nid)["primary"] == {
        "label": "进入正文创作",
        "action": "goto",
        "target": card_page(nid, card),
    }
    volume = builders.volume(tmp_path, nid)
    assert world_done_card(tmp_path, nid)["text"] == "世界观补完了，进入正文创作吗？"
    assert world_done_card(tmp_path, nid)["primary"]["target"] == f"#/n/{nid}/volume/{volume}"


def add_idea(tmp_path, nid, name, volume, pending="new"):
    return builders.card(tmp_path, nid, volume, f"# {name}\n\n## 核心\n\n一个点子", source="ai", pending=pending)


def _outlined_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")


def test_overview_with_only_a_suggested_card_without_chapters_goes_to_that_card(tmp_path, nid, vol):
    _outlined_volume(tmp_path, nid, vol)
    idea = add_idea(tmp_path, nid, "初到小镇", vol)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["primary"] == {"label": "去加一章", "action": "goto", "target": card_page(nid, idea)}


def test_returned_dicts_are_not_shared_between_calls(tmp_path, nid):
    first = world_done_card(tmp_path, nid)
    first["secondary"]["label"] = "被改了"
    assert world_done_card(tmp_path, nid)["secondary"] == {"label": "再看看", "action": "dismiss"}
