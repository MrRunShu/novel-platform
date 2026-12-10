"""节拍表的 HTTP 接口：每个路由一个正常用例加一个错误用例。检验用假模型；提节拍只走聊天工具，没有路由。"""

import json
from types import SimpleNamespace

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import beats, db, lines, plan
from novel_platform.storage.models import Beat

MISSING = fake_id("zzzz")


@pytest.fixture
def env(tmp_path):
    fake = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    vol = plan.first_volume(tmp_path, nid)
    return SimpleNamespace(
        client=client,
        root=tmp_path,
        nid=nid,
        vol=vol,
        fake=fake,
        base=f"/api/novels/{nid}",
        vbase=f"/api/novels/{nid}/volumes/{vol}",
    )


def make(env, goal, **fields):
    r = env.client.post(f"{env.vbase}/beats", json={"goal": goal, **fields})
    assert r.status_code == 200, r.text
    return r.json()


def error(r, status):
    assert r.status_code == status, r.text
    return r.json()["detail"]


def goals(env):
    return [b["goal"] for b in env.client.get(f"{env.vbase}/beats").json()]


def test_post_and_get_beats(env):
    line = lines.create_line(env.root, env.nid, "盗笔记", "作用")
    made = make(env, "拜入山门", who="主角", place="山门前", line_id=line["id"], plant="木工活")
    assert (
        made["state"] == "" and made["position"] == 1 and made["line"]["name"] == "盗笔记" and made["plant"] == "木工活"
    )
    make(env, "第二个")
    got = env.client.get(f"{env.vbase}/beats").json()
    assert [(b["goal"], b["position"], b["card"], b["node"]) for b in got] == [
        ("拜入山门", 1, None, "plan"),
        ("第二个", 2, None, "plan"),
    ]


def test_post_and_get_reject_bad_input(env):
    assert env.client.post(f"{env.vbase}/beats", json={"goal": "  "}).status_code == 422
    assert error(env.client.post(f"{env.vbase}/beats", json={"goal": "x", "line_id": MISSING}), 404)
    assert error(env.client.get(f"/api/novels/{env.nid}/volumes/{MISSING}/beats"), 404)
    assert env.client.post(f"/api/novels/{env.nid}/volumes/{MISSING}/beats", json={"goal": "x"}).status_code == 404
    assert goals(env) == []


def test_put_beat_changes_only_what_is_given(env):
    beat = make(env, "原目标", who="罗兰")
    assert env.client.put(f"{env.base}/beats/{beat['id']}", json={"goal": "新目标"}).json() == {"ok": True}
    [got] = env.client.get(f"{env.vbase}/beats").json()
    assert (got["goal"], got["who"]) == ("新目标", "罗兰")


def test_put_beat_errors(env):
    beat = make(env, "x")
    assert env.client.put(f"{env.base}/beats/{MISSING}", json={"goal": "y"}).status_code == 404
    assert env.client.put(f"{env.base}/beats/{beat['id']}", json={"goal": ""}).status_code == 422
    assert "最长 200" in error(env.client.put(f"{env.base}/beats/{beat['id']}", json={"conflict": "长" * 201}), 400)


def test_delete_beat_and_its_error(env):
    first, second = make(env, "甲")["id"], make(env, "乙")["id"]
    assert env.client.delete(f"{env.base}/beats/{first}").json() == {"ok": True}
    [left] = env.client.get(f"{env.vbase}/beats").json()
    assert (left["id"], left["position"]) == (second, 1)
    assert env.client.delete(f"{env.base}/beats/{first}").status_code == 404


def test_move_beat_and_its_error(env):
    first, second = make(env, "甲")["id"], make(env, "乙")["id"]
    assert env.client.post(f"{env.base}/beats/{second}/move", json={"delta": -1}).json() == {"ok": True}
    assert goals(env) == ["乙", "甲"]
    assert env.client.post(f"{env.base}/beats/{second}/move", json={"delta": -1}).json() == {"ok": True}  # 越界不动
    assert goals(env) == ["乙", "甲"]
    assert error(env.client.post(f"{env.base}/beats/{first}/move", json={"delta": 3}), 400)
    assert env.client.post(f"{env.base}/beats/{MISSING}/move", json={"delta": 1}).status_code == 404


def test_compose_beats_into_a_suggested_card(env):
    a, b, c = (make(env, g)["id"] for g in "甲乙丙")
    card_id = env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [b, c]}).json()["card_id"]
    card = plan.read_card(env.root, env.nid, card_id, volume=env.vol)
    assert card["pending"] == "new" and card["title"] == "乙"
    got = {x["id"]: x["card"] for x in env.client.get(f"{env.vbase}/beats").json()}
    assert got[a] is None and got[b]["id"] == got[c]["id"] == card_id


