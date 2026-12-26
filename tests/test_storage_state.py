"""storage/state.py：书对象上的进度（book.db）、用量.jsonl。"""

import json
import threading
from datetime import date

import pytest

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import db, novels, state
from novel_platform.storage.models import Book


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "甲")


def test_missing_novel_is_not_found(tmp_path):
    for call in (
        lambda: state.mark_opened(tmp_path, "0" * 32),
        lambda: state.get_last_opened(tmp_path, "0" * 32),
        lambda: state.append_usage(tmp_path, "0" * 32, "b", "m", 1, 1),
    ):
        with pytest.raises(NotFound):
            call()
    assert not list(tmp_path.iterdir())


def test_progress_lives_on_the_book_row_and_no_state_file_is_written(tmp_path, nid):
    state.mark_opened(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        assert s.get(Book, nid).last_opened
    assert not list((tmp_path / nid).glob("*.json"))


def test_mark_opened_records_a_time_that_orders_consecutive_opens(tmp_path, nid, monkeypatch):
    ticks = iter(f"2026-01-01T00:00:00.{n:06d}+00:00" for n in range(1, 100))
    monkeypatch.setattr(state, "stamp", lambda: next(ticks))  # 不依赖系统时钟精度：每次取到的时间严格递增
    assert state.get_last_opened(tmp_path, nid) is None
    state.mark_opened(tmp_path, nid)
    first = state.get_last_opened(tmp_path, nid)
    state.mark_opened(tmp_path, nid)
    second = state.get_last_opened(tmp_path, nid)
    assert "T" in first and second > first  # 微秒精度：同一秒里连开两次也分得出先后


# ---- 用量 ----


def write_usage(tmp_path, nid, rows):
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        for time, task, tin, tout in rows:
            record = {"time": time, "task": task, "model": "m", "tokens_in": tin, "tokens_out": tout}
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
    write_usage(tmp_path, nid, [("2026-11-15T10:00:00+08:00", "writing", 1, 1)])
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        f.write("坏行\n[1]\n\n")
    assert len(state.read_usage(tmp_path, nid)) == 1


def test_usage_summary_by_day_and_task(tmp_path, nid):
    write_usage(
        tmp_path,
        nid,
        [
            ("2026-11-14T23:59:00+08:00", "writing", 100, 50),
            ("2026-11-15T00:01:00+08:00", "writing", 10, 5),
            ("2026-11-15T09:00:00+08:00", "chat", 3, 2),
        ],
    )
    with open(tmp_path / nid / "用量.jsonl", "a", encoding="utf-8") as f:
        f.write('{"time": "2026-11-15T10:00:00+08:00", "block": "x", "tokens_in": "a"}\n')  # 字段不对：不计
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 15)) == {
        "today": 20,
        "total": 170,
        "by_task": {"writing": 165, "chat": 5},
    }
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 14))["today"] == 150
    assert state.usage_summary(tmp_path, nid, date(2026, 1, 1))["today"] == 0


def test_usage_summary_empty(tmp_path, nid):
    assert state.usage_summary(tmp_path, nid, date(2026, 11, 15)) == {"today": 0, "total": 0, "by_task": {}}


def test_concurrent_append_usage(tmp_path, nid):
    threads = [threading.Thread(target=state.append_usage, args=(tmp_path, nid, "b", "m", 1, 1)) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(state.read_usage(tmp_path, nid)) == 20
    assert state.usage_summary(tmp_path, nid, date.today())["today"] == 40
