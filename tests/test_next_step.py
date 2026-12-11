"""next_step：总览的规则和各站记完时的确认卡，用 storage 建真实目录。"""

import json
from pathlib import Path

import pytest
from conftest import fake_id

from novel_platform.next_step import NO_PLANNED_CHAPTERS, next_step, volume_to_enter, world_done_card, world_steps_done
from novel_platform.storage import docs, novels, plan, state

STEPS = [
    {"id": "s1", "title": "故事核", "docs": ["总纲"]},
    {"id": "s2", "title": "角色", "docs": ["主角卡"]},
]
CATS = {"总纲": "故事基础", "主角卡": "故事基础"}


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "书")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


def card_page(nid, card, vol):
    return f"#/n/{nid}/card/{vol}/{card}"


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
    assert real_next(tmp_path, nid)["stage"] == "handoff"  # 接着是卷纲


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

    last = plan.create_volume(tmp_path, nid)  # 当前卷是最后一卷：第一卷有卷纲也要看最后一卷
    plan.write_outline(tmp_path, nid, "卷一的卷纲", volume=vol)
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == f"#/n/{nid}/volume/{last}"


def test_overview_outline_with_only_a_title_counts_as_no_outline(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "# 卷纲\n", volume=vol)  # 和总览的"有内容"同一个判断：只有标题行不算
    assert next_step(tmp_path, nid, STEPS, CATS)["text"] == "该立这一卷的卷纲了"


def test_overview_without_cards_goes_to_new_card(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "新增一张故事卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "新增故事卡", "action": "goto", "target": card_page(nid, "new", vol)}


def _ready_card(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 第一张卡\n正文", volume=vol)


def test_overview_card_with_a_planned_chapter_goes_to_write_the_first_chapter(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    plan.add_planned_chapter(tmp_path, nid, fake_id("aaa"), volume=vol, task="入席")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "写第一章：第一张卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{fake_id('aaa')}"}


def test_overview_card_without_planned_chapter_goes_to_the_card_page_instead_of_writing(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == NO_PLANNED_CHAPTERS and out["stage"] == "handoff"
    assert out["primary"] == {"label": "去加一章", "action": "goto", "target": card_page(nid, fake_id("aaa"), vol)}


def test_the_guide_sentence_is_the_agreed_wording():
    assert NO_PLANNED_CHAPTERS == (
        '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。'
    )


def test_overview_with_cards_continues_latest_modified_card(tmp_path, nid, vol, monkeypatch):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    for card_id, stamp in ((fake_id("aaa"), "01"), (fake_id("bbb"), "03"), (fake_id("ccc"), "02")):
        monkeypatch.setattr(plan, "_stamp", lambda stamp=stamp: f"2026-01-01T00:00:{stamp}.000000+00:00")
        plan.add_card(tmp_path, nid, card_id, "", f"# 卡{card_id}\n正文", volume=vol)
    plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "一", "正文", volume=vol)
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == f"继续写故事卡：卡{fake_id('bbb')}"
    assert out["stage"] == "loop" and out["note"] == ""  # 写作循环：前端不显示建议位
    assert out["primary"] == {"label": "继续创作", "action": "goto", "target": card_page(nid, fake_id("bbb"), vol)}


def test_overview_only_looks_at_the_current_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 旧卡\n正文", volume=vol)
    last = plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "卷二纲", volume=last)
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["target"] == card_page(nid, "new", last)


# ---- 各站记完 ----


def test_world_done_card_with_volumes_enters_through_the_entry_page(tmp_path, nid):
    plan.create_volume(tmp_path, nid)
    assert world_done_card(tmp_path, nid) == {
        "text": "世界观补完了，进入正文创作吗？",
        "primary": {"label": "进入正文创作", "action": "goto", "target": f"#/n/{nid}/enter-volume"},
        "secondary": {"label": "再看看", "action": "dismiss"},
    }


def test_world_done_card_without_volumes_offers_to_create_and_enter(tmp_path):
    empty = novels.create(tmp_path, "空书")  # 不用 nid：它自带一卷
    assert world_done_card(tmp_path, empty) == {
        "text": "世界观补完了，现在新建第一卷并进入吗？",
        "primary": {"label": "新建第一卷并进入", "action": "goto", "target": f"#/n/{empty}/enter-volume"},
        "secondary": {"label": "再看看", "action": "dismiss"},
    }


def test_overview_without_volumes_and_world_done_uses_the_same_entry_target(tmp_path):
    empty = novels.create(tmp_path, "空书")
    for step in STEPS:
        state.mark_world_done(tmp_path, empty, step["id"])
    primary = next_step(tmp_path, empty, STEPS, CATS)["primary"]
    assert primary == {
        "label": "新建并进入",
        "action": "goto",
        "target": world_done_card(tmp_path, empty)["primary"]["target"],
    }
    assert plan.list_volumes(tmp_path, empty) == []  # 渲染建议不建卷


def test_overview_world_not_done_still_points_at_the_world_page_without_volumes(tmp_path):
    empty = novels.create(tmp_path, "空书")
    assert next_step(tmp_path, empty, STEPS, CATS)["primary"]["target"] == f"#/n/{empty}/node/world"


def test_volume_to_enter(tmp_path):
    empty = novels.create(tmp_path, "空书")
    assert volume_to_enter(tmp_path, empty) is None
    first = plan.create_volume(tmp_path, empty)
    second = plan.create_volume(tmp_path, empty)
    assert volume_to_enter(tmp_path, empty) == second  # 有卷、没有上次位置：最新的一卷
    state.set_last_position(tmp_path, empty, f"#/n/{empty}/card/{first}/abc123?chapter=2", "故事卡")
    assert volume_to_enter(tmp_path, empty) == first  # 故事卡页的路由里取卷
    state.set_last_position(tmp_path, empty, f"#/n/{empty}/volume/{second}", "卷页")
    assert volume_to_enter(tmp_path, empty) == second
    for route in (f"#/n/{empty}", f"#/n/{empty}/node/world", f"#/n/{empty}/volume/{'0' * 12}"):
        state.set_last_position(tmp_path, empty, route, "别处")
        assert volume_to_enter(tmp_path, empty) == second, route  # 不在某一卷、或那一卷已不存在：退回最新的一卷


def add_idea(tmp_path, nid, vol, name, position="", pending="new"):
    return plan.add_card(
        tmp_path, nid, plan.new_card_id(tmp_path, nid), position, f"# {name}\n\n## 核心\n\n一个点子", source="ai",
        pending=pending, volume=vol,
    )["id"]  # fmt: skip


def _outlined_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)


