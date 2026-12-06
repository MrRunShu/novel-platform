"""聊天对话列表的 HTTP 层：列出、新建、改名、删除，以及第一条消息之后的自动起名。"""

import json

import pytest
from conftest import ai_message, fake_id, wait_for_title
from fastapi.testclient import TestClient
from test_chat import make, new_card

from novel_platform.app import create_app
from novel_platform.storage import chat_sessions


def _setup(tmp_path, script=()):
    svc, nid, fake = make(tmp_path, list(script))
    return svc, nid, fake, TestClient(create_app(svc))


def _url(nid, tail=""):
    return f"/api/novels/{nid}/chat-sessions{tail}"


def _create(client, nid, **body):
    response = client.post(_url(nid), json={"deduce": False, "started_on": "world", **body})
    assert response.status_code == 200
    return response.json()


def _send(client, nid, sid, text="你好", page_scope="world"):
    with client.stream(
        "POST", f"/api/novels/{nid}/chat/{sid}", json={"page_scope": page_scope, "text": text}
    ) as response:
        assert response.status_code == 200
        return [line for line in response.iter_lines() if line.startswith("event: ")]


def test_list_is_empty_for_a_new_book(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    assert client.get(_url(nid)).json() == []


def test_create_returns_the_session_and_list_shows_newest_used_first(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    first = _create(client, nid)
    second = _create(client, nid, deduce=True)
    assert set(second) == {"id", "title", "deduce", "started_on", "created", "last_used"}
    assert second["deduce"] is True and first["deduce"] is False and second["title"] == ""
    assert [s["id"] for s in client.get(_url(nid)).json()] == [second["id"], first["id"]]


def test_sending_moves_the_session_to_the_top(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("好")])
    first = _create(client, nid)
    client.put(_url(nid, f"/{first['id']}"), json={"title": "老的"})
    _create(client, nid)
    _send(client, nid, first["id"])
    assert client.get(_url(nid)).json()[0]["id"] == first["id"]


def test_create_checks_started_on(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    new_card(tmp_path, nid)
    assert client.post(_url(nid), json={"deduce": False, "started_on": "oops"}).status_code == 400
    assert client.post(_url(nid), json={"started_on": f"volume:{fake_id('zzzz')}"}).status_code == 404
    assert client.post(_url(nid), json={"deduce": False}).status_code == 422
    assert client.get(_url(nid)).json() == []  # 失败的不留下空对话
    assert client.post(_url("0" * 32), json={"started_on": "world"}).status_code == 404


def test_rename(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    sid = _create(client, nid)["id"]
    response = client.put(_url(nid, f"/{sid}"), json={"title": "我起的名字"})
    assert response.status_code == 200 and response.json()["title"] == "我起的名字"
    assert client.get(_url(nid)).json()[0]["title"] == "我起的名字"


def test_rename_errors(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    sid = _create(client, nid)["id"]
    assert client.put(_url(nid, f"/{sid}"), json={"title": "  "}).status_code == 400
    assert client.put(_url(nid, f"/{sid}"), json={"title": ""}).status_code == 400
    assert client.put(_url(nid, f"/{'0' * 12}"), json={"title": "x"}).status_code == 404
    assert client.put(_url(nid, f"/{sid}"), json={}).status_code == 422


def test_delete_removes_the_session_and_its_messages(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("好")])
    sid = _create(client, nid)["id"]
    client.put(_url(nid, f"/{sid}"), json={"title": "x"})
    _send(client, nid, sid)
    assert client.delete(_url(nid, f"/{sid}")).status_code == 200
    assert client.get(_url(nid)).json() == []
    assert client.get(f"/api/novels/{nid}/chat/{sid}").status_code == 404


def test_delete_errors(tmp_path):
    _, nid, _, client = _setup(tmp_path)
    assert client.delete(_url(nid, f"/{'0' * 12}")).status_code == 404
    assert client.delete(_url(nid, "/bad")).status_code == 400


def test_delete_busy_session_is_rejected(tmp_path):
    svc, nid, _, client = _setup(tmp_path, [ai_message("好")])
    sid = _create(client, nid)["id"]
    client.put(_url(nid, f"/{sid}"), json={"title": "x"})
    events = svc.chat.send(nid, sid, "world", "嗨")  # 占着位，还没开始迭代
    response = client.delete(_url(nid, f"/{sid}"))
    assert response.status_code == 400 and "正在回复" in response.json()["detail"]
    list(events)
    assert client.delete(_url(nid, f"/{sid}")).status_code == 200


# ---- 自动起名 ----


def test_first_message_names_the_session_and_a_renamed_one_is_not_overwritten(tmp_path):
    svc, nid, fake, client = _setup(tmp_path, [ai_message("在的。"), ai_message("第三卷的结局"), ai_message("又答了")])
    sid = _create(client, nid)["id"]
    names = _send(client, nid, sid, "我想聊聊第三卷的结局")
    assert names[-1] == "event: done"
    assert wait_for_title(tmp_path, nid, sid) == "第三卷的结局"
    assert "我想聊聊第三卷的结局" in fake.seen[1][-1].content  # 起名只看第一句话
    client.put(_url(nid, f"/{sid}"), json={"title": "我改的"})
    _send(client, nid, sid, "第二句")
    assert fake.i == 3  # 名字已经有了：不再调起名
    assert chat_sessions.get(tmp_path, nid, sid)["title"] == "我改的"


def test_naming_failure_is_silent_and_leaves_the_title_empty(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("在的。")])  # 没有起名那条回复：模型调用会失败
    sid = _create(client, nid)["id"]
    names = _send(client, nid, sid)
    assert "event: error" not in names and names[-1] == "event: done"
    assert wait_for_title(tmp_path, nid, sid, timeout=0.5) == ""
    assert json.loads(json.dumps(client.get(_url(nid)).json()))[0]["title"] == ""


def test_a_session_that_already_has_a_title_is_not_named_again(tmp_path):
    _, nid, fake, client = _setup(tmp_path, [ai_message("在的。")])
    sid = _create(client, nid)["id"]
    client.put(_url(nid, f"/{sid}"), json={"title": "有名字了"})
    _send(client, nid, sid)
    assert fake.i == 1


@pytest.mark.parametrize("deduce", [False, True])
def test_both_kinds_of_session_get_named(tmp_path, deduce):
    _, nid, _, client = _setup(tmp_path, [ai_message("好"), ai_message("起好的名字")])
    sid = _create(client, nid, deduce=deduce)["id"]
    _send(client, nid, sid)
    assert wait_for_title(tmp_path, nid, sid) == "起好的名字"
