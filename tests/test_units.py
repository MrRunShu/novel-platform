"""解析与验收规则、规划输入（存储见 test_storage.py，指导文件和问题卡见 test_parsing.py）。"""

import pytest
from conftest import FakeChat

from novel_platform.errors import AgentOutputError
from novel_platform.llm import client as llm
from novel_platform.llm import context
from novel_platform.llm.parsing import extract_json

# ---- 解析与验收规则 ----


def test_extract_json_ignores_trailing_text():
    assert extract_json('前言 {"a": 1} 后面还有 {无关}') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json("没有 json")


# ---- 提示词文件读取 ----


def test_load_prompt_reads_real_prompt_files():
    for name in ("chapter_outline", "chapter_write", "chapter_check"):
        text = llm.load_prompt(name)
        assert text.strip()
        assert text == (llm.PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def test_load_prompt_missing_name_raises():
    with pytest.raises(FileNotFoundError):
        llm.load_prompt("不存在的提示词")


def test_ask_still_sends_the_role_prompt_as_system_message():
    fake = FakeChat(responses=["回复"])
    assert llm.ask(fake, "chapter_write", "用户消息", lambda text: text) == "回复"
    assert fake.calls == [(llm.load_prompt("chapter_write"), "用户消息")]


def test_chat_pick_input_puts_the_authors_words_first_then_what_they_are_doing_then_the_recent_talk():
    text = context.chat_pick_input("陪作者聊这一卷", ["最近一句"], "作者这句话")
    assert text.index("作者这句话") < text.index("陪作者聊这一卷") < text.index("最近一句")


def test_chat_pick_input_cuts_each_part_to_about_200_chars_keeping_the_latest_talk():
    long_said, long_talk = "话" * 500, "旧" * 300 + "最新一句"
    text = context.chat_pick_input("在做" + "事" * 500, [long_talk], long_said)
    assert text.count("话") <= 200 and text.count("事") <= 200 and text.count("旧") <= 200
    assert "最新一句" in text  # 对话取最近的那一头
