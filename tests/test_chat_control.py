"""聊天的控制和记录：停止与断线、问题卡不挡路、重试和空回复、历史还原、上下文压缩、力量体系三层结构。"""

import json
import re
import threading
import time
from typing import Any

import pytest
from conftest import (
    usable_tools,
    leave_opening,
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_history,
    chat_send,
    chat_session,
)
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import Field
from test_chat import ASK_QUESTION, DOC, EDIT, doc_text, make, say

from novel_platform.app import create_app
from novel_platform.chat import agent as chat_agent
from novel_platform.chat import compress
from novel_platform.chat import tools as chat_tools
from novel_platform.chat.agent import Page
from novel_platform.chat.running import RunningReply, Stopped
from novel_platform.errors import InvalidInput
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import abilities, ability_proposal, changes, plan, state, undo
from novel_platform.storage.files import stamp

SECOND_EDIT = ("edit_content", {"ref": DOC, "new_text": "再改一次", "summary": "二"})


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def wait_until(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "等超时了"
        time.sleep(0.01)


def idle(svc, nid):
    sid = chat_session(svc, nid, "world")
    wait_until(lambda: not svc.chat.is_busy(nid, sid))


def roles(history):
    return [m.get("event") or m["role"] for m in history["messages"]]


def users(history):
    return [m["text"] for m in history["messages"] if m["role"] == "user"]


def names(events):
    """事件名；世界观页回复前的"在想"提示不算（思考本身在 test_chat_thinking.py 里测）。"""
    return [e["event"] for e in events if e["event"] != "thinking"]


class Gated(FakeToolChat):
    """第一次回复吐出第一块后停住，等测试放行：模拟"模型说到一半"。"""

    gate: Any = Field(default_factory=threading.Event)
    reached: Any = Field(default_factory=threading.Event)
    finished: Any = Field(default_factory=threading.Event)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        held = self.i == 0
        for chunk in super()._stream(messages, stop, run_manager, **kwargs):
            yield chunk
            if held and not self.reached.is_set():
                self.reached.set()
                self.gate.wait(10)


def gated(tmp_path, script):
    svc, nid, _ = make(tmp_path, [])
    fake = Gated(script=list(script), strict=True)
    svc.get_model = lambda: fake
    return svc, nid, fake


# ---- 停止和断线 ----


def test_stop_while_the_model_is_talking_frees_the_session_at_once_and_changes_nothing(tmp_path):
    svc, nid, fake = gated(tmp_path, [ai_message("我先说一段很长的话", EDIT), ai_message("第二句的回复")])
    sid = chat_session(svc, nid, "world")
    events = chat_send(svc, nid, "world", "改总纲")
    assert next(events)["event"] == "thinking"
    first = next(events)
    assert first["event"] == "token" and fake.reached.wait(5)
    assert svc.chat.stop(nid, sid) == {"stopped": True, "busy": False}
    assert names(list(events))[-2:] == ["stopped", "done"]
    history = svc.chat.history(nid, sid)
    assert roles(history) == ["user", "assistant", "stopped"] and not history["busy"]
    assert history["messages"][1]["text"] == first["data"]["text"]  # 停之前说出来的字留着
    fake.i = 1  # 第一次的脚本已经用过
    assert "".join(e["data"]["text"] for e in say(svc, nid, "接着说") if e["event"] == "token") == "第二句的回复"
    fake.gate.set()  # 被停掉的那次这时才醒过来：不许再改库、不许写记忆
    time.sleep(0.5)
    assert doc_text(tmp_path, nid) == "原来的总纲"
    assert roles(svc.chat.history(nid, sid)) == ["user", "assistant", "stopped", "user", "assistant"]


def test_stop_while_a_tool_is_working_waits_for_it_and_then_ends(tmp_path, monkeypatch):
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT), ai_message("改好了", SECOND_EDIT)], strict=True)
    sid = chat_session(svc, nid, "world")
    working, release = threading.Event(), threading.Event()
    real = changes.apply_write

    def slow(*args, **kwargs):
        working.set()
        release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(changes, "apply_write", slow)
    events = chat_send(svc, nid, "world", "改总纲")
    assert next(events)["event"] == "thinking"
    next(events)  # working
    assert working.wait(5)
    assert svc.chat.stop(nid, sid) == {"stopped": True, "busy": True}
    assert svc.chat.history(nid, sid)["busy"] is True
    release.set()
    assert names(list(events)) == ["changed", "stopped", "done"]
    assert len(fake.seen) == 1  # 不再调模型
    assert roles(svc.chat.history(nid, sid)) == ["user", "changed", "stopped"]


