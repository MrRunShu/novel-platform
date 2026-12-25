"""聊天的 HTTP 层：SSE 事件序列、开流前的 JSON 错误、待回答的卡，以及读取加锁的并发。"""

import json
import threading

import pytest
from conftest import ai_message, fake_id, volume_page
from fastapi.testclient import TestClient
from test_chat import ASK_QUESTION, CONFIRM, DOC, DOC_ID, EDIT, QCARD, make, new_card

from novel_platform.app import create_app
from novel_platform.storage import docs, files, undo


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def _url(nid, session_id, tail=""):
    return f"/api/novels/{nid}/chat/{session_id}{tail}"


def _sid(client, nid):
    """走真实接口建一个对话并取好名字（有名字就不会触发自动起名，不多调一次模型）。"""
    made = client.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": "world"}).json()
    client.put(f"/api/novels/{nid}/chat-sessions/{made['id']}", json={"title": "测试"})
    return made["id"]


def _with_scope(body, page_scope="world"):
    return {"page_scope": page_scope, **body}


def _sse(response):
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line[len("event: ") :]
        elif line.startswith("data: "):
            events.append((name, json.loads(line[len("data: ") :])))
    return events


def _post(client, url, body, page_scope="world"):
    with client.stream("POST", url, json=_with_scope(body, page_scope)) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return _sse(response)


def _setup(tmp_path, script):
    svc, nid, fake = make(tmp_path, script)
    return svc, nid, fake, TestClient(create_app(svc))


def _tokens(events):
    return "".join(d["text"] for n, d in events if n == "token")


def test_send_streams_tokens_then_done(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("你好，想聊哪一部分？")])
    sid = _sid(client, nid)
    events = _post(client, _url(nid, sid), {"text": "你好"})
    assert {n for n, _ in events} == {"thinking", "token", "done"} and events[-1] == ("done", {"pending": False})
    assert _tokens(events) == "你好，想聊哪一部分？"


def test_edit_shows_up_as_changed_in_overview_and_can_be_undone(tmp_path):
    svc, nid, _, client = _setup(tmp_path, [ai_message("我来改。", EDIT), ai_message("改好了。")])
    sid = _sid(client, nid)
    events = _post(client, _url(nid, sid), {"text": "改一下"})
    [changed] = [d for n, d in events if n == "changed"]
    assert changed["ref"] == DOC
    listed = client.get(f"/api/novels/{nid}/overview").json()["changes"]
    assert changed["change_id"] in [c["change_id"] for c in listed]
    assert client.post(f"/api/novels/{nid}/undo/{changed['change_id']}").status_code == 200
    assert docs.get_doc(tmp_path, nid, DOC_ID)["text"] == "原来的总纲"


def test_question_card_then_answer_continues_the_stream(tmp_path):
    svc, nid, _, client = _setup(tmp_path, [ai_message("先问你一个。", ASK_QUESTION), ai_message("好，按孤儿来。")])
    sid, page = _sid(client, nid), volume_page(svc, nid)  # 世界观页没有问题卡
    first = _post(client, _url(nid, sid), {"text": "开始"}, page)
    assert [n for n, _ in first][-2:] == ["card", "done"] and first[-1][1] == {"pending": True}
    card = first[-2][1]
    assert card["card"] == QCARD
    assert client.get(_url(nid, sid)).json()["pending"] == card

    answer = {"answers": {"q1": {"choices": ["孤儿"], "text": ""}}}
    second = _post(client, _url(nid, sid, "/answer"), {"answer": answer, "interrupt_id": card["interrupt_id"]}, page)
    assert _tokens(second) == "好，按孤儿来。" and second[-1] == ("done", {"pending": False})
    assert client.get(_url(nid, sid)).json()["pending"] is None


def test_confirm_card_answer(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("", ("ask_user", CONFIRM)), ai_message("收到")])
    sid = _sid(client, nid)
    first = _post(client, _url(nid, sid), {"text": "开始"})
    assert first[-2][1]["type"] == "confirm"
    body = {"answer": "primary", "interrupt_id": first[-2][1]["interrupt_id"]}
    second = _post(client, _url(nid, sid, "/answer"), body)
    assert _tokens(second) == "收到"


def test_history_returns_messages(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("在的。")])
    sid = _sid(client, nid)
    assert client.get(_url(nid, sid)).json() == {
        "messages": [],
        "pending": None,
        "busy": False,
        "context_summarized": False,
    }
    _post(client, _url(nid, sid), {"text": "你好", "quote": {"ref": DOC, "text": "原来"}})
    messages = client.get(_url(nid, sid)).json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["quote"] == {"ref": DOC, "text": "原来"} and messages[1]["text"] == "在的。"


@pytest.mark.parametrize(
    ("scope", "status", "error"),
    [
        ("oops", 400, "InvalidInput"),
        (f"volume:{fake_id('zzzz')}", 404, "NotFound"),
        (f"card:{fake_id('zzz')}", 404, "NotFound"),
    ],
)
def test_bad_page_scope_fails_before_the_stream_as_json(tmp_path, scope, status, error):
    _, nid, _, client = _setup(tmp_path, [ai_message("x")])
    sid = _sid(client, nid)
    new_card(tmp_path, nid)
    for response in (
        client.post(_url(nid, sid), json=_with_scope({"text": "hi"}, scope)),
        client.post(_url(nid, sid, "/answer"), json=_with_scope({"answer": "primary", "interrupt_id": "x"}, scope)),
    ):
        assert response.status_code == status
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["error"] == error


