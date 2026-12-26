"""DeepSeek 的思考：看本机假服务真正收到的请求体。官方规矩见 llm/deepseek.py。"""

import json
import threading
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer

import builders
import pytest
from conftest import chat_history, chat_send, chat_session, session_rows
from fake_models import FakeModels
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_deepseek import ChatDeepSeek
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform import stopping
from novel_platform.chat.memory import stopped_message
from novel_platform.llm.providers import find
from novel_platform.llm.usage import UsageHandler
from novel_platform.service import Service
from novel_platform.storage import state

KEY = SecretStr("sk-test-1234567890-abcd")
USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 30,
    "total_tokens": 130,
    "completion_tokens_details": {"reasoning_tokens": 20},
}
TOOL = {"type": "function", "function": {"name": "look", "description": "看", "parameters": {"type": "object"}}}
CALL = {"name": "look", "args": {}, "id": "c1", "type": "tool_call"}
CALL_SENT = {"index": 0, "id": "c1", "type": "function", "function": {"name": "look", "arguments": "{}"}}


@pytest.fixture
def server():
    """本机假 DeepSeek：照 replies 的顺序，一次请求回一条（要流式就拆成小块）；got 是收到的请求体。"""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            http.raw.append(self.rfile.read(int(self.headers["content-length"])).decode())
            body = json.loads(http.raw[-1])
            http.got.append(body)
            message = http.replies.pop(0) if http.replies else {"content": "好"}
            whole = {"id": "x", "object": "chat.completion", "created": 1, "model": "deepseek-flash"}
            self.send_response(200)
            self.send_header("content-type", "text/event-stream" if body.get("stream") else "application/json")
            self.end_headers()
            if not body.get("stream"):
                choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", **message}}
                self.wfile.write(json.dumps({**whole, "choices": [choice], "usage": USAGE}).encode())
                return
            letters = [{k: c} for k in ("reasoning_content", "content") for c in message.get(k) or ""]
            calls = [{"tool_calls": message["tool_calls"]}] if "tool_calls" in message else []
            deltas = [{"role": "assistant", "content": None, "reasoning_content": ""}, *letters, *calls]
            chunks = [{"choices": [{"index": 0, "delta": d}]} for d in deltas] + [{"choices": [], "usage": USAGE}]
            for chunk in chunks:
                line = json.dumps({**whole, "object": "chat.completion.chunk", **chunk})
                self.wfile.write(f"data: {line}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    http.url, http.replies, http.got, http.raw = f"http://127.0.0.1:{http.server_port}", [], [], []
    yield http
    http.shutdown()
    http.server_close()


def deepseek(server, effort):
    return find("deepseek").build("deepseek-flash", KEY, server.url, effort)


def thoughts(body) -> list:
    """请求里每条 AI 消息带的思考；没有这一项是 None。"""
    return [m.get("reasoning_content") for m in body["messages"] if m["role"] == "assistant"]


def history() -> list:
    return [
        HumanMessage("看看"),
        AIMessage("", tool_calls=[CALL], additional_kwargs={"reasoning_content": "先看设定"}),
        ToolMessage("设定", tool_call_id="c1"),
        AIMessage("换别家说的"),
        HumanMessage("再来"),
        stopped_message("说到一半"),
        HumanMessage("接着说"),
    ]


def test_a_whole_talk_keeps_its_thoughts_across_the_session_file(tmp_path, server):
    svc = Service(tmp_path, FakeModels(lambda: deepseek(server, "")))
    nid = builders.book(svc.root, "")
    sid = chat_session(svc, nid)
    server.replies = [{"content": "老回复"}]
    list(chat_send(svc, nid, "lines", "你好"))

    thinking = Service(tmp_path, FakeModels(lambda: deepseek(server, "high")))
    server.replies = [
        {"reasoning_content": "先查一下", "tool_calls": [CALL_SENT]},
        {"reasoning_content": "查完了", "content": "新回复"},
    ]
    events = list(thinking.chat.send(nid, sid, "lines", "查一下"))
    assert "".join(e["data"]["text"] for e in events if e["event"] == "token") == "新回复"

    again = Service(tmp_path, FakeModels(lambda: deepseek(server, "max")))
    list(again.chat.send(nid, sid, "lines", "继续"))
    assert [thoughts(b) for b in server.got] == [[], [""], ["", "先查一下"], ["", "先查一下", "查完了"]]
    assert [b["thinking"]["type"] for b in server.got] == ["disabled", "enabled", "enabled", "enabled"]
    assert [b.get("reasoning_effort") for b in server.got] == [None, "high", "high", "max"]

    said = [m["text"] for m in chat_history(svc, nid)["messages"] if m["role"] == "assistant"]
    assert said == ["老回复", "新回复", "好"]
    rows = [r for r in session_rows(svc.root, nid, sid) if r["kind"] == "request"]
    assert [r.get("thinking", "") for r in rows] == ["", "先查一下", "查完了", ""]


@pytest.mark.parametrize("stoppable", [False, True])
def test_a_reply_not_streamed_keeps_its_thought_too(server, stoppable):
    """后台的活能被叫停，走的是异步那条路。"""
    server.replies = [{"content": None, "reasoning_content": "想过", "tool_calls": [CALL_SENT]}]
    model, said = deepseek(server, "low").bind_tools([TOOL]), [HumanMessage("看看")]

    def twice():
        reply = stopping.invoke(model, said, {})
        stopping.invoke(model, [*said, reply, ToolMessage("设定", tool_call_id="c1")], {})

    if stoppable:
        with stopping.stop_on(threading.Event()):
            twice()
    else:
        twice()
    assert thoughts(server.got[1]) == ["想过"]


def test_every_old_reply_carries_the_field_when_tools_are_sent(server):
    model = deepseek(server, "high")
    model.bind_tools([TOOL]).invoke(history())
    model.invoke(history())
    assert [thoughts(b) for b in server.got] == [["先看设定", "", ""], [None, None, None]]


@pytest.mark.parametrize("effort", ["", "none"])
def test_not_thinking_sends_exactly_what_the_library_sends(server, effort):
    plain = ChatDeepSeek(
        model="deepseek-flash",
        api_key=KEY,
        base_url=server.url,
        stream_usage=True,
        extra_body={"thinking": {"type": "disabled"}},
    )
    never_thought = [m for m in history() if "reasoning_content" not in m.additional_kwargs and m.type != "tool"]
    for model in (plain, deepseek(server, effort)):
        model.invoke(never_thought)
        model.bind_tools([TOOL]).invoke(never_thought)
        list(model.bind_tools([TOOL]).stream(never_thought))
    assert server.raw[:3] == server.raw[3:]


def test_thoughts_already_in_the_talk_go_back_after_thinking_is_turned_off(server):
    """官方的规矩只看带没带工具，没说关了思考就可以不发。"""
    deepseek(server, "").bind_tools([TOOL]).invoke(history())
    assert thoughts(server.got[0]) == ["先看设定", None, None]


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", "gpt-6-luna"), ("qwen", "qwen-plus"), ("google", "gemini-3.6-flash"), ("claude", "claude-opus-5-6")],
)
def test_other_providers_never_get_the_thoughts(server, provider, model):
    with suppress(Exception):  # 假服务回的是 DeepSeek 的格式，只看发出去的
        find(provider).build(model, KEY, server.url, "").bind_tools([TOOL]).invoke(history())
    assert "换别家说的" in json.dumps(server.got[0], ensure_ascii=False)
    assert "先看设定" not in json.dumps(server.got[0], ensure_ascii=False)


def test_thinking_tokens_count_as_output(tmp_path, server):
    nid = builders.book(tmp_path, "")
    model = deepseek(server, "high")
    for call in (model.invoke, lambda *a, **k: list(model.stream(*a, **k))):
        call("你好", config={"callbacks": [UsageHandler(tmp_path, nid)]})
    rows = state.read_usage(tmp_path, nid)
    assert [(r["tokens_in"], r["tokens_out"], r["tokens_think"]) for r in rows] == [(100, 30, 20)] * 2


@pytest.mark.parametrize("model", ["deepseek-flash", "deepseek-v4-pro"])
def test_the_levels_are_the_official_ones(model):
    assert find("deepseek").facts(model).efforts == ("none", "low", "high", "max")
