"""storage/state.py：书对象上的进度（book.db）、看过的章、用量.jsonl。"""

import json
import threading
from datetime import date

import pytest
from sqlalchemy import select

from conftest import fake_id
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import db, novels, plan, state
from novel_platform.storage.models import Book, SeenChapter


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "甲")


@pytest.fixture
def vol(tmp_path, nid):
    return plan.create_volume(tmp_path, nid)


@pytest.fixture
def cards(tmp_path, nid, vol):
    """两张卡 abc、def，各有两章；返回 {卡 id: [章 id…]}。"""
    out = {}
    for card in (fake_id("abc"), fake_id("def")):
        plan.add_card(tmp_path, nid, card, "", "x", volume=vol)
        out[card] = [plan.add_card_chapter(tmp_path, nid, card, t, "正文", volume=vol)["id"] for t in "一二"]
    return out


def test_missing_novel_is_not_found(tmp_path):
    for call in (
        lambda: state.world_done(tmp_path, "0" * 32),
        lambda: state.mark_world_done(tmp_path, "0" * 32, "s1"),
        lambda: state.get_last_position(tmp_path, "0" * 32),
        lambda: state.set_last_position(tmp_path, "0" * 32, "#/", "书架"),
        lambda: state.mark_opened(tmp_path, "0" * 32),
        lambda: state.get_last_opened(tmp_path, "0" * 32),
        lambda: state.get_seen(tmp_path, "0" * 32, fake_id("abc")),
        lambda: state.append_usage(tmp_path, "0" * 32, "b", "m", 1, 1),
    ):
        with pytest.raises(NotFound):
            call()
    assert not list(tmp_path.iterdir())


def test_progress_lives_on_the_book_row_and_no_state_file_is_written(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "s1")
    state.set_last_position(tmp_path, nid, "#/n/x", "总览")
    with db.session(tmp_path, nid) as s:
        book = s.get(Book, nid)
        assert book.world_done == ["s1"]
        assert book.last_position["route"] == "#/n/x"
    assert not list((tmp_path / nid).glob("*.json"))


def test_mark_world_done_dedups_and_keeps_order(tmp_path, nid):
    assert state.world_done(tmp_path, nid) == []
    for step in ("s1", "s2", "s1"):
        state.mark_world_done(tmp_path, nid, step)
    assert state.world_done(tmp_path, nid) == ["s1", "s2"]
    with pytest.raises(InvalidInput):
        state.mark_world_done(tmp_path, nid, "")


def test_mark_opened_records_a_time_that_orders_consecutive_opens(tmp_path, nid, monkeypatch):
    ticks = iter(f"2026-01-01T00:00:00.{n:06d}+00:00" for n in range(1, 100))
    monkeypatch.setattr(state, "stamp", lambda: next(ticks))  # 不依赖系统时钟精度：每次取到的时间严格递增
    assert state.get_last_opened(tmp_path, nid) is None
    state.mark_opened(tmp_path, nid)
    first = state.get_last_opened(tmp_path, nid)
    state.mark_opened(tmp_path, nid)
    second = state.get_last_opened(tmp_path, nid)
    assert "T" in first and second > first  # 微秒精度：同一秒里连开两次也分得出先后


def test_last_position(tmp_path, nid):
    assert state.get_last_position(tmp_path, nid) is None
    state.set_last_position(tmp_path, nid, "#/n/x/card/vol1/abc?chapter=2", "故事卡 abc 第 2 章")
    pos = state.get_last_position(tmp_path, nid)
    assert (pos["route"], pos["label"]) == ("#/n/x/card/vol1/abc?chapter=2", "故事卡 abc 第 2 章")
    assert "T" in pos["time"]
    state.set_last_position(tmp_path, nid, "#/n/x", "总览")
    assert state.get_last_position(tmp_path, nid)["route"] == "#/n/x"
    with pytest.raises(InvalidInput):
        state.set_last_position(tmp_path, nid, "", "x")