def test_no_tool_runs_after_stop():
    ctx = chat_tools.ChatToolContext(None, "n", {}, frozenset({"s1"}), may_act=lambda: False)
    for tool in chat_tools.build_tools(ctx):
        text, events = tool.func()
        assert "没有执行" in text and events == []


def test_disconnecting_does_not_stop_the_reply(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("我来改一下总纲", EDIT), ai_message("改好了")], strict=True)
    events = chat_send(svc, nid, "world", "改总纲")
    assert next(events)["event"] == "thinking"
    next(events)
    events.close()  # 客户端换页面
    idle(svc, nid)
    assert doc_text(tmp_path, nid) == "改后的总纲"
    assert roles(chat_history(svc, nid)) == ["user", "assistant", "changed", "assistant"]


def test_stop_over_http_and_when_nothing_is_running(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    sid = chat_session(svc, nid, "world")
    response = TestClient(create_app(svc)).post(f"/api/novels/{nid}/chat/{sid}/stop")
    assert response.json() == {"stopped": False, "busy": False}


# ---- 问题卡 ----


def test_only_one_card_per_turn(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", ASK_QUESTION, ASK_QUESTION), ai_message("好")], strict=True)
    assert names(say(svc, nid, deduce=True))[-2:] == ["card", "done"]
    done = list(chat_answer(svc, nid, "world", {"skip": True}, deduce=True))
    assert names(done)[-1] == "done"
    results = [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage)]
    assert any("一次只能弹一张" in r for r in results) and chat_history(svc, nid, deduce=True)["pending"] is None


def test_a_session_already_stuck_with_two_cards_can_be_answered(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION, ASK_QUESTION), ai_message("好")], strict=True)
    with monkeypatch.context() as old:  # 旧代码没有"一轮一张"：两张卡同时停住
        old.setattr(chat_tools, "_first_ask", lambda messages, call_id: True)
        say(svc, nid, deduce=True)
    assert names(list(chat_answer(svc, nid, "world", {"skip": True}, deduce=True)))[-1] == "done"
    assert chat_history(svc, nid, deduce=True)["pending"] is None


def test_saying_something_while_a_card_waits_skips_the_card(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT, ASK_QUESTION), ai_message("好，聊别的")], strict=True)
    say(svc, nid, deduce=True)
    events = say(svc, nid, "不理你的卡，说点别的", deduce=True)
    assert names(events)[-1] == "done"
    history = chat_history(svc, nid, deduce=True)
    assert history["pending"] is None
    assert roles(history) == ["user", "changed", "asked", "user", "assistant"]
    assert history["messages"][2]["data"]["skipped"] is True


def test_a_card_tool_skipped_by_stop_leaves_no_asked_line(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("好")], strict=True)
    monkeypatch.setattr(RunningReply, "start_tool", lambda self: False)  # 工具执行前已经点了停止
    say(svc, nid)
    assert roles(chat_history(svc, nid)) == ["user", "assistant"]


def test_history_keeps_the_question_and_the_answer(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("好")])
    say(svc, nid, deduce=True)
    list(chat_answer(svc, nid, "world", {"answers": {"q1": {"choices": ["孤儿"], "text": ""}}}, deduce=True))
    [asked] = [m for m in chat_history(svc, nid, deduce=True)["messages"] if m.get("event") == "asked"]
    assert asked["data"]["questions"] == ["主角什么出身？"]
    assert asked["data"]["answers"] == ["主角什么出身？：孤儿"] and asked["data"]["skipped"] is False


def test_the_new_card_page_has_no_directions_or_beats(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])

    scope = f"volume:{plan.first_volume(tmp_path, nid)}"
    here = {t.name for t in usable_tools(svc.chat._tool_context(nid, Page(scope, new_card=True)))}
    assert not here & {"propose_directions", "propose_beats"}
    say(svc, nid, "提几个方向", scope=scope, new_card_page=True)
    assert "新故事卡" in fake.seen[0][-1].content


# ---- 重试、空回复、撤销状态 ----


