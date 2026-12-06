"""storage/chat_sessions.py：聊天对话的元数据（名字、推演标记、最后使用时间）。"""

import pytest

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import chat_sessions, ids, novels, plan


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


def make(tmp_path, nid, **kwargs):
    return chat_sessions.create(tmp_path, nid, **{"deduce": False, "started_on": "world", **kwargs})


def test_create_gives_an_unnamed_session_with_a_fresh_id(tmp_path, nid):
    made = make(tmp_path, nid, deduce=True, started_on="volume:abc")
    assert len(made["id"]) == ids.ID_LEN and made["title"] == ""
    assert made["deduce"] is True and made["started_on"] == "volume:abc"
    assert made["created"] == made["last_used"] != ""
    assert chat_sessions.get(tmp_path, nid, made["id"]) == made


def test_list_is_newest_used_first_and_touch_moves_a_session_up(tmp_path, nid, monkeypatch):
    # 这台机器的时钟约 15 毫秒才跳一次，连着建的几个对话可能同一个时间戳：让时间戳严格递增
    ticks = iter(range(1, 1000))
    monkeypatch.setattr(chat_sessions, "stamp", lambda: f"2026-01-01T00:00:{next(ticks):03d}")
    first, second, third = (make(tmp_path, nid)["id"] for _ in range(3))
    assert [s["id"] for s in chat_sessions.list_sessions(tmp_path, nid)] == [third, second, first]
    chat_sessions.touch(tmp_path, nid, first)
    assert [s["id"] for s in chat_sessions.list_sessions(tmp_path, nid)] == [first, third, second]


def test_title_is_set_only_when_empty(tmp_path, nid):
    sid = make(tmp_path, nid)["id"]
    assert chat_sessions.set_title(tmp_path, nid, sid, "第三卷的结局", only_if_empty=True) is True
    assert (
        chat_sessions.set_title(tmp_path, nid, sid, "别的名字", only_if_empty=True) is False
    )  # 已有名字，自动起名不覆盖
    assert chat_sessions.get(tmp_path, nid, sid)["title"] == "第三卷的结局"
    assert chat_sessions.set_title(tmp_path, nid, sid, " 手动改的 ") is True  # 作者手动改名随时可以，两端空白去掉
    assert chat_sessions.get(tmp_path, nid, sid)["title"] == "手动改的"


@pytest.mark.parametrize("bad", ["", "   ", "字" * (chat_sessions.TITLE_MAX + 1), None])
def test_title_rejects_empty_and_too_long(tmp_path, nid, bad):
    sid = make(tmp_path, nid)["id"]
    with pytest.raises(InvalidInput):
        chat_sessions.set_title(tmp_path, nid, sid, bad)
    with pytest.raises(InvalidInput):
        chat_sessions.set_title(tmp_path, nid, sid, bad, only_if_empty=True)
    assert chat_sessions.get(tmp_path, nid, sid)["title"] == ""


def test_delete_removes_only_that_session(tmp_path, nid):
    keep, gone = make(tmp_path, nid)["id"], make(tmp_path, nid)["id"]
    chat_sessions.delete(tmp_path, nid, gone)
    assert [s["id"] for s in chat_sessions.list_sessions(tmp_path, nid)] == [keep]
    with pytest.raises(NotFound):
        chat_sessions.delete(tmp_path, nid, gone)


def test_unknown_or_malformed_session_id_and_unknown_novel(tmp_path, nid):
    with pytest.raises(NotFound):
        chat_sessions.get(tmp_path, nid, "0" * ids.ID_LEN)
    with pytest.raises(InvalidInput):
        chat_sessions.get(tmp_path, nid, "../x")
    with pytest.raises(NotFound):
        chat_sessions.list_sessions(tmp_path, "0" * 32)


def test_sessions_belong_to_their_own_book(tmp_path, nid):
    other = novels.create(tmp_path, "乙")
    sid = make(tmp_path, nid)["id"]
    assert chat_sessions.list_sessions(tmp_path, other) == []
    with pytest.raises(NotFound):
        chat_sessions.get(tmp_path, other, sid)  # 一个对话只属于它所在的书
