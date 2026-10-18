"""存储、故事状态、解析与验收规则。"""

import sqlite3

import pytest

from novel_platform import context, storage
from novel_platform.errors import AgentOutputError, InvalidInput, NotFound
from novel_platform.parsing import extract_json, parse_chapter, parse_verdicts

FACTS = [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}]


# ---- 存储 ----


@pytest.mark.parametrize("bad", ["../x", "a/b", "A" * 32, "x" * 31, "0" * 32 + "\n", "", "C:\\x"])
def test_invalid_id_rejected(tmp_path, bad):
    with pytest.raises(InvalidInput):
        storage.novel(tmp_path, bad).__enter__()


def test_missing_novel_is_not_found_and_creates_nothing(tmp_path):
    with pytest.raises(NotFound):
        storage.novel(tmp_path, "0" * 32).__enter__()
    with pytest.raises(NotFound):
        storage.checkpoints(tmp_path, "0" * 32).__enter__()
    assert list(tmp_path.iterdir()) == []


def test_list_all(tmp_path):
    a = storage.create(tmp_path, "甲")
    (tmp_path / "junk").mkdir()
    assert [n["novel_id"] for n in storage.list_all(tmp_path)] == [a]


# ---- 故事状态 ----


def test_new_novel_has_empty_setting_and_characters(db):
    snap = storage.snapshot(db)
    assert (snap["title"], snap["setting"], snap["characters"], snap["facts"]) == ("测试小说", "", "", [])


def test_setting_and_characters_roundtrip_and_overwrite(db):
    storage.set_section(db, "setting", "世界观\n等级体系")
    storage.set_section(db, "characters", "林风：主角")
    storage.set_section(db, "setting", "新设定")
    snap = storage.snapshot(db)
    assert (snap["setting"], snap["characters"], snap["title"]) == ("新设定", "林风：主角", "测试小说")


@pytest.mark.parametrize("name", ["title", "created_at", "seed", "world", ""])
def test_unknown_section_rejected(db, name):
    with pytest.raises(InvalidInput):
        storage.set_section(db, name, "x")
    assert storage.snapshot(db)["title"] == "测试小说"


def test_chapter_and_facts_are_saved_together_with_consecutive_numbers(db):
    c1 = storage.add_chapter_with_facts(db, "一", "正文", [("事实1", True), ("事实2", False)])
    c2 = storage.add_chapter_with_facts(db, "二", "正文", [])
    assert (c1["no"], c2["no"]) == (1, 2) and storage.next_chapter_no(db) == 3
    assert [f["confirmed"] for f in storage.snapshot(db)["facts"]] == [True, False]


def test_writer_input_has_setting_characters_confirmed_facts_and_tail(db):
    storage.set_section(db, "setting", "青云山修仙界，想写拜师")
    storage.set_section(db, "characters", "林风：少年主角")
    storage.add_fact(db, 1, "已确认", confirmed=True)
    storage.add_fact(db, 1, "候选", confirmed=False)
    text = context.writer_input(storage.snapshot(db), 2, "写短点", "上章结尾")
    assert "## 设定\n青云山修仙界，想写拜师" in text and "## 主要人物\n林风：少年主角" in text
    assert "已确认" in text and "候选" not in text
    assert "上章结尾" in text and "请写第 2 章" in text and "写短点" in text


def test_chapter_and_facts_roll_back_together(db):
    with pytest.raises(sqlite3.IntegrityError):  # 第二条事实违反 NOT NULL：章节也不能留下
        storage.add_chapter_with_facts(db, "一", "正文", [("事实", True), (None, False)])
    assert storage.list_chapters(db) == [] and storage.snapshot(db)["facts"] == []


def test_writer_input_appends_previous_draft_and_feedback_only_when_given():
    snap = {"title": "书", "setting": "", "characters": "", "facts": []}
    plain = context.writer_input(snap, 1, "写短点")
    assert "上一版草稿" not in plain and "修改意见" not in plain
    text = context.writer_input(snap, 1, "写短点", "", {"title": "旧题", "body": "旧正文"}, " 少点对话 ")
    assert text.startswith(plain)  # 只在末尾追加
    assert text.endswith("\n".join(["## 上一版草稿", "标题：旧题", "", "旧正文", "", "## 作者的修改意见", "少点对话"]))


def test_writer_input_marks_empty_sections():
    snap = {"title": "书", "setting": "  ", "characters": "", "facts": []}
    text = context.writer_input(snap, 1)
    assert "## 设定\n（未填写）" in text and "## 主要人物\n（未填写）" in text and "（暂无）" in text
    assert "上一章结尾" not in text


# ---- 解析与验收规则 ----


def test_extract_json_ignores_trailing_text():
    assert extract_json('前言 {"a": 1} 后面还有 {无关}') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json("没有 json")


def test_parse_chapter_requires_title_and_body_and_filters_facts():
    d = parse_chapter("【标题】T\n【正文】\n正文\n【新增事实】\n- 事实一\n2. 事实二\n以上为本章事实。")
    assert d == {"title": "T", "body": "正文", "new_facts": ["事实一", "事实二"]}
    with pytest.raises(AgentOutputError):
        parse_chapter("【标题】T")


def test_parse_chapter_skips_bare_bullets_and_markdown_rules():
    # 只有符号没有内容的行（"- "、"---"、"**加粗**"）不是事实，不能存成空事实或 "--"
    d = parse_chapter("【标题】T\n【正文】\n正文\n【新增事实】\n- \n---\n**加粗**\n- 事实\n-紧贴\n•圆点\n*星号\n1.编号")
    assert d["new_facts"] == ["事实", "紧贴", "圆点", "星号", "编号"]


def test_verdicts_ok_and_conflict_with_quote():
    reply = '```json\n{"results":[{"id":1,"verdict":"ok"},{"id":2,"verdict":"conflict","quote":"原文"}]}\n```'
    v = parse_verdicts(reply, FACTS)
    assert [x["verdict"] for x in v] == ["ok", "conflict"] and v[1]["quote"] == "原文"


@pytest.mark.parametrize(
    "reply",
    [
        '{"results":[{"id":1,"verdict":"ok"}]}',  # 漏判
        '{"results":[{"id":1,"verdict":"maybe"},{"id":2,"verdict":"ok"}]}',  # 未知结论
        '{"results":[{"id":1,"verdict":"conflict","quote":"x"},{"id":1,"verdict":"ok"},{"id":2,"verdict":"ok"}]}',  # 重复
        '{"results":[{"id":1,"verdict":"conflict","quote":" "},{"id":2,"verdict":"ok"}]}',  # conflict 无原文
        '{"results":[{"id":1,"verdict":"conflict","quote":null},{"id":2,"verdict":"ok"}]}',  # null 不是原文
        '{"results":[{"id":true,"verdict":"ok"},{"id":2,"verdict":"ok"}]}',  # bool 当 id
        '{"results":"x"}',
    ],
)
def test_verdict_violations_are_errors_not_passes(reply):
    with pytest.raises(AgentOutputError):
        parse_verdicts(reply, FACTS)
