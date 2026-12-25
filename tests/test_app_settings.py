"""设置文件和密钥的存取。"""

import json
import logging
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

import pytest
from only_local import only_local  # noqa: F401
from pydantic import SecretStr

from novel_platform.errors import InvalidInput
from novel_platform.storage import app_settings
from novel_platform.storage.app_settings import AppSettings, ModelChoice, SettingsStore, TaskChoice

KEY = "sk-test-1234567890-abcd"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "还没建的文件夹" / "app_settings.json"


@pytest.fixture
def store(path):
    return SettingsStore(path)


def _connected(store, provider="fake", key=KEY, url=""):
    store.connect(provider, SecretStr(key), url)
    return store


def test_empty_when_no_file(store, path):
    assert store.read() == AppSettings()
    assert store.access("fake") is None
    assert not path.exists()  # 只读不建文件


def test_everything_survives_reopening(store, path):
    _connected(store, url="https://example.test/v1/")
    store.put_model("fake", "大模型", 500_000)
    store.assign("writing", "fake", "大模型", "high")
    store.set_default("fake", "小模型")
    store.set_compact_at(40)

    again = SettingsStore(path)
    s = again.read()
    assert s.providers["fake"].base_url == "https://example.test/v1"
    assert [(m.name, m.context) for m in s.providers["fake"].models] == [("大模型", 500_000)]
    assert s.tasks == {"writing": TaskChoice(provider="fake", model="大模型", effort="high")}
    assert s.default == ModelChoice(provider="fake", model="小模型")
    assert s.compact_at == 40
    assert again.access("fake").key.get_secret_value() == KEY


def test_key_is_nowhere_but_in_the_key_file(store, path, caplog):
    caplog.set_level(logging.DEBUG)
    _connected(store)
    shown = [path.read_text(encoding="utf-8"), store.read().model_dump_json(), caplog.text]
    shown += [repr(store.read()), repr(store.access("fake")), str(store.access("fake")), repr(vars(store))]
    assert not any(KEY in text for text in shown)
    assert store.key_tail("fake") == "abcd"


def test_short_key_shows_no_tail(store):
    assert store.key_tail("fake") is None
    _connected(store, key="short-key")
    assert store.key_tail("fake") == ""


def _assert_clean(exc: BaseException, secret: str):
    """这个异常和它背后的所有异常里都没有密钥，包括没显示出来的 __context__。"""
    while exc:
        assert secret not in "".join(traceback.format_exception(type(exc), exc, None, chain=False))
        assert secret not in repr(vars(exc)) + repr(exc.args)
        assert secret not in str(getattr(exc, "doc", "")) + str(getattr(exc, "object", ""))
        exc = exc.__cause__ or exc.__context__


@pytest.mark.parametrize("broken", ['{"fake": "%s"', '["%s"]', '{"fake": ["%s"]}'])
def test_broken_key_file_is_reported_without_the_key(store, path, broken):
    _connected(store)
    path.with_name("api_keys.json").write_text(broken % KEY, encoding="utf-8")
    with pytest.raises(InvalidInput, match="密钥文件已损坏") as caught:
        store.access("fake")
    _assert_clean(caught.value, KEY)


@pytest.mark.parametrize("bad", ["sk-密钥-1234567890", "sk-123 4567890", "sk-1234567890\nabc"])
def test_key_that_cannot_go_in_a_header_is_refused_without_showing_it(store, bad):
    with pytest.raises(InvalidInput) as caught:
        store.connect("fake", SecretStr(bad))
    _assert_clean(caught.value, bad)
    assert store.read() == AppSettings()


def test_redact_removes_stored_keys_of_any_shape(store):
    _connected(store, "a", "plainkey")
    _connected(store, "b", "plainkey-longer")
    text = store.redact("Bearer plainkey-longer / plainkey 错误")
    assert "plainkey" not in text and "longer" not in text
    assert text.endswith("错误")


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


