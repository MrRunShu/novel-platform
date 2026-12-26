"""线库、伏笔、待确认、控制台、总览的 HTTP 接口（设定的在 test_api_world）。每个路由一个正常用例加一个错误用例，假模型。"""

import json
from types import SimpleNamespace

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, fake_id
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import db, lines, setting_changes, shelf
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card

CA, CB = fake_id("carda"), fake_id("cardb")
MISSING = fake_id("zzzz")


@pytest.fixture
def env(tmp_path):
    """一本书：有个人物罗兰；卡 A（甲卡，三个待写章）、卡 B（乙卡，两个待写章）。"""
    client = TestClient(create_app(Service(tmp_path, FakeModels(lambda: None), plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    base = f"/api/novels/{nid}"
    person = builders.person(tmp_path, nid, "罗兰")
    chapters = {}
    for card, body, count in ((CA, "# 甲卡\n正文", 3), (CB, "# 乙卡\n正文", 2)):
        shelf.add_card(tmp_path, nid, card, body)
        chapters[card] = [builders.planned_chapter(tmp_path, nid, card) for _ in range(count)]
    return SimpleNamespace(client=client, root=tmp_path, nid=nid, base=base, person=person, chapters=chapters)


def make_line(env, name="线甲", role="作用"):
    r = env.client.post(f"{env.base}/lines", json={"name": name, "intro": role})
    assert r.status_code == 200, r.text
    return r.json()


def board(env):
    return env.client.get(f"{env.base}/lines").json()


def done(r) -> str:
    """写成了，返回改动的 id。"""
    assert r.status_code == 200, r.text
    return r.json()["change_id"]


def error(r, status):
    assert r.status_code == status, r.text
    return r.json()["detail"]


# ---- 线 ----


def test_a_line_is_made_from_steps_edited_ended_and_deleted_and_each_can_be_undone(env):
    c = env.client
    steps = builders.steps(env.root, env.nid, CA, "桥断了", "上了船") + builders.steps(env.root, env.nid, CB, "进城")
    made = c.post(
        f"{env.base}/lines", json={"name": "刀的来历", "intro": "查清", "step_ids": steps[:2], "spawn_from": steps[2]}
    ).json()
    [line] = board(env)["lines"]
    assert (line["id"], line["intro"], [x["event"] for x in line["steps"]]) == (
        made["id"],
        "查清",
        ["桥断了", "上了船"],
    )
    assert line["steps"][0]["result"] == {"ok": True, "text": "桥断了，过去了", "tone": None, "extra": ""}
    assert line["steps"][0]["chapters"] is None
    url = f"{env.base}/lines/{made['id']}"
    done(c.put(url, json={"color": "#A9713F"}))
    done(c.post(url + "/end", json={"step_id": steps[1]}))
    [line] = board(env)["lines"]
    assert (line["color"], line["closed"], line["end_step_id"]) == ("#A9713F", True, steps[1])
    done(c.delete(url + "/end"))
    assert not board(env)["lines"][0]["closed"]
    before = board(env)
    change_id = done(c.delete(url))
    assert board(env)["lines"] == []
    assert c.post(f"{env.base}/changes/{change_id}/undo").json()["done"]
    assert board(env) == before


def test_steps_are_moved_and_related_to_other_lines(env):
    c = env.client
    steps = builders.steps(env.root, env.nid, CA, "桥断了", "上了船")
    a, b = make_line(env, "甲")["id"], make_line(env, "乙")["id"]
    done(c.post(f"{env.base}/steps/line", json={"step_ids": steps, "line_id": a}))
    done(c.put(f"{env.base}/steps/{steps[0]}/lines", json={"kind": "hit", "line_id": b}))
    assert board(env)["lines"][0]["steps"][0]["relations"] == [{"kind": "hit", "line_id": b}]
    done(c.delete(f"{env.base}/steps/{steps[0]}/lines/{b}"))
    assert board(env)["lines"][0]["steps"][0]["relations"] == []
    done(c.post(f"{env.base}/lines/{a}/merge", json={"into": b}))
    [left] = board(env)["lines"]
    assert (left["name"], len(left["steps"])) == ("乙", 2)
    done(c.post(f"{env.base}/steps/line", json={"step_ids": steps, "line_id": None}))
    assert board(env)["lines"][0]["steps"] == []


def test_line_routes_reject_bad_input(env):
    c = env.client
    line = make_line(env)["id"]
    [step] = builders.steps(env.root, env.nid, CA, "桥断了")
    assert "已经有一条" in error(c.post(f"{env.base}/lines", json={"name": "线甲"}), 400)
    assert c.post(f"{env.base}/lines", json={"name": " "}).status_code == 422
    assert c.put(f"{env.base}/lines/{MISSING}", json={"name": "x"}).status_code == 404
    assert c.post(f"{env.base}/lines/{line}/merge", json={"into": line}).status_code == 400
    assert "归这条线" in error(c.post(f"{env.base}/lines/{line}/end", json={"step_id": step}), 400)
    assert c.put(f"{env.base}/steps/{step}/lines", json={"kind": "别的", "line_id": line}).status_code == 422
    assert c.post(f"{env.base}/steps/line", json={"step_ids": [step], "line_id": MISSING}).status_code == 404
    assert c.post(f"{env.base}/lines/{line}/use", json={"where": f"card:{CA}"}).status_code == 400  # 不是候选


def test_candidates_are_listed_apart_and_one_can_be_used(env):
    c = env.client
    made = lines.create_line(env.root, env.nid, "旧规矩的漏洞", state=lines.CANDIDATE)["id"]
    lines.create_line(env.root, env.nid, "AI 提的", state=lines.PENDING)
    got = board(env)
    assert [[x["name"] for x in got[k]] for k in ("lines", "pending", "candidates")] == [
        [],
        ["AI 提的"],
        ["旧规矩的漏洞"],
    ]
    done(c.post(f"{env.base}/lines/{made}/use", json={"where": f"card:{CA}"}))
    [line] = board(env)["lines"]
    assert (line["name"], line["used_in"]) == ("旧规矩的漏洞", f"card:{CA}")


# ---- 伏笔 ----


def test_a_seed_is_added_moved_closed_reopened_and_deleted_by_hand(env):
    c = env.client
    written = builders.chapter(env.root, env.nid, CA)  # 全书第 4 章，前三章还没写
    url = f"{env.base}/seeds"
    assert "还没写" in error(c.post(url, json={"text": "刀柄上的字", "chapter_no": 1}), 400)
    assert "没有第 99 章" in error(c.post(url, json={"text": "刀柄上的字", "chapter_no": 99}), 400)
    seed = c.post(url, json={"text": "刀柄上的字", "chapter_no": 4}).json()["id"]
    line = make_line(env)["id"]
    done(c.put(f"{url}/{seed}", json={"text": "刀柄上的两个字", "line_id": line}))
    [shown] = board(env)["seeds"]
    assert shown == {
        "id": seed,
        "text": "刀柄上的两个字",
        "line_id": line,
        "planted": {"chapter_id": written, "no": 4},
        "planned_close": None,
        "closed": None,
        "closed_text": "",
    }
    done(c.put(f"{url}/{seed}", json={"line_id": None}))
    done(c.post(f"{url}/{seed}/close", json={"chapter_no": 5, "text": "认出来了"}))
    assert (board(env)["seeds"][0]["planned_close"]["no"], board(env)["seeds"][0]["line_id"]) == (5, None)
    done(c.post(f"{url}/{seed}/close", json={"chapter_no": 4, "text": "认出来了"}))
    assert (board(env)["seeds"][0]["closed"]["no"], board(env)["seeds"][0]["closed_text"]) == (4, "认出来了")
    done(c.delete(f"{url}/{seed}/close"))
    assert board(env)["seeds"][0]["closed"] is None
    change_id = done(c.delete(f"{url}/{seed}"))
    assert board(env)["seeds"] == []
    c.post(f"{env.base}/changes/{change_id}/undo")
    assert len(board(env)["seeds"]) == 1
    assert c.delete(f"{url}/{MISSING}").status_code == 404


def propose_watch(env, place=setting_changes.OPENING, name="怀表"):
    """AI 提的一样资源，等作者点头，返回这次变化的 id。"""
    return builders.change(env.root, env.nid, env.person, fields.RESOURCE, name, place, pending=True)


def items_of(env):
    [person] = env.client.get(f"{env.base}/world").json()["people"]
    return [(i["name"], i["pending"]) for i in person["items"]]


def test_pending_accept_and_reject_for_lines_records_and_settings(env):
    c = env.client
    line = make_line(env)

    def proposed(suffix):
        candidate = lines.create_line(env.root, env.nid, f"候选{suffix}", "作用", state="pending")["id"]
        record = lines.add_record(env.root, env.nid, line["id"], f"待确认{suffix}", state="pending")["id"]
        return candidate, record, propose_watch(env, name=f"怀表{suffix}")

    first, second = proposed("一"), proposed("二")
    for obj_id in first:
        assert c.post(f"{env.base}/pending/{obj_id}/accept").json()["change_id"]
    assert c.post(f"{env.base}/pending/{first[2]}/accept").status_code == 400  # 已经不是待确认
    for obj_id in second:
        assert c.post(f"{env.base}/pending/{obj_id}/reject").json()["change_id"]
    got = board(env)
    assert ([x["name"] for x in got["lines"]], got["pending"]) == (["线甲", "候选一"], [])
    records = lines.read_line(env.root, env.nid, line["id"])["records"]
    assert [(x["text"], x["state"]) for x in records] == [("待确认一", "")]
    assert items_of(env) == [("怀表一", False)]


def test_accepting_a_setting_change_can_be_undone(env):
    done = env.client.post(f"{env.base}/pending/{propose_watch(env)}/accept").json()
    assert items_of(env) == [("怀表", False)]
    assert env.client.post(f"{env.base}/changes/{done['change_id']}/undo").json()["done"]
    assert items_of(env) == [("怀表", True)]


def test_card_proposals_count_what_waits_for_confirmation_and_shrink_as_it_is_handled(env):
    c = env.client
    url = f"{env.base}/cards/{CA}/proposals"
    zero = {"records": 0, "settings": 0, "lines": 0}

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
    chg = propose_watch(env, builders.chapter(env.root, env.nid, CA))
    other = lines.add_record(env.root, env.nid, line["id"], "别的卡", card_id=CB, state="pending")
    assert counts() == {"records": 2, "settings": 1, "lines": 1}  # 别的卡的待确认不算
    assert counts(CB) == {**zero, "records": 1}

    c.post(f"{env.base}/pending/{rec['id']}/accept")
    c.post(f"{env.base}/pending/{chg}/reject")
    assert counts() == {"records": 1, "settings": 0, "lines": 1}
    c.post(f"{env.base}/pending/{cand['id']}/accept")
    assert counts() == {"records": 1, "settings": 0, "lines": 0}
    c.delete(f"{env.base}/cards/{CA}/chapters/{chapter}")  # 删章：它名下待确认的一并清掉
    assert counts() == zero
    assert other["id"] and c.get(f"{env.base}/cards/{MISSING}/proposals").status_code == 404


def test_pending_errors_unknown_id_not_pending_and_bad_shape(env):
    c = env.client
    line = make_line(env)
    rec = lines.add_record(env.root, env.nid, line["id"], "原文")  # 已确认
    assert c.post(f"{env.base}/pending/{MISSING}/accept").status_code == 404
    assert c.post(f"{env.base}/pending/{MISSING}/reject").status_code == 404
    assert c.post(f"{env.base}/pending/BAD-ID/accept").status_code == 400
    assert "待确认" in error(c.post(f"{env.base}/pending/{rec['id']}/accept"), 400)
    assert c.post(f"{env.base}/pending/{line['id']}/reject").status_code == 400
    assert len(board(env)["lines"]) == 1  # 已确认的没被拒绝掉


# ---- 控制台 ----


def test_card_console_roundtrip_shows_in_card_detail_and_list(env):
    c = env.client
    line = make_line(env)
    url = f"{env.base}/cards/{CA}/console"
    body = {
        "idea": "我的想法",
        "people": [env.person],
        "attached_lines": [line["id"]],
    }
    assert c.put(url, json=body).json() == {"ok": True}
    card = c.get(f"{env.base}/cards/{CA}").json()
    assert card["idea"] == "我的想法" and card["people"] == [env.person]
    assert card["attached_lines"] == [line["id"]]
    assert "touched" not in card
    listed = next(x for x in c.get(f"{env.base}/shelf").json() if x["id"] == CA)
    assert listed["idea"] == "我的想法"
    with db.session(env.root, env.nid) as s:
        assert s.get(Card, CA).touched == ["idea"]  # 作者亲手改的想法


def test_card_console_writes_core_back_into_the_body_as_an_author_edit(env):
    c = env.client
    url = f"{env.base}/cards/{CA}"
    body = "# 新卡\n\n## 核心\n\n旧核心\n\n## 故事介绍\n\n介绍"
    shelf.add_card(env.root, env.nid, fake_id("cardn"), body, source="ai", pending="new")
    new_url = f"{env.base}/cards/{fake_id('cardn')}"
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
    url = f"{env.base}/cards/{CA}/console"
    assert c.put(url, json={"idea": "好", "people": [MISSING]}).status_code == 404
    assert c.put(url, json={"attached_lines": [{"line_id": line["id"]}]}).status_code == 422
    assert c.put(url, json={"attached_lines": [MISSING]}).status_code == 404
    assert c.put(url, json={"touched": ["idea"]}).status_code == 422
    assert c.put(f"{env.base}/cards/{MISSING}/console", json={"idea": "x"}).status_code == 404
    card = c.get(f"{env.base}/cards/{CA}").json()
    assert card["idea"] == "" and card["people"] == []
    with db.session(env.root, env.nid) as s:
        assert s.get(Card, CA).touched == []


def test_card_console_counts_as_the_author_approving_the_card_but_a_rejected_one_does_not(env):
    c = env.client
    shelf.add_card(env.root, env.nid, fake_id("cardn"), "# 新卡\n正文", source="ai", pending="new")
    url = f"{env.base}/cards/{fake_id('cardn')}"

    def pending():
        return c.get(url).json()["pending"]

    assert pending() == "new"
    assert c.put(f"{url}/console", json={"people": [MISSING]}).status_code == 404
    assert pending() == "new"  # 被拒绝的修改没改到任何东西，不算认可
    assert c.put(f"{url}/console", json={"idea": "我来定"}).status_code == 200
    assert pending() == ""


# ---- 总览 ----


def test_overview_lines_block_counts_open_lines_and_lists_the_latest_three(env):
    c = env.client
    assert c.get(f"{env.base}/overview").json()["lines"] == {"count": 0, "open": 0, "recent": [], "pending": 0}
    made = [make_line(env, f"线{n}")["id"] for n in range(5)]
    [step] = builders.steps(env.root, env.nid, CA, "桥断了")
    c.post(f"{env.base}/steps/line", json={"step_ids": [step], "line_id": made[4]})
    c.post(f"{env.base}/lines/{made[4]}/end", json={"step_id": step})
    lines.create_line(env.root, env.nid, "候选", "作用", state="pending")
    block = c.get(f"{env.base}/overview").json()["lines"]
    assert (block["count"], block["open"], block["pending"]) == (5, 4, 1)  # 完结的和待确认的不算没完
    assert [x["id"] for x in block["recent"]] == [made[3], made[2], made[1]]
    assert block["recent"][0] == {"id": made[3], "name": "线3", "serial": 4, "color": "", "chapter_no": 0}

    assert c.get("/api/novels/" + "0" * 32 + "/overview").status_code == 404


# ---- 写章这件活的结果里带着提议的条数 ----

PROPOSAL = json.dumps(
    {
        "线记录": [{"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"}],
        "变化": [{"谁": "罗兰", "哪一栏": "资源", "名称": "怀表", "变成": "停在七点", "原文": "罗兰卖掉了股份。"}],
        "新线候选": [],
    },
    ensure_ascii=False,
)


def test_the_write_job_tells_the_client_how_many_items_were_proposed(tmp_path):
    model = FakeChat(responses=["# 入席\n\n第一段正文。罗兰卖掉了股份。", "概述", PROPOSAL])
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE, check_chapter_end=False)
    client = TestClient(create_app(svc))
    nid = svc.create_novel("书")
    builders.person(tmp_path, nid, "罗兰")
    shelf.add_card(tmp_path, nid, CA, "# 卡\n\n正文")
    builders.planned_chapter(tmp_path, nid, CA, story="功能", end_state="章末")
    lines.create_line(tmp_path, nid, "盗笔记", "作用")

    started = client.post(f"/api/novels/{nid}/cards/{CA}/chapters/write", json={"items": [{"mode": "new"}]})
    assert started.status_code == 200
    builders.finish_jobs(svc, nid)
    [job] = client.get(f"/api/novels/{nid}/jobs").json()["jobs"]
    proposed = job["detail"]["done"][0]["proposed"]
    assert job["state"] == "done" and proposed == {"records": 1, "settings": 1, "lines": 0}
