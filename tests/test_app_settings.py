"""设置文件和密钥的存取。"""

import json
import logging
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

import keyring
import pytest
from fake_keys import MemoryKeys
from keyring.backend import KeyringBackend
from keyring.errors import NoKeyringError, PasswordDeleteError
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform.errors import InvalidInput
from novel_platform.storage import app_settings
from novel_platform.storage.app_settings import (
    AppSettings,
    KeyringStore,
    ModelChoice,
    SettingsStore,
    checked_access,
    hide_keys,
)

KEY = "sk-test-1234567890-abcd"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "还没建的文件夹" / "app_settings.json"


@pytest.fixture
def keys():
    return MemoryKeys()


@pytest.fixture
def store(path, keys):
    return SettingsStore(path, keys)


def _connected(store, provider="fake", key=KEY, url=""):
    store.connect(provider, SecretStr(key), url)
    return store


def test_empty_when_no_file(store, path):
    assert store.read() == AppSettings()
    assert store.access("fake") is None
    assert not path.exists()  # 只读不建文件


def test_everything_survives_reopening(store, path, keys):
    _connected(store, url="https://example.test/v1/")
    store.put_model("fake", "大模型", 500_000)
    store.assign("writing", "fake", "大模型", "high")
    store.set_default("fake", "小模型", "low")
    store.set_compact_at(40)

    again = SettingsStore(path, keys)
    s = again.read()
    assert s.providers["fake"].base_url == "https://example.test/v1"
    assert [(m.name, m.context) for m in s.providers["fake"].models] == [("大模型", 500_000)]
    assert s.tasks == {"writing": ModelChoice(provider="fake", model="大模型", effort="high")}
    assert s.default == ModelChoice(provider="fake", model="小模型", effort="low")
    assert s.compact_at == 40
    assert again.access("fake").key.get_secret_value() == KEY


