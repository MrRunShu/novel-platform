"""POST /api/novels/{id}/enter-volume：确认卡、总览建议位点"进入正文创作"后调的接口。"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, FakeToolChat, chat_session, leave_opening, make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import novels, plan, state


@pytest.fixture
def app(tmp_path):
    svc = make_service(tmp_path, [])[0]
    return svc, TestClient(create_app(svc))


def enter(client, nid):
    return client.post(f"/api/novels/{nid}/enter-volume")


@pytest.mark.no_auto_volume
def test_no_volume_creates_the_first_one_and_returns_it(app, tmp_path):
    svc, client = app
    nid = svc.create_novel("书")
    got = enter(client, nid)
    assert got.status_code == 200, got.text
    volumes = plan.list_volumes(tmp_path, nid)
    assert [v["position"] for v in volumes] == [1]
    assert got.json() == {"volume": volumes[0]["id"], "created": True}


@pytest.mark.no_auto_volume
def test_clicking_twice_still_leaves_one_volume(app, tmp_path):
    svc, client = app
    nid = svc.create_novel("书")
    first, second = enter(client, nid).json(), enter(client, nid).json()
    assert first["volume"] == second["volume"]
    assert (first["created"], second["created"]) == (True, False)
    assert len(plan.list_volumes(tmp_path, nid)) == 1


@pytest.mark.no_auto_volume
def test_simultaneous_clicks_leave_one_volume(app, tmp_path):
    svc, client = app
    nid = svc.create_novel("书")
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: svc.enter_volume(nid), range(8)))
    assert len(plan.list_volumes(tmp_path, nid)) == 1
    assert len({r["volume"] for r in results}) == 1 and sum(r["created"] for r in results) == 1


@pytest.mark.no_auto_volume
def test_with_volumes_enters_the_last_worked_one(app, tmp_path):
    svc, client = app
    nid = svc.create_novel("书")
    first, second = plan.create_volume(tmp_path, nid), plan.create_volume(tmp_path, nid)
    assert enter(client, nid).json() == {"volume": second, "created": False}  # 没有上次位置：最新一卷
    state.set_last_position(tmp_path, nid, f"#/n/{nid}/volume/{first}", "卷页")
    assert enter(client, nid).json() == {"volume": first, "created": False}
    assert len(plan.list_volumes(tmp_path, nid)) == 2  # 已有卷不再建


@pytest.mark.no_auto_volume
def test_the_position_the_frontend_records_through_the_api_decides_the_volume(app, tmp_path):
    """前端（stores/novel.js 的 trackPosition）进卷页、卡页时按这个格式发 PUT last-position。"""
    svc, client = app
    nid = svc.create_novel("书")
    first, second = plan.create_volume(tmp_path, nid), plan.create_volume(tmp_path, nid)
    put = client.put(
        f"/api/novels/{nid}/last-position", json={"route": f"#/n/{nid}/card/{first}/abc123", "label": "故事卡页"}
    )
    assert put.status_code == 200, put.text
    assert enter(client, nid).json() == {
        "volume": first,
        "created": False,
    }  # 在第 1 卷的卡页：回第 1 卷，不是最新的第 2 卷
    client.put(f"/api/novels/{nid}/last-position", json={"route": f"#/n/{nid}/volume/{second}", "label": "卷页"})
    assert enter(client, nid).json() == {"volume": second, "created": False}


@pytest.mark.no_auto_volume
def test_a_recorded_volume_that_no_longer_exists_falls_back_to_the_newest(app, tmp_path):
    svc, client = app
    nid = svc.create_novel("书")
    plan.create_volume(tmp_path, nid)
    second = plan.create_volume(tmp_path, nid)
    client.put(f"/api/novels/{nid}/last-position", json={"route": f"#/n/{nid}/volume/{'0' * 12}", "label": "卷页"})
    assert enter(client, nid).json() == {"volume": second, "created": False}


def test_unknown_or_malformed_book_is_a_clear_error(app):
    _, client = app
    assert enter(client, "0" * 32).status_code == 404
    assert enter(client, "NOT-VALID").status_code == 400


# ---- 一卷都没有的书 ----


def zero_volume_app(tmp_path):
    svc = Service(tmp_path, lambda: FakeToolChat(script=[]), GUIDE, plan_guide=PLAN_GUIDE)
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return svc, client, nid


@pytest.mark.no_auto_volume
def test_new_book_no_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    assert client.get(f"/api/novels/{nid}/volumes").json() == []


@pytest.mark.no_auto_volume
def test_overview_no_volume_suggests_creating_the_first_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    leave_opening(svc, nid)
    got = client.get(f"/api/novels/{nid}/overview")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["next"]["text"] == "还没有卷，先新建第一卷"
    assert body["next"]["primary"] == {"label": "新建并进入", "action": "goto", "target": f"#/n/{nid}/enter-volume"}
    assert body["volumes"] == []


@pytest.mark.no_auto_volume
def test_opening_done_no_volume_points_to_creating_the_first_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    session = chat_session(svc, nid, "world")
    events = list(svc.chat.step(nid, session, "skip_step"))  # GUIDE 只有一站：跳过它就开完书
    assert [e for e in events if e["event"] == "error"] == []
    step = [e["data"] for e in events if e["event"] == "step"][-1]
    assert step["phase"] == "done"
    assert step["next"]["primary"] == {
        "label": "新建第一卷并进入", "action": "goto", "target": f"#/n/{nid}/enter-volume"
    }  # fmt: skip
    assert step["next"]["text"] == "世界观补完了，现在新建第一卷并进入吗？"

    other = client.post("/api/novels", json={"title": "另一本"}).json()["novel_id"]
    svc.start_flow(other, ["s1"])
    out = svc.reply_flow(other, {"action": "skip_step"})
    assert out["next"] == client.get(f"/api/novels/{other}/overview").json()["next"]
    assert out["next"]["text"] == "还没有卷，先新建第一卷"


@pytest.mark.no_auto_volume
def test_delete_no_volume_book(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    assert client.delete(f"/api/novels/{nid}").status_code == 200
    assert nid not in [b["id"] for b in client.get("/api/novels").json()]


def test_auto_first_volume_switch_gives_new_books_one_volume(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    assert len(plan.list_volumes(tmp_path, svc.create_novel("书"))) == 1


@pytest.mark.no_auto_volume
def test_auto_first_volume_switch_off_and_old_books_keep_their_volume(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    assert plan.list_volumes(tmp_path, svc.create_novel("书")) == []
    old = novels.create(tmp_path, "旧书")  # 改动前建的书：建书时自带了第一卷
    plan.create_volume(tmp_path, old)
    assert len(plan.list_volumes(tmp_path, old)) == 1
