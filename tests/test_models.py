"""按任务取模型、容量和压缩点；服务商表。不联网。"""

import json
import os
import socket
import subprocess
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fake_keys import MemoryKeys
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.load import dumps
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform.errors import InvalidInput, LLMError
from novel_platform.llm import providers
from novel_platform.llm.models import Models, Task, compact_tokens, recommended_percent
from novel_platform.llm.providers import PROVIDERS, Interface, ModelFacts, Provider, find
from novel_platform.storage.app_settings import SettingsStore
from novel_platform.storage.model_lists import Listed

KEY = "sk-test-1234567890-abcd"


class FakeModel(FakeListChatModel):
    name_: str
    key: SecretStr
    url: str
    effort: str


_PROFILES = {
    "big": {"max_input_tokens": 1_000_000, "reasoning_effort_levels": ["minimal", "low", "medium", "high"]},
    "two": {"max_input_tokens": 200_000, "reasoning_effort_levels": ["low", "high"]},
}


def _make(name, key, url, effort):
    if name == "boom":
        raise ValueError(f"服务商不认 {key.get_secret_value()}")
    return FakeModel(responses=["好"], name_=name, key=key, url=url, effort=effort, profile=_PROFILES.get(name))


class Refused(Exception):
    def __init__(self, status_code, text=""):
        super().__init__(text)
        self.status_code = status_code


def _list(key, url):
    """假服务商：bad 开头的密钥不认，报错还带着密钥原文；地址里有 quiet 的不提供模型列表。"""
    if key.startswith("bad"):
        raise Refused(401, f"不认识 {key}")
    if "quiet" in url:
        raise Refused(404)
    return [Listed("big", 1_000_000), Listed("新出的")]


FAKE = Interface("langchain-core", "langchain_core", _make, _list)
ABSENT = Interface("langchain-nowhere", "langchain_nowhere", _make, _list)
TABLE = (
    Provider("absent", "没装的", ABSENT, "https://absent.test", (("x", ModelFacts(5000, ("low",))),)),
    Provider("fake", "假服务商", FAKE, "https://fake.test", (("big", ModelFacts(1)), ("two", ModelFacts(None)))),
    Provider("home", "本地", FAKE, "http://localhost:1", needs_key=False),
    Provider("mine", "自己填的", FAKE, "", (("any", ModelFacts(9000)),)),
)


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "app_settings.json", MemoryKeys())


@pytest.fixture
def models(store):
    return Models(store, TABLE)


@pytest.fixture
def connected(store):
    store.connect("fake", SecretStr(KEY))
    return store


# ---- 六项分配 ----


def test_each_task_gets_its_own_model(connected, models):
    for task in Task:
        connected.put_model("fake", f"给{task.value}")
        connected.assign(task, "fake", f"给{task.value}")
    assert {t: models.get(t).name_ for t in Task} == {t: f"给{t.value}" for t in Task}
    assert models.get(Task.WRITING).invoke("写").text == "好"


def test_unassigned_task_uses_the_default(connected, models):
    connected.set_default("fake", "two")
    connected.assign(Task.CHAT, "fake", "big")
    assert models.get(Task.CHAT).name_ == "big"
    assert {models.get(t).name_ for t in Task if t is not Task.CHAT} == {"two"}  # 换聊天的模型不动别的
    connected.assign(Task.CHAT)
    assert models.get(Task.CHAT).name_ == "two"


def test_effort_alone_can_be_set_on_a_task_using_the_default(connected, models):
    connected.set_default("fake", "big")
    connected.assign(Task.CHAT, "fake", "big", "low")
    connected.assign(Task.REVIEW, effort="high")
    assert (models.get(Task.REVIEW).name_, models.get(Task.REVIEW).effort) == ("big", "high")
    assert models.get(Task.PLOT).effort == ""


def _used(models, task: Task) -> str:
    """真正建模型时传的强度；顺便确认页面上显示的是同一档。"""
    models.look_up()
    shown = models.overview()["tasks"][task.value]["using"]["effort"]
    assert models.get(task).effort == shown == models.info(task).effort
    return shown


