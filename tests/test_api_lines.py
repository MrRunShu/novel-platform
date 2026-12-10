"""第 4 步：线库、记录、待确认、人物页、控制台、能力与规则、总览的 HTTP 接口。每个路由一个正常用例加一个错误用例，假模型。"""

import json
from types import SimpleNamespace

import pytest
from conftest import CAST_GUIDE, GUIDE, PLAN_GUIDE, fake_id, FakeChat
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import db, lines, plan, resources
from novel_platform.storage.models import Card, Faction, Person

CA, CB = fake_id("carda"), fake_id("cardb")
MISSING = fake_id("zzzz")


@pytest.fixture
def env(tmp_path):
    """一本书："主角派系"里有罗兰；卡 A（甲卡，三个待写章）、卡 B（乙卡，两个待写章）。"""
    client = TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE, plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    base = f"/api/novels/{nid}"
    vol = plan.first_volume(tmp_path, nid)
    faction = next(d["id"] for d in client.get(f"{base}/docs").json() if d["name"] == "主角派系")
    person = client.post(f"{base}/docs/{faction}/people", json={"name": "罗兰", "body": "商人"}).json()["id"]
    chapters = {}
    for card, body, count in ((CA, "# 甲卡\n正文", 3), (CB, "# 乙卡\n正文", 2)):
        plan.add_card(tmp_path, nid, card, "", body, volume=vol)
        chapters[card] = [plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"] for _ in range(count)]
    return SimpleNamespace(
        client=client, root=tmp_path, nid=nid, base=base, vol=vol, person=person, faction=faction, chapters=chapters
    )


def make_line(env, name="线甲", role="作用"):
    r = env.client.post(f"{env.base}/lines", json={"name": name, "role": role})
    assert r.status_code == 200, r.text
    return r.json()


def make_record(env, line, chapter=None, text="原文", **extra):
    body = {"text": text, "chapter_id": chapter, **extra}
    r = env.client.post(f"{env.base}/lines/{line['id']}/records", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def error(r, status):
    assert r.status_code == status, r.text
    return r.json()["detail"]


# ---- 线 ----


def test_create_list_put_and_delete_a_line(env):
    c = env.client
    line = make_line(env, "盗笔记", "找到真相")
    assert line["name"] == "盗笔记" and line["role"] == "找到真相" and line["state"] == "" and line["serial"] == 1
    [row] = c.get(f"{env.base}/lines").json()
    assert row["id"] == line["id"] and row["open"] is True and row["record_count"] == 0
    assert row["recent_nodes"] == [] and row["last_place"] is None and row["people"] == []

    assert c.put(f"{env.base}/lines/{line['id']}", json={"role": "新作用"}).json() == {"ok": True}
    got = c.get(f"{env.base}/lines/{line['id']}").json()
    assert got["name"] == "盗笔记" and got["role"] == "新作用"  # 没给的名字不动
    c.put(f"{env.base}/lines/{line['id']}", json={"name": "改名"})
    assert c.get(f"{env.base}/lines/{line['id']}").json()["name"] == "改名"

    assert c.delete(f"{env.base}/lines/{line['id']}").json() == {"ok": True}
    assert c.get(f"{env.base}/lines").json() == []


def test_line_routes_reject_bad_input(env):
    c = env.client
    line = make_line(env)
    assert c.post(f"{env.base}/lines", json={"name": "  "}).status_code == 422
    assert "已经有一条" in error(c.post(f"{env.base}/lines", json={"name": "线甲"}), 400)
    assert c.put(f"{env.base}/lines/{line['id']}", json={"name": ""}).status_code == 422
    assert c.put(f"{env.base}/lines/{MISSING}", json={"role": "x"}).status_code == 404
    assert c.get(f"{env.base}/lines/{MISSING}").status_code == 404
    assert c.get(f"{env.base}/lines/BAD-ID").status_code == 400
    assert c.delete(f"{env.base}/lines/{MISSING}").status_code == 404


def test_list_gives_recent_nodes_last_place_open_and_related_people(env, monkeypatch):
    ticks = iter(f"2026-01-01T00:00:00.{n:06d}+00:00" for n in range(1, 100))
    monkeypatch.setattr(lines, "stamp", lambda: next(ticks))  # 不依赖系统时钟精度：每次取到的时间严格递增
    c, ch = env.client, env.chapters[CA]
    line = make_line(env)
    for closes_line, chapter in ((False, ch[0]), (False, ch[1]), (False, ch[2]), (True, ch[2])):
        make_record(env, line, chapter, closes_line=closes_line)
    # 罗兰出现在第 2 章的计划里，且这一章涉及这条线
    plan.update_chapter(
        env.root,
        env.nid,
        CA,
        ch[1],
        {"needs": [f"person:{env.person}"], "lines": [{"line_id": line["id"], "note": "", "closes_line": False}]},
        volume=env.vol,
    )
    [row] = c.get(f"{env.base}/lines").json()
    assert row["recent_nodes"] == [False, False, True]  # 最近三条，从早到晚
    assert row["record_count"] == 4 and row["open"] is False
    assert row["last_place"] == {"vol_no": 1, "card_no": 1, "chap_no": 3}
    assert row["people"] == [{"id": env.person, "name": "罗兰"}]


def test_get_line_has_records_in_order_with_labels_gap_entries_and_pending_flag(env):
    c, ch = env.client, env.chapters[CA]
    line, other = make_line(env), make_line(env, "线乙")
    late = make_record(env, line, ch[2])
    early = make_record(env, line, ch[0])
    c.put(
        f"{env.base}/records/{early['id']}/entries",
        json={"entries": [{"line_id": line["id"]}, {"line_id": other["id"]}]},
    )
    pend = lines.add_record(env.root, env.nid, line["id"], "待确认的", chapter_id=env.chapters[CB][0], state="pending")

    got = c.get(f"{env.base}/lines/{line['id']}").json()
    assert [r["id"] for r in got["records"]] == [early["id"], late["id"], pend["id"]]
    first, second, third = got["records"]
    assert first["label"] == "第 1 卷·甲卡·第 1 章" and first["gap"] is None and "kind" not in first
    assert first["also_in"] == [
        {"line_id": other["id"], "line_name": "线乙", "relation": "", "closes_seed": None, "closes_line": False}
    ]
    assert {e["line_id"] for e in first["entries"]} == {line["id"], other["id"]}
    assert second["gap"] == 1  # 第 1 章到第 3 章隔了一章
    assert third["state"] == "pending" and third["gap"] is None and third["label"] == "第 1 卷·乙卡·第 1 章"
    assert got["opened_by"] is None and got["opens"] == []


def test_get_line_shows_what_a_closing_record_opened(env):
    c = env.client
    line = make_line(env)
    closing = make_record(env, line, env.chapters[CA][0], closes_line=True)
    new = c.post(f"{env.base}/records/{closing['id']}/spawn", json={"name": "余波", "role": "后来的事"}).json()
    assert new["opened_by_record"] == closing["id"] and new["name"] == "余波"
    opener = c.get(f"{env.base}/lines/{line['id']}").json()
    assert opener["opens"] == [
        {"id": new["id"], "name": "余波", "serial": new["serial"], "state": "", "record_id": closing["id"]}
    ]
    child = c.get(f"{env.base}/lines/{new['id']}").json()
    assert child["opened_by"] == [
        {"line_id": line["id"], "line_name": "线甲", "relation": "", "closes_seed": None, "closes_line": True}
    ]
    assert [r["closes_line"] for r in child["records"]] == [False]  # 收线的记录在新线上是普通节点


def test_merge_line_moves_records_and_rejects_merging_into_itself(env):
    c = env.client
    a, b = make_line(env, "甲"), make_line(env, "乙")
    make_record(env, a, env.chapters[CA][0])
    assert c.post(f"{env.base}/lines/{a['id']}/merge", json={"into": b["id"]}).json() == {"ok": True, "into": b["id"]}
    assert [r["text"] for r in c.get(f"{env.base}/lines/{b['id']}").json()["records"]] == ["原文"]
    assert c.get(f"{env.base}/lines/{a['id']}").status_code == 404
    assert "自己" in error(c.post(f"{env.base}/lines/{b['id']}/merge", json={"into": b["id"]}), 400)
    assert c.post(f"{env.base}/lines/{b['id']}/merge", json={"into": MISSING}).status_code == 404


# ---- 记录 ----


def test_add_record_by_hand_is_confirmed_and_rejects_closing_both_or_blank_text(env):
    c = env.client
    line = make_line(env)
    rec = make_record(env, line, env.chapters[CA][1], "他卖掉了股份")
    assert rec["state"] == "" and rec["label"] == "第 1 卷·甲卡·第 2 章" and rec["text"] == "他卖掉了股份"
    assert rec["entries"] == [
        {"line_id": line["id"], "line_name": "线甲", "relation": "", "closes_seed": None, "closes_line": False}
    ]
    url = f"{env.base}/lines/{line['id']}/records"
    seed = make_seed(env, record_id=rec["id"])
    both = {"text": "x", "closes_seed_id": seed["id"], "closes_line": True}
    assert "只能收一样" in error(c.post(url, json=both), 400)
    assert c.post(url, json={"text": " "}).status_code == 422
    assert c.post(url, json={"text": "x", "chapter_id": MISSING}).status_code == 404
    assert c.post(f"{env.base}/lines/{MISSING}/records", json={"text": "x"}).status_code == 404


def test_put_entries_joins_sets_marks_and_moves_between_lines(env):
    c = env.client
    a, b = make_line(env, "甲"), make_line(env, "乙")
    rec = make_record(env, a, env.chapters[CA][0])
    url = f"{env.base}/records/{rec['id']}/entries"

    def entries():
        got = next(r for r in c.get(f"{env.base}/lines/{a['id']}").json()["records"] if r["id"] == rec["id"])
        return {(e["line_id"], e["closes_line"]) for e in got["entries"]}

    assert c.put(url, json={"entries": [{"line_id": a["id"]}, {"line_id": b["id"], "closes_line": True}]}).json() == {
        "ok": True
    }
    assert entries() == {(a["id"], False), (b["id"], True)}  # 汇流
    c.put(url, json={"entries": [{"line_id": a["id"]}, {"line_id": b["id"], "closes_line": True}]})
    assert entries() == {(a["id"], False), (b["id"], True)}  # 没给的沿用
    c.put(url, json={"entries": [{"line_id": b["id"], "closes_line": True}]})
    assert c.get(f"{env.base}/lines/{b['id']}").json()["records"][0]["id"] == rec["id"]  # 移到别的线
    assert c.get(f"{env.base}/lines/{a['id']}").json()["records"] == []


def test_put_entries_rejects_empty_duplicate_unknown_line_and_closing_both(env):
    c = env.client
    a = make_line(env)
    rec = make_record(env, a)
    url = f"{env.base}/records/{rec['id']}/entries"
    assert "至少" in error(c.put(url, json={"entries": []}), 400)
    dup = {"line_id": a["id"]}
    assert "只能挂一次" in error(c.put(url, json={"entries": [dup, dup]}), 400)
    assert c.put(url, json={"entries": [{"line_id": MISSING}]}).status_code == 404
    seed = make_seed(env, record_id=rec["id"])
    both = {"line_id": a["id"], "closes_seed_id": seed["id"], "closes_line": True}
    assert c.put(url, json={"entries": [both]}).status_code == 400
    assert c.put(f"{env.base}/records/{MISSING}/entries", json={"entries": [dup]}).status_code == 404
    kept = c.get(f"{env.base}/lines/{a['id']}").json()["records"][0]
    assert (kept["closes_seed"], kept["closes_line"]) == (None, False)  # 被拒的没有改


def test_spawn_from_a_closure_with_a_new_name_or_an_existing_line(env):
    c = env.client
    a, existing = make_line(env, "甲"), make_line(env, "已有")
    closing = make_record(env, a, closes_line=True)
    got = c.post(f"{env.base}/records/{closing['id']}/spawn", json={"line_id": existing["id"]}).json()
    assert got["id"] == existing["id"] and got["opened_by_record"] == closing["id"]
    marks = {
        (e["line_id"], e["closes_line"])
        for r in c.get(f"{env.base}/lines/{existing['id']}").json()["records"]
        for e in r["entries"]
    }
    assert (existing["id"], False) in marks
    again = c.post(f"{env.base}/records/{closing['id']}/spawn", json={"line_id": existing["id"]})
    assert "已经在这条线上" in error(again, 400)


def test_spawn_needs_a_closure_and_exactly_one_target(env):
    c = env.client
    a = make_line(env)
    progress = make_record(env, a)
    url = f"{env.base}/records/{progress['id']}/spawn"
    assert "只有收了这条线的节点" in error(c.post(url, json={"name": "新线"}), 400)
    closing = make_record(env, a, closes_line=True)
    url = f"{env.base}/records/{closing['id']}/spawn"
    assert "二选一" in error(c.post(url, json={}), 400)
    assert "二选一" in error(c.post(url, json={"name": "新线", "line_id": a["id"]}), 400)
    assert c.post(url, json={"line_id": MISSING}).status_code == 404
    assert [x["name"] for x in c.get(f"{env.base}/lines").json()] == ["线甲"]  # 被拒的没有留下新线


def test_delete_record_whole_or_only_from_one_line(env):
    c = env.client
    a, b = make_line(env, "甲"), make_line(env, "乙")
    rec = make_record(env, a)
    c.put(
        f"{env.base}/records/{rec['id']}/entries",
        json={"entries": [{"line_id": a["id"]}, {"line_id": b["id"]}]},
    )
    assert c.delete(f"{env.base}/records/{rec['id']}", params={"line": a["id"]}).json() == {"ok": True}
    assert c.get(f"{env.base}/lines/{a['id']}").json()["records"] == []
    assert len(c.get(f"{env.base}/lines/{b['id']}").json()["records"]) == 1  # 在别的线上还留着
    c.delete(f"{env.base}/records/{rec['id']}")
    assert c.get(f"{env.base}/lines/{b['id']}").json()["records"] == []
    assert c.delete(f"{env.base}/records/{rec['id']}").status_code == 404


# ---- 待确认：四种表共用一对路由 ----


def test_put_resource_edits_only_given_fields_and_null_clears_the_grade(env):
    c = env.client
    made = c.post(f"{env.base}/people/{env.person}/resources", json={"name": "怀表", "note": "旧的"}).json()
    url = f"{env.base}/resources/{made['id']}"
    system = c.put(
        f"{env.base}/abilities",
        json={"systems": [{"name": "体系", "layers": [{"name": "层"}], "items": [{"name": "项"}]}]},
    ).json()["systems"][0]
    ref = [system["id"], system["items"][0]["id"]]
    assert c.put(url, json={"grade_ref": ref}).json()["grade_ref"] == ref
    got = c.put(url, json={"note": "新的"}).json()
    assert (got["name"], got["note"], got["grade_ref"]) == ("怀表", "新的", ref)  # 没给的不动
    assert c.put(url, json={"grade_ref": None}).json()["grade_ref"] is None
    assert c.put(f"{env.base}/resources/{MISSING}", json={"note": "x"}).status_code == 404
    assert c.put(url, json={"grade_ref": "路径"}).status_code == 422
    assert "体系已经不存在" in error(c.put(url, json={"grade_ref": [fake_id("sys")]}), 400)
    assert c.put(url, json={"name": None}).status_code == 400
    sheet = c.get(f"{env.base}/people/{env.person}/sheet").json()
    assert [r["note"] for r in sheet["resources"]] == ["新的"]


def test_put_resource_change_edits_note_and_result_for_confirmed_and_pending_ones(env):
    c = env.client
    res = c.post(f"{env.base}/people/{env.person}/resources", json={"name": "怀表"}).json()
    made = c.post(f"{env.base}/resources/{res['id']}/changes", json={"kind": "使用", "note": "旧说明"}).json()
    url = f"{env.base}/resource-changes/{made['id']}"
    got = c.put(url, json={"note": "改过的说明"}).json()
    assert (got["note"], got["result"], got["kind"]) == ("改过的说明", "持有", "使用")  # 没给的不动
    assert c.put(url, json={"note": ""}).json()["note"] == ""  # 空说明允许
    assert c.put(url, json={"result": "待卖"}).json()["result"] == "待卖"
    assert c.put(url, json={"result": ""}).json()["result"] == "持有"  # 空结果回到种类的默认
    p_chg = resources.add_change(env.root, env.nid, res["id"], "获得", state="pending")
    assert (
        c.put(f"{env.base}/resource-changes/{p_chg['id']}", json={"note": "待确认也能改"}).json()["state"] == "pending"
    )
    assert c.put(f"{env.base}/resource-changes/{MISSING}", json={"note": "x"}).status_code == 404
    assert c.put(url, json={"note": None}).status_code == 400
    assert c.put(url, json={"note": "长" * 3000}).status_code == 400


def test_pending_accept_and_reject_for_all_four_tables(env):
    c = env.client
    line = make_line(env)
    p_line = lines.create_line(env.root, env.nid, "候选线", "作用", state="pending")
    p_rec = lines.add_record(env.root, env.nid, line["id"], "待确认", state="pending")
    p_res = resources.add_resource(env.root, env.nid, env.person, "怀表", state="pending")
    p_chg = resources.add_change(env.root, env.nid, p_res["id"], "获得", state="pending")

    for obj in (p_line, p_rec, p_res):
        assert c.post(f"{env.base}/pending/{obj['id']}/accept").json() == {"ok": True}
    assert {x["id"]: x["state"] for x in c.get(f"{env.base}/lines").json()}[p_line["id"]] == ""
    assert [r["state"] for r in c.get(f"{env.base}/lines/{line['id']}").json()["records"]] == [""]
    sheet = c.get(f"{env.base}/people/{env.person}/sheet").json()
    assert sheet["resources"][0]["state"] == ""
    assert sheet["resources"][0]["changes"][0]["state"] == ""  # 采纳资源，它名下待确认的变化一起进来
    assert c.post(f"{env.base}/pending/{p_chg['id']}/accept").status_code == 400  # 已经不是待确认

    q_line = lines.create_line(env.root, env.nid, "候选二", "作用", state="pending")
    q_rec = lines.add_record(env.root, env.nid, line["id"], "又一条", state="pending")
    q_res = resources.add_resource(env.root, env.nid, env.person, "刀", state="pending")
    q_chg = resources.add_change(env.root, env.nid, p_res["id"], "使用", state="pending")
    for obj in (q_line, q_rec, q_res, q_chg):
        assert c.post(f"{env.base}/pending/{obj['id']}/reject").json() == {"ok": True}
    assert q_line["id"] not in {x["id"] for x in c.get(f"{env.base}/lines").json()}
    assert [r["id"] for r in c.get(f"{env.base}/lines/{line['id']}").json()["records"]] == [p_rec["id"]]
    assert [r["name"] for r in c.get(f"{env.base}/people/{env.person}/sheet").json()["resources"]] == ["怀表"]
    assert [x["id"] for x in c.get(f"{env.base}/people/{env.person}/sheet").json()["resources"][0]["changes"]] == [
        p_chg["id"]
    ]


def test_card_proposals_count_what_waits_for_confirmation_and_shrink_as_it_is_handled(env):
    c = env.client
    url = f"{env.base}/volumes/{env.vol}/cards/{CA}/proposals"
    zero = {"records": 0, "resources": 0, "lines": 0}

    def counts(card=CA):  # 明细 items 另有测试，这里只数条数
        got = c.get(url.replace(CA, card)).json()
        assert len(got["items"]) == sum(v for k, v in got.items() if k != "items")
        return {k: v for k, v in got.items() if k != "items"}

    assert counts() == zero
    line = make_line(env)
    chapter = env.chapters[CA][0]
    cand = lines.create_line(env.root, env.nid, "候选线", "作用", state="pending")
    rec = lines.add_record(env.root, env.nid, line["id"], "原文", card_id=CA, chapter_id=chapter, state="pending")
    lines.add_record(env.root, env.nid, cand["id"], "候选的记录", card_id=CA, chapter_id=chapter, state="pending")
    res = resources.add_resource(env.root, env.nid, env.person, "怀表", state="pending")
    chg = resources.add_change(env.root, env.nid, res["id"], "获得", card_id=CA, chapter_id=chapter, state="pending")
    other = lines.add_record(env.root, env.nid, line["id"], "别的卡", card_id=CB, state="pending")
    assert counts() == {"records": 2, "resources": 1, "lines": 1}  # 别的卡的待确认不算
    assert counts(CB) == {**zero, "records": 1}

    c.post(f"{env.base}/pending/{rec['id']}/accept")
    c.post(f"{env.base}/pending/{chg['id']}/reject")
    assert counts() == {"records": 1, "resources": 0, "lines": 1}
    c.post(f"{env.base}/pending/{cand['id']}/accept")
    assert counts() == {"records": 1, "resources": 0, "lines": 0}
    c.delete(f"{env.base}/volumes/{env.vol}/cards/{CA}/chapters/{chapter}")  # 删章：它名下待确认的一并清掉
    assert counts() == zero
    assert other["id"] and c.get(f"{env.base}/volumes/{env.vol}/cards/{MISSING}/proposals").status_code == 404


def test_pending_errors_unknown_id_not_pending_and_bad_shape(env):
    c = env.client
    line = make_line(env)
    rec = make_record(env, line)  # 已确认
    assert c.post(f"{env.base}/pending/{MISSING}/accept").status_code == 404
    assert c.post(f"{env.base}/pending/{MISSING}/reject").status_code == 404
    assert c.post(f"{env.base}/pending/BAD-ID/accept").status_code == 400
    assert "待确认" in error(c.post(f"{env.base}/pending/{rec['id']}/accept"), 400)
    assert c.post(f"{env.base}/pending/{line['id']}/reject").status_code == 400
    assert c.get(f"{env.base}/lines/{line['id']}").status_code == 200  # 已确认的没被拒绝掉


def test_accepting_a_pending_record_can_move_it(env):
    c = env.client
    a, b = make_line(env, "甲"), make_line(env, "乙")
    first = lines.add_record(env.root, env.nid, a["id"], "一", state="pending")
    second = lines.add_record(env.root, env.nid, a["id"], "二", state="pending")
    assert c.post(f"{env.base}/pending/{first['id']}/accept").json() == {"ok": True}
    assert c.post(f"{env.base}/pending/{second['id']}/accept", json={"line": b["id"]}).json() == {"ok": True}
    [rec] = c.get(f"{env.base}/lines/{a['id']}").json()["records"]
    assert rec["id"] == first["id"] and rec["state"] == ""
    [moved] = c.get(f"{env.base}/lines/{b['id']}").json()["records"]
    assert moved["id"] == second["id"] and moved["state"] == ""


def test_accept_with_a_line_is_refused_for_anything_but_a_record(env):
    c = env.client
    a = make_line(env)
    p_line = lines.create_line(env.root, env.nid, "候选", "作用", state="pending")
    p_res = resources.add_resource(env.root, env.nid, env.person, "怀表", state="pending")
    for obj in (p_line, p_res):
        assert "只有线上的记录" in error(c.post(f"{env.base}/pending/{obj['id']}/accept", json={"line": a["id"]}), 400)
    pend = lines.add_record(env.root, env.nid, a["id"], "x", state="pending")
    assert c.post(f"{env.base}/pending/{pend['id']}/accept", json={"line": MISSING}).status_code == 404
    still = c.get(f"{env.base}/lines/{a['id']}").json()["records"][0]
    assert still["state"] == "pending"  # 被拒的采纳没有改任何东西
    assert c.get(f"{env.base}/lines").json()[1]["state"] == "pending"  # 候选线也没动


# ---- 人物页 ----


def test_person_sheet_states_resources_and_changes(env):
    c = env.client
    base = f"{env.base}/people/{env.person}"
    assert c.get(f"{base}/sheet").json() == {"states": [], "pending_states": [], "resources": [], "lines": []}
    chapter = env.chapters[CA][1]
    first = c.post(f"{base}/states", json={"item": "等级", "value": "序列九", "chapter_id": chapter}).json()
    assert first["item"] == "等级" and first["label"] == "第 2 章"
    c.post(f"{base}/states", json={"item": "等级", "value": "序列八", "label": "第 9 章"})
    c.post(f"{base}/states", json={"item": "立场", "value": "中立"})
    states = {s["item"]: s for s in c.get(f"{base}/sheet").json()["states"]}
    assert states["等级"]["value"] == "序列八" and states["等级"]["label"] == "第 9 章"
    assert [(h["value"], h["label"]) for h in states["等级"]["history"]] == [("序列九", "第 2 章")]  # 旧值带章

    res = c.post(f"{base}/resources", json={"name": "怀表", "note": "祖传"}).json()
    assert res["state"] == "" and res["name"] == "怀表"
    change = c.post(
        f"{env.base}/resources/{res['id']}/changes", json={"kind": "消耗", "chapter_id": chapter, "note": "卖了"}
    ).json()
    assert change["result"] == "已用完" and change["label"] == "第 2 章"
    [sheet_res] = c.get(f"{base}/sheet").json()["resources"]
    assert sheet_res["status"] == "已用完" and [x["id"] for x in sheet_res["changes"]] == [change["id"]]


def test_person_routes_reject_bad_input(env):
    c = env.client
    base = f"{env.base}/people/{env.person}"
    assert c.get(f"{env.base}/people/{MISSING}/sheet").status_code == 404
    assert c.post(f"{base}/states", json={"item": "", "value": "x"}).status_code == 422
    assert c.post(f"{base}/states", json={"item": "等级", "value": "x", "chapter_id": MISSING}).status_code == 404
    assert c.post(f"{base}/states", json={"item": "等级", "value": "x", "ref": "不是结构"}).status_code == 422
    c.post(f"{base}/resources", json={"name": "怀表"})
    assert "已经有资源" in error(c.post(f"{base}/resources", json={"name": "怀表"}), 400)
    assert c.post(f"{env.base}/people/{MISSING}/resources", json={"name": "刀"}).status_code == 404
    res = c.get(f"{base}/sheet").json()["resources"][0]
    assert "种类" in error(c.post(f"{env.base}/resources/{res['id']}/changes", json={"kind": "乱写"}), 400)
    assert c.post(f"{env.base}/resources/{MISSING}/changes", json={"kind": "获得"}).status_code == 404


def test_delete_resource_and_change_only_when_confirmed(env):
    c = env.client
    base = f"{env.base}/people/{env.person}"
    res = c.post(f"{base}/resources", json={"name": "怀表"}).json()
    change = c.post(f"{env.base}/resources/{res['id']}/changes", json={"kind": "获得"}).json()
    assert c.delete(f"{env.base}/resource-changes/{change['id']}").json() == {"ok": True}
    assert c.get(f"{base}/sheet").json()["resources"][0]["changes"] == []
    pend = resources.add_resource(env.root, env.nid, env.person, "刀", state="pending")
    assert "拒绝" in error(c.delete(f"{env.base}/resources/{pend['id']}"), 400)
    assert c.delete(f"{env.base}/resources/{res['id']}").json() == {"ok": True}
    assert [r["name"] for r in c.get(f"{base}/sheet").json()["resources"]] == ["刀"]
    assert c.delete(f"{env.base}/resources/{res['id']}").status_code == 404
    assert c.delete(f"{env.base}/resource-changes/{change['id']}").status_code == 404


def test_docs_people_carry_line_ids_resource_count_and_stance(env):
    c, ch = env.client, env.chapters[CA]
    line = make_line(env)
    plan.update_chapter(
        env.root,
        env.nid,
        CA,
        ch[0],
        {"needs": [f"person:{env.person}"], "lines": [{"line_id": line["id"], "note": "", "closes_line": False}]},
        volume=env.vol,
    )
    base = f"{env.base}/people/{env.person}"
    c.post(f"{base}/states", json={"item": "立场", "value": "中立"})
    c.post(f"{base}/states", json={"item": "立场", "value": "站队"})
    held = c.post(f"{base}/resources", json={"name": "怀表"}).json()
    spent = c.post(f"{base}/resources", json={"name": "旧刀"}).json()
    c.post(f"{env.base}/resources/{spent['id']}/changes", json={"kind": "消耗"})
    resources.add_resource(env.root, env.nid, env.person, "待确认的", state="pending")
    faction = next(d for d in c.get(f"{env.base}/docs").json() if d["id"] == env.faction)
    [person] = faction["people"]
    assert person["line_ids"] == [line["id"]] and person["resource_count"] == 1 and person["stance"] == "站队"
    assert held["id"] != spent["id"] and person["name"] == "罗兰"


def test_undoing_a_created_person_clears_the_cards_reference_to_them(env):
    c = env.client
    made = c.post(f"{env.base}/docs/{env.faction}/people", json={"name": "新人", "body": "x"}).json()
    c.put(f"{env.base}/volumes/{env.vol}/cards/{CA}/console", json={"people": [made["id"], env.person]})
    c.post(f"{env.base}/people/{made['id']}/states", json={"item": "立场", "value": "中立"})
    assert c.post(f"{env.base}/undo/{made['change_id']}").status_code == 200
    card = c.get(f"{env.base}/volumes/{env.vol}/cards/{CA}").json()
    assert card["people"] == [env.person]
    assert c.get(f"{env.base}/people/{made['id']}/sheet").status_code == 404


# ---- 控制台 ----


def test_volume_console_roundtrip_and_errors(env):
    c = env.client
    line = make_line(env)
    url = f"{env.base}/volumes/{env.vol}/console"
    assert c.put(url, json={"idea": "想写成悬疑", "tone": "压抑", "line_ids": [line["id"], line["id"]]}).json() == {
        "ok": True
    }
    got = c.get(f"{env.base}/volumes/{env.vol}/outline").json()
    assert (got["idea"], got["tone"], got["line_ids"]) == ("想写成悬疑", "压抑", [line["id"]])  # 重复的去掉
    c.put(url, json={"tone": "明亮"})
    got = c.get(f"{env.base}/volumes/{env.vol}/outline").json()
    assert (got["idea"], got["tone"]) == ("想写成悬疑", "明亮")  # 没给的不动
    assert c.put(url, json={"line_ids": [MISSING]}).status_code == 404
    assert c.put(url, json={"idea": "x" * 2001}).status_code == 400
    assert c.put(url, json={"questions": []}).status_code == 422  # 卷没有 questions
    assert c.put(f"{env.base}/volumes/{MISSING}/console", json={"idea": "x"}).status_code == 404
    assert c.get(f"{env.base}/volumes/{env.vol}/outline").json()["tone"] == "明亮"  # 被拒的没有写进去


def test_card_console_roundtrip_shows_in_card_detail_and_list(env):
    c = env.client
    line = make_line(env)
    with db.session(env.root, env.nid) as s:
        s.get(Card, CA).questions = [{"q": "他叫什么？", "a": ""}, {"q": "谁赢？", "a": ""}]
    url = f"{env.base}/volumes/{env.vol}/cards/{CA}/console"
    body = {
        "idea": "我的想法",
        "people": [env.person],
        "attached_lines": [line["id"]],
        "answers": [{"index": 1, "answer": "主角"}],
    }
    assert c.put(url, json=body).json() == {"ok": True}
    card = c.get(f"{env.base}/volumes/{env.vol}/cards/{CA}").json()
    assert card["idea"] == "我的想法" and card["people"] == [env.person]
    assert card["attached_lines"] == [line["id"]]
    assert card["questions"] == [{"q": "他叫什么？", "a": ""}, {"q": "谁赢？", "a": "主角"}]
    assert "touched" not in card
    listed = next(x for x in c.get(f"{env.base}/volumes/{env.vol}/cards").json() if x["id"] == CA)
    assert listed["idea"] == "我的想法"
    with db.session(env.root, env.nid) as s:
        assert s.get(Card, CA).touched == ["idea"]  # 作者亲手改的想法，规划不再覆盖


def test_card_console_writes_core_back_into_the_body_as_an_author_edit(env):
    c = env.client
    url = f"{env.base}/volumes/{env.vol}/cards/{CA}"
    body = "# 新卡\n\n## 核心\n\n旧核心\n\n## 故事介绍\n\n介绍"
    plan.add_card(env.root, env.nid, fake_id("cardn"), "", body, source="ai", pending="new", volume=env.vol)
    new_url = f"{env.base}/volumes/{env.vol}/cards/{fake_id('cardn')}"
    assert c.get(new_url).json()["core"] == "旧核心"
    assert c.put(f"{new_url}/console", json={"core": "  "}).status_code == 400
    assert c.get(new_url).json()["pending"] == "new"  # 被拒的不算认可
    assert c.put(f"{new_url}/console", json={"core": "新核心", "idea": "想法"}).status_code == 200
    got = c.get(new_url).json()
    assert got["core"] == "新核心" and "## 故事介绍" in got["body"] and got["idea"] == "想法"
    assert got["pending"] == ""  # 改核心算作者改
    assert c.get(url).json()["core"] == "正文"


def test_card_console_rejects_bad_fields_and_changes_nothing(env):
    c = env.client
    line = make_line(env)
    with db.session(env.root, env.nid) as s:
        s.get(Card, CA).questions = [{"q": "他叫什么？", "a": ""}]
    url = f"{env.base}/volumes/{env.vol}/cards/{CA}/console"
    assert c.put(url, json={"idea": "好", "people": [MISSING]}).status_code == 404
    assert "没有第 5" in error(c.put(url, json={"answers": [{"index": 5, "answer": "x"}]}), 400)
    assert c.put(url, json={"attached_lines": [{"line_id": line["id"]}]}).status_code == 422
    assert c.put(url, json={"attached_lines": [MISSING]}).status_code == 404
    assert c.put(url, json={"touched": ["idea"]}).status_code == 422
    assert c.put(f"{env.base}/volumes/{env.vol}/cards/{MISSING}/console", json={"idea": "x"}).status_code == 404
    card = c.get(f"{env.base}/volumes/{env.vol}/cards/{CA}").json()
    assert card["idea"] == "" and card["people"] == [] and card["questions"][0]["a"] == ""
    with db.session(env.root, env.nid) as s:
        assert s.get(Card, CA).touched == []


def test_card_console_counts_as_the_author_approving_the_card_but_a_rejected_one_does_not(env):
    c = env.client
    plan.add_card(env.root, env.nid, fake_id("cardn"), "", "# 新卡\n正文", source="ai", pending="new", volume=env.vol)
    url = f"{env.base}/volumes/{env.vol}/cards/{fake_id('cardn')}"

    def pending():
        return c.get(url).json()["pending"]

    assert pending() == "new"
    assert c.put(f"{url}/console", json={"people": [MISSING]}).status_code == 404
    assert pending() == "new"  # 被拒绝的修改没改到任何东西，不算认可
    assert c.put(f"{url}/console", json={"idea": "我来定"}).status_code == 200
    assert pending() == ""


# ---- 能力与规则 ----


def test_abilities_get_put_roundtrip_with_generated_ids(env):
    c = env.client
    empty = c.get(f"{env.base}/abilities").json()
    assert empty["rules"] == [] and empty["systems"] == [] and empty["realistic"] is False
    doc = {
        "realistic": True,
        "supernatural": "序列",
        "rules": [{"name": "不能复活"}],
        "systems": [{"name": "序列", "layers": [{"name": "层"}], "items": [{"name": "序列九"}]}],
    }
    saved = c.put(f"{env.base}/abilities", json=doc).json()
    assert saved["rules"][0]["id"] and saved["systems"][0]["id"] and saved["systems"][0]["items"][0]["id"]
    assert c.get(f"{env.base}/abilities").json() == saved
    again = c.put(f"{env.base}/abilities", json=saved).json()
    assert again == saved  # 带着 id 整份存回去，id 不变（引用靠它）


def test_abilities_put_rejects_an_invalid_whole_and_keeps_the_old(env):
    c = env.client
    saved = c.put(f"{env.base}/abilities", json={"rules": [{"name": "规则一"}]}).json()
    url = f"{env.base}/abilities"
    assert "格式不对" in error(
        c.put(url, json={"systems": [{"name": "体系", "items": [{"name": "项"}]}]}), 400
    )  # 有条目没有层
    assert c.put(url, json={"rules": [{"name": ""}]}).status_code == 400
    assert c.put(url, json={"乱写": 1}).status_code == 400
    assert c.put(url, json=[]).status_code == 422
    assert c.get(url).json() == saved
    assert c.get("/api/novels/" + "0" * 32 + "/abilities").status_code == 404


# ---- 总览 ----


def test_overview_lines_block_counts_open_lines_and_lists_the_latest_three(env):
    c = env.client
    assert c.get(f"{env.base}/overview").json()["lines"] == {"open": 0, "recent": [], "pending": 0}
    made = [make_line(env, f"线{n}") for n in range(5)]
    closed = made[4]
    make_record(env, closed, closes_line=True)
    lines.create_line(env.root, env.nid, "候选", "作用", state="pending")
    block = c.get(f"{env.base}/overview").json()["lines"]
    assert block["open"] == 4  # 已收的和待确认的不算
    assert block["pending"] == 1
    flags = {"is_main": False, "is_long": False, "is_reference": False}
    assert block["recent"] == [
        {"id": m["id"], "name": m["name"], "serial": m["serial"], **flags} for m in (made[3], made[2], made[1])
    ]

    assert c.get("/api/novels/" + "0" * 32 + "/overview").status_code == 404


def test_overview_recent_lines_carry_the_tags_shown_next_to_the_name(env):
    line = lines.create_line(env.root, env.nid, "主线甲", "作用", is_main=True, is_long=True)
    [recent] = env.client.get(f"{env.base}/overview").json()["lines"]["recent"]
    assert (recent["id"], recent["is_main"], recent["is_long"], recent["is_reference"]) == (
        line["id"],
        True,
        True,
        False,
    )


# ---- 写章流里的 proposed 事件 ----

PROPOSAL = json.dumps(
    {
        "线记录": [{"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"}],
        "资源变化": [{"人物": "罗兰", "资源": "怀表", "变化": "获得"}],
        "新线候选": [],
    },
    ensure_ascii=False,
)


def test_write_stream_relays_the_proposed_event_to_the_client(tmp_path):
    model = FakeChat(responses=["# 入席\n\n第一段正文。罗兰卖掉了股份。", "概述", PROPOSAL])
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE, check_chapter_end=False)
    client = TestClient(create_app(svc))
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=fake_id("per"), faction_id=fake_id("fac"), position=1, name="罗兰"))
    plan.add_card(tmp_path, nid, CA, "", "# 卡\n\n正文", volume=vol)
    row = plan.add_planned_chapter(tmp_path, nid, CA, volume=vol, task="功能")
    plan.update_chapter(tmp_path, nid, CA, row["id"], {"end_state": "章末"}, volume=vol)
    lines.create_line(tmp_path, nid, "盗笔记", "作用")

    url = f"/api/novels/{nid}/volumes/{vol}/cards/{CA}/chapters/write"
    with client.stream("POST", url, json={"mode": "new"}) as r:
        assert r.status_code == 200
        text = "".join(r.iter_text())
    sent = [line.split(": ", 1) for line in text.splitlines() if line.startswith(("event: ", "data: "))]
    events = [value for key, value in sent if key == "event"]
    assert events[-3:] == ["summary", "proposed", "done"]
    proposed = json.loads(sent[sent.index(["event", "proposed"]) + 1][1])
    assert proposed["records"] == 1 and proposed["resources"] == 1 and "text" not in proposed


