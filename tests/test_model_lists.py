"""模型清单自己更新：先用上次问到的，后台再问，筛掉不能写字的；打开设置不加载各家的库。服务商是本机的假 HTTP 服务，不联网。"""

import json
import os
import subprocess
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic as real_clock

import pytest
from fake_keys import MemoryKeys
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform.errors import InvalidInput
from novel_platform.llm import models as models_module
from novel_platform.llm.model_filter import for_writing
from novel_platform.llm.models import Models, Task
from novel_platform.llm.providers import ModelFacts, Provider, find
from novel_platform.storage.app_settings import SettingsStore
from novel_platform.storage.model_lists import Listed

KEY = SecretStr("sk-test-1234567890-abcd")


class Fake:
    """一家服务商的假服务：reply 是 (状态码, 回什么)，asked 是被问了几次清单；hold 给了的话，等它放行才回。"""

    def __init__(self):
        self.reply, self.asked, self.hold, self.arrived = (200, {"data": []}), 0, None, threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.endswith("/key"):
                    status, body = 200, {}
                else:
                    fake.asked += 1
                    status, body = fake.reply
                    fake.arrived.set()
                    if fake.hold:
                        fake.hold.wait(10)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def lists(self, *items):
        """OpenAI 那种清单；一项是名字，或者名字之外还有别的的字典。"""
        self.reply = (200, {"data": [{"id": x} if isinstance(x, str) else x for x in items]})


@pytest.fixture
def fake():
    it = Fake()
    yield it
    it.http.shutdown()
    it.http.server_close()


class Home:
    """一台电脑上的软件。start() 是（再）启动一次；later() 让时间过去。"""

    def __init__(self, folder, monkeypatch):
        self.folder, self.file = folder, folder / "model_lists.json"
        self._skipped = 0
        monkeypatch.setattr(models_module.time, "monotonic", lambda: real_clock() + self._skipped)
        self.keys = MemoryKeys()

    def start(self, *providers) -> Models:
        store = SettingsStore(self.folder / "s.json", self.keys)
        return Models(store, providers) if providers else Models(store)

    def later(self, seconds: float = 601):
        self._skipped += seconds


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def rows(models, provider: str) -> dict[str, dict]:
    [view] = [p for p in models.overview()["providers"] if p["id"] == provider]
    return {m["name"]: m for m in view["models"]}


def new(models, provider: str) -> list[str]:
    """清单上问到的，不算内置的。"""
    return [name for name, m in rows(models, provider).items() if not m["built_in"]]


def gone(models) -> list[str]:
    return [name for name, m in rows(models, "deepseek").items() if m["gone"]]


def test_connecting_keeps_the_list_it_already_asked_for(home, fake):
    fake.lists("b", "a")
    models = home.start()
    models.connect("custom", KEY, fake.url)
    assert new(models, "custom") == ["b", "a"]  # 先后照服务商给的
    models.refresh("custom")
    assert fake.asked == 1


def test_a_provider_is_asked_again_only_after_ten_minutes(home, fake):
    fake.lists("a")
    models = home.start()
    models.connect("custom", KEY, fake.url)
    fake.lists("a", "新的")
    home.later(590)
    models.refresh("custom")
    assert (fake.asked, new(models, "custom")) == (1, ["a"])
    home.later(11)
    models.refresh("custom")
    models.refresh("custom")
    assert (fake.asked, new(models, "custom")) == (2, ["a", "新的"])
    with pytest.raises(InvalidInput, match="尚未连接"):
        models.refresh("openai")


def test_the_last_list_is_there_after_a_restart_without_asking(home, fake):
    fake.lists({"id": "a", "context_length": 5000, "reasoning": {"supported_efforts": ["high", "low", "xhigh"]}})
    home.start().connect("custom", KEY, fake.url)
    again = home.start()
    row = rows(again, "custom")["a"]
    assert (row["context"], row["efforts"], fake.asked) == (5000, ("low", "high", "xhigh"), 1)
    assert '"a"' not in (home.folder / "s.json").read_text(encoding="utf-8")  # 没混进设置文件