@pytest.mark.parametrize(("session_id", "status"), [("nope", 400), ("0" * 12, 404)])
def test_bad_session_fails_before_the_stream_as_json(tmp_path, session_id, status):
    _, nid, _, client = _setup(tmp_path, [ai_message("x")])
    for response in (
        client.post(_url(nid, session_id), json=_with_scope({"text": "hi"})),
        client.post(_url(nid, session_id, "/answer"), json=_with_scope({"answer": "primary", "interrupt_id": "x"})),
        client.get(_url(nid, session_id)),
    ):
        assert response.status_code == status
        assert response.headers["content-type"].startswith("application/json")


def test_unknown_novel_is_404(tmp_path):
    _, _, _, client = _setup(tmp_path, [])
    assert client.post(_url("0" * 32, "0" * 12), json=_with_scope({"text": "hi"})).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"text": ""},
        {"text": "   "},
        {"text": "字" * 4001},
        {"text": "x", "quote": {"ref": DOC, "text": "字" * 8001}},
        {"text": "x", "quote": {"ref": "字" * 201, "text": "a"}},
        {"text": "x", "modifier": {"ref": "字" * 201}},
    ],
)
def test_send_validates_body(tmp_path, body):
    _, nid, _, client = _setup(tmp_path, [ai_message("x")])
    sid = _sid(client, nid)
    assert client.post(_url(nid, sid), json=_with_scope(body)).status_code == 422


def test_send_requires_page_scope(tmp_path):
    _, nid, _, client = _setup(tmp_path, [ai_message("x")])
    sid = _sid(client, nid)
    assert client.post(_url(nid, sid), json={"text": "hi"}).status_code == 422


def test_answer_requires_page_scope(tmp_path):
    svc, nid, _, client = _setup(tmp_path, [ai_message("", ASK_QUESTION)])
    sid, page = _sid(client, nid), volume_page(svc, nid)  # 世界观页没有问题卡
    card = _post(client, _url(nid, sid), {"text": "开始"}, page)[-2][1]
    body = {"answer": {"skip": True}, "interrupt_id": card["interrupt_id"]}
    assert client.post(_url(nid, sid, "/answer"), json=body).status_code == 422
    assert client.post(_url(nid, sid, "/answer"), json=_with_scope(body, page)).status_code == 200


def test_answer_without_a_card_and_bad_answers_are_400(tmp_path):
    svc, nid, _, client = _setup(tmp_path, [ai_message("", ASK_QUESTION)])
    sid, page = _sid(client, nid), volume_page(svc, nid)  # 世界观页没有问题卡
    skip = {"answer": {"skip": True}, "interrupt_id": "x"}
    assert client.post(_url(nid, sid, "/answer"), json=_with_scope(skip, page)).status_code == 400
    card = _post(client, _url(nid, sid), {"text": "开始"}, page)[-2][1]
    bad = {"answer": {"bad": 1}, "interrupt_id": card["interrupt_id"]}
    assert client.post(_url(nid, sid, "/answer"), json=_with_scope(bad, page)).status_code == 400
    stale = client.post(_url(nid, sid, "/answer"), json=_with_scope(skip, page))
    assert stale.status_code == 400 and "过时" in stale.json()["detail"]
    unnamed = _with_scope({"answer": {"skip": True}}, page)
    assert client.post(_url(nid, sid, "/answer"), json=unnamed).status_code == 422


def test_answer_body_has_a_size_limit(tmp_path):
    _, nid, _, client = _setup(tmp_path, [])
    sid = _sid(client, nid)
    for answer in ("字" * 20001, {"answers": {"q1": {"choices": [], "text": "字" * 20000}}}):
        assert client.post(_url(nid, sid, "/answer"), json=_with_scope({"answer": answer})).status_code == 422


def test_quote_and_modifier_reach_the_model(tmp_path):
    _, nid, fake, client = _setup(tmp_path, [ai_message("好")])
    sid = _sid(client, nid)
    _post(client, _url(nid, sid), {"text": "改这里", "quote": {"ref": DOC, "text": "原来的"}, "modifier": {"ref": DOC}})
    assert "原来的" in fake.seen[0][-1].content


# ---- 读取加锁 ----


def test_read_text_never_trips_over_a_concurrent_replace(tmp_path):
    path = tmp_path / "a.md"
    versions = {f"版本{n}" * 50 for n in range(200)}
    files.write_text(path, "版本0" * 50)
    errors, seen = [], []

    def writer():
        try:
            for n in range(200):
                files.write_text(path, f"版本{n}" * 50)
        except Exception as exc:
            errors.append(exc)

    def reader():
        try:
            for _ in range(200):
                seen.append(files.read_text(path))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and len(seen) == 200 and set(seen) <= versions
