"""解析与验收规则、规划输入（存储见 test_storage.py，指导文件和问题卡见 test_parsing.py）。"""

import pytest

from conftest import FakeChat
from novel_platform import context, llm
from novel_platform.errors import AgentOutputError
from novel_platform.parsing import extract_json, parse_chapter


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
        idea="想法",
        outline="总纲",
        cards=[],
        previous="旧",
        feedback="改",
    )
    heads = [
        "## 本次要生成",
        "## 设定",
        "## 本轮问答",
        "## 作者的一句话想法",
        "## 作品：测试小说",
        "## 卷纲",
        "## 这一卷已有的故事卡",
        "## 你上一版的稿子",
        "## 作者的修改意见",
    ]
    positions = [text.index(h) for h in heads]
    assert positions == sorted(positions)


# ---- 写章输入 ----

CHAPTER_TASK = {
    "title": "章",
    "spec": "写这张卡的下一章",
    "required": ["q_goal"],
    "questions": [
        {"id": "q_opt", "header": "可选", "question": "可选问题文本", "options": [], "multi": False},
        {"id": "q_goal", "header": "目标", "question": "必需问题文本", "options": [], "multi": False},
    ],
}
CHAPTER_CARD = {"id": "abc", "position": "卷中部", "title": "初见", "body": "# 初见\n卡的正文"}
CHAPTER_SLOTS = ["## 设定", "## 前情提要", "## 写作技巧", "## 作者的意见"]


def _chapter(**kw):
    args = dict(
        task=CHAPTER_TASK,
        docs=PLAN_DOCS,
        outline="卷纲全文",
        card=CHAPTER_CARD,
        chapters=[],
        rag_skill="技巧全文",
        answers=[],
        idea="",
    )
    args.update(kw)
    return context.chapter_input(**args)


def test_chapter_input_slots_in_fixed_order():
    text = _chapter()
    positions = [text.index(h) for h in ["## 本次要生成"] + CHAPTER_SLOTS]
    assert positions == sorted(positions)


def test_chapter_input_empty_slots_are_not_written():
    text = _chapter()
    # 空槽位整段不输出，免得给模型一堆空标题
    assert "## 伏笔系统" not in text and "## 预留" not in text


def test_chapter_input_task_and_required_questions_only():
    text = _chapter()
    assert "要写的东西：章" in text and "写这张卡的下一章" in text
    assert "q_goal: 必需问题文本" in text
    assert "q_opt" not in text and "可选问题文本" not in text


def test_chapter_input_docs_outline_and_card_go_into_their_slots():
    text = _chapter()
    setting = text.split("## 设定")[1].split("## 前情提要")[0]
    assert "青云山修仙界" in setting and "林风：少年主角" in setting
    recap = text.split("## 前情提要")[1].split("## 写作技巧")[0]
    assert "卷纲全文" in recap and "abc" in recap and "卡的正文" in recap


def test_chapter_input_written_chapters_enter_in_full_and_in_order():
    chapters = [
        {"no": 1, "title": "第一章名", "body": "第一章全文甲\n\n第一章全文乙"},
        {"no": 2, "title": "第二章名", "body": "第二章全文"},
    ]
    text = _chapter(chapters=chapters)
    recap = text.split("## 前情提要")[1].split("## 写作技巧")[0]
    assert "第一章名" in recap and "第一章全文甲\n\n第一章全文乙" in recap and "第二章全文" in recap
    assert recap.index("第一章名") < recap.index("第二章名")
    assert recap.index("卡的正文") < recap.index("第一章名")  # 先卡后章


def test_chapter_input_skill_text_goes_into_skill_slot():
    text = _chapter(rag_skill="写作技巧独有的一句话")
    skill = text.split("## 写作技巧")[1].split("## 作者的意见")[0]
    assert "写作技巧独有的一句话" in skill
    assert "写作技巧独有的一句话" not in text.split("## 写作技巧")[0]


def test_chapter_input_answers_and_idea_go_into_authors_opinion():
    answers = [{"id": "q_goal", "question": "目标是什么", "answer": "拜师", "round": 1}]
    text = _chapter(answers=answers, idea="  这章写比武  ")
    opinion = text.split("## 作者的意见")[1]
    assert "问：目标是什么" in opinion and "答：拜师" in opinion
    assert "### 这一章的要求\n这章写比武" in opinion
    assert "拜师" not in text.split("## 作者的意见")[0]


def test_chapter_input_blank_idea_not_written_and_no_answers_marked():
    text = _chapter(idea="  \n ")
    assert "这一章的要求" not in text
    assert "### 本轮问答\n（还没有）" in text


def test_chapter_input_revision_carries_previous_title_body_and_feedback():
    previous = {"title": "旧标题", "body": "  旧正文  "}
    text = _chapter(previous=previous, feedback="  节奏太慢  ")
    opinion = text.split("## 作者的意见")[1]
    assert "### 你上一版的稿子" in opinion and "旧标题" in opinion and "旧正文" in opinion
    assert "### 作者的修改意见\n节奏太慢" in opinion
    assert opinion.index("旧标题") < opinion.index("旧正文") < opinion.index("节奏太慢")


def test_chapter_input_first_draft_has_no_previous_or_feedback():
    text = _chapter()
    assert "你上一版的稿子" not in text and "作者的修改意见" not in text


# ---- 提示词文件读取 ----


def test_load_prompt_reads_real_prompt_files():
    for name in ("plan_followup", "plan_chapter_draft", "writing_skill"):
        text = llm.load_prompt(name)
        assert text.strip()
        assert text == (llm.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def test_load_prompt_missing_name_raises():
    with pytest.raises(FileNotFoundError):
        llm.load_prompt("不存在的提示词")


def test_ask_still_sends_the_role_prompt_as_system_message():
    fake = FakeChat(responses=["回复"])
    assert llm.ask(fake, "plan_chapter_draft", "用户消息", lambda text: text) == "回复"
    assert fake.calls == [(llm.load_prompt("plan_chapter_draft"), "用户消息")]
