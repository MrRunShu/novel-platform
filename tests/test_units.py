"""解析与验收规则、规划输入（存储见 test_storage.py，指导文件和问题卡见 test_parsing.py）。"""

import pytest

from conftest import FakeChat
from novel_platform.llm import context
from novel_platform.llm import client as llm
from novel_platform.writing.chapter_check import check_chapter
from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import extract_json


# ---- 解析与验收规则 ----


def test_extract_json_ignores_trailing_text():
    assert extract_json('前言 {"a": 1} 后面还有 {无关}') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json("没有 json")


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


@pytest.mark.parametrize("blank", ["", "  "])
def test_plan_input_without_title_omits_the_work_line(blank):
    assert "## 作品" not in _plan(title=blank)


def test_plan_input_card_target_with_outline_and_cards():
    cards = [
        {"id": "c1", "position": "开头", "title": "第一张标题", "body": "第一张正文"},
        {"id": "c2", "position": "", "title": "第二张标题", "body": "第二张正文"},
    ]
    text = _plan(outline="卷纲正文", cards=cards)
    assert "## 卷纲\n卷纲正文" in text
    assert "- （开头）第一张标题" in text
    assert "- （不指定）第二张标题" in text
    assert "第一张正文" not in text and "第二张正文" not in text  # 已有故事卡只放位置和标题
    assert "c1" not in text and "c2" not in text  # id 不给模型
    assert text.index("第一张标题") < text.index("第二张标题")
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


def test_plan_input_sections_in_order():
    text = _plan(
        answers=[{"id": "q_goal", "question": "问", "answer": "答", "round": 1}],
        idea="想法",
        outline="总纲",
        cards=[],
    )
    heads = [
        "## 本次要生成",
        "## 设定",
        "## 本轮问答",
        "## 作者的一句话想法",
        "## 作品：测试小说",
        "## 卷纲",
        "## 这一卷已有的故事卡",
    ]
    positions = [text.index(h) for h in heads]
    assert positions == sorted(positions)


# ---- 写章输入 ----

CHAPTER_GUIDE = {"title": "章", "spec": "按本章任务写", "target_words": 2500}
THIS_CHAPTER = {"task": "主角赴宴", "end_state": "村长问几时离开"}
SECTION_ORDER = ["spec", "task", "end_state", "settings", "prior", "skill", "idea"]


def _sections(guide=CHAPTER_GUIDE, **kw):
    args = dict(
        chapter=THIS_CHAPTER,
        card_body="卡纲全文",
        is_last=False,
        endpoint="卡的终点",
        settings=[{"name": "青云山", "text": "青云山修仙界"}],
        prior=[{"position": 1, "title": "入席", "summary": "罗兰入席。"}],
        tail="上一章的末尾",
        here_shifts=[],
        all_shifts=[],
        skill="技巧全文",
        idea="这章写比武",
    )
    args.update(kw)
    return context.chapter_bundle_sections(guide, **args)


def _by_key(sections):
    return {s["key"]: s["text"] for s in sections}


def test_bundle_sections_in_fixed_order_and_empty_ones_are_dropped():
    sections = _sections()
    assert [s["key"] for s in sections] == SECTION_ORDER
    assert [s["key"] for s in _sections(idea="", skill="", prior=[], settings=[])] == ["spec", "task", "end_state"]
    assert all(s["title"] and s["text"] for s in sections)  # 界面按 title 显示，空段不出现


def test_bundle_has_no_questions_and_no_card_or_volume_text():
    text = context.chapter_bundle(_sections())
    assert "必需项" not in text and "本轮问答" not in text
    assert "卡纲全文" not in text and "卡的终点" not in text  # 有本章任务就不退回卡纲；终点只给最后一章


def test_bundle_spec_task_and_target_words():
    spec = _by_key(_sections())["spec"]
    assert "要写的东西：章" in spec and "按本章任务写" in spec and "目标字数：约 2500 字" in spec
    assert "目标字数" not in _by_key(_sections({**CHAPTER_GUIDE, "target_words": None}))["spec"]


def test_bundle_text_joins_sections_with_titles():
    sections = _sections()
    text = context.chapter_bundle(sections)
    assert text.startswith("## 本次要生成\n")
    positions = [text.index(f"## {s['title']}\n") for s in sections]
    assert positions == sorted(positions)
    assert "## 本章任务\n主角赴宴" in text and "## 章末情形\n村长问几时离开" in text
    assert "### 青云山\n青云山修仙界" in text


def test_bundle_prior_has_summaries_and_only_the_tail_of_the_last_chapter():
    prior = [
        {"position": 1, "title": "甲", "summary": "甲摘要"},
        {"position": 2, "title": "乙", "summary": ""},
    ]
    text = _by_key(_sections(prior=prior, tail="乙的末尾"))["prior"]
    assert "第 1 章 甲：甲摘要" in text and "第 2 章 乙：（未填写）" in text
    assert text.index("甲摘要") < text.index("乙的末尾") and "上一章（第 2 章）的末尾原文：\n乙的末尾" in text
    assert "prior" not in _by_key(_sections(prior=[], tail=""))  # 第一章没有前文


