import pytest

from novel_platform import config
from novel_platform.config import Settings, load_settings
from novel_platform.errors import LLMError
from novel_platform.llm import make_model

_VARS = ["DATA_DIR", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "LLM_PROVIDER", "GOOGLE_API_KEY", "GOOGLE_MODEL"]


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch


def _settings(**kw):
    base = dict(data_dir="x", deepseek_api_key="", deepseek_model="deepseek-chat",
                llm_provider="deepseek", google_api_key="", google_model="")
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
