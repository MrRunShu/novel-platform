"""token 用量记录：ask 的 block 参数、UsageHandler、Service 里的整条流程。"""

from datetime import date

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, UsageChat

from novel_platform.llm import client as llm
from novel_platform.llm.usage import UsageHandler, block_tag
from novel_platform.service import Service
from novel_platform.storage import novels, state

ANSWER_GENRE = {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}
DONE = '{"done": true, "card": null, "suggestions": []}'


def _handler_model(tmp_path, responses, **kwargs):
    nid = novels.create(tmp_path, "书")
    model = UsageChat(responses=responses, **kwargs).with_config(callbacks=[UsageHandler(tmp_path, nid, "usage-fake")])
    return model, nid


def test_ask_records_block_tokens_and_model(tmp_path):
    model, nid = _handler_model(tmp_path, ["好"], tokens_in=12, tokens_out=3)
    assert llm.ask(model, "worldbuild_draft", "写", lambda s: s, block="卷纲") == "好"
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["model"], r["tokens_in"], r["tokens_out"]) for r in rows] == [("卷纲", "usage-fake", 12, 3)]


def test_ask_without_block_is_unclassified(tmp_path):
    model, nid = _handler_model(tmp_path, ["好"])
    llm.ask(model, "worldbuild_draft", "写", lambda s: s)
    assert [r["block"] for r in state.read_usage(tmp_path, nid)] == ["未分类"]


def test_model_without_usage_metadata_records_nothing(tmp_path):
    nid = novels.create(tmp_path, "书")
    model = FakeChat(responses=["好"]).with_config(callbacks=[UsageHandler(tmp_path, nid)])
    assert llm.ask(model, "worldbuild_draft", "写", lambda s: s, block="卷纲") == "好"
    assert state.read_usage(tmp_path, nid) == []


def test_usage_write_failure_does_not_break_the_call(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("磁盘满了")

    monkeypatch.setattr(state, "append_usage", boom)
    model, nid = _handler_model(tmp_path, ["好"])
    assert llm.ask(model, "worldbuild_draft", "写", lambda s: s, block="卷纲") == "好"
    assert state.read_usage(tmp_path, nid) == []


def test_stream_records_usage_once(tmp_path):
    model, nid = _handler_model(tmp_path, ["你好世界"], tokens_in=7, tokens_out=2)
    chunks = list(model.stream("hi", config={"tags": [block_tag("故事卡")]}))
    assert "".join(c.text for c in chunks) == "你好世界"
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["tokens_in"], r["tokens_out"]) for r in rows] == [("故事卡", 7, 2)]


def test_invoke_text_wraps_errors_and_empty_reply():
    from novel_platform.errors import LLMError

    with pytest.raises(LLMError):
        llm.invoke_text(FakeChat(responses=[]), [], tags=[])
    with pytest.raises(LLMError):
        llm.invoke_text(FakeChat(responses=[""]), [], tags=[])


def test_service_world_flow_records_usage_by_block(tmp_path):
    fake = UsageChat(responses=[DONE, "【总纲】\n总纲全文"], tokens_in=10, tokens_out=5)
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    svc.start_flow(nid, "world", ["s1"])
    svc.reply_flow(nid, "world", ANSWER_GENRE)
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows] == ["世界观补完", "世界观补完"]
    assert {r["model"] for r in rows} == {"usage-fake"}
    summary = state.usage_summary(tmp_path, nid, date.today())
    assert summary["by_block"] == {"世界观补完": 30}
    assert summary["total"] == 30