def test_a_task_on_the_default_model_follows_its_effort(connected, models):
    connected.set_default("fake", "big", "medium")
    models.look_up()
    assert models.overview()["default"]["using"]["effort"] == "medium"
    connected.assign(Task.REVIEW, effort="high")  # 只单独设了强度
    connected.assign(Task.CHAT, "fake", "big")  # 单独选了模型，哪怕和默认的是同一个，也是自动
    assert [_used(models, t) for t in (Task.PLOT, Task.REVIEW, Task.CHAT)] == ["medium", "high", ""]
    connected.set_default("fake", "big", "low")
    assert [_used(models, t) for t in (Task.PLOT, Task.REVIEW, Task.CHAT)] == ["low", "high", ""]
    connected.set_default("fake", "big")
    assert _used(models, Task.PLOT) == ""


def test_an_effort_the_default_model_lacks_falls_back_to_the_default_one(connected, models):
    connected.set_default("fake", "two", "low")
    connected.assign(Task.CHAT, effort="medium")  # two 没有「中」
    assert _used(models, Task.CHAT) == "low"
    connected.set_default("fake", "two", "medium")
    assert _used(models, Task.PLOT) == ""


def test_nothing_chosen_uses_the_first_connected_provider(connected, models):
    connected.connect("home", None)
    connected.put_model("home", "own")
    assert models.get(Task.WORLD).name_ == "big"
    models.disconnect("fake")
    assert models.get(Task.WORLD).name_ == "own"


def test_nothing_usable_says_what_to_do(store, models):
    with pytest.raises(LLMError, match="还没有可用的模型.*设置"):
        models.get(Task.CHAT)
    store.connect("home", None)  # 连上了但一个模型都没有
    with pytest.raises(LLMError, match="还没有可用的模型"):
        models.get(Task.CHAT)
    store.connect("absent", SecretStr(KEY))
    with pytest.raises(LLMError, match="没装的 需要安装 langchain-nowhere"):
        models.get(Task.CHAT)


def test_effort_the_model_lacks_is_not_sent(connected, models):
    connected.assign(Task.CHAT, "fake", "two", "medium")
    assert models.get(Task.CHAT).effort == ""
    assert models.info(Task.CHAT).efforts == ("low", "high")


# ---- 不能用时 ----


def test_chosen_model_that_cannot_run_is_reported_not_swapped(connected, models):
    connected.connect("absent", SecretStr(KEY))
    connected.assign(Task.WRITING, "absent", "x")
    with pytest.raises(LLMError, match="正文写作用的模型不能用：没装的 需要安装 langchain-nowhere"):
        models.get(Task.WRITING)
    assert models.get(Task.CHAT).name_ == "big"


def test_missing_key_is_reported(store, models):
    store.connect("fake", None)
    store.assign(Task.CHAT, "fake", "big")
    with pytest.raises(LLMError, match="尚未填写 假服务商 的 API 密钥"):
        models.get(Task.CHAT)


def test_missing_address_is_reported(store, models):
    store.connect("mine", SecretStr(KEY))
    store.assign(Task.CHAT, "mine", "any")
    with pytest.raises(LLMError, match="尚未填写 自己填的 的 API 地址"):
        models.get(Task.CHAT)
    assert "API 地址" in models.overview()["tasks"]["chat"]["problem"]


def test_connect_checks_provider_key_and_address(store, models):
    for args, message in [
        (("没有的", SecretStr(KEY), "https://x.test"), "没有这家服务商"),
        (("mine", SecretStr(KEY), " "), "请填写 API 地址"),
        (("fake", SecretStr(" ")), "请填写 API 密钥"),
        (("fake", None), "请填写 API 密钥"),
    ]:
        with pytest.raises(InvalidInput, match=message):
            models.connect(*args)
    assert store.read().providers == {}
    assert models.connect("mine", SecretStr(KEY), "https://x.test") is True
    models.connect("home", None)
    assert models.get(Task.CHAT).url == "https://x.test"


