"""叫停真的模型对象（服务商换成本机的假服务）：干活的线程马上醒，和服务商的连接当场断开，不留任务。
停在等首字、停在逐字输出中间、非流式调用等回复，三种都测。"""

import asyncio
import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from langchain_core.messages import HumanMessage
from langchain_deepseek import ChatDeepSeek
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform import stopping
from novel_platform.llm import client as llm
from novel_platform.llm.providers import find

_OPENAI_CHUNK = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m"}
_OPENAI_CHUNK["choices"] = [{"index": 0, "delta": {"role": "assistant", "content": "字"}, "finish_reason": None}]
_GEMINI_CHUNK = {"candidates": [{"content": {"role": "model", "parts": [{"text": "字"}]}, "index": 0}]}
_CLAUDE_START = {"type": "message_start", "message": {"id": "x", "type": "message", "role": "assistant"}}
_CLAUDE_START["message"] |= {"model": "m", "content": [], "stop_reason": None, "stop_sequence": None}
_CLAUDE_START["message"] |= {"usage": {"input_tokens": 1, "output_tokens": 1}}
_CLAUDE_BLOCK = {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}
_CLAUDE_CHUNK = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "字"}}
OPTIONS = {"model": "m", "api_key": "x", "timeout": 60, "max_retries": 1}
MODELS = {
    "openai": lambda url: ChatOpenAI(base_url=f"{url}/v1", **OPTIONS),
    "deepseek": lambda url: ChatDeepSeek(api_base=f"{url}/v1", **OPTIONS),
    "gemini": lambda url: ChatGoogleGenerativeAI(base_url=url, **OPTIONS),
    "claude": lambda url: find("claude").build("claude-opus-5-6", SecretStr("x"), url),
}


class Provider(ThreadingHTTPServer):
    """收下请求后一直不回（talks 为假），或一直逐块往外发。connected 是还连着的请求数。"""

    daemon_threads = True
    talks = False
    connected = 0
    asked = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _hung_up(self) -> bool:
        ready, _, _ = select.select([self.connection], [], [], 0.02)
        try:
            return bool(ready) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _send(self, event: dict) -> None:
        name = f"event: {event['type']}\r\n" if "type" in event else ""  # 只有 Claude 的事件有名字
        self.wfile.write(f"{name}data: {json.dumps(event)}\r\n\r\n".encode())

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["content-length"]))
        first, chunk = [], _GEMINI_CHUNK if "enerateContent" in self.path else _OPENAI_CHUNK
        if self.path.endswith("/messages"):
            first, chunk = [_CLAUDE_START, _CLAUDE_BLOCK], _CLAUDE_CHUNK
        self.server.connected += 1
        self.server.asked += 1
        try:
            if self.server.talks:
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for event in first:
                    self._send(event)
            while not self._hung_up():
                if self.server.talks:
                    self._send(chunk)
        except OSError:
            pass
        finally:
            self.server.connected -= 1


@pytest.fixture
def provider():
    server = Provider(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _until(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "等了太久"
        time.sleep(0.005)


@pytest.mark.parametrize("when", ["等首字", "逐字中", "非流式"])
@pytest.mark.parametrize("name", MODELS)
def test_stopping_a_real_model_object_hangs_up_at_once(provider, name, when):
    provider.talks = when == "逐字中"
    model, messages = MODELS[name](provider.url), [HumanMessage("写")]
    signal, got, outcome = threading.Event(), [], []

    def work() -> None:
        try:
            with stopping.stop_on(signal):
                if when == "非流式":
                    llm.invoke_text(model, messages, tags=[])
                for text in llm.stream_text(model, messages, tags=[]):
                    got.append(text)
        except BaseException as exc:
            outcome.append(exc)

    worker = threading.Thread(target=work)
    worker.start()
    _until(lambda: outcome or (len(got) >= 3 if provider.talks else provider.asked))
    began = time.monotonic()
    signal.set()
    worker.join(5)
    assert [type(exc) for exc in outcome] == [stopping.Stopped], outcome
    assert time.monotonic() - began < 2
    _until(lambda: provider.connected == 0)  # 服务商那边看到连接断了
    _until(lambda: not asyncio.all_tasks(stopping._model_loop()))
    assert provider.asked == 1  # 停了就是停了，不重试


@pytest.mark.parametrize("name", MODELS)
def test_giving_up_a_stream_halfway_also_hangs_up(provider, name):
    provider.talks = True
    with stopping.stop_on(threading.Event()):
        texts = llm.stream_text(MODELS[name](provider.url), [HumanMessage("写")], tags=[])
        assert next(texts) == "字"
        texts.close()
    _until(lambda: provider.connected == 0)
