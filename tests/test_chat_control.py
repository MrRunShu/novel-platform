"""聊天的控制和记录：停止与断线、问题卡不挡路、重试和空回复、历史还原、上下文压缩、排查轨迹、力量体系三层结构。"""

import json
import re
import threading
import time
from typing import Any

import pytest
from conftest import FakeToolChat, GUIDE, PLAN_GUIDE, ai_message, chat_history, chat_send, chat_session, plan_reply
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage
from pydantic import Field
from test_chat import ASK_QUESTION, DOC, EDIT, doc_text, make, new_card, say

from novel_platform.app import create_app
from novel_platform.chat import compress
from novel_platform.chat import tools as chat_tools
from novel_platform.chat.agent import Page
from novel_platform.errors import InvalidInput
from novel_platform.llm.client import PROMPTS_DIR, ask
from novel_platform.llm.parsing import parse_guide, split_extras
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
    return [e["event"] for e in events]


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
    assert names(say(svc, nid))[-2:] == ["card", "done"]
    sid = chat_session(svc, nid, "world")
    done = list(svc.chat.answer(nid, sid, "world", {"skip": True}))
    assert names(done)[-1] == "done"
    results = [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage)]
    assert any("一次只能弹一张" in r for r in results) and chat_history(svc, nid)["pending"] is None


def test_a_session_already_stuck_with_two_cards_can_be_answered(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION, ASK_QUESTION), ai_message("好")], strict=True)
    with monkeypatch.context() as old:  # 旧代码没有"一轮一张"：两张卡同时停住
        old.setattr(chat_tools, "_first_ask", lambda messages, call_id: True)
        say(svc, nid)
    sid = chat_session(svc, nid, "world")
    assert names(list(svc.chat.answer(nid, sid, "world", {"skip": True})))[-1] == "done"
    assert chat_history(svc, nid)["pending"] is None


def test_saying_something_while_a_card_waits_skips_the_card(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT, ASK_QUESTION), ai_message("好，聊别的")], strict=True)
    say(svc, nid)
    events = say(svc, nid, "不理你的卡，说点别的")
    assert names(events)[-1] == "done"
    history = chat_history(svc, nid)
    assert history["pending"] is None
    assert roles(history) == ["user", "changed", "asked", "user", "assistant"]
    assert history["messages"][2]["data"]["skipped"] is True


def test_history_keeps_the_question_and_the_answer(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("好")])
    say(svc, nid)
    sid = chat_session(svc, nid, "world")
    list(svc.chat.answer(nid, sid, "world", {"answers": {"q1": {"choices": ["孤儿"], "text": ""}}}))
    [asked] = [m for m in chat_history(svc, nid)["messages"] if m.get("event") == "asked"]
    assert asked["data"]["questions"] == ["主角什么出身？"]
    assert asked["data"]["answers"] == ["主角什么出身？：孤儿"] and asked["data"]["skipped"] is False


def test_a_reply_to_an_old_flow_card_is_refused(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    card = svc.start_flow(nid, "world", ["s1"])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/flows/reply?scope=world"
    response = client.post(url, json={"action": "skip", "task": card["task"], "round": card["round"] + 1})
    assert response.status_code == 400 and "过时" in response.json()["detail"]
    assert svc.pending_flow(nid, "world")["round"] == card["round"]  # 没有被跳过
    with pytest.raises(InvalidInput, match="过时"):
        svc.reply_flow(nid, "world", {"action": "skip", "task": "别的站", "round": card["round"]})
    svc.reply_flow(nid, "world", {"action": "discard", "task": card["task"], "round": card["round"]})
    assert svc.pending_flow(nid, "world") == {"pending": False}


def test_no_visible_card_means_no_card_in_context_and_no_answer_tool(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    svc.start_flow(nid, "world", ["s1"])
    say(svc, nid, "聊聊卖点", pending_card_visible=False)
    assert "待答的问题卡" not in fake.seen[0][-1].content

    def tools(visible):
        ctx = svc.chat._tool_context(nid, Page("world", card_visible=visible))
        return {t.name for t in chat_tools.build_tools(ctx)}

    assert "answer_pending_question" in tools(True) and "answer_pending_question" not in tools(False)


def test_the_new_card_page_has_no_directions_or_beats(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])

    scope = f"volume:{plan.first_volume(tmp_path, nid)}"
    here = {t.name for t in chat_tools.build_tools(svc.chat._tool_context(nid, Page(scope, new_card=True)))}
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
    assert names(events) == ["error"] and "空内容" in events[0]["data"]["message"]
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
    assert cache == {"text": "摘要甲", "upto": "h3"} and len(out) == 2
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
    assert [x["role"] for x in trace_lines(tmp_path, nid)] == ["chat_system", "chat_summary", "chat_system"]
    assert history["context_summarized"] is True and len(users(history)) == 2
    assert roles(history) == ["user", "assistant", "user", "assistant"]


def test_when_the_summary_fails_only_recent_turns_are_sent(tmp_path, monkeypatch):
    small_limits(monkeypatch)
    svc, nid, fake = make(tmp_path, [ai_message("回一"), ai_message(""), ai_message("回二")], strict=True)
    say(svc, nid, "很长的第一句" + "。" * 600)
    assert names(say(svc, nid, "第二句"))[-1] == "done"  # 总结返回空：当失败
    assert len(fake.seen[-1]) == 2 and "很长的第一句" not in fake.seen[-1][1].content
    assert chat_history(svc, nid)["context_summarized"] is False


# ---- 排查轨迹 ----


def trace_lines(tmp_path, nid):
    return [json.loads(x) for x in (tmp_path / nid / "轨迹.jsonl").read_text(encoding="utf-8").splitlines()]


def test_trace_records_chat_model_calls_tools_and_the_session(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("我改。", EDIT), ai_message("好了")], tokens=(7, 3))
    say(svc, nid, "改总纲")
    lines = trace_lines(tmp_path, nid)
    assert [x["kind"] for x in lines] == ["model", "tool", "model"]
    first, tool, second = lines
    assert first["session"] == chat_session(svc, nid, "world") and first["role"] == "chat_system"
    assert first["block"] == "聊天" and first["tokens_in"] == 7 and first["time"]
    assert "你是网文写作平台" in first["system"] and "改总纲" in first["input"][0]["text"]
    assert first["tool_calls"][0]["name"] == "edit_content" and first["reply"] == "我改。"
    assert tool["tool"] == "edit_content" and "已改" in tool["result"] and tool["args"]["new_text"] == "改后的总纲"
    assert [m["type"] for m in second["input"]] == ["tool"]  # 只记这次新带上的消息