def test_bundle_last_chapter_end_state_is_the_endpoint_and_gets_person_outcomes():
    shifts = [
        {"name": "罗兰", "before": "天真", "after": "老练"},
        {"name": "村长", "before": "", "after": "败露"},
        {"name": "路人", "before": "旁观", "after": ""},
    ]
    middle = _by_key(_sections(is_last=False, all_shifts=shifts))
    assert middle["end_state"] == "村长问几时离开" and "outcomes" not in middle
    last = _by_key(_sections(is_last=True, all_shifts=shifts))
    assert last["end_state"] == "卡的终点" and "endpoint" not in last  # 终点只存卡上一处，不再单列一段
    assert last["outcomes"] == "- 罗兰：老练\n- 村长：败露"  # 只要有结果的，不给"变化前"


def test_bundle_shifts_of_this_chapter_show_before_and_after():
    here = [{"name": "罗兰", "before": "天真", "after": "起了疑心"}]
    assert _by_key(_sections(here_shifts=here))["shifts"] == "- 罗兰：天真 → 起了疑心"


def test_bundle_old_chapter_without_task_falls_back_to_the_card_outline():
    sections = _by_key(_sections(chapter={"task": "", "end_state": ""}))
    assert sections["card"] == "卡纲全文" and "task" not in sections and "end_state" not in sections
    assert "card" not in _by_key(_sections())


def test_bundle_idea_and_skill_have_their_own_sections():
    sections = _by_key(_sections(idea="  这章写比武  ", skill="写作技巧独有的一句话"))
    assert sections["idea"] == "这章写比武" and sections["skill"] == "写作技巧独有的一句话"
    assert "idea" not in _by_key(_sections(idea="  \n "))


def test_partial_section_is_the_last_one_when_appended():
    text = context.chapter_bundle([*_sections(), context.partial_section("已经写出的半章")])
    assert text.rstrip().endswith("## 你上一版写到这里\n已经写出的半章")


# ---- 写完后的检查 ----

WITHHELD = [
    {"name": "黑衣人", "type": "人物", "keywords": []},
    {"name": "身世", "type": "情节", "keywords": ["血脉", "遗孤", ""]},
    {"name": "玉佩", "type": "设定", "keywords": ["龙纹"]},
]


def test_check_chapter_counts_words_and_reports_withheld_hits_by_keyword():
    text = "黑衣人没有出现，只提到了遗孤和血脉。"
    check = check_chapter(None, text=text, bundle={"withheld": WITHHELD}, plan_end="")
    assert check == {
        "words": len(text),
        "withheld_hits": [
            {"name": "黑衣人", "keywords": ["黑衣人"]},  # 没写关键词就用名字
            {"name": "身世", "keywords": ["血脉", "遗孤"]},  # 空关键词不算命中
        ],
        "reached": None,
        "note": "",
    }


def test_check_chapter_asks_the_model_for_every_chapter_when_switched_on_and_there_is_a_planned_end():
    reply = '{"reached": false, "note": "还差一步"}'
    check = check_chapter(FakeChat(responses=[reply]), text="正文", bundle={"withheld": []}, plan_end="停在门口")
    assert check["reached"] is False and check["note"] == "还差一步"
    reached = check_chapter(
        FakeChat(responses=['{"reached": true, "note": "停在门口"}']),
        text="正文",
        bundle={"withheld": []},
        plan_end="门口",
    )
    assert reached["reached"] is True


def test_check_chapter_does_not_ask_when_switched_off_or_there_is_no_planned_end():
    model = FakeChat(responses=['{"reached": true, "note": "x"}'])
    off = check_chapter(None, text="正文", bundle={"withheld": []}, plan_end="终点")
    assert off["reached"] is None and off["note"] == ""
    blank = check_chapter(model, text="正文", bundle={"withheld": []}, plan_end="  ")
    assert blank["reached"] is None and not model.calls


def test_check_chapter_model_failure_is_only_logged_and_leaves_the_rest_of_the_check():
    model = FakeChat(responses=["不是 JSON"] * 5)
    check = check_chapter(model, text="黑衣人来了", bundle={"withheld": WITHHELD}, plan_end="终点")
    assert check["reached"] is None and check["note"] == "" and check["withheld_hits"][0]["name"] == "黑衣人"


# ---- 提示词文件读取 ----


def test_load_prompt_reads_real_prompt_files():
    for name in ("plan_followup", "plan_chapter_draft", "chapter_check", "writing_skill"):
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


# ---- 规划（拆章）的输入 ----