def test_a_refused_key_is_not_saved_and_not_shown(store, models):
    models.connect("fake", SecretStr(KEY))
    with pytest.raises(LLMError, match="验证失败：密钥不正确或没有权限") as caught:
        models.connect("fake", SecretStr("bad-key-1234567890"))
    assert "bad-key" not in str(caught.value) and caught.value.__context__ is None
    assert store.access("fake").tail == "abcd"  # 原来那把还在


def test_a_provider_without_a_model_list_is_saved_unverified(store, models):
    assert models.connect("mine", SecretStr(KEY), "https://quiet.test") is False
    assert store.access("mine").tail == "abcd"
    assert [m["name"] for m in models.overview()["providers"][3]["models"]] == ["any"]


def test_provider_not_in_the_table_is_skipped(store, models):
    store.connect("新版才有的", SecretStr(KEY))
    store.set_default("新版才有的", "m")
    store.assign(Task.WRITING, "新版才有的", "m")
    with pytest.raises(LLMError, match="还没有可用的模型"):
        models.get(Task.CHAT)
    models.connect("fake", SecretStr(KEY))
    assert {models.get(t).name_ for t in Task} == {"big"}
    assert models.overview()["tasks"]["writing"]["using"]["model"] == "big"


def test_settings_page_opens_without_a_keyring(connected, models, monkeypatch):
    def gone(self, provider):
        raise InvalidInput("没有可用的系统钥匙串")

    monkeypatch.setattr(MemoryKeys, "get", gone)
    view = models.overview()
    assert view["providers"][1]["connected"] is False
    assert "系统钥匙串" in view["tasks"]["chat"]["problem"]


def test_build_error_hides_the_key(connected, models):
    connected.assign(Task.CHAT, "fake", "boom")
    with pytest.raises(LLMError, match="boom 用不了") as caught:
        models.get(Task.CHAT)
    assert KEY not in str(caught.value)
    assert caught.value.__context__ is None


def test_new_key_or_address_takes_effect_at_once(connected, models):
    first = models.get(Task.CHAT)
    assert models.get(Task.CHAT) is first
    assert first.url == "https://fake.test"
    connected.connect("fake", SecretStr("new-key-1234567890"), "https://proxy.test/v1")
    second = models.get(Task.CHAT)
    assert (second.key.get_secret_value(), second.url) == ("new-key-1234567890", "https://proxy.test/v1")


# ---- 验证要等网络 ----


class SlowList:
    """假服务商的模型列表：slow 开头的密钥要等 go 才回。"""

    def __init__(self):
        self.asked, self.go = threading.Event(), threading.Event()

    def __call__(self, key, url):
        if key.startswith("slow"):
            self.asked.set()
            assert self.go.wait(10)
        return [Listed("m")]


@pytest.mark.parametrize(("then", "left"), [("换一把", "new2"), ("移除", None)])
def test_a_slow_check_never_undoes_what_came_after(tmp_path, then, left):
    slow = SlowList()
    table = (Provider("p", "P", Interface("langchain-core", "langchain_core", _make, slow), "https://p.test"),)
    models, refused = Models(SettingsStore(tmp_path / "s.json", MemoryKeys()), table), []

    def first():
        try:
            models.connect("p", SecretStr("slow-key-1234567-old1"))
        except InvalidInput as exc:
            refused.append(str(exc))

    worker = threading.Thread(target=first)
    worker.start()
    assert slow.asked.wait(10)
    if then == "换一把":
        models.connect("p", SecretStr("key-1234567-new2"))
    else:
        models.disconnect("p")
    slow.go.set()
    worker.join(10)
    access = models.store.access("p")
    assert (access.tail if access else None) == left
    assert refused and "没有保存" in refused[0]


def test_each_key_is_read_once(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path / "s.json", MemoryKeys())
    for provider in ("deepseek", "openai", "google", "qwen"):
        store.connect(provider, SecretStr(KEY))
    read, real = [], MemoryKeys.get
    monkeypatch.setattr(MemoryKeys, "get", lambda self, p: (read.append(p), real(self, p))[1])
    models = Models(store)
    models.overview()
    assert sorted(read) == ["deepseek", "google", "openai", "qwen"]
    read.clear()
    models.get(Task.CHAT)
    assert read == ["deepseek"]