@pytest.mark.parametrize("text", ["{", "[1]", '{"listed": {"custom": [{"没有": 1}]}}', "\x00"])
def test_a_broken_list_file_is_the_same_as_none(home, fake, text):
    fake.lists("a")
    home.start().connect("custom", KEY, fake.url)
    home.file.write_text(text, encoding="utf-8")
    again = home.start()
    assert new(again, "custom") == []
    again.refresh("custom")
    assert new(again, "custom") == ["a"]


def test_starting_does_not_read_the_lists(home, fake, monkeypatch):
    fake.lists("deepseek-flash")
    home.start().connect("deepseek", KEY, fake.url)
    monkeypatch.setattr("novel_platform.storage.files.read_json", lambda path: pytest.fail("启动时读了清单"))
    assert home.start().default_name() == "DeepSeek · deepseek-flash"


def test_when_asking_fails_the_last_list_stays(home, fake):
    fake.lists("a", "deepseek-flash", "deepseek-v4-pro")
    models = home.start()
    models.connect("deepseek", KEY, fake.url)
    for reply in [(500, {}), (401, {}), (404, {}), (200, {"data": "x"})]:
        fake.reply = reply
        home.later()
        models.refresh("deepseek")
        assert (new(models, "deepseek"), gone(models)) == (["a"], [])


def test_a_withdrawn_built_in_is_said_so_only_when_the_list_was_really_got(home, fake):
    fake.lists("deepseek-flash", "deepseek-v4-pro-20260910")  # 只列了带日期的，不带日期的照样能用
    models = home.start()
    models.connect("deepseek", KEY, fake.url)
    models.store.set_default("deepseek", "deepseek-flash")
    assert gone(models) == []
    fake.lists("deepseek-v4-pro")
    home.later()
    models.refresh("deepseek")
    assert gone(models) == ["deepseek-flash"]
    assert models.info(Task.CHAT).model == "deepseek-flash"  # 不替他换
    assert gone(home.start()) == []  # 重开以后还没问过
    fake.reply = (500, {})
    home.later()
    models.refresh("deepseek")
    assert gone(models) == []


def test_an_answer_that_comes_after_a_change_is_thrown_away(home, fake):
    fake.lists("旧的")
    models = home.start()
    models.connect("custom", KEY, fake.url)
    home.later()
    fake.hold = threading.Event()
    fake.arrived.clear()
    worker = threading.Thread(target=models.refresh, args=("custom",))
    worker.start()
    assert fake.arrived.wait(10)
    models.disconnect("custom")
    fake.hold.set()
    worker.join(10)
    assert new(models, "custom") == [] and "旧的" not in home.file.read_text(encoding="utf-8")


def test_what_the_user_kept_stays_even_when_filtered_or_gone(home, fake):
    fake.lists("a", "fav-image", "used-2026-01-02", "used")
    models = home.start()
    models.connect("custom", KEY, fake.url)
    models.store.set_favorite("custom", "fav-image", True)
    models.store.put_model("custom", "my-embedding", 9000)
    models.store.assign("chat", "custom", "used-2026-01-02")
    assert new(models, "custom") == ["my-embedding", "fav-image", "used-2026-01-02", "a", "used"]
    models.store.put_model("custom", "used", 7000)  # 清单上也有的：填了长度，位置不动
    row = rows(models, "custom")["used"]
    assert new(models, "custom")[-1] == "used" and (row["own"], row["context"]) == (True, 7000)


# ---- 长度和思考强度 ----