def test_compose_errors(env):
    a, b, c = (make(env, g)["id"] for g in "甲乙丙")
    env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [a, b]})
    assert "已经合成过卡" in error(env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [b, c]}), 400)
    make(env, "丁")
    e = make(env, "戊")["id"]
    assert "只能合并相邻的节拍" in error(env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [c, e]}), 400)
    assert env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [c]}).status_code == 200  # 一个节拍也能合成
    assert env.client.post(f"{env.vbase}/beats/compose", json={}).status_code == 422


def test_put_beat_card_claims_and_releases(env):
    a, b, c = (make(env, g)["id"] for g in "甲乙丙")
    card_id = env.client.post(f"{env.vbase}/beats/compose", json={"beat_ids": [a]}).json()["card_id"]
    assert "挨在一起" in error(env.client.put(f"{env.base}/beats/{c}/card", json={"card_id": card_id}), 400)
    assert env.client.put(f"{env.base}/beats/{b}/card", json={"card_id": card_id}).json() == {"ok": True}
    got = {x["id"]: x["card"] for x in env.client.get(f"{env.vbase}/beats").json()}
    assert got[a]["id"] == got[b]["id"] == card_id and got[c] is None
    assert env.client.put(f"{env.base}/beats/{b}/card", json={"card_id": None}).json() == {"ok": True}
    assert [x["card"] is None for x in env.client.get(f"{env.vbase}/beats").json()] == [False, True, True]
    assert env.client.put(f"{env.base}/beats/{MISSING}/card", json={"card_id": None}).status_code == 404
    assert env.client.put(f"{env.base}/beats/{c}/card", json={"card_id": MISSING}).status_code == 404


def test_check_calls_the_model_and_changes_nothing_in_the_beats_table(env):
    first, second = make(env, "甲")["id"], make(env, "乙")["id"]
    assert env.fake.calls == []  # 开关关着（没人调这个路由）时没有任何检验调用
    with db.session(env.root, env.nid) as s:
        before = [
            {c.name: getattr(b, c.name) for c in Beat.__table__.columns} for b in s.query(Beat).order_by(Beat.position)
        ]
    verdict = {
        "links": [{"from_id": first, "to_id": second, "link": "所以"}],
        "items": [
            {
                "id": i,
                "state_changed": True,
                "exposes_gap": False,
                "opponent_harder": True,
                "reasons": {"exposes_gap": "没暴露"},
            }
            for i in (first, second)
        ],
    }
    env.fake.refill(json.dumps(verdict, ensure_ascii=False))
    got = env.client.post(f"{env.vbase}/beats/check").json()
    assert got["links"] == verdict["links"] and got["items"][0]["reasons"] == {"exposes_gap": "没暴露"}
    assert len(env.fake.calls) == 1 and "挑错" in env.fake.calls[0][0]
    with db.session(env.root, env.nid) as s:
        assert [
            {c.name: getattr(b, c.name) for c in Beat.__table__.columns} for b in s.query(Beat).order_by(Beat.position)
        ] == before


def test_check_errors(env):
    assert "还没有节拍" in error(env.client.post(f"{env.vbase}/beats/check"), 400)
    assert env.client.post(f"/api/novels/{env.nid}/volumes/{MISSING}/beats/check").status_code == 404
    make(env, "甲")
    env.fake.refill("不是 JSON", "还是不是", "仍然不是")
    assert env.client.post(f"{env.vbase}/beats/check").status_code == 502  # 格式一直不对：502
    assert len(env.fake.calls) == 2 and goals(env) == ["甲"]


def test_there_is_no_propose_route_because_proposing_goes_through_chat(env):
    assert env.client.post(f"{env.vbase}/beats/propose", json={"answers": ""}).status_code in (404, 405)


def test_undo_a_chat_edit_restores_the_beats(env):
    first, _ = make(env, "甲"), make(env, "乙")
    got = beats.edit_volume(env.root, env.nid, env.vol, [{"op": "delete", "beat": first["id"]}], "删了一个")
    assert goals(env) == ["乙"]
    r = env.client.post(f"{env.base}/beats/undo/{got['change_id']}")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert goals(env) == ["甲", "乙"]


def test_undo_a_chat_edit_that_is_not_recorded(env):
    error(env.client.post(f"{env.base}/beats/undo/0123456789ab"), 404)
