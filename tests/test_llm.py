import pytest

from novel_platform import config
from novel_platform.config import load_settings
from novel_platform.errors import LLMError
from novel_platform.llm import client as llm

_VARS = [
    "DATA_DIR",
    "CHECK_CHAPTER_END",
]


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    return monkeypatch


def test_settings_file_is_in_the_users_folder_unless_told_otherwise(clean_env, tmp_path):
    clean_env.setenv("SETTINGS_DIR", str(tmp_path))
    assert load_settings().settings_file == tmp_path / "app_settings.json"
    clean_env.delenv("SETTINGS_DIR")
    usual = load_settings().settings_file
    assert usual.parent.name == "novel-platform" and usual.name == "app_settings.json"
    assert load_settings().data_dir not in usual.parents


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
        (_WithStatus(401), "密钥无效"),
        (_WithStatus(403), "密钥无效"),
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