def test_state_ref_out_of_range_and_bad_deltas_are_rejected_over_http(env):
    c = env.client
    doc = {
        "systems": [
            {"name": "体系", "layers": [{"name": "层"}], "items": [{"name": "级", "range": {"start": 1, "end": 7}}]}
        ]
    }
    system = c.put(f"{env.base}/abilities", json=doc).json()["systems"][0]
    ref = [system["id"], system["items"][0]["id"]]
    states = f"{env.base}/people/{env.person}/states"
    assert "不在 1～7 级的范围内" in error(c.post(states, json={"item": "等级", "value": "x", "ref": [*ref, 120]}), 400)
    assert c.post(states, json={"item": "等级", "value": "x", "ref": []}).status_code == 400
    assert c.post(states, json={"item": "等级", "value": "x", "ref": [*ref, 5]}).status_code == 200

    res = c.post(f"{env.base}/people/{env.person}/resources", json={"name": "现金"}).json()
    changes = f"{env.base}/resources/{res['id']}/changes"
    assert "不能是 0" in error(c.post(changes, json={"kind": "获得", "delta": 0}), 400)
    assert c.post(changes, json={"kind": "获得", "delta": "12"}).status_code == 422
    assert c.post(changes, json={"kind": "获得", "delta": True}).status_code == 422
    made = c.post(changes, json={"kind": "获得", "delta": 12}).json()
    assert made["delta"] == 12
    assert c.put(f"{env.base}/resource-changes/{made['id']}", json={"delta": "5"}).status_code == 422
    assert c.put(f"{env.base}/resource-changes/{made['id']}", json={"delta": 0}).status_code == 400