def test_settings_saved_before_the_default_had_an_effort_still_open(store, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    old = {
        "providers": {"fake": {}},
        "default": {"provider": "fake", "model": "m"},
        "tasks": {"chat": {"effort": "high"}},
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    s = store.read()
    assert s.default == ModelChoice(provider="fake", model="m")
    assert s.tasks["chat"] == ModelChoice(effort="high")
    store.set_default("fake", "n")  # 只换模型时文件里不多出一格，旧一点的软件也照样能读
    assert json.loads(path.read_text(encoding="utf-8"))["default"] == {"provider": "fake", "model": "n"}


def test_key_is_not_in_the_settings_or_the_log(store, path, caplog):
    caplog.set_level(logging.DEBUG)
    _connected(store)
    shown = [path.read_text(encoding="utf-8"), store.read().model_dump_json(), caplog.text]
    shown += [repr(store.read()), repr(store.access("fake")), str(store.access("fake")), repr(vars(store))]
    assert not any(KEY in text for text in shown)
    assert store.access("fake").tail == "abcd"


def test_short_key_shows_no_tail(store):
    assert store.access("fake") is None
    _connected(store, key="short-key")
    assert store.access("fake").tail == ""


def _assert_clean(exc: BaseException, secret: str):
    """这个异常和它背后的所有异常里都没有密钥，包括没显示出来的 __context__。"""
    while exc:
        assert secret not in "".join(traceback.format_exception(type(exc), exc, None, chain=False))
        assert secret not in repr(vars(exc)) + repr(exc.args)
        assert secret not in str(getattr(exc, "doc", "")) + str(getattr(exc, "object", ""))
        exc = exc.__cause__ or exc.__context__


@pytest.mark.parametrize("bad", ["sk-密钥-1234567890", "sk-123 4567890", "sk-1234567890\nabc"])
def test_key_that_cannot_go_in_a_header_is_refused_without_showing_it(store, bad):
    with pytest.raises(InvalidInput) as caught:
        store.connect("fake", SecretStr(bad))
    _assert_clean(caught.value, bad)
    assert store.read() == AppSettings()


def test_used_keys_of_any_shape_are_hidden(store):
    _connected(store, "a", "plainkey")
    _connected(store, "b", "plainkey-longer")
    text = hide_keys("Bearer plainkey-longer / plainkey 错误")
    assert "plainkey" not in text and "longer" not in text
    assert text.endswith("错误")


def test_a_key_read_back_is_hidden_too(store, path, keys):
    path.parent.mkdir()
    path.write_text('{"providers": {"fake": {}}}', encoding="utf-8")
    keys.keys["fake"] = "from-the-vault-1"
    store.access("fake")
    assert hide_keys("from-the-vault-1") == "（密钥已隐藏）"


def test_a_key_not_saved_yet_is_hidden():
    checked_access(SecretStr("never-saved-key"), "")
    assert "never-saved" not in hide_keys("出错 never-saved-key")


def test_a_made_up_short_key_does_not_punch_holes_in_text(store):
    _connected(store, key="ollama")
    assert hide_keys("连不上 ollama") == "连不上 ollama"


def test_favorites_go_with_the_model(store):
    _connected(store)
    store.put_model("fake", "甲")
    store.set_favorite("fake", "甲", True)
    store.set_favorite("fake", "甲", True)
    store.set_favorite("fake", "乙", True)
    assert store.read().providers["fake"].favorites == ("甲", "乙")
    store.set_favorite("fake", "乙", False)
    store.remove_model("fake", "甲")
    assert store.read().providers["fake"].favorites == ()


@pytest.mark.parametrize("url", ["example.test/v1", "ftp://x/v1", "https://u:p@x/v1", "https://x/v1?key=1", "http://["])
def test_bad_address_is_refused(store, url):
    with pytest.raises(InvalidInput, match="API 地址"):
        _connected(store, url=url)
    assert store.read() == AppSettings()


@pytest.mark.parametrize("content", ["{", "[]", '{"compact_at": 33}', '{"以后的字段": 1}'])
def test_broken_settings_are_reported_and_never_overwritten(store, path, content):
    path.parent.mkdir()
    path.write_text(content, encoding="utf-8")
    with pytest.raises(InvalidInput, match="设置文件已损坏"):
        store.read()
    with pytest.raises(InvalidInput):
        store.set_compact_at(40)
    assert path.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_write_cut_short_keeps_the_old_files(store, path, monkeypatch, step):
    _connected(store)
    store.set_compact_at(40)

    def cut(*_):
        raise OSError("断电")

    with monkeypatch.context() as m:
        m.setattr(app_settings.os, step, cut)
        with pytest.raises(InvalidInput, match="读写设置失败"):
            store.set_compact_at(80)
        with pytest.raises(InvalidInput, match="读写设置失败"):
            store.connect("other", SecretStr("another-key-123456"))
    assert store.read().compact_at == 40
    assert store.access("fake").key.get_secret_value() == KEY
    assert not list(path.parent.glob("*.tmp"))


def test_flushed_to_disk_before_the_swap(store, monkeypatch):
    done = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(app_settings.os, "fsync", lambda fd: (done.append("fsync"), fsync(fd)))
    monkeypatch.setattr(app_settings.os, "replace", lambda a, b: (done.append("replace"), replace(a, b)))
    store.set_compact_at(40)
    assert done == ["fsync", "replace"]


def test_leftover_temp_file_does_no_harm(store, path):
    _connected(store)
    left = path.with_name(path.name + ".99999.tmp")
    left.write_text('{"写到一', encoding="utf-8")
    assert store.access("fake").key.get_secret_value() == KEY
    store.set_compact_at(40)
    assert store.read().compact_at == 40 and not left.exists()


class PowerCut(BaseException):
    """不是 Exception：程序当场没了，没有机会收拾。"""


@pytest.mark.parametrize("url", ["https://old.test/v1", "https://new.test/v1"])
def test_a_key_that_cannot_be_stored_leaves_the_old_connection_as_it_was(store, monkeypatch, url):
    _connected(store, url="https://old.test/v1")
    store.put_model("fake", "m")
    before, access = store.read(), store.access("fake")
    with monkeypatch.context() as m:
        m.setattr(MemoryKeys, "set", _raise(InvalidInput("钥匙串锁住了")))
        with pytest.raises(InvalidInput, match="锁住了"):
            _connected(store, key="new-key-1234567890", url=url)
        with pytest.raises(InvalidInput, match="锁住了"):
            _connected(store, "other")
    assert store.read() == before and store.access("fake") == access


def _raise(exc):
    def cut(*_):
        raise exc

    return cut


def test_a_power_cut_while_changing_the_address_never_pairs_the_old_key_with_it(store, monkeypatch):
    _connected(store, url="https://old.test/v1")
    with monkeypatch.context() as m:
        m.setattr(MemoryKeys, "set", _raise(PowerCut()))
        with pytest.raises(PowerCut):
            _connected(store, key="new-key-1234567890", url="https://new.test/v1")
    access = store.access("fake")
    assert (access.base_url, access.key) == ("https://new.test/v1", None)
    _connected(store, key="new-key-1234567890", url="https://new.test/v1")
    assert store.access("fake").tail == "7890"


def test_file_saved_by_notepad_is_read(store, path):
    _connected(store)
    store.set_compact_at(40)
    path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8-sig")
    assert store.read().compact_at == 40
    assert store.access("fake").key.get_secret_value() == KEY


@pytest.mark.parametrize("step", ["replace", "read"])
def test_file_briefly_held_by_another_program(store, path, monkeypatch, step):
    _connected(store)
    target, name = (app_settings.os, "replace") if step == "replace" else (Path, "read_text")
    real, busy = getattr(target, name), [PermissionError(13, "占用")] * 3

    def held(*a, **kw):
        if busy:
            raise busy.pop()
        return real(*a, **kw)

    monkeypatch.setattr(target, name, held)
    store.set_compact_at(40)
    assert not busy and store.read().compact_at == 40

    monkeypatch.setattr(app_settings, "_RETRY_SECONDS", 0.05)
    busy.extend([PermissionError(13, "占用")] * 10_000)
    with pytest.raises(InvalidInput, match="读写设置失败，文件可能被别的程序占用"):
        store.set_compact_at(80)
    busy.clear()
    assert store.read().compact_at == 40


_WRITER = """
import sys
from fake_keys import MemoryKeys
from novel_platform.storage.app_settings import SettingsStore
store, name = SettingsStore(sys.argv[1], MemoryKeys()), sys.argv[2]
for i in range(200):
    store.put_model("fake", f"{name}-{i}")
"""


def _start(code, *args):
    here = [str(Path(app_settings.__file__).parents[2]), str(Path(__file__).parent)]  # 免得导入到别的那份代码
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(here)}
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], stderr=subprocess.PIPE, env=env)


