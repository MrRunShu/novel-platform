"""旧 chat.db 转会话文件。样本和历史接口返回由改造前的代码生成（tests/fixtures/old_chat/）。"""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeToolChat, ai_message
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import convert_chat, transcript, undo

OLD = Path(__file__).parent / "fixtures" / "old_chat"
EXPECTED = json.loads((OLD / "history.json").read_text(encoding="utf-8"))
NID = EXPECTED["novel_id"]


@pytest.fixture
def root(tmp_path):
    shutil.copytree(OLD, tmp_path / NID, ignore=shutil.ignore_patterns("history.json"))
    return tmp_path


def _session_files(root):
    return {p.name: p.read_bytes() for p in (root / NID / "会话").glob("*.jsonl")}


def _without_ids(history: dict) -> dict:
    """uuid 是新记法才有的；卡的 interrupt_id 从 langgraph 的暂停号换成了那条回复的 uuid。"""
    for message in history["messages"]:
        message.pop("uuid", None)
        message.pop("rewindable", None)
    if history["pending"]:
        history["pending"].pop("interrupt_id")
    return history


def _client(root, script=()):
    undo._store.clear()
    model = FakeToolChat(script=list(script))
    return TestClient(create_app(Service(root, lambda: model, GUIDE, PLAN_GUIDE, check_chapter_end=False)))


def _everything(root):
    """会话文件和书的全部内容（页面请求记录除外）；数据库比内容（打开就会动 wal 文件）。"""
    found = {}
    for path in (root / NID).rglob("*"):
        if "轨迹" in path.parts:
            continue
        if path.suffix == ".db":
            conn = sqlite3.connect(path)
            found[path.name] = list(conn.iterdump())
            conn.close()
        elif path.is_file() and ".db-" not in path.name:
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def _user_items(client, session_id):
    messages = client.get(f"/api/novels/{NID}/chat/{session_id}").json()["messages"]
    return [m for m in messages if m["role"] == "user"]


def test_converted_sentences_cannot_be_rewound_but_can_be_forked(root):
    convert_chat.convert(root)
    client = _client(root, [ai_message("好的。")])
    session_id = max(EXPECTED["sessions"], key=lambda s: len(EXPECTED["sessions"][s]["messages"]))
    url = f"/api/novels/{NID}/chat/{session_id}"
    old = _user_items(client, session_id)
    assert old and all(m["rewindable"] is False for m in old)
    answer = next(
        x["uuid"] for x in transcript.rows(root, NID, session_id) if x["type"] == "tool_result"
    )  # 问题卡回答所在的那种行

    before = _everything(root)
    for turn_id in [m["uuid"] for m in old] + [answer]:
        res = client.post(f"{url}/rewind", json={"uuid": turn_id})
        assert res.status_code == 400 and "改造前" in res.json()["detail"] and "分叉" in res.json()["detail"], res.text
    assert _everything(root) == before

    made = client.post(f"{url}/fork", json={"uuid": old[-1]["uuid"]}).json()["id"]
    copied = _user_items(client, made)
    assert [m["uuid"] for m in copied] == [m["uuid"] for m in old[:-1]]
    res = client.post(f"/api/novels/{NID}/chat/{made}/rewind", json={"uuid": copied[0]["uuid"]})
    assert res.status_code == 400 and "改造前" in res.json()["detail"], res.text

    said = client.post(url, json={"page_scope": "world", "text": "转换之后的新话"})
    assert "event: done" in said.text and "event: error" not in said.text, said.text
    new = _user_items(client, session_id)[-1]
    assert new["text"] == "转换之后的新话" and "rewindable" not in new
    assert client.post(f"{url}/rewind", json={"uuid": new["uuid"]}).status_code == 200
    assert [m["uuid"] for m in _user_items(client, session_id)] == [m["uuid"] for m in old]


def test_the_page_history_is_the_same_after_converting(root):
    old_db = (root / NID / "chat.db").read_bytes()
    assert len(convert_chat.convert(root)) == len(EXPECTED["sessions"])
    assert (root / NID / "chat.db").read_bytes() == old_db
    undo._store.clear()
    service = Service(root, lambda: FakeToolChat(script=[]), GUIDE, PLAN_GUIDE, check_chapter_end=False)
    client = TestClient(create_app(service))
    for session_id, expected in EXPECTED["sessions"].items():
        got = client.get(f"/api/novels/{NID}/chat/{session_id}").json()
        assert _without_ids(got) == _without_ids(json.loads(json.dumps(expected)))


def test_running_again_writes_nothing_and_finishes_a_half_written_file(root):
    convert_chat.convert(root)
    done = _session_files(root)
    assert convert_chat.convert(root) == []
    assert _session_files(root) == done
    name, content = max(done.items(), key=lambda x: len(x[1]))
    path = root / NID / "会话" / name
    lines = content.splitlines(keepends=True)
    path.write_bytes(b"".join(lines[:2]))  # 上次写到一半
    assert convert_chat.convert(root) == [(NID, path.stem)]
    kept = [json.loads(x)["uuid"] for x in path.read_bytes().splitlines()]
    assert kept == [json.loads(x)["uuid"] for x in lines]
    assert convert_chat.convert(root) == []


def test_a_conflicting_session_file_stops_everything(root):
    convert_chat.convert(root)
    first, second = sorted((root / NID / "会话").glob("*.jsonl"))
    first.unlink()
    rows = second.read_bytes().splitlines(keepends=True)
    second.write_bytes(b"".join([rows[1], rows[0], *rows[2:]]))  # 旧消息的先后对不上
    before = _session_files(root)
    with pytest.raises(convert_chat.CannotConvert, match="对不上"):
        convert_chat.convert(root)
    assert _session_files(root) == before


@pytest.mark.parametrize("how", ["said", "button", "rewound-to-start"])
def test_old_sentences_go_before_what_the_new_software_already_wrote(root, how):
    session_id = max(EXPECTED["sessions"], key=lambda s: len(EXPECTED["sessions"][s]["messages"]))
    url = f"/api/novels/{NID}/chat/{session_id}"
    client = _client(root, [ai_message("好的。")])
    if how == "button":
        transcript.action(root, NID, session_id, "pressed", "POST", "/x")
    else:
        said = client.post(url, json={"page_scope": "world", "text": "转换之前的新话"})
        assert "event: done" in said.text and "event: error" not in said.text, said.text
    if how == "rewound-to-start":
        [first] = _user_items(client, session_id)
        assert client.post(f"{url}/rewind", json={"uuid": first["uuid"]}).status_code == 200
    new = _user_items(client, session_id)

    assert (NID, session_id) in convert_chat.convert(root)
    done = _session_files(root)
    assert convert_chat.convert(root) == []
    assert _session_files(root) == done

    items = _user_items(client, session_id)
    old = items[: len(items) - len(new)]
    assert old and all(m["rewindable"] is False for m in old)
    assert items[len(old) :] == new
    if how == "said":
        assert client.post(f"{url}/rewind", json={"uuid": new[0]["uuid"]}).status_code == 200
        assert _user_items(client, session_id) == old
    if how == "button":
        tree = [x for x in transcript.rows(root, NID, session_id) if "uuid" in x]
        assert [x["type"] for x in tree][-1] == "action" and tree[-1]["parentUuid"] == tree[-2]["uuid"]
