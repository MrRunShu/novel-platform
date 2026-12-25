"""按任务取模型、容量和压缩点；服务商表。不联网。"""

import json
import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.load import dumps
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform.errors import InvalidInput, LLMError
from novel_platform.llm import providers
from novel_platform.llm.models import Models, Task, compact_tokens, recommended_percent
from novel_platform.llm.providers import PROVIDERS, Interface, ModelFacts, Provider, find
from novel_platform.storage.app_settings import SettingsStore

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


FAKE = Interface("langchain-core", "langchain_core", _make)
ABSENT = Interface("langchain-nowhere", "langchain_nowhere", _make)
TABLE = (
    Provider("absent", "没装的", ABSENT, "https://absent.test", (("x", ModelFacts(5000, ("low",))),)),
    Provider("fake", "假服务商", FAKE, "https://fake.test", (("big", ModelFacts(1)), ("two", ModelFacts(None)))),
    Provider("home", "本地", FAKE, "http://localhost:1", needs_key=False),
    Provider("mine", "自己填的", FAKE, "", (("any", ModelFacts(9000)),)),
)


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "app_settings.json")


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


def test_nothing_chosen_uses_the_first_connected_provider(connected, models):
    connected.connect("home", None)
    connected.put_model("home", "own")
    assert models.get(Task.WORLD).name_ == "big"
    connected.disconnect("fake")
    assert models.get(Task.WORLD).name_ == "own"


def test_nothing_usable_says_what_to_do(store, models):
    with pytest.raises(LLMError, match="还没有可用的模型.*设置"):
        models.get(Task.CHAT)
    store.connect("absent", SecretStr(KEY))
    store.connect("home", None)  # 连上了但一个模型都没有
    with pytest.raises(LLMError, match="还没有可用的模型"):
        models.get(Task.CHAT)


def test_effort_the_model_lacks_is_not_sent(connected, models):
    connected.assign(Task.CHAT, "fake", "two", "medium")
    assert models.get(Task.CHAT).effort == ""
    assert models.info(Task.CHAT).efforts == ("low", "high")


# ---- 不能用时 ----


def test_chosen_model_that_cannot_run_is_reported_not_swapped(connected, models):
    connected.connect("absent", SecretStr(KEY))
    connected.assign(Task.WRITING, "absent", "x")
    with pytest.raises(LLMError, match="没装的 需要安装 langchain-nowhere"):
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
    models.connect("mine", SecretStr(KEY), "https://x.test")
    models.connect("home", None)
    assert models.get(Task.CHAT).url == "https://x.test"


def test_provider_not_in_the_table_is_skipped(store, models):
    store.connect("新版才有的", SecretStr(KEY))
    store.set_default("新版才有的", "m")
    store.assign(Task.WRITING, "新版才有的", "m")
    with pytest.raises(LLMError, match="还没有可用的模型"):
        models.get(Task.CHAT)
    models.connect("fake", SecretStr(KEY))
    assert {models.get(t).name_ for t in Task} == {"big"}
    assert models.overview()["tasks"]["writing"]["using"]["model"] == "big"


def test_settings_page_opens_when_the_key_file_is_broken(connected, models, tmp_path):
    connected.set_default("fake", "big")
    (tmp_path / "api_keys.json").write_text("{", encoding="utf-8")
    view = models.overview()
    assert "重新填写" in view["tasks"]["chat"]["problem"]
    models.connect("fake", SecretStr(KEY))
    assert models.get(Task.CHAT).name_ == "big"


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
    view = models.overview()
    assert KEY not in json.dumps(view, ensure_ascii=False)

    absent, fake, home, mine = view["providers"]
    assert absent["missing_package"] == "langchain-nowhere"
    assert absent["models"] == [{"name": "x", "own": False, "context": 5000, "efforts": ("low",)}]
    assert (fake["connected"], fake["key_tail"], fake["missing_package"]) == (True, "abcd", "")
    assert fake["models"][-1] == {"name": "自己的", "own": True, "context": 64_000, "efforts": ()}
    assert (home["connected"], home["needs_key"]) == (False, False)
    assert (mine["connected"], mine["default_url"]) == (False, "")

    assert set(view["tasks"]) == {t.value for t in Task}
    assert view["tasks"]["writing"]["using"]["model"] == "two"
    assert view["tasks"]["world"]["chosen"]["model"] == ""
    assert view["tasks"]["world"]["using"]["model"] == "two"
    assert view["tasks"]["after_chapter"]["using"] is None
    assert "需要安装" in view["tasks"]["after_chapter"]["problem"]
    assert view["default"]["chosen"] == {"provider": "fake", "model": "two"}
    assert view["default"]["using"]["model"] == "two"
    assert view["tasks"]["chat"]["using"]["model"] == "自己的"


def test_overview_before_any_setup(models):
    view = models.overview()
    assert view["default"]["using"] is None and "还没有可用的模型" in view["default"]["problem"]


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
    """本机假服务：记下收到的请求，一律回 401。"""
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
            got.append((self.path, dict(self.headers), body))
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "no", "code": 401}}')

        def log_message(self, *_):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    http.got, http.url = got, f"http://127.0.0.1:{http.server_port}"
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
_SENDS += [("google", "gemini-3.6-flash"), ("local", "随便")]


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


@pytest.mark.parametrize(("provider", "model"), [("google", "gemini-3.6-flash"), ("openai", "gpt-5.6")])
def test_real_model_takes_effort(provider, model):
    assert find(provider).build(model, SecretStr(KEY), effort="low").reasoning_effort == "low"


def test_effort_is_not_sent_to_a_model_without_levels():
    assert find("qwen").build("qwen-plus", SecretStr(KEY), effort="low").reasoning_effort is None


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