def test_two_processes_writing_lose_nothing(store, path):
    _connected(store)
    writers = [_start(_WRITER, path, name) for name in "ab"]
    seen = 0
    while any(w.poll() is None for w in writers):
        count = len(store.read().providers["fake"].models)
        assert count >= seen  # 没读到过空的、旧的
        assert store.access("fake").key.get_secret_value() == KEY
        assert path.exists()
        seen = count
    errors = [w.communicate(timeout=60)[1].decode("utf-8", "replace") for w in writers]
    assert [w.returncode for w in writers] == [0, 0], errors
    names = {m.name for m in store.read().providers["fake"].models}
    assert names == {f"{name}-{i}" for name in "ab" for i in range(200)}
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name, path.name + ".lock"]


def test_lock_held_by_another_process_is_reported_and_freed_when_it_dies(store, path, monkeypatch):
    _connected(store)
    code = """
import sys, time
from novel_platform.storage.app_settings import SettingsStore
with SettingsStore(sys.argv[1], None)._locked():
    sys.stderr.write("x"); sys.stderr.flush(); time.sleep(60)
"""
    holder = _start(code, path)
    try:
        assert holder.stderr.read(1) == b"x"
        monkeypatch.setattr(app_settings, "_LOCK_SECONDS", 0.05)
        with pytest.raises(InvalidInput, match="另一个程序正在修改设置"):
            store.set_compact_at(40)
    finally:
        holder.kill()
        holder.communicate()
    monkeypatch.setattr(app_settings, "_LOCK_SECONDS", 10)
    store.set_compact_at(40)
    assert store.read().compact_at == 40


def test_concurrent_changes_all_land(path, keys):
    stores = [SettingsStore(path, keys), SettingsStore(path, keys)]
    stores[0].connect("fake", SecretStr(KEY))
    failures = []

    def work(n):
        try:
            store = stores[n % 2]
            for i in range(5):
                store.put_model("fake", f"m{n}-{i}")
                store.read()
            store.connect(f"p{n}", SecretStr(f"key-number-{n:04}-xyz"))
        except Exception as exc:  # noqa: BLE001 线程里的异常要带回主线程
            failures.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not failures
    s = stores[0].read()
    assert {m.name for m in s.providers["fake"].models} == {f"m{n}-{i}" for n in range(8) for i in range(5)}
    assert all(stores[0].access(f"p{n}").key.get_secret_value() == f"key-number-{n:04}-xyz" for n in range(8))


def test_replacing_a_key_keeps_own_models_and_choices(store):
    _connected(store)
    store.put_model("fake", "m", 1000)
    store.assign("chat", "fake", "m")
    _connected(store, key="new-key-1234567890")
    s = store.read()
    assert s.providers["fake"].models[0].name == "m" and s.tasks["chat"].model == "m"
    assert store.access("fake").key.get_secret_value() == "new-key-1234567890"


