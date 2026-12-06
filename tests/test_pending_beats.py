"""AI 提的节拍是待确认的：采纳、拒绝复用 storage/pending.py 和 /pending 路由；节拍不计入线库的待确认条数。"""

import pytest
from conftest import GUIDE, PLAN_GUIDE
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import beats, db, lines, novels, pending, plan, proposals


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


def _pending_beats(tmp_path, nid, vol, count=3):
    return [
        beats.add_beat(tmp_path, nid, vol, {"goal": f"目标{n}"}, state=proposals.PENDING)["id"]
        for n in range(1, count + 1)
    ]


def test_accepting_a_pending_beat_makes_it_confirmed(tmp_path, nid, vol):
    first, second, _ = _pending_beats(tmp_path, nid, vol)
    pending.accept(tmp_path, nid, first)
    states = {b["id"]: b["state"] for b in beats.list_beats(tmp_path, nid, vol)}
    assert states[first] == "" and states[second] == "pending"
    with pytest.raises(InvalidInput, match="不是待确认的"):
        pending.accept(tmp_path, nid, first)  # 已经确认的不能再采纳


def test_rejecting_a_pending_beat_deletes_it_and_closes_the_gap(tmp_path, nid, vol):
    first, second, third = _pending_beats(tmp_path, nid, vol)
    pending.reject(tmp_path, nid, second)
    got = beats.list_beats(tmp_path, nid, vol)
    assert [(b["id"], b["position"]) for b in got] == [(first, 1), (third, 2)]
    with pytest.raises(NotFound):
        pending.reject(tmp_path, nid, second)


def test_the_pending_routes_accept_and_reject_beats(tmp_path, nid, vol):
    client = TestClient(create_app(Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)))
    first, second, _ = _pending_beats(tmp_path, nid, vol)
    base = f"/api/novels/{nid}/pending"
    assert client.post(f"{base}/{first}/accept").json() == {"ok": True}
    assert client.post(f"{base}/{second}/reject").json() == {"ok": True}
    got = {b["id"]: b["state"] for b in beats.list_beats(tmp_path, nid, vol)}
    assert second not in got and got[first] == ""
    assert client.post(f"{base}/{first}/accept").status_code == 400
    assert client.post(f"{base}/{second}/reject").status_code == 404


def test_pending_beats_do_not_count_as_line_library_pending(tmp_path, nid, vol):
    _pending_beats(tmp_path, nid, vol)
    assert lines.pending_count(tmp_path, nid) == 0
    card_id = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card_id, "", "# 卡", volume=vol)
    with db.session(tmp_path, nid) as s:
        assert proposals.pending_counts(s, card_id) == {"records": 0, "resources": 0, "lines": 0}
