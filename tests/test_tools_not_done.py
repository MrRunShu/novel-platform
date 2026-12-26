"""工具没做成时回给模型的话：开头固定「失败，库里什么都没改：」，模型读不成「已保存」。"""

from functools import partial

import builders
from conftest import FakeToolChat, chat_tools
from fake_models import FakeModels

from novel_platform.errors import LLMError
from novel_platform.service import Service
from novel_platform.storage import novels

NOT_DONE = "失败，库里什么都没改："


def make(tmp_path, script):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, FakeModels(lambda: fake))
    nid = builders.book(svc.root, "")
    return svc, nid, fake


def test_a_failed_tool_and_a_stopped_tool_start_with_the_fixed_opening(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    tools = chat_tools(svc, nid)
    text, events = tools["read_content"].func(ref="entry:abc")
    assert text.startswith(f"{NOT_DONE}读不了 entry:abc：") and events == []
    stopped = chat_tools(svc, nid, may_act=lambda: False)
    text, _ = stopped["edit_content"].func(ref=f"card:{builders.card(svc.root, nid)}", new_text="x", summary="改")
    assert text.startswith(f"{NOT_DONE}作者点了停止")


def test_a_job_that_cannot_reach_a_model_is_told_to_the_chat_not_thrown(tmp_path):
    def none():
        raise LLMError("还没有可用的模型")

    svc = Service(tmp_path, FakeModels(none))
    nid = builders.book(tmp_path)
    builders.steps(tmp_path, nid, card := builders.card(tmp_path, nid), "桥断了")
    text, events = chat_tools(svc, nid)["split_chapters"].func(card=f"card:{card}")
    assert text == f"{NOT_DONE}没开始分章：还没有可用的模型" and events == []


def test_the_book_with_a_bad_tag_changes_nothing(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    save = partial(chat_tools(svc, nid)["save_setting"].func, target="书", summary="改了书名")
    text, events = save(cells={"title": "新书名", "genre": "悬" * 31})
    assert text.startswith(NOT_DONE) and events == []
    assert novels.get_meta(svc.root, nid)["title"] == ""
    text, events = save(cells={"title": "新书名", "tone": "冷"})
    assert events[0]["event"] == "changed" and text == "已改：改了书名"
    meta = novels.get_meta(svc.root, nid)
    assert (meta["title"], meta["tags"]) == ("新书名", ["", "", "冷"])
