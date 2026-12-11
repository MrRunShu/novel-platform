"""app.py 的 _install_embedder：配了向量模型就装进技巧检索并在后台预热；没配、或构造失败，应用照常启动。"""

import logging

import pytest
from conftest import write_skill

from novel_platform import app as app_module
from novel_platform.config import Settings
from novel_platform.skills import index


class RecordedThreads:
    """替换 app 模块里的 threading：Thread 只记下要跑的函数，不真的起线程，测试要跑预热时自己调 run_all()。"""

    def __init__(self):
        self.targets = []

    def Thread(self, target, daemon):  # noqa: N802 —— 和 threading.Thread 同名，替身要能原样顶替
        outer = self

        class _Thread:
            def start(self):
                outer.targets.append(target)

        return _Thread()

    def run_all(self):
        for target in self.targets:
            target()


@pytest.fixture
def env(tmp_path, monkeypatch):
    """DATA_DIR 和 SKILLS_DIR 都在 tmp_path 下（绝不碰真库）；预热线程不真的起；开始时没有向量化器。"""
    data_dir = tmp_path / "data"
    skills_dir = tmp_path / "skills"
    data_dir.mkdir()
    skills_dir.mkdir()
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("SKILLS_DIR", str(skills_dir))
    threads = RecordedThreads()
    monkeypatch.setattr(app_module, "threading", threads)
    index.clear_embedder()

    def configure(**kw):
        settings = Settings(
            data_dir=data_dir,
            deepseek_api_key="",
            deepseek_model="deepseek-chat",
            llm_provider="deepseek",
            google_api_key=kw.get("google_api_key", ""),
            google_model="",
            google_embed_model=kw.get("google_embed_model", ""),
        )
        monkeypatch.setattr(app_module, "load_settings", lambda: settings)

    configure.threads = threads
    configure.skills_dir = skills_dir
    return configure


def test_without_an_embed_model_the_app_starts_and_no_embedder_is_installed(env):
    env(google_api_key="x", google_embed_model="")
    app_module.create_app()
    assert index.has_embedder() is False and env.threads.targets == []


def test_without_an_api_key_no_embedder_is_installed(env):
    env(google_api_key="", google_embed_model="m")
    app_module.create_app()
    assert index.has_embedder() is False


def test_with_a_key_and_model_the_embedder_is_built_with_that_model_and_installed(env, monkeypatch):
    built = []

    class StubEmbeddings:
        def __init__(self, **kwargs):
            built.append(kwargs)

        def embed_documents(self, texts):
            return [[1.0, 0.0]] * len(texts)

        def embed_query(self, text):
            return [1.0, 0.0]

    monkeypatch.setattr("langchain_google_genai.GoogleGenerativeAIEmbeddings", StubEmbeddings)
    env(google_api_key="x", google_embed_model="m")
    write_skill(env.skills_dir, "甲")
    app_module.create_app()
    assert built == [{"model": "m", "api_key": "x"}]
    assert index.has_embedder() is True
    assert len(env.threads.targets) == 1
    env.threads.run_all()  # 预热：在 tmp 的库里建出缓存
    assert (env.skills_dir / index.CACHE_NAME).exists()


def test_a_failing_embedder_constructor_does_not_stop_the_app_from_starting(env, monkeypatch, caplog):
    def explode(**kwargs):
        raise RuntimeError("构造失败")

    monkeypatch.setattr("langchain_google_genai.GoogleGenerativeAIEmbeddings", explode)
    env(google_api_key="x", google_embed_model="m")
    with caplog.at_level(logging.WARNING):
        app_module.create_app()
    assert index.has_embedder() is False and env.threads.targets == []
    assert any("向量化器构造失败" in r.getMessage() for r in caplog.records)


def test_a_failing_warm_up_is_swallowed(env, monkeypatch, caplog):
    class BrokenEmbeddings:
        def __init__(self, **kwargs):
            pass

        def embed_documents(self, texts):
            raise RuntimeError("接口调不通")

        def embed_query(self, text):
            raise RuntimeError("接口调不通")

    monkeypatch.setattr("langchain_google_genai.GoogleGenerativeAIEmbeddings", BrokenEmbeddings)
    env(google_api_key="x", google_embed_model="m")
    write_skill(env.skills_dir, "甲")
    app_module.create_app()
    with caplog.at_level(logging.WARNING):
        env.threads.run_all()
    assert not (env.skills_dir / index.CACHE_NAME).exists()
