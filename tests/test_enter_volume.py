"""POST /api/novels/{id}/enter-volume：确认卡、总览建议位点"进入正文创作"后调的接口。"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.storage import plan, state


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