# ---- 容量和压缩点 ----


@pytest.mark.parametrize(
    ("context", "percent"),
    [(8_000, 80), (200_000, 80), (250_000, 80), (250_001, 70), (272_000, 70), (400_000, 40), (500_000, 40)]
    + [(500_001, 20), (1_000_000, 20), (1_048_576, 20), (2_000_000, 20)],
)
def test_recommended_percent(context, percent):
    assert recommended_percent(context) == percent


@pytest.mark.parametrize(
    ("context", "choice", "tokens"),
    [(1_000_000, None, 200_000), (100_000, 40, 40_000), (1_000_000, 90, 900_000), (100_000, "off", 95_000)]
    + [(None, None, 121_600), (None, 40, 121_600), (None, "off", 121_600)],
)
def test_compact_tokens(context, choice, tokens):
    assert compact_tokens(context, choice) == tokens


def test_context_prefers_what_the_user_typed_then_profile_then_table(connected, models):
    assert models.info(Task.CHAT).context == 1_000_000  # 表里写的是 1
    connected.put_model("fake", "big", 32_000)
    connected.set_compact_at(40)
    info = models.info(Task.CHAT)
    assert (info.context, info.compact_at) == (32_000, 12_800)


def test_own_model_without_context(connected, models):
    connected.put_model("fake", "自己的")
    connected.assign(Task.CHAT, "fake", "自己的")
    info = models.info(Task.CHAT)
    assert (info.context, info.recommended_percent, info.efforts) == (None, None, ())
    assert info.compact_at == 121_600


# ---- 给页面的数据 ----


def test_overview_has_everything_but_the_key(connected, models):
    connected.put_model("fake", "自己的", 64_000)
    connected.assign(Task.WRITING, "fake", "two", "high")
    connected.connect("absent", SecretStr(KEY))
    connected.assign(Task.AFTER, "absent", "x")
    connected.set_default("fake", "two")
    connected.assign(Task.CHAT, "fake", "自己的")
    models.look_up()
    view = models.overview()
    assert KEY not in json.dumps(view, ensure_ascii=False)

    absent, fake, home, mine = view["providers"]
    assert absent["missing_package"] == "langchain-nowhere"
    kind = {"built_in": True, "own": False, "in_use": True, "gone": False, "unchecked": False}
    assert absent["models"] == [{"name": "x", "context": 5000, "efforts": ("low",)} | kind]
    assert (fake["connected"], fake["key_tail"], fake["missing_package"]) == (True, "abcd", "")
    assert fake["models"][-1] == {"name": "自己的", "context": 64_000, "efforts": ()} | kind | {
        "built_in": False,
        "own": True,
    }
    assert (home["connected"], home["needs_key"]) == (False, False)
    assert (mine["connected"], mine["default_url"]) == (False, "")

    assert set(view["tasks"]) == {t.value for t in Task}
    assert view["tasks"]["writing"]["using"]["model"] == "two"
    assert view["tasks"]["world"]["chosen"]["model"] == ""
    assert view["tasks"]["world"]["using"]["model"] == "two"
    assert view["tasks"]["after_chapter"]["using"] is None
    assert "需要安装" in view["tasks"]["after_chapter"]["problem"]
    assert view["default"]["chosen"] == {"provider": "fake", "model": "two", "effort": ""}
    assert view["default"]["using"]["model"] == "two"
    assert view["tasks"]["chat"]["using"]["model"] == "自己的"


def test_overview_before_any_setup(models):
    view = models.overview()
    assert view["default"]["using"] is None and "还没有可用的模型" in view["default"]["problem"]
    assert view["skill_search"]["enabled"] is False


# ---- 真的服务商表（只建对象，不联网）----


def test_ten_providers_four_interfaces():
    assert len({p.id for p in PROVIDERS}) == 10
    assert len({p.interface.package for p in PROVIDERS}) == 4
    assert [p.id for p in PROVIDERS if not p.needs_key] == ["local"]
    with pytest.raises(InvalidInput):
        find("nowhere")


