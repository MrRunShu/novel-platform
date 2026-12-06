"""GET /api/novels/{id}/ledger：信息账本只读接口。"""

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import cardplan, lines, plan

CARD = fake_id("abc")


@pytest.fixture
def env(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, CARD, "", "# 入山\n正文", volume=vol)
    chapters = [{"task": "甲", "end_state": "乙", "knowings": [{"fact": "账本被调包", "who": "读者"}]}]
    chapters.append({"task": "丙", "end_state": "丁", "knowings": [{"fact": "账本被调包", "who": "罗兰"}]})
    cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)
    return TestClient(create_app(svc)), svc, nid, tmp_path


def test_get_ledger_returns_an_empty_list_for_a_book_without_a_reference_line(env):
    client, _, nid, _ = env
    assert client.get(f"/api/novels/{nid}/ledger").json() == {"facts": []}


def test_get_ledger_returns_the_registered_facts_when_the_book_has_a_reference_line(env):
    client, _, nid, root = env
    lines.create_line(root, nid, "真相", "作用", is_reference=True)
    cardplan.replace_plan(  # 有了参照线后再规划，条目才会登记
        root,
        nid,
        CARD,
        {
            "endpoint": "终",
            "chapters": [
                {"task": "甲", "end_state": "乙", "knowings": [{"fact": "账本被调包", "who": "读者"}]},
                {"task": "丙", "end_state": "丁", "knowings": [{"fact": "账本被调包", "who": "罗兰"}]},
            ],
        },
        volume=plan.first_volume(root, nid),
    )
    [fact] = client.get(f"/api/novels/{nid}/ledger").json()["facts"]
    assert fact["text"] == "账本被调包"
    assert [(k["who"], k["chapter_label"], k["done"]) for k in fact["knowings"]] == [
        ("读者", "第 1 卷·入山·第 1 章", False),
        ("罗兰", "第 1 卷·入山·第 2 章", False),
    ]
    assert client.get(f"/api/novels/{nid}/ledger?volume=2").json() == {"facts": []}


def test_get_ledger_of_a_missing_book_is_404(env):
    client = env[0]
    assert client.get(f"/api/novels/{'0' * 32}/ledger").status_code == 404
