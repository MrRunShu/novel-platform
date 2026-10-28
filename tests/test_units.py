"""写章输入、解析与验收规则（存储见 test_storage.py，指导文件和问题卡见 test_parsing.py）。"""

import pytest

from novel_platform import context
from novel_platform.errors import AgentOutputError
from novel_platform.parsing import extract_json, parse_chapter


# ---- 写章输入 ----


def test_writer_input_has_title_docs_in_order_and_tail():
    text = context.writer_input("测试小说", {"总纲": "青云山修仙界，想写拜师", "主角卡": "林风：少年主角"}, 2, "写短点", "上章结尾")
    assert "# 作品：测试小说" in text
    assert "## 总纲\n青云山修仙界，想写拜师" in text and "## 主角卡\n林风：少年主角" in text
    assert text.index("## 总纲") < text.index("## 主角卡")
    assert "上章结尾" in text and "请写第 2 章" in text and "写短点" in text


def test_writer_input_appends_previous_draft_and_feedback_only_when_given():
    plain = context.writer_input("书", {}, 1, "写短点")
    assert "上一版草稿" not in plain and "修改意见" not in plain
    text = context.writer_input("书", {}, 1, "写短点", "", {"title": "旧题", "body": "旧正文"}, " 少点对话 ")
    assert text.startswith(plain)  # 只在末尾追加
    assert text.endswith("\n".join(["## 上一版草稿", "标题：旧题", "", "旧正文", "", "## 作者的修改意见", "少点对话"]))


def test_writer_input_marks_empty_sections():
    text = context.writer_input("书", {"总纲": "  ", "主角卡": ""}, 1)
    assert "## 总纲\n（未填写）" in text and "## 主角卡\n（未填写）" in text
    assert "上一章结尾" not in text


# ---- 解析与验收规则 ----


def test_extract_json_ignores_trailing_text():
    assert extract_json('前言 {"a": 1} 后面还有 {无关}') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json("没有 json")


def test_parse_chapter_returns_title_and_body_to_the_end():
    d = parse_chapter("【标题】T\n【正文】\n第一段\n\n第二段\n")
    assert d == {"title": "T", "body": "第一段\n\n第二段"}
    with pytest.raises(AgentOutputError):
        parse_chapter("【标题】T")
    with pytest.raises(AgentOutputError):
        parse_chapter("【正文】\n只有正文")
