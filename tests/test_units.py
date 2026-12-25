"""解析与验收规则、规划输入（存储见 test_storage.py，指导文件和问题卡见 test_parsing.py）。"""

import pytest
from conftest import FakeChat

from novel_platform.errors import AgentOutputError
from novel_platform.llm import client as llm
from novel_platform.llm import context
from novel_platform.llm.parsing import extract_json
from novel_platform.writing.chapter_check import check_chapter

# ---- 解析与验收规则 ----


def test_extract_json_ignores_trailing_text():
    assert extract_json('前言 {"a": 1} 后面还有 {无关}') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json("没有 json")


# ---- 写章输入 ----

CHAPTER_GUIDE = {"title": "章", "spec": "照那段话写", "target_words": 2500}
THIS_CHAPTER = {"title": "赴宴", "story": "这一章要让主角坐上村长的酒桌。", "end_state": "村长问几时离开"}
SECTION_ORDER = ["spec", "title", "story", "end_state", "settings", "previous", "skill", "idea"]


def _sections(guide=CHAPTER_GUIDE, **kw):
    args = dict(
        chapter=THIS_CHAPTER,
        settings="青云山（地点）：修仙界",
        previous={"title": "入席", "body": "罗兰推门。\n\n满屋的人都看他。"},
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
    assert [s["key"] for s in _sections(idea="", skill="", previous=None, settings="")] == [
        "spec",
        "title",
        "story",
        "end_state",
    ]
    assert all(s["title"] and s["text"] for s in sections)  # 界面按 title 显示，空段不出现


def test_bundle_spec_task_and_target_words():
    spec = _by_key(_sections())["spec"]
    assert "要写的东西：章" in spec and "照那段话写" in spec and "目标字数：约 2500 字" in spec
    assert "目标字数" not in _by_key(_sections({**CHAPTER_GUIDE, "target_words": None}))["spec"]


def test_bundle_text_joins_sections_with_titles():
    sections = _sections()
    text = context.chapter_bundle(sections)
    # 写作技巧排第一个（保底条目每章一样，排前面才缓存得上），其余照分段的顺序
    assert text.startswith("## 写作技巧\n")
    rest = [s for s in sections if s["key"] != "skill"]
    positions = [text.index(f"## {s['title']}\n") for s in rest]
    assert positions == sorted(positions)
    assert "## 这一章要写的\n这一章要让主角坐上村长的酒桌。" in text and "## 停在\n村长问几时离开" in text
    assert "## 相关设定\n青云山（地点）：修仙界" in text
    assert "## 上一章\n入席\n\n罗兰推门。\n\n满屋的人都看他。" in text


def test_bundle_idea_and_skill_have_their_own_sections():
    sections = _by_key(_sections(idea="  这章写比武  ", skill="写作技巧独有的一句话"))
    assert sections["idea"] == "这章写比武" and sections["skill"] == "写作技巧独有的一句话"
    assert "idea" not in _by_key(_sections(idea="  \n "))


def test_partial_section_is_the_last_one_when_appended():
    text = context.chapter_bundle([*_sections(), context.partial_section("已经写出的半章")])
    assert text.rstrip().endswith("## 你上一版写到这里\n已经写出的半章")


# ---- 写完后的检查 ----

WITHHELD = [{"ref": "person:a", "name": "黑衣人"}, {"ref": "entry:b", "name": "玉佩"}]


def test_check_chapter_counts_words_and_reports_withheld_names_that_show_up():
    text = "黑衣人推门进来。"
    check = check_chapter(None, text=text, bundle={"withheld": WITHHELD}, plan_end="")
    assert check == {
        "words": len(text),
        "withheld_hits": ["黑衣人"],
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
    assert check["reached"] is None and check["note"] == "" and check["withheld_hits"] == ["黑衣人"]


# ---- 提示词文件读取 ----


def test_load_prompt_reads_real_prompt_files():
    for name in ("chapter_outline", "plan_chapter_draft", "chapter_check"):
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


def test_chat_pick_input_puts_the_authors_words_first_then_what_they_are_doing_then_the_recent_talk():
    text = context.chat_pick_input("陪作者聊这一卷", ["最近一句"], "作者这句话")
    assert text.index("作者这句话") < text.index("陪作者聊这一卷") < text.index("最近一句")


def test_chat_pick_input_cuts_each_part_to_about_200_chars_keeping_the_latest_talk():
    long_said, long_talk = "话" * 500, "旧" * 300 + "最新一句"
    text = context.chat_pick_input("在做" + "事" * 500, [long_talk], long_said)
    assert text.count("话") <= 200 and text.count("事") <= 200 and text.count("旧") <= 200
    assert "最新一句" in text  # 对话取最近的那一头