@pytest.mark.parametrize("provider", PROVIDERS, ids=lambda p: p.id)
def test_every_built_in_model_has_a_context(provider):
    for name, _ in provider.models:
        assert provider.facts(name).context, name


@pytest.fixture
def server():
    """本机假服务：记下收到的请求；replies 里没写的路径一律回 401。"""
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
            got.append((self.path, dict(self.headers), body))
            status, reply = http.replies.get(self.path.split("?")[0], (401, {"error": {"message": "no", "code": 401}}))
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write((reply if isinstance(reply, str) else json.dumps(reply)).encode())

        do_GET = do_POST

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    http.got, http.url, http.replies = got, f"http://127.0.0.1:{http.server_port}", {}
    yield http
    http.shutdown()
    http.server_close()


@pytest.fixture
def poisoned(monkeypatch, server):
    """别的软件留下的环境变量。地址也指到假服务，免得漏掉时连到外网。"""
    for name in ("OPENAI", "DEEPSEEK", "GOOGLE", "GEMINI", "ANTHROPIC"):
        monkeypatch.setenv(f"{name}_API_KEY", "POISON-key")
    for name in ("OPENAI_BASE_URL", "OPENAI_API_BASE", "DEEPSEEK_API_BASE", "GOOGLE_GEMINI_BASE_URL"):
        monkeypatch.setenv(name, server.url + "/POISON")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url + "/POISON")
    monkeypatch.setenv("OPENAI_PROXY", server.url + "/POISON")
    for name in (
        "OPENAI_ORG_ID",
        "OPENAI_ORGANIZATION",
        "OPENAI_PROJECT_ID",
        "OPENAI_ADMIN_KEY",
        "ANTHROPIC_AUTH_TOKEN",
    ):
        monkeypatch.setenv(name, "POISON-id")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Extra: POISON\nAuthorization: Bearer POISON")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "POISON-project")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")


_SENDS = [("openai", "gpt-6-luna"), ("deepseek", "deepseek-flash"), ("qwen", "qwen-plus"), ("custom", "随便")]
_SENDS += [("google", "gemini-3.6-flash"), ("local", "随便"), ("claude", "claude-opus-5-6")]


@pytest.mark.parametrize("effort", ["", "high"])
@pytest.mark.parametrize(("provider", "model"), _SENDS)
def test_request_carries_only_what_the_user_set(provider, model, effort, poisoned, server):
    before = dict(os.environ)
    built = find(provider).build(model, None if provider == "local" else SecretStr(KEY), server.url + "/mine", effort)
    assert dict(os.environ) == before
    assert KEY not in repr(built) + str(built) + dumps(built)
    with pytest.raises(Exception, match="401|no"):
        built.invoke("你好")
    assert server.got
    for path, headers, body in server.got:
        sent = {k.lower(): v for k, v in headers.items()}
        assert "POISON" not in path + json.dumps(headers) + body
        assert path.startswith("/mine/")
        assert not {"openai-organization", "openai-project", "x-extra"} & set(sent)
        if provider == "google":
            assert sent["x-goog-api-key"] == KEY
        else:
            assert sent["authorization"] == ("Bearer not-needed" if provider == "local" else f"Bearer {KEY}")