def test_retry_continues_from_the_recorded_message(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT)], strict=True)
    assert names(say(svc, nid, "改总纲"))[-1] == "error"  # 改完之后脚本用尽：模型报错
    fake.script.append(ai_message("改好了"))
    fake.i = 1
    assert names(say(svc, nid, "改总纲", retry=True))[-1] == "done"
    history = chat_history(svc, nid)
    assert users(history) == ["改总纲"] and roles(history) == ["user", "changed", "assistant"]
    assert [m for m in fake.seen[-1] if isinstance(m, ToolMessage)]  # 已经做过的那步模型看得到，不会重做
    fake.script.append(ai_message("又一次"))
    say(svc, nid, "改总纲", retry=True)  # 那句话已经答完了：当新的一句
    assert users(chat_history(svc, nid)) == ["改总纲", "改总纲"]


def test_an_empty_reply_is_reported_and_retry_does_not_duplicate(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message(""), ai_message("这次有话了")], strict=True)
    events = say(svc, nid, "在吗")
    assert names(events) == ["error"] and "空内容" in events[-1]["data"]["message"]
    assert names(say(svc, nid, "在吗", retry=True))[-1] == "done"
    assert roles(chat_history(svc, nid)) == ["user", "assistant"]


def test_history_says_whether_a_change_can_still_be_undone(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT), ai_message("好")])
    say(svc, nid)

    def change():
        return next(m for m in chat_history(svc, nid)["messages"] if m.get("event") == "changed")["data"]

    assert change()["undoable"] is True
    changes.undo_change(tmp_path, nid, change()["change_id"], svc.categories)
    assert change()["undoable"] is False


# ---- 上下文压缩 ----


def small_limits(monkeypatch):
    monkeypatch.setattr(compress, "COMPRESS_AT", 600)
    monkeypatch.setattr(compress, "KEEP_RECENT", 0)


def filler(n):
    return [HumanMessage(f"第{i}句" + "长" * 200, id=f"h{i}") for i in range(n)]


def test_context_for_summarizes_old_turns_once_and_caches_it(monkeypatch):
    calls = []

    def summarize(text):
        calls.append(text)
        return "摘要甲"

    messages = filler(2)
    out, cache = compress.context_for(messages, None, summarize)
    assert out == messages and cache is None and calls == []
    messages = filler(6)
    monkeypatch.setattr(compress, "COMPRESS_AT", 600)
    monkeypatch.setattr(compress, "KEEP_RECENT", 450)
    out, cache = compress.context_for(messages, None, summarize)
    assert cache == {"text": "摘要甲", "upto": "h3", "material": "", "forget_upto": "h4"} and len(out) == 2
    assert "摘要甲" in out[0].content and "第4句" in out[0].content
    assert messages[4].content.startswith("第4句")  # 原消息没被改
    again, new = compress.context_for(messages, cache, summarize)
    assert again == out and new is None and len(calls) == 1


def test_a_long_chat_is_compressed_but_history_stays_complete(tmp_path, monkeypatch):
    small_limits(monkeypatch)
    svc, nid, fake = make(
        tmp_path, [ai_message("回一"), ai_message("定了：主角叫罗兰"), ai_message("回二")], strict=True
    )
    say(svc, nid, "主角叫罗兰" + "。" * 600)
    events = say(svc, nid, "第二句")
    assert "context_summarized" in names(events)
    last = fake.seen[-1]
    assert len(last) == 2 and "更早的对话（已压缩成摘要）" in last[1].content and "主角叫罗兰" in last[1].content
    assert "作者：主角叫罗兰" in fake.seen[1][-1].content  # 总结用的是作者原话
    history = chat_history(svc, nid)
    traced = tmp_path / nid / "轨迹" / f"{chat_session(svc, nid, 'world')}.jsonl"  # 压缩那次也记在对话自己的轨迹里
    roles_traced = [json.loads(x)["role"] for x in traced.read_text(encoding="utf-8").splitlines()]
    assert roles_traced == ["chat_world", "chat_summary", "chat_world"]
    assert history["context_summarized"] is True and len(users(history)) == 2
    assert roles(history) == ["user", "assistant", "user", "assistant"]


def test_when_the_summary_fails_only_recent_turns_are_sent(tmp_path, monkeypatch):
    small_limits(monkeypatch)
    svc, nid, fake = make(tmp_path, [ai_message("回一"), ai_message(""), ai_message("回二")], strict=True)
    say(svc, nid, "很长的第一句" + "。" * 600)
    assert names(say(svc, nid, "第二句"))[-1] == "done"  # 总结返回空：当失败
    assert len(fake.seen[-1]) == 2 and "很长的第一句" not in fake.seen[-1][1].content
    assert chat_history(svc, nid)["context_summarized"] is False


# ---- 力量体系三层 ----


