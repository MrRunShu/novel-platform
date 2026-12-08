"""工具没做成时回给模型的话：开头固定「失败，库里什么都没改：」，模型读不成「已保存」。
存稿时这一稿是同一条回复里刚起草的（作者还没看过），另说明不要对作者说已保存。"""

import re
from dataclasses import replace

from conftest import PLAN_GUIDE, FakeToolChat, ai_message, chat_send
from langchain_core.messages import ToolMessage

from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.errors import InvalidInput
from novel_platform.storage import docs, novels, refs, state

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
NOT_DONE = "失败，库里什么都没改："
ENGINE = "爽点来源：靠读懂规则翻盘"


class ReactingChat(FakeToolChat):
    """脚本里可以放函数：轮到它时拿这次收到的消息现算回复（稿号要到出稿后才知道）。"""

    def _next(self, messages):
        reply = super()._next(messages)
        return reply(messages) if callable(reply) else reply


def make(tmp_path, script):
    fake = ReactingChat(script=list(script))
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel(""), fake


def engine_ref(svc, nid):
    found = docs.find_by_name(svc.root, nid, "故事引擎", svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def save_the_new_draft(messages):
    """同一轮里、作者还没回话，就拿刚出的稿号存稿。"""
    drafted = next(m for m in reversed(messages) if isinstance(m, ToolMessage) and m.name == "draft_content")
    draft_id = re.match(r"稿号 (\w+)", drafted.content)[1]
    return ai_message("", ("save_draft", {"draft_id": draft_id}))


def test_saving_a_draft_the_author_has_not_seen_fails_with_the_fixed_opening(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    ref = engine_ref(svc, nid)
    fake.script += [
        ai_message("", ("draft_content", {"target": ref, "brief": "写吧"})),
        ai_message(ENGINE),  # 起草调用的回复
        save_the_new_draft,
        ai_message("稿在上面，行吗？"),
    ]
    list(chat_send(svc, nid, "world", "起草故事引擎"))
    saved = [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage) and m.name == "save_draft"]
    assert len(saved) == 1
    assert saved[0].startswith(NOT_DONE) and "不要对作者说已保存" in saved[0]
    assert refs.read_ref(svc.root, nid, ref, svc.categories) == ""


def test_a_failed_tool_and_a_stopped_tool_start_with_the_fixed_opening(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    context = svc.chat._tool_context(nid, Page("world"))
    tools = {t.name: t for t in build_tools(context)}
    text, events = tools["read_content"].func(ref="doc:abc")
    assert text.startswith(f"{NOT_DONE}读不了 doc:abc：") and events == []
    stopped = {t.name: t for t in build_tools(replace(context, may_act=lambda: False))}
    text, _ = stopped["edit_content"].func(ref=engine_ref(svc, nid), new_text="x", summary="改")
    assert text.startswith(f"{NOT_DONE}作者点了停止")


def _world_tools(svc, nid):
    page = Page("world")
    return {t.name: t for t in build_tools(svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, False)))}


def test_set_book_that_fails_halfway_says_what_was_already_changed(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [])

    def broken(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(novels, "set_genres", broken)
    text, events = _world_tools(svc, nid)["set_book"].func(title="新书名", genres=["悬疑"])
    assert text.startswith("只做成了一部分：已改书名《新书名》") and "写不进去" in text
    assert not text.startswith(NOT_DONE) and events[0]["data"]["what"] == "书名《新书名》"
    assert novels.get_meta(svc.root, nid)["title"] == "新书名"


def test_finish_station_that_fails_halfway_says_which_stations_were_recorded(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [])
    first, second = [s["id"] for s in GUIDE["steps"]][:2]
    real = state.mark_world_done

    def fails_on_the_second(root, novel_id, step):
        if step == second:
            raise InvalidInput("写不进去")
        real(root, novel_id, step)

    monkeypatch.setattr(state, "mark_world_done", fails_on_the_second)
    text, events = _world_tools(svc, nid)["finish_station"].func(step_ids=[first, second])
    titles = {s["id"]: s["title"] for s in GUIDE["steps"]}
    assert text.startswith(f"只做成了一部分：记下了{titles[first]}") and not text.startswith(NOT_DONE)
    assert events[0]["data"]["what"] == titles[first]
    assert state.world_done(svc.root, nid) == [first]