_LISTS = {
    "openai": ("/models", {"object": "list", "data": [{"id": "m1", "context_length": 5000}, {"id": "m2"}]}),
    "deepseek": ("/models", {"object": "list", "data": [{"id": "m1"}, {"id": "m2"}]}),
    "openrouter": ("/models", {"data": [{"id": "m1", "context_length": 5000}, {"id": "m2"}]}),
    "google": (
        "/v1beta/models",
        {
            "models": [
                {"name": "models/m1", "inputTokenLimit": 5000, "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/m2", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/向量", "supportedGenerationMethods": ["embedContent"]},
            ]
        },
    ),
    "claude": (
        "/v1/models",
        {
            "data": [
                {"id": "m1", "type": "model", "display_name": "", "created_at": "2026-01-01T00:00:00Z"}
                | {"lifecycle": "active", "max_input_tokens": 5000},
                {"id": "m2", "type": "model", "display_name": "", "created_at": "2026-01-01T00:00:00Z"}
                | {"lifecycle": "active"},
            ],
            "has_more": False,
        },
    ),
}


@pytest.mark.parametrize("provider", _LISTS)
def test_the_real_addresses_list_models_and_notice_a_bad_key(provider, poisoned, server, tmp_path):
    path, reply = _LISTS[provider]
    models = Models(SettingsStore(tmp_path / "s.json", MemoryKeys()))
    with pytest.raises(LLMError, match="验证失败：密钥不正确或没有权限"):
        models.connect(provider, SecretStr(KEY), server.url)
    server.replies = {path: (200, reply)}
    if provider == "openrouter":  # 它的列表谁都能看：列得出来不等于密钥对
        with pytest.raises(LLMError, match="验证失败"):
            models.connect(provider, SecretStr(KEY), server.url)
        server.replies["/key"] = (200, {"data": {}})
    assert models.connect(provider, SecretStr(KEY), server.url) is True
    size = None if provider == "deepseek" else 5000
    [view] = [p for p in models.overview()["providers"] if p["id"] == provider]
    rows = view["models"][len(find(provider).models) :]
    assert [(m["name"], m["context"]) for m in rows] == [("m1", size), ("m2", None)]
    assert "POISON" not in str(server.got)
    assert all(KEY in str(headers) and KEY not in path for path, headers, _ in server.got)


def test_google_says_a_bad_key_with_400(server, tmp_path):
    refused = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}}
    server.replies = {"/v1beta/models": (400, refused)}
    with pytest.raises(LLMError, match="验证失败：密钥不正确或没有权限"):
        Models(SettingsStore(tmp_path / "s.json", MemoryKeys())).connect("google", SecretStr(KEY), server.url)


def test_only_an_address_the_user_typed_may_lack_a_model_list(server, tmp_path):
    server.replies = {"/v1/models": (404, {"error": {"message": "not found"}})}
    models = Models(SettingsStore(tmp_path / "s.json", MemoryKeys()))
    assert models.connect("custom", SecretStr(KEY), server.url + "/v1") is False
    usual = replace(find("openai"), default_url=server.url + "/v1")
    with pytest.raises(LLMError, match="服务商没有返回模型列表"):
        Models(SettingsStore(tmp_path / "t.json", MemoryKeys()), (usual,)).connect("openai", SecretStr(KEY))


@pytest.mark.parametrize(
    "reply", ["<html>你好</html>", {"ok": True}, {"data": "x"}, {"data": [{"name": "没有 id"}]}, []]
)
@pytest.mark.parametrize("provider", ["openai", "google", "claude", "custom"])
def test_an_address_that_is_not_a_model_service_is_refused(provider, reply, server, tmp_path):
    server.replies = dict.fromkeys(("/x/models", "/x/v1/models", "/x/v1beta/models"), (200, reply))
    store = SettingsStore(tmp_path / "s.json", MemoryKeys())
    with pytest.raises(LLMError, match="验证失败：这个地址不是模型接口，请检查 API 地址"):
        Models(store).connect(provider, SecretStr(KEY), server.url + "/x")
    assert store.read().providers == {}


def test_a_refusal_does_not_repeat_what_the_provider_said(server, tmp_path):
    """服务商会把密钥的一部分、改过写法的密钥放在报错里，遮不全。"""
    said = {"error": {"message": f"Incorrect API key {KEY[:8]}...{KEY[-4:]}"}}
    server.replies = {"/x/models": (403, said)}
    with pytest.raises(LLMError) as caught:
        Models(SettingsStore(tmp_path / "s.json", MemoryKeys())).connect("openai", SecretStr(KEY), server.url + "/x")
    assert str(caught.value) == "验证失败：密钥不正确或没有权限。"