def three_levels(root, nid):
    [system] = abilities.get_abilities(root, nid)["systems"]
    assert [x["name"] for x in system["layers"]] == ["途径", "序列"]
    [path] = system["items"]
    assert path["name"] == "御雷人" and path["range"] is None
    assert [re.match(r"序列(\d)", c["name"])[1] for c in path["children"]] == list("987654321")
    assert all(c["range"] is None for c in path["children"])


def test_chat_proposal_with_named_levels_lands_as_three_levels(tmp_path):
    levels = [{"name": f"序列{n}（待定）", "text": "（待定）"} for n in range(9, 0, -1)]
    data = {
        "name": "超凡序列",
        "layers": [{"name": "途径"}, {"name": "序列"}],
        "items": [{"name": "御雷人", "children": levels}],
    }
    call = (
        "propose_abilities",
        {"summary": "搭序列", "ops": [{"op": "add", "parent": "root", "kind": "system", "data": data}]},
    )
    svc, nid, _ = make(tmp_path, [ai_message("", call), ai_message("提好了")])

    real = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
    svc = Service(tmp_path, svc.get_model, real, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    leave_opening(svc, nid)
    say(svc, nid, "主角是御雷人序列")
    ability_proposal.accept(tmp_path, nid, svc.categories)
    three_levels(tmp_path, nid)


def test_stamps_are_strictly_increasing_even_when_the_clock_has_not_ticked():
    made = [stamp() for _ in range(500)]
    assert made == sorted(set(made))


# ---- 停止要掐断模型；删书、过时的卡、空回复 ----


class Drip(FakeToolChat):
    """像真模型那样一直吐字（每 10 毫秒一个）。produced 数吐了几个，closed 说明这条流被放掉了。"""

    total: int = 500
    produced: int = 0
    closed: Any = Field(default_factory=threading.Event)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        try:
            for _ in range(self.total):
                time.sleep(0.01)
                self.produced += 1
                yield ChatGenerationChunk(message=AIMessageChunk(content="字"))
        finally:
            self.closed.set()


def dripping(tmp_path):
    """起一个正在不停吐字的回复。返回时页面已经收到过第一个字。"""
    svc, nid, _ = make(tmp_path, [])
    fake = Drip(script=[])
    svc.get_model = lambda: fake
    events = chat_send(svc, nid, "world", "说长一点")
    assert next(events)["event"] == "thinking"
    assert next(events)["event"] == "token"
    return svc, nid, fake, events


def test_stop_cuts_the_model_off_instead_of_letting_it_generate_to_the_end(tmp_path, caplog):
    svc, nid, fake, events = dripping(tmp_path)
    sid = chat_session(svc, nid, "world")
    wait_until(lambda: fake.produced >= 20)
    assert svc.chat.stop(nid, sid) == {"stopped": True, "busy": False}
    at_stop = fake.produced
    assert fake.closed.wait(2), "模型的流没有被放掉"
    time.sleep(0.3)
    assert fake.produced <= at_stop + 2 < fake.total
    assert names(list(events))[-2:] == ["stopped", "done"]
    assert roles(chat_history(svc, nid)) == ["user", "assistant", "stopped"]
    assert "cannot schedule new futures" not in caplog.text


class MeteredDrip(Drip):
    """每个字都带用量增量：第一个带输入 100，每个带输出 1。"""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        for chunk in super()._stream(messages, stop, run_manager, **kwargs):
            tokens_in = 100 if self.produced == 1 else 0
            usage = {"input_tokens": tokens_in, "output_tokens": 1, "total_tokens": tokens_in + 1}
            yield ChatGenerationChunk(message=AIMessageChunk(content=chunk.message.content, usage_metadata=usage))


def test_stopped_reply_still_records_the_usage_that_arrived(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    fake = MeteredDrip(script=[])
    svc.get_model = lambda: fake
    events = chat_send(svc, nid, "world", "说长一点")
    assert next(events)["event"] == "thinking"
    next(events)
    wait_until(lambda: fake.produced >= 5)
    svc.chat.stop(nid, chat_session(svc, nid, "world"))
    assert fake.closed.wait(2)
    wait_until(lambda: state.read_usage(tmp_path, nid))
    time.sleep(0.2)
    [row] = state.read_usage(tmp_path, nid)
    # 掐断发生在最后那一块上，它带的用量也要算进去
    assert (row["tokens_in"], row["tokens_out"]) == (100, fake.produced)


def test_the_model_guard_leaves_calls_inside_a_working_tool_alone():
    reply = RunningReply()
    guard = reply.model_guard()
    reply.start_tool()
    assert reply.request_stop() == "later"
    guard.on_chat_model_start({}, [], run_id=None)  # 工具里的调用让它做完
    guard.on_llm_new_token("字")
    other = RunningReply()
    assert other.request_stop() == "now"
    with pytest.raises(Stopped):
        other.model_guard().on_llm_new_token("字")


def test_deleting_a_book_stops_its_running_reply(tmp_path):
    svc, nid, fake, events = dripping(tmp_path)
    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists() and fake.produced < fake.total
    assert names(list(events))[-2:] == ["stopped", "done"]


def test_a_reply_that_will_not_end_blocks_deletion_with_a_message(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_agent, "_STOP_WAIT", 0.2)
    svc, nid, fake = gated(tmp_path, [ai_message("说到一半就卡住了")])
    events = chat_send(svc, nid, "world", "说吧")
    assert next(events)["event"] == "thinking"
    next(events)
    assert fake.reached.wait(5)
    for _ in range(2):  # 第一次停掉之后占位已经放了，后台线程还卡着：第二次照样要认出来
        with pytest.raises(InvalidInput, match="还在回复，稍后再删"):
            svc.delete_novel(nid)
    assert (tmp_path / nid).exists()
    monkeypatch.setattr(chat_agent, "_STOP_WAIT", 10.0)
    fake.gate.set()
    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()


def test_an_empty_reply_after_answering_a_card_is_reported(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message(""), ai_message("在的")], strict=True)
    say(svc, nid, deduce=True)
    events = list(chat_answer(svc, nid, "world", {"skip": True}, deduce=True))
    assert names(events) == ["error"] and "回答已经记下" in events[0]["data"]["message"]
    history = chat_history(svc, nid, deduce=True)
    assert history["pending"] is None and not history["busy"]
    assert names(say(svc, nid, "还在吗", deduce=True))[-1] == "done"


def test_an_answer_for_an_old_card_is_refused(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("", ASK_QUESTION), ai_message("好")])
    first = say(svc, nid, deduce=True)[-2]["data"]
    sid = chat_session(svc, nid, "world", deduce=True)
    assert chat_history(svc, nid, deduce=True)["pending"] == first
    second = say(svc, nid, "换个问法", deduce=True)[-2]["data"]  # 另一个标签页里这时又弹了一张
    assert second["interrupt_id"] != first["interrupt_id"]
    with pytest.raises(InvalidInput, match="过时"):
        svc.chat.answer(nid, sid, "world", {"skip": True}, interrupt_id=first["interrupt_id"])
    assert chat_history(svc, nid, deduce=True)["pending"] == second
    done = list(svc.chat.answer(nid, sid, "world", {"skip": True}, interrupt_id=second["interrupt_id"]))
    assert names(done)[-1] == "done"