def test_blank_range_unit_falls_back_to_the_default_over_http(env):
    c = env.client
    doc = {
        "systems": [
            {
                "name": "体系",
                "layers": [{"name": "层"}],
                "items": [{"name": "级", "range": {"start": 1, "end": 7, "unit": "  "}}],
            }
        ]
    }
    saved = c.put(f"{env.base}/abilities", json=doc).json()
    assert saved["systems"][0]["items"][0]["range"]["unit"] == "级"


# ---- 线的类别标记、相撞汇流、伏笔、阶段视图 ----


def make_seed(env, **body):
    r = env.client.post(f"{env.base}/seeds", json={"what": "猎枪", **body})
    assert r.status_code == 200, r.text
    return r.json()


def test_line_flags_and_texts_roundtrip_and_only_one_line_is_main(env):
    c = env.client
    a = c.post(f"{env.base}/lines", json={"name": "甲", "is_main": True, "main_impact": "拖住主角"}).json()
    assert (a["is_main"], a["main_impact"], a["is_long"]) == (True, "拖住主角", False)
    b = make_line(env, "乙")
    c.put(f"{env.base}/lines/{b['id']}", json={"is_main": True, "is_reference": True, "people_note": "甲乙反目"})
    rows = {r["name"]: r for r in c.get(f"{env.base}/lines").json()}
    assert (rows["甲"]["is_main"], rows["乙"]["is_main"], rows["乙"]["is_reference"]) == (False, True, True)
    got = c.get(f"{env.base}/lines/{b['id']}").json()
    assert got["people_note"] == "甲乙反目" and got["absent_notice"] == 5
    assert c.put(f"{env.base}/lines/{b['id']}", json={"is_long": None}).status_code == 400
    assert c.put(f"{env.base}/lines/{b['id']}", json={"main_impact": "字" * 501}).status_code == 400