def test_trace_records_flow_questions_and_answers_and_stop(tmp_path):
    svc, nid, fake = gated(tmp_path, [ai_message("说到一半就停")])
    svc.start_flow(nid, "world", ["s1"])
    svc.reply_flow(nid, "world", {"action": "discard"})
    sid = chat_session(svc, nid, "world")
    events = chat_send(svc, nid, "world", "嗨")
    next(events)
    svc.chat.stop(nid, sid)
    fake.gate.set()
    list(events)
    lines = trace_lines(tmp_path, nid)
    pause = next(x for x in lines if x["kind"] == "flow_pause")
    assert pause["task"] == "s1" and pause["card"]["questions"][0]["question"] == "这本书是什么题材？"
    assert next(x for x in lines if x["kind"] == "flow_reply")["reply"] == {"action": "discard"}
    assert next(x for x in lines if x["kind"] == "stop")["session"] == sid


def test_trace_records_other_model_calls_once_with_role_and_errors(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("书名")])

    ask(svc.model_for(nid), "chat_title", "第一句话", str, block="聊天起名")
    with pytest.raises(Exception):
        ask(svc.model_for(nid), "chat_title", "第二句话", str, block="聊天起名")
    good, bad = trace_lines(tmp_path, nid)
    assert good["role"] == "chat_title" and good["block"] == "聊天起名" and good["input"][0]["text"] == "第一句话"
    assert "预设响应已用完" in bad["error"] and "session" not in good


def test_trace_can_be_turned_off_rotates_and_never_breaks_the_chat(tmp_path, monkeypatch):
    svc, nid, _ = make(tmp_path, [ai_message("一"), ai_message("二"), ai_message("三")])
    monkeypatch.setenv("NOVEL_TRACE", "0")
    say(svc, nid)
    assert not (tmp_path / nid / "轨迹.jsonl").exists()
    monkeypatch.delenv("NOVEL_TRACE")
    say(svc, nid)
    monkeypatch.setattr(state, "TRACE_MAX_BYTES", 10)
    say(svc, nid)
    assert len(trace_lines(tmp_path, nid)) == 1 and (tmp_path / nid / "轨迹.1.jsonl").is_file()

    def boom(*args):
        raise OSError("盘满了")

    monkeypatch.setattr(state, "append_trace", boom)
    fresh = Service(tmp_path, lambda: FakeToolChat(script=[ai_message("照常")]), GUIDE, plan_guide=PLAN_GUIDE)
    assert names(say(fresh, nid))[-1] == "done"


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
    say(svc, nid, "主角是御雷人序列")
    ability_proposal.accept(tmp_path, nid, svc.categories)
    three_levels(tmp_path, nid)


def test_the_example_in_the_draft_prompt_is_a_valid_three_level_system(tmp_path):
    """模型会照抄提示词里的例子（上次就是抄了带 1～9 范围的一项），所以例子本身要能原样落库成三层。"""
    prompt = (PROMPTS_DIR / "worldbuild_draft.md").read_text(encoding="utf-8")
    _, extras = split_extras(prompt[prompt.index("\n【结构建议】\n{") :], ("结构建议",))
    assert '"range"' not in extras["结构建议"]
    svc = Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    patch = abilities.parse_patch({"ops": json.loads(extras["结构建议"])["ops"]})
    saved = abilities.put_abilities(tmp_path, nid, abilities.apply_patch(abilities.get_abilities(tmp_path, nid), patch))
    assert saved["systems"]
    three_levels(tmp_path, nid)


def test_a_model_call_made_inside_a_chat_tool_is_traced_once_under_its_own_role(tmp_path):
    call = ("plan_card_chapters", {})
    svc, nid, _ = make(
        tmp_path, [ai_message("", call), ai_message(plan_reply(3)), ai_message("规划好了")], tokens=(1, 1)
    )
    say(svc, nid, "拆章", scope=f"card:{new_card(tmp_path, nid)}")
    inner = [x for x in trace_lines(tmp_path, nid) if x.get("role") == "plan_chapters"]
    assert len(inner) == 1 and inner[0]["kind"] == "model" and inner[0]["block"] == "故事卡"


def test_stamps_are_strictly_increasing_even_when_the_clock_has_not_ticked():
    made = [stamp() for _ in range(500)]
    assert made == sorted(set(made))
