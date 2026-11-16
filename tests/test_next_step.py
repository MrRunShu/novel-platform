"""next_step：总览的四条规则和四种事件，用 storage 建真实目录。"""

import os

import pytest

from novel_platform.storage import novels, plan, state
from novel_platform.errors import InvalidInput
from novel_platform.next_step import next_step

STEPS = [{"id": "s1", "title": "故事核"}, {"id": "s2", "title": "角色"}]


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


def card_page(nid, card, vol="01"):
    return f"#/n/{nid}/card/{vol}/{card}"


# ---- 总览 ----


def test_overview_world_not_covered_points_at_first_missing_step(tmp_path, nid):
    out = next_step(tmp_path, nid, STEPS)
    assert out == {
        "text": "补完世界观的下一步：故事核",
        "primary": {"label": "继续创作", "action": "goto", "target": f"#/n/{nid}/node/world"},
    }
    state.mark_world_done(tmp_path, nid, "s1")
    assert next_step(tmp_path, nid, STEPS)["text"] == "补完世界观的下一步：角色"
    state.mark_world_done(tmp_path, nid, "s2")
    assert "世界观" not in next_step(tmp_path, nid, STEPS)["text"]


def test_overview_world_done_order_does_not_matter_only_coverage(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "s2")  # 只做了第二站：下一步仍是第一个没做的
    assert next_step(tmp_path, nid, STEPS)["text"] == "补完世界观的下一步：故事核"


def test_overview_without_outline_goes_to_current_volume(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "该立这一卷的卷纲了"
    assert out["primary"] == {"label": "继续创作", "action": "goto", "target": f"#/n/{nid}/volume/01"}

    plan.create_volume(tmp_path, nid)  # 当前卷是最后一卷：卷 01 有卷纲也要看卷 02
    plan.write_outline(tmp_path, nid, "卷一的卷纲")
    assert next_step(tmp_path, nid, STEPS)["primary"]["target"] == f"#/n/{nid}/volume/02"


def test_overview_outline_with_only_a_title_counts_as_no_outline(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "# 卷纲\n")  # 和总览的"有内容"同一个判断：只有标题行不算
    assert next_step(tmp_path, nid, STEPS)["text"] == "该立这一卷的卷纲了"


def test_overview_without_cards_goes_to_new_card(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲")
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "新增一张故事卡"
    assert out["primary"]["target"] == card_page(nid, "new")


def test_overview_with_cards_continues_latest_modified_card(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲")
    for card_id, mtime in (("aaa", 100), ("bbb", 300), ("ccc", 200)):
        plan.add_card(tmp_path, nid, card_id, "", f"# 卡{card_id}\n正文")
        os.utime(tmp_path / nid / "规划" / "卷01" / "故事卡" / f"{card_id}.md", (mtime, mtime))
    out = next_step(tmp_path, nid, STEPS)
    assert out["text"] == "继续写故事卡：卡bbb"
    assert out["primary"] == {"label": "继续创作", "action": "goto", "target": card_page(nid, "bbb")}


def test_overview_only_looks_at_the_current_volume(tmp_path, nid):
    for step in STEPS:
        state.mark_world_done(tmp_path, nid, step["id"])
    plan.write_outline(tmp_path, nid, "卷纲")
    plan.add_card(tmp_path, nid, "aaa", "", "# 旧卡\n正文")
    plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "卷二纲", volume="02")
    assert next_step(tmp_path, nid, STEPS)["primary"]["target"] == card_page(nid, "new", "02")


# ---- 事件 ----


def test_event_world_done(tmp_path, nid):
    plan.create_volume(tmp_path, nid)
    assert next_step(tmp_path, nid, STEPS, event="world_done") == {
        "text": "世界观补完了，进入正文创作吗？",
        "primary": {"label": "进入正文创作", "action": "goto", "target": f"#/n/{nid}/volume/02"},  # 最后一卷
        "secondary": {"label": "再看看", "action": "dismiss"},
    }


def test_event_outline_done(tmp_path, nid):
    assert next_step(tmp_path, nid, STEPS, event="outline_done") == {
        "text": "卷纲有了，先写一张故事卡试一试？",
        "primary": {"label": "写故事卡", "action": "goto", "target": card_page(nid, "new")},
        "secondary": {"label": "先看看", "action": "dismiss"},
    }


def test_event_outline_done_targets_the_volume_it_happened_in(tmp_path, nid):
    plan.create_volume(tmp_path, nid)  # 最后一卷是 02，但卷纲是在 01 写完的
    got = next_step(tmp_path, nid, STEPS, event="outline_done", volume="01")
    assert got["primary"]["target"] == card_page(nid, "new", vol="01")


def test_event_card_done_targets_the_card_ref(tmp_path, nid):
    assert next_step(tmp_path, nid, STEPS, event="card_done", card_ref="card:01:abc") == {
        "text": "这张故事卡有了，要写第一章吗？",
        "primary": {"label": "写第一章", "action": "write_chapter", "target": "card:01:abc"},
        "secondary": {"label": "先看看", "action": "dismiss"},
    }


def test_event_chapter_written(tmp_path, nid):
    assert next_step(tmp_path, nid, STEPS, event="chapter_written", card_ref="card:01:abc") == {
        "text": "要写下一章吗？",
        "primary": {"label": "写下一章", "action": "write_chapter", "target": "card:01:abc"},
        "secondary": {"label": "先看看", "action": "dismiss"},
    }
    assert "target" not in next_step(tmp_path, nid, STEPS, event="chapter_written")["primary"]


def test_unknown_event_raises(tmp_path, nid):
    with pytest.raises(InvalidInput):
        next_step(tmp_path, nid, STEPS, event="nope")


def test_returned_dicts_are_not_shared_between_calls(tmp_path, nid):
    first = next_step(tmp_path, nid, STEPS, event="outline_done")
    first["secondary"]["label"] = "被改了"
    second = next_step(tmp_path, nid, STEPS, event="outline_done")
    assert second["secondary"] == {"label": "先看看", "action": "dismiss"}
    assert first["secondary"] is not second["secondary"]
