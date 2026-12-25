import logging

import pytest

from novel_platform import config
from novel_platform.config import Settings, load_settings
from novel_platform.errors import LLMError
from novel_platform.llm import client as llm
from novel_platform.llm.client import describe_model, make_model

_VARS = [
    "DATA_DIR",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_MODEL",
    "LLM_PROVIDER",
    "GOOGLE_API_KEY",
    "GOOGLE_MODEL",
    "CHECK_CHAPTER_END",
]


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch


def _settings(**kw):
    base = dict(
        data_dir="x",
        deepseek_api_key="",
        deepseek_model="deepseek-chat",
        llm_provider="deepseek",
        google_api_key="",
        google_model="",
    )
    base.update(kw)
    return Settings(**base)


def test_load_settings_defaults(clean_env):
    s = load_settings()
    assert (s.llm_provider, s.google_api_key, s.google_model) == ("deepseek", "", "")


def test_load_settings_google(clean_env):
    clean_env.setenv("LLM_PROVIDER", "google")
    clean_env.setenv("GOOGLE_API_KEY", "k")
    clean_env.setenv("GOOGLE_MODEL", "m")
    s = load_settings()
    assert (s.llm_provider, s.google_api_key, s.google_model) == ("google", "k", "m")


def test_bad_provider():
    with pytest.raises(LLMError, match="LLM_PROVIDER"):
        make_model(_settings(llm_provider="openai"))


def test_deepseek_without_key():
    with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
        make_model(_settings())


def test_google_without_key():
    with pytest.raises(LLMError, match="GOOGLE_API_KEY"):
        make_model(_settings(llm_provider="google", google_model="m"))


def test_google_without_model():
    with pytest.raises(LLMError, match="GOOGLE_MODEL"):
        make_model(_settings(llm_provider="google", google_api_key="k"))


def test_google_creates_client(monkeypatch):
    import langchain_google_genai

    seen = {}

    class Fake:
        def __init__(self, **kw):
            seen.update(kw)

        def invoke(self, *a):
            pass

    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", Fake)
    m = make_model(_settings(llm_provider="google", google_api_key="k", google_model="m"))
    assert hasattr(m, "invoke")
    assert seen["model"] == "m" and seen["api_key"] == "k"


def test_deepseek_creates_client(monkeypatch):
    import langchain_deepseek

    seen = {}

    class Fake:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(langchain_deepseek, "ChatDeepSeek", Fake)
    make_model(_settings(deepseek_api_key="k", deepseek_model="dm"))
    assert seen["model"] == "dm" and seen["api_key"] == "k"


def test_deepseek_streams_usage_even_when_openai_base_url_is_set(monkeypatch):
    """langchain_openai 在设了 OPENAI_BASE_URL 时默认不要流式用量，聊天和写章的用量就记不上。"""
    monkeypatch.setenv("OPENAI_BASE_URL", "http://example.invalid/v1")
    assert llm.deepseek("k").stream_usage is True


_SECRET = "sk-UNIQUE-SECRET-123"


def test_describe_model_deepseek():
    s = _settings(deepseek_api_key=_SECRET, google_api_key=_SECRET, deepseek_model="dm")
    out = describe_model(s)
    assert out == "deepseek / dm" and _SECRET not in out


def test_describe_model_google():
    s = _settings(llm_provider="google", deepseek_api_key=_SECRET, google_api_key=_SECRET, google_model="gm")
    out = describe_model(s)
    assert out == "google / gm" and _SECRET not in out


def test_describe_model_google_empty_model():
    out = describe_model(_settings(llm_provider="google", google_api_key=_SECRET))
    assert out == "google / （未设置）" and _SECRET not in out


def test_describe_model_unknown_provider():
    out = describe_model(_settings(llm_provider="openai", deepseek_api_key=_SECRET))
    assert out == "openai / （未知）" and _SECRET not in out


def test_create_app_logs_model(monkeypatch, caplog, tmp_path):
    from novel_platform import app as app_module

    fake = _settings(data_dir=tmp_path, llm_provider="google", google_api_key=_SECRET, google_model="gm")
    monkeypatch.setattr(app_module, "load_settings", lambda: fake)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        app_module.create_app()
    assert "当前模型：google / gm" in caplog.text
    assert _SECRET not in caplog.text


# ---- ModelSelector ----

import threading  # noqa: E402

from novel_platform.errors import InvalidInput  # noqa: E402
from novel_platform.llm.client import ModelSelector  # noqa: E402
from novel_platform.storage import novels  # noqa: E402

_DK, _GK = "sk-DEEP-UNIQUE-777", "sk-GOOG-UNIQUE-888"


@pytest.fixture
def fakes(monkeypatch):
    """把真实客户端换成只记参数的假类，不联网。"""
    import langchain_deepseek
    import langchain_google_genai

    made = []

    def fake(name):
        class Fake:
            def __init__(self, **kw):
                self.name, self.kw = name, kw
                made.append(self)

        return Fake

    monkeypatch.setattr(langchain_deepseek, "ChatDeepSeek", fake("deepseek"))
    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", fake("google"))
    return made


def _selector(tmp_path, **kw):
    kw.setdefault("data_dir", tmp_path)
    kw.setdefault("deepseek_api_key", _DK)
    kw.setdefault("google_api_key", _GK)
    kw.setdefault("google_model", "gem-default")
    return ModelSelector(_settings(**kw), tmp_path)