def test_seen_chapters_are_per_card_sets_of_chapter_ids(tmp_path, nid, cards):
    a, b = cards[fake_id("abc")]
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == set()
    state.set_seen(tmp_path, nid, fake_id("abc"), [a, b, a])
    state.set_seen(tmp_path, nid, fake_id("def"), cards[fake_id("def")][:1])
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == {a, b}
    assert state.get_seen(tmp_path, nid, fake_id("def")) == set(cards[fake_id("def")][:1])
    state.set_seen(tmp_path, nid, fake_id("abc"), [b])  # 整个换掉，不是追加
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == {b}
    state.set_seen(tmp_path, nid, fake_id("abc"), [])
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("def")) == set(cards[fake_id("def")][:1])


def test_set_seen_validates_ids_and_the_card(tmp_path, nid, cards):
    for args in (
        ("../x", []),
        ("abc", ["bad"]),
        ("abc", "ab12"),  # 不是列表
        (fake_id("abc"), 3),  # 旧的章数不再认
        (fake_id("abc"), [True]),
    ):
        with pytest.raises(InvalidInput):
            state.set_seen(tmp_path, nid, *args)
    with pytest.raises(NotFound):
        state.set_seen(tmp_path, nid, fake_id("zzz"), [])
    with pytest.raises(InvalidInput):
        state.get_seen(tmp_path, nid, "A")
    assert state.get_seen(tmp_path, nid, fake_id("zzz")) == set()  # 没有这张卡：没看过


def test_set_seen_skips_chapters_that_are_not_in_this_card(tmp_path, nid, cards):
    foreign = cards[fake_id("def")][0]
    state.set_seen(
        tmp_path, nid, fake_id("abc"), [cards[fake_id("abc")][0], foreign, fake_id("zz99")]
    )  # 别的卡的章、已被删的章：略过
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == {cards[fake_id("abc")][0]}


def test_seen_rows_disappear_when_the_chapter_or_card_is_deleted(tmp_path, nid, vol, cards):
    for card, chapter_ids in cards.items():
        state.set_seen(tmp_path, nid, card, chapter_ids)
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), cards[fake_id("abc")][0])
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == {cards[fake_id("abc")][1]}
    assert state.get_seen(tmp_path, nid, fake_id("def")) == set(cards[fake_id("def")])
    plan.delete_card(tmp_path, nid, fake_id("def"), volume=vol)
    assert state.get_seen(tmp_path, nid, fake_id("def")) == set()
    with db.session(tmp_path, nid) as s:
        assert [r.chapter_id for r in s.scalars(select(SeenChapter))] == [cards[fake_id("abc")][1]]


def test_has_new_chapter_is_a_finished_chapter_outside_the_seen_set(tmp_path, nid, vol, cards):
    state.set_seen(tmp_path, nid, fake_id("abc"), cards[fake_id("abc")])
    new = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "三", "正文", volume=vol)["id"]
    done = {c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), statuses=(plan.DONE,), volume=vol)}
    assert done - state.get_seen(tmp_path, nid, fake_id("abc")) == {new}


def test_progress_and_seen_updates_do_not_clobber_each_other(tmp_path, nid, cards):
    state.mark_world_done(tmp_path, nid, "s1")
    state.set_seen(tmp_path, nid, fake_id("abc"), cards[fake_id("abc")][:1])
    state.set_last_position(tmp_path, nid, "#/", "书架")
    assert state.world_done(tmp_path, nid) == ["s1"]
    assert state.get_seen(tmp_path, nid, fake_id("abc")) == set(cards[fake_id("abc")][:1])
    assert state.get_last_position(tmp_path, nid)["label"] == "书架"
    assert novels.get_meta(tmp_path, nid)["title"] == "甲"


def test_concurrent_world_done_updates_lose_nothing(tmp_path, nid):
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


def test_concurrent_seen_writes_and_reads_do_not_fail(tmp_path, nid, cards):
    errors = []

    def writer():
        try:
            for _ in range(20):
                state.set_seen(tmp_path, nid, fake_id("abc"), cards[fake_id("abc")])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def reader():
        try:
            for _ in range(40):
                assert state.get_seen(tmp_path, nid, fake_id("abc")) in (set(), set(cards[fake_id("abc")]))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer) for _ in range(4)] + [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