def test_cards_passed_by_a_message_are_kept_in_history_and_hidden_from_the_model(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    record = {"key": "directions:1", "title": "AI 提了三个方向", "lines": ["入山：拜师", "选项：选这个"]}
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/chat/{chat_session(svc, nid, 'world')}"
    body = {"page_scope": "world", "text": "先聊别的", "passed": [record]}
    assert client.post(url, json=body).status_code == 200
    assert client.get(url).json()["messages"][0]["passed"] == [record]
    assert "入山：拜师" not in str([m.content for m in fake.seen[-1]])
    too_long = {**record, "lines": ["长" * 2001]}
    assert client.post(url, json={**body, "passed": [too_long]}).status_code == 422


@pytest.mark.parametrize(
    "asked, shown",
    [
        (ASK_QUESTION, lambda card: card["card"]["questions"][0]["options"]),
        (
            ("ask_user", {"type": "confirm", "text": "进整卷？", "primary_label": "进", "primary_action": "dismiss"}),
            lambda card: [card["primary"]["label"], card["secondary"]["label"]] == ["进", "先看看"],
        ),
    ],
)
def test_a_card_passed_by_talking_keeps_its_choices_in_history(tmp_path, asked, shown):
    svc, nid, _ = make(tmp_path, [ai_message("", asked), ai_message("好")], strict=True)
    say(svc, nid, deduce=True)
    say(svc, nid, "说点别的", deduce=True)
    [found] = [m for m in chat_history(svc, nid, deduce=True)["messages"] if m.get("event") == "asked"]
    assert shown(found["data"]["card"])