def test_an_address_that_moved_and_an_answer_without_words(server, tmp_path):
    server.replies = {"/moved/models": (307, ""), "/mute/models": (418, "")}
    models = Models(SettingsStore(tmp_path / "s.json", MemoryKeys()))
    with pytest.raises(LLMError, match="这个地址会跳到别处，请检查 API 地址"):
        models.connect("custom", SecretStr(KEY), server.url + "/moved")
    with pytest.raises(LLMError, match="服务商返回 418，没有说原因"):
        models.connect("custom", SecretStr(KEY), server.url + "/mute")


def test_nothing_listens_at_that_address(tmp_path):
    with pytest.raises(LLMError, match="连不上这个地址"):
        Models(SettingsStore(tmp_path / "s.json", MemoryKeys())).connect("local", None, "http://127.0.0.1:9/v1")


def test_claude_may_write_a_whole_chapter():
    build = find("claude").build
    assert build("claude-opus-5-6", SecretStr(KEY)).max_tokens == 32_000  # 库不认识的新模型，不写就只有 4096
    assert build("claude-opus-5", SecretStr(KEY)).max_tokens == 32_000


def test_guard_blocks_the_outside(only_local):  # noqa: F811
    with pytest.raises(OSError, match="不许连外网"):
        socket.create_connection(("example.test", 80))
    assert only_local == ["example.test"]
    only_local.clear()


def test_no_address_no_model(poisoned, server):
    with pytest.raises(InvalidInput, match="请填写 API 地址"):
        find("custom").build("m", SecretStr(KEY))
    assert not server.got


def test_deepseek_is_asked_not_to_think(server):
    with pytest.raises(Exception, match="401|no"):
        find("deepseek").build("deepseek-flash", SecretStr(KEY), server.url).invoke("你好")
    assert json.loads(server.got[0][2])["thinking"] == {"type": "disabled"}


@pytest.mark.parametrize(("model", "asked"), [("gemini-3.6-flash", True), ("gemini-2.5-flash-image", False)])
def test_only_thinking_gemini_is_asked_for_thoughts(server, model, asked):
    with pytest.raises(Exception, match="401|no"):
        find("google").build(model, SecretStr(KEY), server.url).invoke("你好")
    assert ('"include_thoughts": true' in server.got[0][2]) is asked


@pytest.mark.parametrize(("model", "size"), [("gpt-5.4-mini", 272_000), ("gpt-5.6", 922_000), ("gpt-5", 272_000)])
def test_context_is_what_can_be_put_in(model, size):
    assert find("openai").facts(model).context == size


def test_retired_models_are_gone():
    names = {name for p in PROVIDERS for name, _ in p.models}
    assert not names & {"deepseek-chat", "kimi-k2.5", "google/gemini-2.5-flash"}


@pytest.mark.parametrize(
    ("provider", "model"), [("google", "gemini-3.6-flash"), ("openai", "gpt-5.6"), ("claude", "claude-opus-5-6")]
)
def test_real_model_takes_effort(provider, model):
    assert find(provider).build(model, SecretStr(KEY), effort="low").reasoning_effort == "low"


def test_app_loads_without_provider_packages():
    """包没装时，导入和列服务商都照常；只有要用时才说缺哪个。"""
    code = """
import sys
class Hide:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("langchain_openai", "langchain_deepseek", "langchain_google_genai", "langchain_anthropic"):
            raise ModuleNotFoundError(name)
sys.meta_path.insert(0, Hide())
from novel_platform.llm import models, providers
print(sorted({p.interface.package for p in providers.PROVIDERS}))
"""
    env = {**os.environ, "PYTHONPATH": str(Path(providers.__file__).parents[2])}  # 免得导入到别的那份代码
    done = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True, timeout=60, env=env
    )
    assert done.returncode == 0, done.stderr


def test_missing_package_falls_back_to_own_facts(monkeypatch):
    monkeypatch.setattr(providers, "find_spec", lambda name: None)
    claude = find("claude")
    assert claude.missing_package == "langchain-anthropic"
    assert claude.facts("claude-opus-5-6") == ModelFacts(1_000_000, ("low", "medium", "high"))
