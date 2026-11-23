"""next_step：总览的四条规则和四种事件，用 storage 建真实目录。"""

import pytest

from conftest import fake_id
from novel_platform.storage import novels, plan, state
from novel_platform.errors import InvalidInput
from novel_platform.flow.next_step import NO_PLANNED_CHAPTERS, next_step

STEPS = [{"id": "s1", "title": "故事核"}, {"id": "s2", "title": "角色"}]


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
    out = next_step(tmp_path, nid, STEPS)
    assert out == {
        "text": "补完世界观的下一步：故事核",
        "note": "还差 2 站，世界观就写完了",
        "stage": "handoff",
        "primary": {"label": "补完这一站", "action": "goto", "target": f"#/n/{nid}/node/world"},
    }
    state.mark_world_done(tmp_path, nid, "s1")
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "补完世界观的下一步：角色" and out["note"] == "还差 1 站，世界观就写完了"
    state.mark_world_done(tmp_path, nid, "s2")
    assert "世界观" not in next_step(tmp_path, nid, STEPS)["text"]


def test_overview_world_done_order_does_not_matter_only_coverage(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "s2")  # 只做了第二站：下一步仍是第一个没做的
    assert next_step(tmp_path, nid, STEPS)["text"] == "补完世界观的下一步：故事核"


def test_overview_without_outline_goes_to_current_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "该立这一卷的卷纲了"
    assert out["stage"] == "handoff"
    assert out["primary"] == {"label": "立卷纲", "action": "goto", "target": f"#/n/{nid}/volume/{vol}"}

    last = plan.create_volume(tmp_path, nid)  # 当前卷是最后一卷：第一卷有卷纲也要看最后一卷
    plan.write_outline(tmp_path, nid, "卷一的卷纲", volume=vol)
    assert next_step(tmp_path, nid, STEPS)["primary"]["target"] == f"#/n/{nid}/volume/{last}"


def test_overview_outline_with_only_a_title_counts_as_no_outline(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "# 卷纲\n", volume=vol)  # 和总览的"有内容"同一个判断：只有标题行不算
    assert next_step(tmp_path, nid, STEPS)["text"] == "该立这一卷的卷纲了"


def test_overview_without_cards_goes_to_new_card(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    out = next_step(tmp_path, nid, STEPS)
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
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "写第一章：第一张卡" and out["stage"] == "handoff"
    assert out["primary"] == {"label": "写第一章", "action": "write_chapter", "target": f"card:{fake_id('aaa')}"}


def test_overview_card_without_planned_chapter_goes_to_the_card_page_instead_of_writing(tmp_path, nid, vol):
    _ready_card(tmp_path, nid, vol)
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == NO_PLANNED_CHAPTERS and out["stage"] == "handoff"
    assert out["primary"] == {"label": "去加一章", "action": "goto", "target": card_page(nid, fake_id("aaa"), vol)}


def test_the_guide_sentence_is_the_agreed_wording():
    assert NO_PLANNED_CHAPTERS == (
        '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章任务"和"章末情形"，再写这一章。'
    )


def test_overview_with_cards_continues_latest_modified_card(tmp_path, nid, vol, monkeypatch):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    for card_id, stamp in ((fake_id("aaa"), "01"), (fake_id("bbb"), "03"), (fake_id("ccc"), "02")):
        monkeypatch.setattr(plan, "_stamp", lambda stamp=stamp: f"2026-01-01T00:00:{stamp}.000000+00:00")
        plan.add_card(tmp_path, nid, card_id, "", f"# 卡{card_id}\n正文", volume=vol)
    plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "一", "正文", volume=vol)
    out = next_step(tmp_path, nid, STEPS)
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
    assert next_step(tmp_path, nid, STEPS)["primary"]["target"] == card_page(nid, "new", last)


# ---- 事件 ----


def test_event_world_done(tmp_path, nid):
    last = plan.create_volume(tmp_path, nid)
    assert next_step(tmp_path, nid, STEPS, event="world_done") == {
        "text": "世界观补完了，进入正文创作吗？",
        "primary": {"label": "进入正文创作", "action": "goto", "target": f"#/n/{nid}/volume/{last}"},  # 最后一卷
        "secondary": {"label": "再看看", "action": "dismiss"},
    }


