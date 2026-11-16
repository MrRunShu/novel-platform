"""storage/state.py：state.json 与 用量.jsonl。"""

import json
import threading
from datetime import date

import pytest

from novel_platform.storage import novels, state
from novel_platform.errors import InvalidInput, NotFound

DEFAULT = {"world_done": [], "last_position": None, "seen_chapters": {}}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "甲")


def test_read_state_default_and_bad_file(tmp_path, nid):
    assert state.read_state(tmp_path, nid) == DEFAULT
    path = tmp_path / nid / "state.json"
    for bad in ("{坏的", "[1]", '"x"', '{"world_done": "oops", "seen_chapters": 3, "last_position": 5}'):
        path.write_text(bad, encoding="utf-8")
        assert state.read_state(tmp_path, nid) == DEFAULT
    path.write_bytes(b"\xff\xfe\x00bad")
    assert state.read_state(tmp_path, nid) == DEFAULT


def test_missing_novel_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        state.read_state(tmp_path, "0" * 32)
    with pytest.raises(NotFound):
        state.append_usage(tmp_path, "0" * 32, "b", "m", 1, 1)


def test_write_state_roundtrip(tmp_path, nid):
    s = {"world_done": ["a"], "last_position": None, "seen_chapters": {"01/abc": 2}}
    state.write_state(tmp_path, nid, s)
    assert state.read_state(tmp_path, nid) == s
    assert not list((tmp_path / nid).glob("*.tmp"))


def test_mark_world_done_dedups_and_keeps_order(tmp_path, nid):
    assert state.world_done(tmp_path, nid) == []
    for step in ("s1", "s2", "s1"):
        state.mark_world_done(tmp_path, nid, step)
    assert state.world_done(tmp_path, nid) == ["s1", "s2"]
    with pytest.raises(InvalidInput):
        state.mark_world_done(tmp_path, nid, "")


def test_last_position(tmp_path, nid):
    assert state.get_last_position(tmp_path, nid) is None
    state.set_last_position(tmp_path, nid, "#/n/x/card/01/abc?chapter=2", "故事卡 abc 第 2 章")
    pos = state.get_last_position(tmp_path, nid)
    assert (pos["route"], pos["label"]) == ("#/n/x/card/01/abc?chapter=2", "故事卡 abc 第 2 章")
    assert "T" in pos["time"]
    state.set_last_position(tmp_path, nid, "#/n/x", "总览")
    assert state.get_last_position(tmp_path, nid)["route"] == "#/n/x"
    with pytest.raises(InvalidInput):
        state.set_last_position(tmp_path, nid, "", "x")


def test_seen_chapters(tmp_path, nid):
    assert state.get_seen(tmp_path, nid, "01", "abc") == 0
    state.set_seen(tmp_path, nid, "01", "abc", 3)
    state.set_seen(tmp_path, nid, "02", "abc", 1)
    assert state.get_seen(tmp_path, nid, "01", "abc") == 3
    assert state.read_state(tmp_path, nid)["seen_chapters"] == {"01/abc": 3, "02/abc": 1}
    for args in (("1", "abc", 1), ("01", "../x", 1), ("01", "abc", -1), ("01", "abc", True), ("01", "abc", "2")):
        with pytest.raises(InvalidInput):
            state.set_seen(tmp_path, nid, *args)
    with pytest.raises(InvalidInput):
        state.get_seen(tmp_path, nid, "x", "abc")


def test_state_updates_do_not_clobber_each_other(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "s1")
    state.set_seen(tmp_path, nid, "01", "abc", 2)
    state.set_last_position(tmp_path, nid, "#/", "书架")
    s = state.read_state(tmp_path, nid)
    assert s["world_done"] == ["s1"]
    assert s["seen_chapters"] == {"01/abc": 2}
    assert s["last_position"]["label"] == "书架"


def test_concurrent_state_updates(tmp_path, nid):
    threads = [threading.Thread(target=state.mark_world_done, args=(tmp_path, nid, f"s{i}")) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(state.world_done(tmp_path, nid)) == sorted(f"s{i}" for i in range(20))


# ---- 用量 ----


def write_usage(tmp_path, nid, rows):
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        for time, block, tin, tout in rows:
            record = {"time": time, "block": block, "model": "m", "tokens_in": tin, "tokens_out": tout}
            f.write(json.dumps(record) + "\n")


def test_append_and_read_usage(tmp_path, nid):
    assert state.read_usage(tmp_path, nid) == []
    state.append_usage(tmp_path, nid, "写章", "gpt", 10, 20)
    state.append_usage(tmp_path, nid, "聊天", "gpt", 1, 2)
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["model"], r["tokens_in"], r["tokens_out"]) for r in rows] == [
        ("写章", "gpt", 10, 20),
        ("聊天", "gpt", 1, 2),
    ]
    assert rows[0]["time"][:10] == date.today().isoformat()
    with pytest.raises(InvalidInput):
        state.append_usage(tmp_path, nid, "b", "m", -1, 0)
    with pytest.raises(InvalidInput):
        state.append_usage(tmp_path, nid, "b", "m", 1.5, 0)


def test_read_usage_skips_bad_lines(tmp_path, nid):
    write_usage(tmp_path, nid, [("2026-11-15T10:00:00+08:00", "写章", 1, 1)])
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        f.write("坏行\n[1]\n\n")
    assert len(state.read_usage(tmp_path, nid)) == 1


def test_usage_summary_by_day_and_block(tmp_path, nid):
    write_usage(
        tmp_path,
        nid,
        [
            ("2026-11-14T23:59:00+08:00", "写章", 100, 50),
            ("2026-11-15T00:01:00+08:00", "写章", 10, 5),
            ("2026-11-15T09:00:00+08:00", "聊天", 3, 2),
        ],
    )
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        f.write('{"time": "2026-11-15T10:00:00+08:00", "block": "x", "tokens_in": "a"}\n')  # 字段不对：不计
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 15)) == {
        "today": 20,
        "total": 170,
        "by_block": {"写章": 165, "聊天": 5},
    }
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 14))["today"] == 150
    assert state.usage_summary(tmp_path, nid, date(2026, 1, 1))["today"] == 0


def test_usage_summary_empty(tmp_path, nid):
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 15)) == {"today": 0, "total": 0, "by_block": {}}


def test_concurrent_append_usage(tmp_path, nid):
    threads = [threading.Thread(target=state.append_usage, args=(tmp_path, nid, "b", "m", 1, 1)) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(state.read_usage(tmp_path, nid)) == 20
    assert state.usage_summary(tmp_path, nid, date.today())["today"] == 40


def test_forget_seen_removes_only_that_card_and_tolerates_missing(tmp_path, nid):
    state.set_seen(tmp_path, nid, "01", "aaa", 3)
    state.set_seen(tmp_path, nid, "01", "bbb", 2)
    state.forget_seen(tmp_path, nid, "01", "aaa")
    assert state.get_seen(tmp_path, nid, "01", "aaa") == 0
    assert state.get_seen(tmp_path, nid, "01", "bbb") == 2
    state.forget_seen(tmp_path, nid, "01", "aaa")  # 没有记录不算错
    with pytest.raises(InvalidInput):
        state.forget_seen(tmp_path, nid, "01", "A")


def test_concurrent_state_reads_and_writes_do_not_fail(tmp_path, nid):
    errors = []

    def writer(i):
        try:
            for k in range(20):
                state.set_seen(tmp_path, nid, "01", "aaa", i * 100 + k)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def reader():
        try:
            for _ in range(40):
                state.read_state(tmp_path, nid)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)] + [
        threading.Thread(target=reader) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