def test_seeds_create_list_edit_and_delete_with_filters(env):
    c = env.client
    line = make_line(env)
    seed = make_seed(env, line_id=line["id"], plan_close="第三卷", chapter_id=env.chapters[CA][0])
    assert (seed["line_name"], seed["status"], seed["plan_close"]) == ("线甲", "planned", "第三卷")
    other = make_seed(env, what="怀表")
    assert [s["what"] for s in c.get(f"{env.base}/seeds").json()] == ["猎枪", "怀表"]
    assert [s["what"] for s in c.get(f"{env.base}/seeds?status=planned").json()] == ["猎枪", "怀表"]
    assert c.get(f"{env.base}/seeds?status=closed").json() == []
    assert [s["what"] for s in c.get(f"{env.base}/seeds?volume=1").json()] == ["猎枪"]  # 怀表没挂章，不在任何卷
    assert c.put(f"{env.base}/seeds/{seed['id']}", json={"plan_close": "", "line_id": None}).json() == {"ok": True}
    got = next(s for s in c.get(f"{env.base}/seeds").json() if s["id"] == seed["id"])
    assert (got["plan_close"], got["line_id"]) == ("", None)  # null 是改成不挂线
    assert c.delete(f"{env.base}/seeds/{other['id']}").json() == {"ok": True}
    assert [s["what"] for s in c.get(f"{env.base}/seeds").json()] == ["猎枪"]


