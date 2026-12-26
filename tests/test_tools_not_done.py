"""工具没做成时回给模型的话：开头固定「失败，库里什么都没改：」，模型读不成「已保存」。"""

import builders
from conftest import PLAN_GUIDE, FakeToolChat, chat_tools
from fake_models import FakeModels

from novel_platform.service import Service
from novel_platform.storage import novels

NOT_DONE = "失败，库里什么都没改："


def make(tmp_path, script):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, fake


def test_a_failed_tool_and_a_stopped_tool_start_with_the_fixed_opening(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    tools = chat_tools(svc, nid)
    text, events = tools["read_content"].func(ref="entry:abc")
    assert text.startswith(f"{NOT_DONE}读不了 entry:abc：") and events == []
    stopped = chat_tools(svc, nid, may_act=lambda: False)
    text, _ = stopped["edit_content"].func(ref=f"card:{builders.card(svc.root, nid)}", new_text="x", summary="改")
    assert text.startswith(f"{NOT_DONE}作者点了停止")


def test_set_book_with_a_bad_tag_changes_nothing(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    set_book = chat_tools(svc, nid)["set_book"].func
    text, events = set_book(title="新书名", genre="悬" * 31)
    assert text.startswith(NOT_DONE) and events == []
    assert novels.get_meta(svc.root, nid)["title"] == ""
    text, events = set_book(title="新书名", tone="冷")
    assert events[0]["data"]["what"] == "书名《新书名》；冷"
    meta = novels.get_meta(svc.root, nid)
    assert (meta["title"], meta["tags"]) == ("新书名", ["", "", "冷"])
