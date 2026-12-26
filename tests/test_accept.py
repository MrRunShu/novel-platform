"""认可：清 pending 的只有 cardstore.accept_card；
只有作者自己的动作触发（采纳、亲手改、开始写），AI 改的路径不触发。"""

import builders
import pytest
from conftest import FakeChat, FakeToolChat, ai_message, chat_send
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.service import Service
from novel_platform.storage import cardstore, novels, shelf
from novel_platform.storage.models import Card

CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"


def make(tmp_path, model=None):
    svc = Service(tmp_path, FakeModels(lambda: model))
    nid = builders.book(svc.root, "书")
    cid = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, cid, "# 初见\n卡的正文", source="ai")
    chapters = [builders.planned_chapter(tmp_path, nid, cid, story=f"任务{n}") for n in (1, 2)]
    return svc, nid, cid, chapters


def set_pending(tmp_path, nid, cid, pending):
    with novels.session(tmp_path, nid) as s:
        s.get(Card, cid).pending = pending


def pending_of(tmp_path, nid, cid):
    return cardstore.read_card(tmp_path, nid, cid)["pending"]


# ---- 路由 ----


def make_client(tmp_path):
    svc, nid, cid, chapters = make(tmp_path)
    return TestClient(create_app(svc)), svc, nid, cid, chapters


def url(nid, cid, tail=""):
    return f"/api/novels/{nid}/cards/{cid}{tail}"


def test_accepting_from_the_inbox_is_allowed_while_writing(tmp_path):
    client, svc, nid, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    with builders.busy_card(svc, nid, cid):  # 正在写章：结构修改被拒，采纳不是结构修改
        response = client.post(f"/api/novels/{nid}/inbox/card:{cid}/act", json={"key": "yes"})
    assert response.status_code == 200 and response.json()["change_id"]
    assert pending_of(tmp_path, nid, cid) == ""


def _calls(client, nid, cid, chapters):
    """作者亲手改的每条写路由：名字 -> 发一次请求。"""
    first = chapters[0]
    return {
        "put_card": lambda: client.put(url(nid, cid), json={"position": "开头", "body": "改过的卡纲"}),
        "put_core": lambda: client.put(url(nid, cid, "/console"), json={"core": "新核心"}),
        "add_chapter": lambda: client.post(url(nid, cid, "/chapters"), json={"story": "新章"}),
        "put_outline": lambda: client.put(url(nid, cid, f"/chapters/{first}/outline"), json={"story": "改了"}),
        "delete_chapter": lambda: client.delete(url(nid, cid, f"/chapters/{first}")),
    }


@pytest.mark.parametrize(
    "name",
    [
        "put_card",
        "put_core",
        "add_chapter",
        "put_outline",
        "delete_chapter",
    ],
)
def test_every_user_edit_route_accepts_the_card(tmp_path, name):
    client, _, nid, cid, chapters = make_client(tmp_path)
    call = _calls(client, nid, cid, chapters)[name]
    set_pending(tmp_path, nid, cid, "new")
    assert call().status_code == 200
    assert pending_of(tmp_path, nid, cid) == ""


def test_a_structure_edit_refused_because_the_card_is_being_written_does_not_accept(tmp_path):
    client, svc, nid, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    with builders.busy_card(svc, nid, cid):
        refused = client.post(url(nid, cid, "/chapters"), json={"story": "新章"})
    assert refused.status_code == 409
    assert pending_of(tmp_path, nid, cid) == "new"


def test_read_routes_do_not_accept(tmp_path):
    client, _, nid, cid, chapters = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    for tail in ("", "/route", "/push"):
        assert client.get(url(nid, cid, tail)).status_code == 200
    assert client.get(f"/api/novels/{nid}/chapters/{chapters[0]}/material").status_code == 200
    assert pending_of(tmp_path, nid, cid) == "new"


# ---- AI 改的路径 ----


def test_chat_edit_content_on_a_card_body_does_not_accept(tmp_path):
    edit = ai_message("", ("edit_content", {"ref": "card:X", "new_text": "# 新卡纲\n改了", "summary": "改卡纲"}))
    fake = FakeToolChat(script=[edit, ai_message("好了")])
    svc, nid, cid, _ = make(tmp_path, fake)
    edit.tool_calls[0]["args"]["ref"] = f"card:{cid}"
    set_pending(tmp_path, nid, cid, "new")
    events = list(chat_send(svc, nid, f"card:{cid}", "改一下"))
    assert any(e["event"] == "changed" for e in events)  # 真的改了
    assert cardstore.read_card(tmp_path, nid, cid)["body"] == "# 新卡纲\n改了"
    assert pending_of(tmp_path, nid, cid) == "new"


# ---- 开始写 ----


def test_starting_to_write_accepts_the_card(tmp_path):
    svc, nid, cid, _ = make(tmp_path, FakeChat(responses=[CHAPTER, "概述。"]))
    set_pending(tmp_path, nid, cid, "new")
    assert builders.write(svc, nid, cid).state == "done"
    assert pending_of(tmp_path, nid, cid) == ""


def test_a_refused_write_does_not_accept(tmp_path):
    svc, nid, cid, _ = make(tmp_path, FakeChat(responses=[]))
    set_pending(tmp_path, nid, cid, "new")
    with pytest.raises(InvalidInput):
        builders.start_write(svc, nid, cid, mode="continue")  # 没给章
    assert pending_of(tmp_path, nid, cid) == "new"
    with builders.busy_card(svc, nid, cid, "分章"), pytest.raises(InvalidInput, match="正在分章"):
        builders.start_write(svc, nid, cid)  # 请求没毛病，但卡上正有别的活
    assert pending_of(tmp_path, nid, cid) == "new"