def test_failed_change_of_address_never_pairs_old_key_with_it(store, monkeypatch):
    _connected(store, url="https://old.test/v1")
    real = app_settings.FileKeyStore.set

    def cut(*_):
        raise OSError("断电")

    monkeypatch.setattr(app_settings.FileKeyStore, "set", cut)
    with pytest.raises(OSError, match="断电"):
        _connected(store, key="new-key-1234567890", url="https://new.test/v1")
    monkeypatch.setattr(app_settings.FileKeyStore, "set", real)
    access = store.access("fake")
    assert (access.base_url, access.key) == ("https://new.test/v1", None)


def test_file_saved_by_notepad_is_read(store, path):
    _connected(store)
    store.set_compact_at(40)
    for file in (path, path.with_name("api_keys.json")):
        file.write_text(file.read_text(encoding="utf-8"), encoding="utf-8-sig")
    assert store.read().compact_at == 40
    assert store.access("fake").key.get_secret_value() == KEY


@pytest.mark.parametrize("broken", [b"{", b"[1]", b"\xff\xfe\x00"])
def test_broken_key_file_can_be_replaced_by_connecting_again(store, path, broken):
    _connected(store)
    path.with_name("api_keys.json").write_bytes(broken)
    with pytest.raises(InvalidInput, match="重新填写"):
        store.key_tail("fake")
    _connected(store, key="new-key-1234567890")
    assert store.key_tail("fake") == "7890"


def test_redact_never_raises_and_still_hides_seen_keys(store, path):
    _connected(store)
    for file in (path, path.with_name("api_keys.json")):
        file.write_text("{坏了", encoding="utf-8")
        assert store.redact(f"出错 {KEY}") == "出错 （密钥已隐藏）"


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
from pydantic import SecretStr
from novel_platform.storage.app_settings import SettingsStore
store, name = SettingsStore(sys.argv[1]), sys.argv[2]
for i in range(200):
    store.put_model("fake", f"{name}-{i}")
    if i % 20 == 0:
        store.connect(f"p-{name}", SecretStr(f"key-{name}-{i:04}-xyz"))
"""


def _start(code, *args):
    env = {**os.environ, "PYTHONPATH": str(Path(app_settings.__file__).parents[2])}  # 免得导入到别的那份代码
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
    assert all(store.access(f"p-{n}").key.get_secret_value() == f"key-{n}-0180-xyz" for n in "ab")
    assert sorted(p.name for p in path.parent.iterdir()) == ["api_keys.json", path.name, path.name + ".lock"]


def test_lock_held_by_another_process_is_reported_and_freed_when_it_dies(store, path, monkeypatch):
    _connected(store)
    code = """
import sys, time
from novel_platform.storage.app_settings import SettingsStore
with SettingsStore(sys.argv[1])._locked():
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


def test_concurrent_changes_all_land(path):
    stores = [SettingsStore(path), SettingsStore(path)]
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


def test_disconnect_clears_key_and_choices_that_used_it(store, path):
    _connected(store)
    _connected(store, "other")
    store.assign("writing", "fake", "m", "high")
    store.assign("review", "other", "n")
    store.set_default("fake", "m")
    store.disconnect("fake")
    s = store.read()
    assert list(s.providers) == ["other"]
    assert s.tasks["writing"] == TaskChoice(effort="high")
    assert s.tasks["review"].model == "n"
    assert s.default == ModelChoice()
    assert list(json.loads(path.with_name("api_keys.json").read_text(encoding="utf-8"))) == ["other"]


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


def test_other_key_store_can_be_plugged_in(path):
    class Memory:
        def __init__(self):
            self.keys = {}

        def get(self, provider):
            return self.keys.get(provider)

        def set(self, provider, key):
            self.keys[provider] = key

        def delete(self, provider):
            self.keys.pop(provider, None)

    store = _connected(SettingsStore(path, Memory()))
    assert store.access("fake").key.get_secret_value() == KEY
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name, path.name + ".lock"]