def test_seed_routes_reject_bad_input(env):
    c = env.client
    seed = make_seed(env)
    assert c.post(f"{env.base}/seeds", json={"what": "  "}).status_code == 422
    assert c.post(f"{env.base}/seeds", json={"what": "x", "line_id": MISSING}).status_code == 404
    assert c.post(f"{env.base}/seeds", json={"what": "x", "chapter_id": "../x"}).status_code == 400
    assert c.get(f"{env.base}/seeds?status=没收").status_code == 400
    assert c.put(f"{env.base}/seeds/{MISSING}", json={"what": "x"}).status_code == 404
    assert c.put(f"{env.base}/seeds/{seed['id']}", json={"what": None}).status_code == 400
    assert c.delete(f"{env.base}/seeds/{MISSING}").status_code == 404


def test_closing_a_seed_over_http_leaves_the_line_open(env):
    c = env.client
    line = make_line(env)
    seed = make_seed(env, record_id=make_record(env, line, env.chapters[CA][0])["id"])
    r = c.post(
        f"{env.base}/lines/{line['id']}/records",
        json={"text": "开枪", "closes_seed_id": seed["id"]},
    )
    assert r.status_code == 200 and r.json()["entries"][0]["closes_seed"]["what"] == "猎枪"
    assert c.get(f"{env.base}/lines").json()[0]["open"] is True
    assert [s["status"] for s in c.get(f"{env.base}/seeds").json()] == ["closed"]
    bad = {"text": "x", "closes_seed_id": seed["id"], "closes_line": True}
    assert c.post(f"{env.base}/lines/{line['id']}/records", json=bad).status_code == 400
    assert c.delete(f"{env.base}/seeds/{seed['id']}").status_code == 400  # 有节点收了它