def _plan_chapters(**kw):
    args = {
        "card_body": "# 初见\n\n正文一",
        "idea": "想写入山",
        "answers": [{"question": "功能？", "answer": "推动主线"}],
        "outline": "这一卷讲主角入山。",
        "settings": [
            {"label": "黑森林", "text": "# 黑森林\n- **位置**：城外的林子。很危险。"},
            {"label": "空设定", "text": ""},
        ],
        "people": [
            {"label": "老陈（甲派）", "text": "一个老猎人。"},
            {"label": "老陈（乙派）", "text": "一个老骗子。"},
            {"label": "罗兰", "text": ""},
        ],
    }
    return context.plan_chapters_input(**{**args, **kw})


def test_plan_chapters_input_follows_the_template_with_one_line_lists():
    text = _plan_chapters()
    assert text.startswith(
        "故事想法：卡纲：\n# 初见\n\n正文一\n\n作者的一句话想法：想写入山\n\n作者回答过的问题：\n- 问：功能？"
    )
    assert "这张卡所在卷的卷纲（只供你规划，不会给写章模型）：\n这一卷讲主角入山。" in text
    assert "章数范围" not in text  # 范围在系统提示词里
    assert "【设定名单】（名字：一句话说明）\n黑森林：位置：城外的林子。\n空设定：（未填写）" in text
    assert (  # 重名的人物已带派系名；没有状态、资源、线的写"（无）"
        "老陈（甲派）：一个老猎人。；状态：（无）；资源：（无）；相关的线：（无）\n老陈（乙派）：一个老骗子。"
    ) in text
    assert (
        "【线库里的线】（每条线：名字；作用；已有记录（编号，每条写种类：伏笔／进展／收束，和章、原文位置））\n（无）"
        in text
    )
    assert text.endswith(
        "用户指定要推进的线（可为空；每条写线名和动作：伏笔／进展／收束）：\n"
        "上一张卡的终点（可为空）：\n"
        "前面各张卡的故事概要（按顺序，每张一两句话加终点）：\n（无）\n"
        "用户指定的章数（可为空）："
    )


def test_plan_chapters_input_carries_lines_people_resources_endpoint_and_earlier_cards():
    text = _plan_chapters(
        tone="压抑",
        chosen_people=["罗兰"],
        people=[
            {
                "label": "罗兰",
                "text": "一个刚到城里的年轻主角。",
                "states": [{"item": "立场", "value": "中立"}, {"item": "等级", "value": "序列九"}],
                "resources": [{"name": "银币", "status": "持有"}],
                "lines": ["红祭司"],
            }
        ],
        library=[
            {
                "name": "红祭司",
                "role": "查清仪式",
                "records": [{"id": "rec1", "kind": "伏笔", "where": "第 1 卷第 2 张卡第 3 章", "text": "第二张高背椅"}],
            },
            {"name": "空线", "role": "", "records": []},
        ],
        to_advance=[{"name": "红祭司", "kind": "进展"}, {"name": "空线", "kind": "收束"}],
        prev_end="他站在门前。",
        earlier_cards=[{"title": "初见", "story": "罗兰进了城。", "endpoint": "罗兰站稳了脚。"}],
    )
    assert "这一卷的基调：压抑" in text and "作者指定这张卡对应的人物：罗兰" in text
    assert (
        "罗兰：一个刚到城里的年轻主角。；状态：立场：中立、等级：序列九；资源：银币［现在：持有］；相关的线：红祭司"
        in text
    )
    assert (
        "- 红祭司；作用：查清仪式；已有记录：\n  - 记录 rec1：伏笔，第 1 卷第 2 张卡第 3 章，原文「第二张高背椅」\n"
        "- 空线；作用：（未填写）；已有记录：（无）"
    ) in text
    assert "：红祭司（进展）；空线（收束）\n上一张卡的终点（可为空）：他站在门前。\n" in text
    assert "前面各张卡的故事概要（按顺序，每张一两句话加终点）：\n1. 初见：罗兰进了城。；终点：罗兰站稳了脚。\n" in text


def test_plan_chapters_input_passes_the_chapter_count_only_when_given_and_skips_empty_parts():
    assert _plan_chapters(chapter_count=5).endswith("用户指定的章数（可为空）：5")
    bare = _plan_chapters(idea="", answers=[], outline="", settings=[], people=[])
    assert "作者的一句话想法" not in bare and "作者回答过的问题" not in bare
    assert "卷纲（只供你规划，不会给写章模型）：\n（未填写）" in bare
    assert "【设定名单】（名字：一句话说明）\n（没有）" in bare


def test_the_planning_prompt_keeps_its_placeholders_and_the_rendered_one_has_none():
    from novel_platform.llm.client import load_prompt
    from novel_platform.planning.plan_card import _system_prompt

    raw = load_prompt("plan_chapters")
    assert "{{min_chapters}}" in raw and "{{max_chapters}}" in raw and "{{chapter_count}}" in raw
    for count in (None, 5):
        assert "{{" not in _system_prompt(count)
    assert "章数在 2 到 20 之间" in _system_prompt(None) and "指定了章数 5，就按它" in _system_prompt(5)
