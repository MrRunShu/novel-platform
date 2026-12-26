"""token 用量记录：ask 的 block 参数、UsageHandler、Service 里的动作。"""

from datetime import date

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, UsageChat, outline_reply, split_reply
from fake_models import FakeModels
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from novel_platform.llm import client as llm
from novel_platform.llm.usage import UsageHandler, block_tag
from novel_platform.planning import chapters
from novel_platform.service import Service
from novel_platform.storage import cardstore, novels, shelf, state


def _handler_model(tmp_path, responses, **kwargs):
    nid = novels.create(tmp_path, "书")
    model = UsageChat(responses=responses, **kwargs).with_config(callbacks=[UsageHandler(tmp_path, nid, "usage-fake")])
    return model, nid


def test_ask_records_block_tokens_and_model(tmp_path):
    model, nid = _handler_model(tmp_path, ["好"], tokens_in=12, tokens_out=3)
    assert llm.ask(model, "chat_title", "写", lambda s: s, block="卷纲") == "好"
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["model"], r["tokens_in"], r["tokens_out"]) for r in rows] == [("卷纲", "usage-fake", 12, 3)]


def test_ask_without_block_is_unclassified(tmp_path):
    model, nid = _handler_model(tmp_path, ["好"])
    llm.ask(model, "chat_title", "写", lambda s: s)
    assert [r["block"] for r in state.read_usage(tmp_path, nid)] == ["未分类"]


def test_model_without_usage_metadata_records_nothing(tmp_path):
    nid = novels.create(tmp_path, "书")
    model = FakeChat(responses=["好"]).with_config(callbacks=[UsageHandler(tmp_path, nid)])
    assert llm.ask(model, "chat_title", "写", lambda s: s, block="卷纲") == "好"
    assert state.read_usage(tmp_path, nid) == []


def test_usage_write_failure_does_not_break_the_call(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("磁盘满了")

    monkeypatch.setattr(state, "append_usage", boom)
    model, nid = _handler_model(tmp_path, ["好"])
    assert llm.ask(model, "chat_title", "写", lambda s: s, block="卷纲") == "好"
    assert state.read_usage(tmp_path, nid) == []


def test_stream_records_usage_once(tmp_path):
    model, nid = _handler_model(tmp_path, ["你好世界"], tokens_in=7, tokens_out=2)
    chunks = list(model.stream("hi", config={"tags": [block_tag("故事卡")]}))
    assert "".join(c.text for c in chunks) == "你好世界"
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["tokens_in"], r["tokens_out"]) for r in rows] == [("故事卡", 7, 2)]


class BreakingChat(UsageChat):
    """流式吐出两块，每块带一份用量增量（reports 为假时不带），然后断掉；broken 次之后恢复正常。"""

    broken: int = 1
    reports: bool = True

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.broken <= 0:
            yield from super()._stream(messages, stop, run_manager, **kwargs)
            return
        self.broken -= 1
        for tokens_in, tokens_out in ((10, 1), (0, 2)):
            usage = {"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="字", usage_metadata=usage if self.reports else None)
            )
        raise ConnectionError("断了")


def _breaking(tmp_path, **kwargs):
    nid = novels.create(tmp_path, "书")
    model = BreakingChat(responses=["好的"], tokens_in=7, tokens_out=2, **kwargs)
    return model.with_config(callbacks=[UsageHandler(tmp_path, nid)]), nid


def _rows(tmp_path, nid):
    return [(r["block"], r["tokens_in"], r["tokens_out"]) for r in state.read_usage(tmp_path, nid)]


def _stream(model):
    return llm.stream_text(model, [], tags=[block_tag("故事卡")])


def test_broken_stream_records_what_arrived_and_the_retry_is_counted_separately(tmp_path):
    from novel_platform.errors import LLMError

    model, nid = _breaking(tmp_path)
    with pytest.raises(LLMError):
        list(_stream(model))
    assert _rows(tmp_path, nid) == [("故事卡", 10, 3)]
    list(_stream(model))
    assert _rows(tmp_path, nid) == [("故事卡", 10, 3), ("故事卡", 7, 2)]


def test_abandoned_stream_records_what_arrived_once(tmp_path):
    model, nid = _breaking(tmp_path)
    chunks = _stream(model)
    next(chunks)
    chunks.close()  # 写章时点停止就是这样放掉流的
    assert _rows(tmp_path, nid) == [("故事卡", 10, 1)]


def test_broken_stream_without_usage_records_nothing(tmp_path):
    from novel_platform.errors import LLMError

    model, nid = _breaking(tmp_path, reports=False)
    with pytest.raises(LLMError):
        list(_stream(model))
    assert state.read_usage(tmp_path, nid) == []


def test_invoke_text_wraps_errors_and_empty_reply():
    from novel_platform.errors import LLMError

    with pytest.raises(LLMError):
        llm.invoke_text(FakeChat(responses=[]), [], tags=[])
    with pytest.raises(LLMError):
        llm.invoke_text(FakeChat(responses=[""]), [], tags=[])


def test_a_service_action_records_usage_for_this_book_by_task_including_the_retry(tmp_path):
    fake = UsageChat(
        responses=["不是 JSON", split_reply([(1, 1)]), outline_reply("桥断了。")], tokens_in=10, tokens_out=5
    )
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 题\n\n## 核心\n有")
    builders.steps(tmp_path, nid, card, "桥断了")
    chapters.start(svc, nid, card)
    builders.finish_jobs(svc, nid)
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows] == ["分章"] * 3 and {r["model"] for r in rows} == {"usage-fake"}
    summary = state.usage_summary(tmp_path, nid, date.today())
    assert summary["by_task"] == {"plot": 45} and summary["total"] == 45