def test_put_entries_takes_a_relation_and_keeps_it_when_not_given(env):
    c = env.client
    a, b = make_line(env, "甲"), make_line(env, "乙")
    rec = make_record(env, a, env.chapters[CA][0])
    body = {"entries": [{"line_id": a["id"]}, {"line_id": b["id"], "relation": "clash"}]}
    assert c.put(f"{env.base}/records/{rec['id']}/entries", json=body).json() == {"ok": True}
    got = c.get(f"{env.base}/lines/{a['id']}").json()["records"][0]
    assert {e["line_name"]: e["relation"] for e in got["entries"]} == {"甲": "", "乙": "clash"}
    again = {"entries": [{"line_id": a["id"]}, {"line_id": b["id"]}]}
    c.put(f"{env.base}/records/{rec['id']}/entries", json=again)
    got = c.get(f"{env.base}/lines/{a['id']}").json()["records"][0]
    assert {e["line_name"]: e["relation"] for e in got["entries"]} == {"甲": "", "乙": "clash"}  # 没给就沿用
    bad = {"entries": [{"line_id": a["id"], "relation": "撞"}]}
    assert c.put(f"{env.base}/records/{rec['id']}/entries", json=bad).status_code == 400


def test_lines_stages_is_a_route_of_its_own_not_a_line_id(env):
    c = env.client
    line = make_line(env)
    make_record(env, line, env.chapters[CA][0], text="埋下")
    r = c.get(f"{env.base}/lines/stages")
    assert r.status_code == 200
    table = r.json()
    assert [col["kind"] for col in table["columns"]] == ["stage"]
    assert table["rows"][0]["line_id"] == line["id"] and table["rows"][0]["cells"][0][0]["text"] == "埋下"
    assert c.get(f"{env.base}/lines/{MISSING}").status_code == 404  # 别的 id 仍当线 id 查