def test_overview_with_only_idea_cards_asks_which_to_write_first(tmp_path, nid, vol):
    _outlined_volume(tmp_path, nid, vol)
    add_idea(tmp_path, nid, vol, "反杀村长", "卷末尾")
    first = add_idea(tmp_path, nid, vol, "初到小镇", "开头")
    out = next_step(tmp_path, nid, STEPS, CATS)
    assert out["text"] == "先写哪一张？从「初到小镇」开始？"
    assert out["primary"] == {"label": "写「初到小镇」", "action": "adopt_card", "target": card_page(nid, first, vol)}
    assert out["secondary"] == {"label": "先看看", "action": "dismiss"}
    assert out["stage"] == "handoff"


def test_overview_idea_card_does_not_hide_an_approved_card(tmp_path, nid, vol):
    _outlined_volume(tmp_path, nid, vol)
    add_idea(tmp_path, nid, vol, "点子", "开头")
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 已认可的卡\n正文", volume=vol)
    plan.add_planned_chapter(tmp_path, nid, fake_id("aaa"), volume=vol, task="入席")
    assert next_step(tmp_path, nid, STEPS, CATS)["primary"]["action"] != "adopt_card"


def test_returned_dicts_are_not_shared_between_calls(tmp_path, nid):
    first = world_done_card(tmp_path, nid)
    first["secondary"]["label"] = "被改了"
    assert world_done_card(tmp_path, nid)["secondary"] == {"label": "再看看", "action": "dismiss"}
