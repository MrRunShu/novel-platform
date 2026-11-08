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


# ---- 章节规划输入 ----

PLAN_TASK = {
    "title": "第一卷故事卡",
    "spec": "写出这一卷的故事卡，每张一句话",
    "required": ["q_goal"],
    "questions": [
        {"id": "q_opt", "header": "可选", "question": "可选问题文本", "options": [], "multi": False},
        {"id": "q_goal", "header": "目标", "question": "必需问题文本", "options": [], "multi": False},
    ],
}
PLAN_DOCS = {"总纲": "青云山修仙界", "主角卡": "林风：少年主角"}


def _plan(**kw):
    args = dict(task=PLAN_TASK, docs=PLAN_DOCS, answers=[], idea="", title="测试小说")
    args.update(kw)
    return context.plan_input(**args)


def test_plan_input_outline_target_omits_outline_and_cards_sections():
    text = _plan()
    assert "## 卷纲" not in text and "## 这一卷已有的故事卡" not in text
    assert "要写的东西：第一卷故事卡" in text and "写出这一卷的故事卡，每张一句话" in text
    assert "- q_goal：必需问题文本" in text
    assert "q_opt" not in text and "可选问题文本" not in text
    assert "### 总纲\n青云山修仙界" in text and "### 主角卡\n林风：少年主角" in text
    assert text.index("### 总纲") < text.index("### 主角卡")
    assert "## 作品：测试小说" in text


def test_plan_input_card_target_with_outline_and_cards():
    cards = [
        {"id": "c1", "position": "开头", "title": "第一张标题", "body": "第一张正文"},
        {"id": "c2", "position": "", "title": "第二张标题", "body": "第二张正文"},
    ]
    text = _plan(outline="卷纲正文", cards=cards)
    assert "## 卷纲\n卷纲正文" in text
    assert "- c1（开头）第一张标题" in text
    assert "- c2（不指定）第二张标题" in text
    assert "第一张正文" not in text and "第二张正文" not in text  # 已有故事卡只放编号、位置和标题
    assert text.index("c1") < text.index("c2")
    assert "（还没有）" in _plan(outline="x", cards=[]).split("## 这一卷已有的故事卡")[1]


def test_plan_input_empty_outline_marked_unfilled():
    text = _plan(outline="", cards=[])
    assert "## 卷纲\n（未填写）" in text
    assert "## 这一卷已有的故事卡\n（还没有）" in text


def test_plan_input_no_required_marks_none():
    task = dict(PLAN_TASK, required=[])
    text = _plan(task=task)
    assert "（没有）" in text
    assert "- q_goal：" not in text and "- q_opt：" not in text


def test_plan_input_answers_section():
    empty = _plan()
    assert "## 本轮问答\n（还没有）" in empty
    text = _plan(answers=[{"id": "q_goal", "question": "目标是什么", "answer": "拜师", "round": 1}])
    assert "问：目标是什么" in text and "答：拜师" in text
    assert "## 本轮问答\n（还没有）" not in text


def test_plan_input_idea_only_when_non_blank():
    assert "## 作者的一句话想法" not in _plan(idea="")
    assert "## 作者的一句话想法" not in _plan(idea="  \n ")
    assert "## 作者的一句话想法\n想写拜师\n" in _plan(idea="  想写拜师  ") + "\n"


def test_plan_input_previous_and_feedback_sections():
    both = _plan(previous="  旧稿  ", feedback="  改短  ")
    assert "## 你上一版的稿子\n旧稿\n" in both and both.endswith("## 作者的修改意见\n改短")
    assert both.index("## 你上一版的稿子") < both.index("## 作者的修改意见")
    only_prev = _plan(previous="旧稿")
    assert "你上一版的稿子" in only_prev and "作者的修改意见" not in only_prev
    only_fb = _plan(feedback="改短")
    assert "作者的修改意见" in only_fb and "你上一版的稿子" not in only_fb
    neither = _plan()
    assert "你上一版的稿子" not in neither and "作者的修改意见" not in neither


def test_plan_input_sections_in_order():
    text = _plan(
        answers=[{"id": "q_goal", "question": "问", "answer": "答", "round": 1}],
        idea="想法", outline="总纲", cards=[], previous="旧", feedback="改",
    )
    heads = ["## 本次要生成", "## 设定", "## 本轮问答", "## 作者的一句话想法", "## 作品：测试小说",
             "## 卷纲", "## 这一卷已有的故事卡", "## 你上一版的稿子", "## 作者的修改意见"]
    positions = [text.index(h) for h in heads]
    assert positions == sorted(positions)