def add_idea(tmp_path, nid, vol, name, position="", pending="new"):
    return plan.add_card(
        tmp_path, nid, plan.new_card_id(tmp_path, nid), position, f"# {name}\n\n## 核心\n\n一个点子", source="ai",
        pending=pending, volume=vol,
    )["id"]  # fmt: skip


def _outlined_volume(tmp_path, nid, vol):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)


def test_overview_with_only_idea_cards_asks_which_to_write_first_like_outline_done(tmp_path, nid, vol):
    _outlined_volume(tmp_path, nid, vol)
    add_idea(tmp_path, nid, vol, "反杀村长", "卷末尾")
    first = add_idea(tmp_path, nid, vol, "初到小镇", "开头")
    out = next_step(tmp_path, nid, STEPS)
    done = next_step(tmp_path, nid, STEPS, event="outline_done")
    assert out["text"] == "先写哪一张？从「初到小镇」开始？"
    assert out["primary"] == {"label": "写「初到小镇」", "action": "adopt_card", "target": card_page(nid, first, vol)}
    assert (out["text"], out["primary"], out["secondary"]) == (done["text"], done["primary"], done["secondary"])
    assert out["stage"] == "handoff"


def test_overview_idea_card_does_not_hide_an_approved_card(tmp_path, nid, vol):
    _outlined_volume(tmp_path, nid, vol)
    add_idea(tmp_path, nid, vol, "点子", "开头")
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 已认可的卡\n正文", volume=vol)
    plan.add_planned_chapter(tmp_path, nid, fake_id("aaa"), volume=vol, task="入席")
    assert next_step(tmp_path, nid, STEPS)["primary"]["action"] != "adopt_card"


def test_event_outline_done_without_idea_cards_offers_a_new_card(tmp_path, nid, vol):
    assert next_step(tmp_path, nid, STEPS, event="outline_done") == {
        "text": "卷纲有了，新增一张故事卡？",
        "primary": {"label": "新增故事卡", "action": "goto", "target": card_page(nid, "new", vol)},
        "secondary": {"label": "先看看", "action": "dismiss"},
    }


def test_event_outline_done_asks_which_idea_to_write_first(tmp_path, nid, vol):
    add_idea(tmp_path, nid, vol, "反杀村长", "卷末尾")
    first = add_idea(tmp_path, nid, vol, "初到小镇", "开头")
    add_idea(tmp_path, nid, vol, "被拒绝的", "开头", pending="rejected")
    assert next_step(tmp_path, nid, STEPS, event="outline_done") == {
        "text": "先写哪一张？从「初到小镇」开始？",
        "primary": {"label": "写「初到小镇」", "action": "adopt_card", "target": card_page(nid, first, vol)},
        "secondary": {"label": "先看看", "action": "dismiss"},
    }


def test_event_outline_done_targets_the_volume_it_happened_in(tmp_path, nid, vol):
    plan.create_volume(tmp_path, nid)  # 最后一卷是新建的，但卷纲是在第一卷写完的
    got = next_step(tmp_path, nid, STEPS, event="outline_done", volume=vol)
    assert got["primary"]["target"] == card_page(nid, "new", vol)


@pytest.mark.parametrize("event", ["card_done", "chapter_written"])
def test_card_and_chapter_events_no_longer_make_a_confirm_card(tmp_path, nid, event):
    # 聊天里已有建议卡和"交给 AI"，这两种确认卡是冗余的
    with pytest.raises(InvalidInput):
        next_step(tmp_path, nid, STEPS, event=event)


def test_unknown_event_raises(tmp_path, nid):
    with pytest.raises(InvalidInput):
        next_step(tmp_path, nid, STEPS, event="nope")


def test_returned_dicts_are_not_shared_between_calls(tmp_path, nid):
    first = next_step(tmp_path, nid, STEPS, event="outline_done")
    first["secondary"]["label"] = "被改了"
    second = next_step(tmp_path, nid, STEPS, event="outline_done")
    assert second["secondary"] == {"label": "先看看", "action": "dismiss"}
    assert first["secondary"] is not second["secondary"]
