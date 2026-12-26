"""工具没做成时回给模型的话：开头固定「失败，库里什么都没改：」，模型读不成「已保存」。
存稿时这一稿是同一条回复里刚起草的（作者还没看过），另说明不要对作者说已保存。"""

import re
from functools import partial

import builders
from conftest import PLAN_GUIDE, FakeToolChat, ai_message, chat_send, chat_tools
from fake_models import FakeModels
from langchain_core.messages import ToolMessage

from novel_platform.service import Service
from novel_platform.storage import novels, volumestore

NOT_DONE = "失败，库里什么都没改："
OUTLINE = "## 这一卷讲什么\n靠读懂规则翻盘"


class ReactingChat(FakeToolChat):
    """脚本里可以放函数：轮到它时拿这次收到的消息现算回复（稿号要到出稿后才知道）。"""

    def _next(self, messages):
        reply = super()._next(messages)
        return reply(messages) if callable(reply) else reply


def make(tmp_path, script):
    fake = ReactingChat(script=list(script))
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, fake


def save_the_new_draft(messages):
    """同一轮里、作者还没回话，就拿刚出的稿号存稿。"""
    drafted = next(m for m in reversed(messages) if isinstance(m, ToolMessage) and m.name == "draft_outline")
    draft_id = re.match(r"稿号 (\w+)", drafted.content)[1]
    return ai_message("", ("save_draft", {"draft_id": draft_id}))


def test_saving_a_draft_the_author_has_not_seen_fails_with_the_fixed_opening(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    volume = builders.volume(svc.root, nid)
    fake.script += [
        ai_message("", ("draft_outline", {"volume": f"outline:{volume}", "brief": "写吧"})),
        ai_message(OUTLINE),  # 起草调用的回复
        save_the_new_draft,
        ai_message("稿在上面，行吗？"),
    ]
    list(chat_send(svc, nid, "lines", "起草卷纲"))
    saved = [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage) and m.name == "save_draft"]
    assert len(saved) == 1
    assert saved[0].startswith(NOT_DONE) and "不要对作者说已保存" in saved[0]
    assert volumestore.read_outline(svc.root, nid, volume) == ""


def test_a_failed_tool_and_a_stopped_tool_start_with_the_fixed_opening(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    tools = chat_tools(svc, nid)
    text, events = tools["read_content"].func(ref="entry:abc")
    assert text.startswith(f"{NOT_DONE}读不了 entry:abc：") and events == []
    stopped = chat_tools(svc, nid, may_act=lambda: False)
    text, _ = stopped["edit_content"].func(ref=f"outline:{builders.volume(svc.root, nid)}", new_text="x", summary="改")
    assert text.startswith(f"{NOT_DONE}作者点了停止")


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
