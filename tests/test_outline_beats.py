"""planning/outline_beats.py：卷纲落笔后把"关键场景"一节放成待确认的节拍；已有节拍、没有这一节时不放。"""

import pytest

from novel_platform.planning.outline_beats import MAX_SCENES, place_idea_beats
from novel_platform.storage import beats, changes, novels, plan

OUTLINE = """## 这一卷讲什么

主角入山拜师。

## 关键场景（✦ AI 建议）

AI 为这一卷放了几个场景。

- **主角在山门前**：想拜入山门；守门弟子刁难；被留下
2. 主角在后山：想练成第一式；师兄抢灵草；夺了回来
* 《主角在大殿》：想揭穿掌门
- 没有冒号的一行也算一个场景
不是列表的一行不要

## 卷末钩子

- 这一节的列表不属于关键场景
"""


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


def test_each_list_line_of_the_key_scenes_section_becomes_a_pending_beat_in_order(tmp_path, nid, vol):
    made = place_idea_beats(tmp_path, nid, vol, OUTLINE)
    got = beats.list_beats(tmp_path, nid, vol)
    assert made == [b["id"] for b in got]
    assert [(b["position"], b["goal"], b["state"]) for b in got] == [
        (1, "主角在山门前：想拜入山门；守门弟子刁难；被留下", "pending"),
        (2, "主角在后山：想练成第一式；师兄抢灵草；夺了回来", "pending"),
        (3, "《主角在大殿》：想揭穿掌门", "pending"),
        (4, "没有冒号的一行也算一个场景", "pending"),
    ]
    assert all(b["who"] == b["conflict"] == b["outcome"] == "" and b["line"] is None for b in got)  # 其余字段空
    assert plan.read_cards(tmp_path, nid, volume=vol) == []  # 不再放点子卡


def test_at_most_max_scenes_are_placed_and_long_lines_are_cut_to_the_text_limit(tmp_path, nid, vol):
    many = "## 关键场景\n\n" + "\n".join(f"- 场景{n}" for n in range(MAX_SCENES + 3)) + "\n"
    assert len(place_idea_beats(tmp_path, nid, vol, many)) == MAX_SCENES
    other = plan.create_volume(tmp_path, nid)
    place_idea_beats(tmp_path, nid, other, "## 关键场景\n\n- " + "长" * 500 + "\n")
    assert len(beats.list_beats(tmp_path, nid, other)[0]["goal"]) == beats.TEXT_MAX


def test_nothing_is_placed_when_the_volume_already_has_beats(tmp_path, nid, vol):
    beats.add_beat(tmp_path, nid, vol, {"goal": "我自己排的"})
    assert place_idea_beats(tmp_path, nid, vol, OUTLINE) == []
    assert [b["goal"] for b in beats.list_beats(tmp_path, nid, vol)] == ["我自己排的"]


@pytest.mark.parametrize(
    "outline",
    [
        "",
        "## 这一卷讲什么\n\n只有这一节。",
        "## 关键场景\n\n只有一段话，没有列表。",
        "## 关键故事卡\n\n- 旧书里的点子：不再认",
    ],
)
def test_returns_an_empty_list_without_a_usable_key_scenes_section(tmp_path, nid, vol, outline):
    assert place_idea_beats(tmp_path, nid, vol, outline) == []
    assert beats.list_beats(tmp_path, nid, vol) == []


def test_placing_beats_writes_one_log_line_for_the_outline(tmp_path, nid, vol):
    place_idea_beats(tmp_path, nid, vol, OUTLINE)
    [entry] = changes.read_changes(tmp_path, nid)
    assert (entry["who"], entry["ref"], entry["summary"]) == ("ai", f"outline:{vol}", "AI 放了 4 个建议节拍")