# ---- 节点的两个属性：埋下了什么、收了什么 ----


def test_read_line_gives_plants_and_closes_per_record(env):
    c, ch = env.client, env.chapters[CA]
    line = make_line(env)
    first = make_record(env, line, ch[0], text="名册锁在抽屉里", plants=["名册"])
    planted = first["plants"][0]
    make_record(env, line, ch[1], text="打开名册", closes_seed_id=planted["id"])
    make_record(env, line, ch[2], text="事情了结", closes_line=True)
    records = c.get(f"{env.base}/lines/{line['id']}").json()["records"]
    assert all("kind" not in r for r in records)
    assert [(r["plants"], r["closes_seed"], r["closes_line"]) for r in records] == [
        ([{"id": planted["id"], "what": "名册"}], None, False),
        ([], {"id": planted["id"], "what": "名册"}, False),
        ([], None, True),
    ]


def test_put_marks_sets_plants_and_closes_in_one_go(env):
    c, ch = env.client, env.chapters[CA]
    line = make_line(env)
    rec = make_record(env, line, ch[0])
    url = f"{env.base}/records/{rec['id']}/marks"

    def mine():
        return next(r for r in c.get(f"{env.base}/lines/{line['id']}").json()["records"] if r["id"] == rec["id"])

    body = {"line_id": line["id"], "plants": [{"what": "甲"}, {"what": "乙"}], "closes": "line"}
    assert c.put(url, json=body).json() == {"ok": True}
    got = mine()
    assert [p["what"] for p in got["plants"]] == ["甲", "乙"] and got["closes_line"] is True
    assert c.get(f"{env.base}/lines").json()[0]["open"] is False
    jia = got["plants"][0]["id"]
    other = make_seed(env, record_id=make_record(env, line, ch[1])["id"], what="别的伏笔")
    body = {"line_id": line["id"], "plants": [{"id": jia, "what": "甲改"}], "closes": other["id"]}
    assert c.put(url, json=body).json() == {"ok": True}
    got = mine()
    assert got["plants"] == [{"id": jia, "what": "甲改"}]  # 乙被删
    assert got["closes_line"] is False and got["closes_seed"]["id"] == other["id"]
    assert c.get(f"{env.base}/lines").json()[0]["open"] is True
    make_record(env, line, ch[2], closes_seed_id=jia)  # 甲改被另一个节点收了
    before = mine()
    bad = {"line_id": line["id"], "plants": [], "closes": "line"}
    assert "已经被收了" in error(c.put(url, json=bad), 400)
    assert mine() == before
