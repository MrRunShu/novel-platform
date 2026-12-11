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


# ---- 卷纲草稿输入 ----

PLAN_DOCS = {"总纲": "青云山修仙界", "主角卡": "林风：少年主角"}


def _outline(idea="", tone="", title="测试小说"):
    book = {"library": [], "seeds": [], "people": []}
    task = {"title": "卷纲", "spec": "这一卷要讲好什么故事"}
    direction = {"title": "拜师", "desc": "主角入山"}
    return context.outline_plan_input(task, PLAN_DOCS, idea, tone, title, direction, book, [])


def test_outline_input_sections_in_order():
    text = _outline(idea="  想写拜师  ", tone="轻松")
    assert "要写的东西：卷纲" in text and "说明：\n这一卷要讲好什么故事" in text
    assert "### 总纲\n青云山修仙界" in text and "## 作者的一句话想法\n想写拜师\n这一卷的基调：轻松" in text
    heads = ["## 本次要生成", "## 设定", "### 总纲", "### 主角卡", "## 作者的一句话想法", "## 作品：测试小说"]
    positions = [text.index(h) for h in [*heads, "## 选定的方向\n拜师：主角入山"]]
    assert positions == sorted(positions)


@pytest.mark.parametrize("blank", ["", "  \n "])
def test_outline_input_omits_a_blank_idea_and_title(blank):
    text = _outline(idea=blank, title=blank)
    assert "## 作者的一句话想法" not in text and "## 作品" not in text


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
    # 写作技巧排第一个（保底条目每章一样，排前面才缓存得上），其余照分段的顺序
    assert text.startswith("## 写作技巧\n")
    rest = [s for s in sections if s["key"] != "skill"]
    positions = [text.index(f"## {s['title']}\n") for s in rest]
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
    for name in ("plan_chapters", "plan_chapter_draft", "chapter_check"):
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
        "【线库里的线】（每条线：名字；作用；已有记录（编号、章和原文位置，有埋下、收了什么再写一句））\n（无）" in text
    )
    assert text.endswith(
        "用户指定要推进的线（可为空）：\n"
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
                "records": [
                    {"id": "rec1", "marks": "埋下：高背椅", "where": "第 1 卷第 2 张卡第 3 章", "text": "第二张高背椅"}
                ],
            },
            {"name": "空线", "role": "", "records": []},
        ],
        to_advance=["红祭司", "空线"],
        prev_end="他站在门前。",
        earlier_cards=[{"title": "初见", "story": "罗兰进了城。", "endpoint": "罗兰站稳了脚。"}],
    )
    assert "这一卷的基调：压抑" in text and "作者指定这张卡对应的人物：罗兰" in text
    assert (
        "罗兰：一个刚到城里的年轻主角。；状态：立场：中立、等级：序列九；资源：银币［现在：持有］；相关的线：红祭司"
        in text
    )
    assert (
        "- 红祭司；作用：查清仪式；已有记录：\n  - 记录 rec1：第 1 卷第 2 张卡第 3 章，原文「第二张高背椅」；埋下：高背椅\n"
        "- 空线；作用：（未填写）；已有记录：（无）"
    ) in text
    assert "：红祭司；空线\n上一张卡的终点（可为空）：他站在门前。\n" in text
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


def test_chat_pick_input_puts_the_authors_words_first_then_what_they_are_doing_then_the_recent_talk():
    text = context.chat_pick_input("陪作者聊这一卷", ["最近一句"], "作者这句话")
    assert text.index("作者这句话") < text.index("陪作者聊这一卷") < text.index("最近一句")


def test_chat_pick_input_cuts_each_part_to_about_200_chars_keeping_the_latest_talk():
    long_said, long_talk = "话" * 500, "旧" * 300 + "最新一句"
    text = context.chat_pick_input("在做" + "事" * 500, [long_talk], long_said)
    assert text.count("话") <= 200 and text.count("事") <= 200 and text.count("旧") <= 200
    assert "最新一句" in text  # 对话取最近的那一头
