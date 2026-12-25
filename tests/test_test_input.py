"""测试用补充输入（NOVEL_TEST_INPUTS）：关闭时不改任何东西；开启时补充文字拼进用户消息、干跑不调模型。"""

import pytest
from conftest import PLAN_GUIDE, FakeChat
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.llm import test_input
from novel_platform.llm.client import ask
from novel_platform.service import Service
from novel_platform.storage import cardstore, shelf

ROLE = "annotate_plan"
REPLY = '{"changes": [{"target": "card", "field": "endpoint", "value": "上了山"}], "reply": "改了"}'
NOTE = {"notes": [{"target": {"kind": "endpoint"}, "text": "停在山上"}]}
PASTED = "前面各卷概要：第一卷主角入山。"


@pytest.fixture(autouse=True)
def _clean_state():
    test_input.reset()
    yield
    test_input.reset()


def client_and_card(tmp_path, fake):
    """环境变量要在调用本函数之前设好：create_app 按它决定挂不挂路由。"""
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 入山\n\n主角入山拜师")
    url = f"/api/novels/{nid}/cards/{card}/annotations/apply"
    return TestClient(create_app(svc)), url


def test_off_unchanged(monkeypatch):
    monkeypatch.delenv("NOVEL_TEST_INPUTS", raising=False)
    test_input.put(ROLE, PASTED)  # 即使内存里有，功能关闭就不能生效
    test_input.set_dry_run(True)
    fake = FakeChat(responses=["好"])
    assert ask(fake, ROLE, "用户消息", lambda r: r, system="系统消息") == "好"
    assert fake.calls == [("系统消息", "用户消息")]


def test_on_injected(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    fake = FakeChat(responses=[REPLY])
    client, url = client_and_card(tmp_path, fake)
    assert client.put(f"/api/test-input/{ROLE}", json={"text": PASTED}).status_code == 200
    assert client.get("/api/test-input").json() == {"texts": {ROLE: PASTED}}
    assert client.post(url, json=NOTE).status_code == 200
    user = fake.calls[0][1]
    assert user.endswith(f"{test_input.MARK}\n{PASTED}")
    assert "停在山上" in user  # 原来的内容还在
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert PASTED.encode() not in path.read_bytes(), path

    assert client.delete(f"/api/test-input/{ROLE}").status_code == 200
    assert client.get("/api/test-input").json() == {"texts": {}}


def test_dry_run(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    fake = FakeChat(responses=[REPLY])
    client, url = client_and_card(tmp_path, fake)
    client.put(f"/api/test-input/{ROLE}", json={"text": PASTED})
    assert client.put("/api/test-input-dry-run", json={"on": True}).status_code == 200
    resp = client.post(url, json=NOTE)
    assert resp.status_code == 200
    body = resp.json()
    assert body["dry_run"] is True and body["system"] and PASTED in body["user"]
    assert fake.calls == []  # 没调模型


def test_route_absent(tmp_path, monkeypatch):
    monkeypatch.delenv("NOVEL_TEST_INPUTS", raising=False)
    client = TestClient(create_app(Service(tmp_path, FakeModels(lambda: None))))
    assert client.get("/api/test-input").status_code == 404
    resp = client.put("/api/test-input-dry-run", json={"on": True})  # 静态文件挂载会让它是 405，不是 404
    assert resp.status_code != 200 and "dry_run" not in resp.text


@pytest.mark.parametrize("role", sorted(test_input.NO_DRY_RUN_ROLES))
def test_write_chain_roles_ignore_dry_run(monkeypatch, role):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    test_input.put(role, PASTED)
    test_input.set_dry_run(True)
    fake = FakeChat(responses=["好"])
    assert ask(fake, role, "用户消息", lambda r: r, system="系统消息") == "好"
    assert len(fake.calls) == 1  # 没抛 DryRun，模型被调了一次
    expected = "用户消息" + chr(10) * 2 + test_input.MARK + chr(10) + PASTED
    assert fake.calls[0][1] == expected  # 补充文字照样拼进去