def test_the_library_is_asked_only_for_what_the_list_did_not_say(home, fake, monkeypatch):
    asked, real = [], Provider.facts
    monkeypatch.setattr(Provider, "facts", lambda self, name: asked.append(name) or real(self, name))
    mine = Provider("p", "P", find("custom").interface, fake.url, (("内置", ModelFacts(100, ("low",))),))
    full = {"id": "说全了", "context_length": 5, "reasoning": {"supported_efforts": ["high"]}}
    fake.lists("内置", full, "gpt-5", "谁也不知道")
    models = home.start(mine)
    models.connect("p", KEY)
    models.look_up()
    assert asked == ["内置"]  # 只是列着的不查
    models.store.assign("chat", "p", "说全了", "high")
    assert (models.info(Task.CHAT).context, models.get(Task.CHAT).reasoning_effort) == (5, "high")
    assert "说全了" not in asked
    models.store.assign("chat", "p", "gpt-5", "low")
    assert (models.info(Task.CHAT).context, models.info(Task.CHAT).effort) == (272_000, "low")
    models.store.assign("chat", "p", "谁也不知道", "low")
    assert (models.info(Task.CHAT).context, models.info(Task.CHAT).effort) == (None, "")


def test_settings_show_what_was_looked_up_before_and_check_again_once_per_start(home, fake, monkeypatch):
    fake.lists("deepseek-flash", "deepseek-v4-pro")
    models = home.start()
    models.connect("deepseek", KEY, fake.url)
    models.store.set_default("deepseek", "deepseek-flash", "low")
    row, using = rows(models, "deepseek")["deepseek-flash"], models.overview()["default"]["using"]
    assert (row["context"], row["unchecked"], using["context"]) == (None, True, None)
    models.look_up()
    row = rows(models, "deepseek")["deepseek-flash"]
    assert row["context"] and row["efforts"] and not row["unchecked"]

    again = home.start()
    monkeypatch.setattr(Provider, "facts", lambda self, name: pytest.fail("读设置时查了资料"))
    using = again.overview()["default"]["using"]
    assert (using["context"], using["effort"]) == (row["context"], "low")
    assert rows(again, "deepseek")["deepseek-flash"]["unchecked"]  # 库可能更新过，这次启动还要对一遍


_READ_ONCE = """
import sys, tempfile
from pathlib import Path
import this_copy
this_copy.check()
from fake_keys import MemoryKeys
from fastapi.testclient import TestClient
from pydantic import SecretStr
from novel_platform.app import create_app
from novel_platform.llm.models import Models
from novel_platform.service import Service
from novel_platform.storage.app_settings import SettingsStore

LIBRARIES = {"langchain_deepseek", "langchain_google_genai", "langchain_anthropic", "langchain_openai"}
root = Path(sys.argv[1])
store = SettingsStore(root / "s.json", MemoryKeys())
for provider in ("deepseek", "google"):
    store.connect(provider, SecretStr("sk-test-1234567890-abcd"))
store.set_default("google", "gemini-3.6-flash", "high")
http = TestClient(create_app(Service(root / "books", Models(store))))
view = http.get("/api/settings").json()
print(sum(p["connected"] for p in view["providers"]), sorted(LIBRARIES & set(sys.modules)))
view = http.post("/api/settings/look-up").json()
print(view["default"]["using"]["effort"], sorted(LIBRARIES & set(sys.modules)))
"""