def test_selector_current_defaults_to_env(tmp_path):
    assert _selector(tmp_path).current() == {"provider": "deepseek", "model": "deepseek-chat", "source": "环境变量"}
    cur = _selector(tmp_path, llm_provider="google").current()
    assert (cur["provider"], cur["model"], cur["source"]) == ("google", "gem-default", "环境变量")


def test_selector_choose_switches_current_and_writes_file(tmp_path):
    sel = _selector(tmp_path)
    out = sel.choose("google", "  gem-2 ")
    assert out == {"provider": "google", "model": "gem-2", "source": "页面选择"}
    assert sel.current() == out
    assert novels.read_model_choice(tmp_path) == {"provider": "google", "model": "gem-2"}
    assert "页面选择" in sel.describe() and "gem-2" in sel.describe()


def test_selector_choose_without_key_is_rejected_and_not_written(tmp_path):
    sel = _selector(tmp_path, google_api_key="")
    with pytest.raises(InvalidInput, match="GOOGLE_API_KEY"):
        sel.choose("google", "m")
    assert not (tmp_path / "settings.json").exists()
    assert sel.current()["source"] == "环境变量"


@pytest.mark.parametrize("provider,model", [("openai", "m"), ("google", ""), ("google", "   ")])
def test_selector_choose_invalid_input(tmp_path, provider, model):
    sel = _selector(tmp_path)
    with pytest.raises(InvalidInput):
        sel.choose(provider, model)
    assert not (tmp_path / "settings.json").exists()


def test_selector_bad_saved_provider_falls_back_to_env(tmp_path):
    novels.write_model_choice(tmp_path, "openai", "m")
    assert _selector(tmp_path).current()["source"] == "环境变量"


def test_selector_get_model_follows_choice_and_caches(tmp_path, fakes):
    sel = _selector(tmp_path)
    a = sel.get_model()
    assert sel.get_model() is a and len(fakes) == 1
    assert (a.name, a.kw["model"], a.kw["api_key"]) == ("deepseek", "deepseek-chat", _DK)
    sel.choose("google", "gem-2")
    b = sel.get_model()
    assert b is not a and (b.name, b.kw["model"], b.kw["api_key"]) == ("google", "gem-2", _GK)
    assert sel.get_model() is b
    sel.choose("deepseek", "deepseek-other")
    c = sel.get_model()
    assert c is not a and c.kw["model"] == "deepseek-other"
    sel.choose("deepseek", "deepseek-chat")
    assert sel.get_model() is a  # 回到原选择：命中缓存


def test_selector_get_model_without_key_raises_every_time(tmp_path, fakes):
    sel = _selector(tmp_path, deepseek_api_key="")
    for _ in range(2):
        with pytest.raises(LLMError, match="DEEPSEEK_API_KEY"):
            sel.get_model()
    assert fakes == [] and sel._cache == {}


def test_selector_get_model_unknown_env_provider_raises(tmp_path):
    with pytest.raises(LLMError, match="LLM_PROVIDER"):
        _selector(tmp_path, llm_provider="openai").get_model()


def test_selector_options_and_current_hide_keys(tmp_path):
    sel = _selector(tmp_path, google_api_key="")
    opts = sel.options()
    assert {o["id"]: o["has_key"] for o in opts} == {"deepseek": True, "google": False}
    assert all(set(o) == {"id", "label", "has_key", "default_model"} for o in opts)
    assert [o["default_model"] for o in opts] == ["deepseek-chat", "gem-default"]
    full = _selector(tmp_path)
    full.choose("google", "m")
    text = str(full.options()) + str(full.current()) + full.describe()
    assert _DK not in text and _GK not in text


def test_selector_get_model_is_thread_safe(tmp_path, fakes):
    sel = _selector(tmp_path)
    got = []
    ts = [threading.Thread(target=lambda: got.append(sel.get_model())) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(fakes) == 1 and all(g is got[0] for g in got)


def test_check_chapter_end_is_on_by_default_and_can_be_turned_off(clean_env):
    assert load_settings().check_chapter_end is True
    for off in ("0", "false", "OFF"):
        clean_env.setenv("CHECK_CHAPTER_END", off)
        assert load_settings().check_chapter_end is False
    clean_env.setenv("CHECK_CHAPTER_END", "1")
    assert load_settings().check_chapter_end is True


# ---- 调用失败的说法 ----


class _WithStatus(Exception):
    def __init__(self, status_code):
        super().__init__("原始说明")
        self.status_code = status_code


class ReadTimeout(Exception):
    pass


class ConnectError(Exception):  # 名字里没有 Connection：认不出的归到原说明
    pass


class APIConnectionError(Exception):
    pass


@pytest.mark.parametrize(
    "exc, hint",
    [
        (_WithStatus(401), "key 无效"),
        (_WithStatus(403), "key 无效"),
        (_WithStatus(402), "余额不足"),
        (_WithStatus(429), "限流"),
        (_WithStatus(500), "服务商"),
        (_WithStatus(503), "服务商"),
        (ReadTimeout("x"), "超时"),
        (APIConnectionError("x"), "连不上"),
    ],
)
def test_call_failed_names_the_cause_and_the_next_step(exc, hint):
    error = llm.call_failed(exc)
    assert isinstance(error, LLMError) and hint in str(error)
    assert str(error).endswith(f"（{exc}）")  # 原文放在中文提示后面的括号里


@pytest.mark.parametrize("exc", [_WithStatus(418), ConnectError("连接被重置"), RuntimeError("别的毛病")])
def test_call_failed_keeps_the_original_text_when_it_cannot_tell(exc):
    assert str(llm.call_failed(exc)) == f"调用模型失败：{exc}"
