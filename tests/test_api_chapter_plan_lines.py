"""手改章计划的"涉及的线"：PUT .../chapters/{id}/plan 收 lines，不收 unit_id。校验在 storage/plan.py，这里只测接口。假模型。"""

from types import SimpleNamespace

import pytest
from conftest import PLAN_GUIDE, fake_id
from fastapi.testclient import TestClient
from test_flow_graph import CAST_GUIDE

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import plan

CARD = fake_id("carda")
MISSING = fake_id("zzzz")


@pytest.fixture
def env(tmp_path):
    """一本书，一张卡，两个待写章、一个已写完的章，两条线。"""
    client = TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE, plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, CARD, "", "# 甲卡\n正文", volume=vol)
    planned = [plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol)["id"] for _ in range(2)]
    done = plan.add_card_chapter(tmp_path, nid, CARD, "写完的", "正文", volume=vol)["id"]
    line_ids = [
        client.post(f"/api/novels/{nid}/lines", json={"name": n, "role": "作用"}).json()["id"] for n in ("线甲", "线乙")
    ]
    base = f"/api/novels/{nid}/volumes/{vol}/cards/{CARD}"
    return SimpleNamespace(client=client, base=base, planned=planned, done=done, lines=line_ids)


def put_plan(env, chapter_id, body):
    return env.client.put(f"{env.base}/chapters/{chapter_id}/plan", json=body)


def chapter(env, chapter_id):
    rows = env.client.get(f"{env.base}/chapters").json()
    return next(c for c in rows if c["id"] == chapter_id)


def test_put_lines_is_saved_and_listed(env):
    a, b = env.lines
    uses = [{"line_id": a, "kind": "伏笔", "note": "埋下"}, {"line_id": b, "kind": "收束", "note": ""}]
    assert put_plan(env, env.planned[0], {"lines": uses}).json() == {"ok": True}
    got = chapter(env, env.planned[0])["lines"]
    assert [(u["line_id"], u["kind"], u["note"]) for u in got] == [(a, "伏笔", "埋下"), (b, "收束", "")]
    assert [u["name"] for u in got] == ["线甲", "线乙"]


def test_put_lines_empty_list_clears(env):
    put_plan(env, env.planned[0], {"lines": [{"line_id": env.lines[0], "kind": "进展", "note": ""}]})
    assert put_plan(env, env.planned[0], {"lines": []}).status_code == 200
    assert chapter(env, env.planned[0])["lines"] == []


def test_unknown_line_is_404(env):
    assert (
        put_plan(env, env.planned[0], {"lines": [{"line_id": MISSING, "kind": "伏笔", "note": ""}]}).status_code == 404
    )


def test_bad_kind_is_400(env):
    r = put_plan(env, env.planned[0], {"lines": [{"line_id": env.lines[0], "kind": "别的", "note": ""}]})
    assert r.status_code == 400, r.text


def test_same_line_twice_is_400(env):
    use = {"line_id": env.lines[0], "kind": "伏笔", "note": ""}
    assert put_plan(env, env.planned[0], {"lines": [use, {**use, "kind": "进展"}]}).status_code == 400


def test_lines_can_change_after_chapter_is_done(env):
    use = {"line_id": env.lines[0], "kind": "收束", "note": "收了"}
    assert chapter(env, env.done)["status"] == "done"
    assert put_plan(env, env.done, {"lines": [use]}).status_code == 200
    assert chapter(env, env.done)["lines"][0]["note"] == "收了"


def test_unit_id_is_not_accepted(env):
    assert put_plan(env, env.planned[0], {"unit_id": fake_id("unit")}).status_code == 422


def test_request_without_lines_still_works_and_keeps_lines(env):
    use = {"line_id": env.lines[0], "kind": "伏笔", "note": ""}
    put_plan(env, env.planned[0], {"lines": [use]})
    assert put_plan(env, env.planned[0], {"task": "新任务"}).status_code == 200
    got = chapter(env, env.planned[0])
    assert got["task"] == "新任务" and [u["line_id"] for u in got["lines"]] == [env.lines[0]]