def test_reading_the_settings_loads_no_provider_library(tmp_path):
    here = Path(__file__).parent
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(here.parent / "src"), str(here)]), "PYTHONUTF8": "1"}
    done = subprocess.run(
        [sys.executable, "-c", _READ_ONCE, str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env=env,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    read, looked = done.stdout.splitlines()
    assert read == "2 []"
    assert looked.startswith("high ") and "langchain_google_genai" in looked  # 查的时候才加载，说明上一行没量错


# ---- 筛 ----

_KEPT = {
    "openai": ["gpt-6-sol", "gpt-4o-search-preview", "gpt-5-codex", "o3", "chatgpt-4o-latest", "gpt-4-1106-preview"],
    "google": ["gemini-3.6-flash", "gemma-4-31b-it", "gemini-flash-latest"],
    "qwen": ["qwen-plus", "qwen-vl-max", "qwen-omni-turbo", "qwen-plus-latest", "qwen-long"],
    "zhipu": ["glm-4.7", "glm-4v", "charglm-4"],
    "custom": ["imagenary-7b", "wan-story", "live-action", "deepseek-r1:14b", "moonshot-v1-8k-vision-preview"],
}
_DROPPED = {
    "openai": ["gpt-image-1.5", "dall-e-3", "whisper-1", "gpt-4o-mini-tts", "sora-2-pro", "text-embedding-3-large"]
    + ["omni-moderation-latest", "gpt-realtime-2.1", "gpt-4o-audio-preview", "gpt-4o-transcribe", "babbage-002"]
    + ["gpt-3.5-turbo-instruct", "gpt-4o-2024-08-06", "gpt-4o-search-preview-2025-03-11"],
    "google": ["gemini-3.1-flash-image", "gemini-2.5-flash-preview-tts", "gemini-robotics-er-2", "lyria-3-pro-preview"]
    + ["gemini-3.1-flash-live-preview", "gemini-2.5-computer-use-preview-10-2025", "gemini-embedding-2", "veo-3.1"],
    "qwen": ["wan2.6-t2v", "qwen-image-edit", "cosyvoice-v3", "paraformer-v2", "text-embedding-v4", "qwen3-asr-flash"]
    + ["qwen-plus-2025-07-28", "qwen-plus-0112", "qwen3-omni-flash-realtime", "gte-rerank-v2"],
    "zhipu": ["cogview-4", "cogvideox-3", "embedding-3", "glm-tts"],
    "custom": ["nomic-embed-text:latest", "BAAI/bge-m3", "meta-llama/llama-guard-4-12b", "imagenary-7b-20251001"],
}


@pytest.mark.parametrize("provider", _KEPT)
def test_only_what_can_write_is_left(provider):
    names = [*_DROPPED[provider], "gpt-4o", *_KEPT[provider]]
    left = [m.name for m in for_writing([Listed(n) for n in names], find(provider).not_chat)]
    assert left == ["gpt-4o", *_KEPT[provider]]


def _makes(name: str, *kinds: str) -> dict:
    return {"id": name, "architecture": {"output_modalities": list(kinds)}}


def test_providers_that_say_what_a_model_is_for_are_believed(home, fake):
    fake.lists(_makes("x/画", "image"), _makes("x/写", "text"), _makes("x/都会", "image", "text"))
    models = home.start()
    models.connect("openrouter", KEY, fake.url)
    assert new(models, "openrouter") == ["x/写", "x/都会"]
    google = [("能写", ["generateContent"]), ("向量的", ["embedContent"]), ("实时的", ["bidiGenerateContent"])]
    fake.reply = (200, {"models": [{"name": f"models/{n}", "supportedGenerationMethods": m} for n, m in google]})
    models.store.connect("google", KEY, fake.url)
    models.refresh("google")
    assert new(models, "google") == ["能写"]


def test_claude_says_length_effort_and_what_is_retired(home, fake):
    yes, no = {"supported": True}, {"supported": False}
    effort = {"supported": True, "low": yes, "medium": no, "high": yes, "max": yes}
    fake.lists(
        {"id": "claude-new", "max_input_tokens": 7, "capabilities": {"effort": effort}, "lifecycle": "active"},
        {"id": "claude-opus-5-6", "lifecycle": "retired"},
    )
    models = home.start(replace(find("claude"), default_url=fake.url))
    models.connect("claude", KEY)
    row = rows(models, "claude")
    assert (row["claude-new"]["context"], row["claude-new"]["efforts"]) == (7, ("low", "high", "max"))
    assert row["claude-opus-5-6"]["gone"]