def test_disconnect_clears_key_and_choices_that_used_it(store, keys):
    _connected(store)
    _connected(store, "other")
    store.assign("writing", "fake", "m", "high")
    store.assign("review", "other", "n")
    store.set_default("fake", "m", "low")
    store.disconnect("fake")
    s = store.read()
    assert list(s.providers) == ["other"]
    assert s.tasks["writing"] == ModelChoice(effort="high")
    assert s.tasks["review"].model == "n"
    assert s.default == ModelChoice()
    assert list(keys.keys) == ["other"]


def test_own_model_context_can_be_changed_and_removal_clears_choices(store):
    _connected(store)
    store.put_model("fake", "m")
    store.put_model("fake", " m ", 1000)
    store.put_model("fake", "n")
    assert [(m.name, m.context) for m in store.read().providers["fake"].models] == [("m", 1000), ("n", None)]
    store.assign("chat", "fake", "m")
    store.assign("world", "fake", "n")
    store.remove_model("fake", "m")
    s = store.read()
    assert [m.name for m in s.providers["fake"].models] == ["n"]
    assert s.tasks["chat"].model == "" and s.tasks["world"].model == "n"


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.assign("chat", "没连的", "m"),
        lambda s: s.set_default("没连的", "m"),
        lambda s: s.set_default("fake", "m", "xhigh"),
        lambda s: s.put_model("没连的", "m"),
        lambda s: s.assign("chat", "fake", ""),
        lambda s: s.assign("chat", "fake", "m", "xhigh"),
        lambda s: s.put_model("fake", " "),
        lambda s: s.put_model("fake", "m", 0),
        lambda s: s.set_compact_at(50),
    ],
)
def test_bad_values_are_refused(store, change):
    _connected(store)
    before = store.read()
    with pytest.raises(InvalidInput):
        change(store)
    assert store.read() == before


# ---- 系统钥匙串 ----


class Vault(KeyringBackend):
    """假的系统钥匙串。broken 是一碰就抛的异常。"""

    priority = 0

    def __init__(self, broken: Exception | None = None):
        super().__init__()
        self.saved, self.broken = {}, broken

    def _open(self):
        if self.broken:
            raise self.broken
        return self.saved

    def get_password(self, service, username):
        return self._open().get((service, username))

    def set_password(self, service, username, password):
        self._open()[service, username] = password

    def delete_password(self, service, username):
        if self._open().pop((service, username), None) is None:
            raise PasswordDeleteError(service)


@pytest.fixture
def in_vault(path):
    vault = Vault()
    keyring.set_keyring(vault)  # 测完由 conftest 换回一碰就报错的那个
    return SettingsStore(path, KeyringStore()), vault


def test_keys_are_kept_in_the_system_keyring_one_entry_each(in_vault, path):
    store, vault = in_vault
    _connected(store)
    _connected(store, "other", "other-key-1234567")
    assert vault.saved == {
        ("novel-platform/fake", "fake"): KEY,
        ("novel-platform/other", "other"): "other-key-1234567",
    }
    assert SettingsStore(path, KeyringStore()).access("fake").key.get_secret_value() == KEY
    store.disconnect("fake")
    store.disconnect("没连过的")
    assert list(vault.saved) == [("novel-platform/other", "other")]
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name, path.name + ".lock"]


@pytest.mark.parametrize(
    ("broken", "says"),
    [(NoKeyringError("no backend"), "没有可用的系统钥匙串"), (OSError(f"存不下 {KEY}"), "读写系统钥匙串失败")],
)
def test_an_unusable_keyring_is_explained_and_nothing_is_saved_in_clear(in_vault, path, broken, says):
    store, vault = in_vault
    vault.broken = broken
    with pytest.raises(InvalidInput, match=says) as caught:
        _connected(store)
    _assert_clean(caught.value, KEY)
    assert store.read() == AppSettings()
    assert not any(KEY.encode() in p.read_bytes() for p in path.parent.iterdir())


def test_a_key_too_long_for_the_keyring_is_refused_before_anything_changes(in_vault):
    store, _ = in_vault
    _connected(store, key="k" * 1280)
    with pytest.raises(InvalidInput, match="API 密钥太长（1281 个字符，最多 1280 个）"):
        _connected(store, key="k" * 1281)
    assert store.access("fake").key.get_secret_value() == "k" * 1280
