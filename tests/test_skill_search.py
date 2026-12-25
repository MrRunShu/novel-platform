"""技巧检索的向量接口跟着设置里 Google 的密钥走：有就装、换了重装、没了卸下并说明原因；出什么错都不影响启动和写作。"""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import write_skill
from fake_keys import MemoryKeys
from pydantic import SecretStr

from novel_platform.llm import skill_search
from novel_platform.llm.models import Models
from novel_platform.llm.providers import GOOGLE_EMBED_MODEL, Interface, Provider, google_embeddings
from novel_platform.skills import index
from novel_platform.storage.app_settings import SettingsStore

GOOGLE = Provider(
    "google",
    "Google Gemini",
    Interface("langchain-core", "langchain_core", None, lambda key, url: []),
    "https://g.test",
)
KEY = SecretStr("google-key-111111")


class Embeddings:
    def __init__(self, broken=False):
        self.broken = broken

    def embed_documents(self, texts):
        if self.broken:
            raise RuntimeError("接口调不通")
        return [[1.0, 0.0]] * len(texts)

    def embed_query(self, text):
        return [1.0, 0.0]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """(models, 建过的向量接口 [(密钥, 地址)], 预热要跑的函数)。技巧库在临时目录；预热线程不真的起。"""
    built, warm_ups = [], []

    def make(key, url):
        built.append((key.get_secret_value(), url))
        return Embeddings()

    class Thread:
        def __init__(self, target, daemon):
            self.start = lambda: warm_ups.append(target)

    monkeypatch.setattr(skill_search, "google_embeddings", make)
    monkeypatch.setattr(skill_search.threading, "Thread", Thread)
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "skills"))
    index.clear_embedder()
    return Models(SettingsStore(tmp_path / "set" / "s.json", MemoryKeys()), (GOOGLE,)), built, warm_ups


def state(models) -> dict:
    return models.overview()["skill_search"]


def test_without_google_the_settings_say_why(setup):
    models, built, _ = setup
    models.install_skill_search()
    assert not index.has_embedder() and built == []
    assert state(models) == {"enabled": False, "problem": "技巧检索未启用：需要连接 Google Gemini。"}


def test_connecting_changing_and_removing_google_takes_effect_without_a_restart(setup, tmp_path):
    models, built, warm_ups = setup
    models.install_skill_search()
    models.connect("google", KEY)
    assert index.has_embedder() and state(models) == {"enabled": True, "problem": ""}
    assert index._identity == f"google:{GOOGLE_EMBED_MODEL}"  # 换了型号，旧索引不能接着用
    write_skill(tmp_path / "skills", "甲")
    warm_ups[-1]()
    assert (tmp_path / "skills" / index.CACHE_NAME).exists()
    models.connect("google", SecretStr("google-key-222222"), "https://proxy.test")
    assert built == [("google-key-111111", "https://g.test"), ("google-key-222222", "https://proxy.test")]
    models.disconnect("google")
    assert not index.has_embedder() and "需要连接" in state(models)["problem"]


def test_a_failing_constructor_is_a_reason_not_an_error(setup, monkeypatch):
    models, _, warm_ups = setup

    def explode(*_):
        raise RuntimeError(f"构造失败 {KEY.get_secret_value()}")

    monkeypatch.setattr(skill_search, "google_embeddings", explode)
    models.connect("google", KEY)
    assert not index.has_embedder() and warm_ups == []
    assert state(models)["problem"] == "技巧检索未启用：构造失败 （密钥已隐藏）"


def test_a_failing_warm_up_is_swallowed(setup, monkeypatch, caplog, tmp_path):
    models, _, warm_ups = setup
    monkeypatch.setattr(skill_search, "google_embeddings", lambda *_: Embeddings(broken=True))
    write_skill(tmp_path / "skills", "甲")
    models.connect("google", KEY)
    with caplog.at_level(logging.WARNING):
        warm_ups[-1]()
    assert not (tmp_path / "skills" / index.CACHE_NAME).exists() and "预热没成功" in caplog.text


@pytest.fixture
def google(monkeypatch):
    """本机假的 Google 向量接口：记下请求，每段文字回一个向量。"""
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            got.append((self.path, self.headers["x-goog-api-key"], body["requests"]))
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            vectors = [{"values": [n, 1.0]} for n in range(len(body["requests"]))]
            self.wfile.write(json.dumps({"embeddings": vectors}).encode())

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "*")
    yield f"http://127.0.0.1:{http.server_port}", got
    http.shutdown()
    http.server_close()


def test_the_real_library_asks_one_vector_per_text(google, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "POISON")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    url, got = google
    made = google_embeddings(KEY, url)
    assert made.embed_documents(["甲", "乙", "丙"]) == [[0.0, 1.0], [1.0, 1.0], [2.0, 1.0]]
    made.embed_query("问")
    (path, key, documents), (_, _, [query]) = got
    assert f"/models/{GOOGLE_EMBED_MODEL}:" in path and key == KEY.get_secret_value()
    said = [r["content"]["parts"][0]["text"] for r in (*documents, query)]
    assert said == [*(f"title: none | text: {t}" for t in "甲乙丙"), "task: search result | query: 问"]
