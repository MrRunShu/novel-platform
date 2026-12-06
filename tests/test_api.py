import re

import pytest
from conftest import PLAN_GUIDE, all_marks, fake_id, make_service
from fastapi.testclient import TestClient
from test_flow_graph import CAST_GUIDE

from novel_platform.errors import NotFound
from novel_platform.storage import changes, ids, novels, plan, state, undo
from novel_platform.storage.models import Card, Chapter
from novel_platform.app import create_app
from novel_platform.service import Service

CHAPTER_PLAN_FIELDS = (
    "task",
    "end_state",
    "needs",
    "withheld",
    "summary",
    "check",
    "ai_touched",
    "unit_id",
    "lines",
    "update_error",
    "switches",
    "tension",
)


def make_client(tmp_path, responses=()):
    return TestClient(create_app(make_service(tmp_path, responses)[0]))


def doc_id(client, nid, name="总纲"):
    return next(d["id"] for d in client.get(f"/api/novels/{nid}/docs").json() if d["name"] == name)


def test_broken_book_db_does_not_break_the_list(tmp_path):
    client = make_client(tmp_path)
    good = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    bad = tmp_path / ("1" * 32)
    bad.mkdir()
    (bad / "book.db").write_text("not a database", encoding="utf-8")
    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [good]


def test_errors_map_to_http_status(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/novels/" + "0" * 32).status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID").status_code == 400
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for bad in ("title", "总纲", "a:b", "ABCD", "abc"):  # 名字、旧路径、不合 id 形状的都是 400
        assert client.put(f"/api/novels/{nid}/docs/{bad}", json={"body": "x"}).status_code == 400, bad
    for unknown in (fake_id("zzzz"), fake_id("0000")):  # 形状对但没有这个对象
        assert client.put(f"/api/novels/{nid}/docs/{unknown}", json={"body": "x"}).status_code == 404, unknown
    assert client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={}).status_code == 422
    assert [d["text"] for d in client.get(f"/api/novels/{nid}/docs").json()] == ["", ""]  # 被拒的没有写进任何东西
    assert client.get(f"/api/novels/{'0' * 32}/docs").status_code == 404


def test_removed_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for method, path in (
        ("POST", "facts"),
        ("POST", "facts/confirm"),
        ("DELETE", "facts/1"),
        ("PUT", "sections/setting"),
        ("PUT", "sections/characters"),
        ("POST", "seed/accept"),
        ("POST", "seed/questions"),
        ("POST", "goals"),
        ("PUT", "characters"),
        ("POST", "chapters/generate"),
        ("GET", "chapters/pending"),
        ("POST", "chapters/review"),
        ("GET", "chapters/1"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405)


# ---- 流程：flows/start、pending、reply（conftest 的 GUIDE：一站 s1 写总纲，问题 genre）----

DONE = '{"done": true, "card": null, "suggestions": []}'
DRAFT = "【总纲】\n总纲一稿"
GENRE = {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}
OUTLINE_QUESTION = next(t for t in PLAN_GUIDE["targets"] if t["id"] == "outline")["questions"][0]["id"]
OUTLINE_ANSWER = {"action": "answer", "answers": {OUTLINE_QUESTION: {"choices": [], "text": "主角入山门"}}}


def novel(client):
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return nid, f"/api/novels/{nid}/flows"


def test_world_flow_over_http_start_pending_reply_done(tmp_path):
    client = make_client(tmp_path, [DONE, DRAFT])
    nid, base = novel(client)
    vol = plan.first_volume(tmp_path, nid)
    r = client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"], "idea": "想法"})
    assert r.status_code == 200
    first = r.json()
    assert first["pending"] and first["kind"] == "question" and first["task"] == "s1" and first["scope"] == "world"
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == first
    assert client.get(f"{base}/pending", params={"scope": f"volume:{vol}"}).json() == {"pending": False}

    r = client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE)
    assert r.status_code == 200
    done = r.json()
    assert done["done"] is True and done["discarded"] is False
    assert [x["ref"] for x in done["results"]] == [f"doc:{doc_id(client, nid)}"]
    assert done["next"]["primary"]["action"] == "goto" and done["next"]["secondary"]["action"] == "dismiss"
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == {"pending": False}
    docs = {d["name"]: d["text"] for d in client.get(f"/api/novels/{nid}/docs").json()}
    assert docs["总纲"] == "总纲一稿"


def test_outline_flow_over_http_uses_volume_scope(tmp_path):
    client = make_client(tmp_path, [DONE, "这一卷讲主角入山。"])
    nid, base = novel(client)
    vol = plan.first_volume(tmp_path, nid)
    out = client.post(f"{base}/start", json={"scope": f"volume:{vol}", "queue": ["outline"]}).json()
    assert out["pending"] and out["scope"] == f"volume:{vol}" and out["task"] == "outline"
    done = client.post(f"{base}/reply", params={"scope": f"volume:{vol}"}, json=OUTLINE_ANSWER).json()
    assert done["done"] and done["results"][0]["ref"] == f"outline:{vol}"
    assert client.get(f"/api/novels/{nid}/volumes/{vol}/outline").json()["text"] == "这一卷讲主角入山。"
    assert done["next"]["primary"]["target"] == f"#/n/{nid}/card/{vol}/new"


def test_flow_start_validation(tmp_path):
    client = make_client(tmp_path)
    nid, base = novel(client)
    for body in ({}, {"scope": "world"}, {"queue": ["s1"]}, {"scope": "world", "queue": "s1"}):
        assert client.post(f"{base}/start", json=body).status_code == 422, body
    for scope, queue in (
        ("bad", ["s1"]),
        ("volume:1", ["outline"]),
        ("world", []),
        ("world", ["nope"]),
        ("world", ["outline"]),
    ):
        r = client.post(f"{base}/start", json={"scope": scope, "queue": queue})
        assert r.status_code == 400 and r.json()["error"] == "InvalidInput", (scope, queue)
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == {"pending": False}  # 被拒的没有留下断点

    assert client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]}).status_code == 200
    r = client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]})
    assert r.status_code == 400 and "正在进行" in r.json()["detail"]

    nid2, base2 = novel(client)  # 另一本小说不受影响
    assert client.post(f"{base2}/start", json={"scope": "world", "queue": ["s1"]}).status_code == 200


def test_flow_reply_invalid_is_400_and_keeps_pause(tmp_path):
    client = make_client(tmp_path)
    nid, base = novel(client)
    assert client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE).status_code == 400  # 没有进行中的流程
    first = client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]}).json()
    for bad in ({"action": "approve"}, {"action": "retry"}, {"action": "back_round"}, {"action": "answer"}):
        assert client.post(f"{base}/reply", params={"scope": "world"}, json=bad).status_code == 400, bad
    assert client.post(f"{base}/reply", params={"scope": "bad"}, json=GENRE).status_code == 400
    assert client.post(f"{base}/reply", json=GENRE).status_code == 422  # 缺 scope
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == first


def test_flow_on_missing_or_invalid_novel(tmp_path):
    client = make_client(tmp_path)
    base = f"/api/novels/{'0' * 32}/flows"
    assert client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]}).status_code == 404
    assert client.get(f"{base}/pending", params={"scope": "world"}).status_code == 404
    assert client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE).status_code == 404
    assert client.get("/api/novels/NOT-VALID/flows/pending", params={"scope": "world"}).status_code == 400


def test_flow_discard_over_http_and_restart(tmp_path):
    client = make_client(tmp_path)
    nid, base = novel(client)
    vol = plan.first_volume(tmp_path, nid)
    client.post(f"{base}/start", json={"scope": f"volume:{vol}", "queue": ["card"]})
    done = client.post(f"{base}/reply", params={"scope": f"volume:{vol}"}, json={"action": "discard"}).json()
    assert done["done"] and done["discarded"] is True and done["results"] == []
    assert client.post(f"{base}/start", json={"scope": f"volume:{vol}", "queue": ["card"]}).status_code == 200


def test_error_pause_over_http_rejects_answers(tmp_path):
    client = make_client(tmp_path)  # 没有预设回复：追问调模型失败，落入出错暂停（不是 502）
    nid, base = novel(client)
    client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]})
    err = client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE).json()
    assert err["pending"] and err["kind"] == "error"
    r = client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE)  # 出错暂停不收答案
    assert r.status_code == 400


def test_delete_novel_with_pending_flows(tmp_path):
    client = make_client(tmp_path)
    nid, base = novel(client)
    vol = plan.first_volume(tmp_path, nid)
    assert client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]}).json()["pending"]
    assert client.post(f"{base}/start", json={"scope": f"volume:{vol}", "queue": ["outline"]}).json()["pending"]
    assert client.delete(f"/api/novels/{nid}").status_code == 200
    assert client.get(f"/api/novels/{nid}").status_code == 404
    assert client.get(f"{base}/pending", params={"scope": "world"}).status_code == 404


def test_removed_flow_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid, _ = novel(client)
    for method, path in (
        ("POST", "worldbuild/start"),
        ("GET", "worldbuild/pending"),
        ("POST", "worldbuild/reply"),
        ("POST", "plan/start"),
        ("GET", "plan/pending"),
        ("POST", "plan/reply"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405), path


def test_post_novel_lists_registered_docs_and_factions_as_empty_objects(tmp_path):
    client = TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    docs = client.get(f"/api/novels/{nid}/docs").json()
    assert [(d["name"], d["category"], d["text"], d["kind"]) for d in docs] == [
        ("总纲", "故事基础", "", "doc"),
        ("主角派系", "角色设计", "", "faction"),
        ("敌对派系", "角色设计", "", "faction"),
    ]
    assert docs[1]["people"] == [] and "people" not in docs[0]
    assert len({d["id"] for d in docs}) == 3


def test_rename_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    created = client.get("/api/novels").json()[0]["created_at"]
    assert client.put(f"/api/novels/{nid}", json={"title": " 新名 "}).json() == {"ok": True}
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新名"
    shelf = client.get("/api/novels").json()
    assert [(n["novel_id"], n["title"], n["created_at"]) for n in shelf] == [(nid, "新名", created)]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_rename_blank_clears_the_title(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    assert client.put(f"/api/novels/{nid}", json={"title": blank}).status_code == 200
    got = client.get(f"/api/novels/{nid}").json()
    assert got["title"] == "" and got["created_at"]


@pytest.mark.parametrize("body", [{}, {"title": ""}, {"title": "  "}])
def test_create_novel_without_title_and_duplicate_titles(tmp_path, body):
    client = make_client(tmp_path)
    ids = [client.post("/api/novels", json=body).json()["novel_id"] for _ in range(2)]
    assert len(set(ids)) == 2
    assert [n["title"] for n in client.get("/api/novels").json()] == ["", ""]
    assert client.get(f"/api/novels/{ids[0]}/overview").json()["title"] == ""
    a, b = (client.post("/api/novels", json={"title": "同名"}).json()["novel_id"] for _ in range(2))
    assert a != b


def test_rename_and_delete_missing_or_bad_id(tmp_path):
    client = make_client(tmp_path)
    assert client.put("/api/novels/" + "0" * 32, json={"title": "名"}).status_code == 404
    assert client.delete("/api/novels/" + "0" * 32).status_code == 404
    assert client.put("/api/novels/ABC", json={"title": "名"}).status_code == 400
    assert client.delete("/api/novels/ABC").status_code == 400


def test_delete_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    a = client.post("/api/novels", json={"title": "甲"}).json()["novel_id"]
    b = client.post("/api/novels", json={"title": "乙"}).json()["novel_id"]
    client.put(f"/api/novels/{a}/docs/{doc_id(client, a)}", json={"body": "设定"})
    assert client.delete(f"/api/novels/{a}").json() == {"ok": True}

    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [b]
    assert client.get(f"/api/novels/{a}").status_code == 404
    assert client.delete(f"/api/novels/{a}").status_code == 404
    assert client.get(f"/api/novels/{b}").json()["title"] == "乙"  # 另一本不受影响


def test_delete_keeps_unrelated_files_in_data_root(tmp_path):
    svc = make_service(tmp_path, [])[0]
    client = TestClient(create_app(svc))
    a = client.post("/api/novels", json={"title": "甲"}).json()["novel_id"]
    b = client.post("/api/novels", json={"title": "乙"}).json()["novel_id"]
    (svc.root / "other.txt").write_text("别动", encoding="utf-8")
    assert client.delete(f"/api/novels/{a}").status_code == 200
    assert (svc.root / "other.txt").read_text(encoding="utf-8") == "别动"
    assert (svc.root / b / "book.db").is_file()


def model_client(tmp_path, google_key="gk"):
    from novel_platform.config import Settings
    from novel_platform.llm.client import ModelSelector

    s = Settings(
        data_dir=tmp_path,
        deepseek_api_key="dk",
        deepseek_model="deepseek-chat",
        llm_provider="deepseek",
        google_api_key=google_key,
        google_model="gem",
    )
    service, _ = make_service(tmp_path, [])
    return TestClient(create_app(service, models=ModelSelector(s, tmp_path)))


def test_get_model_lists_current_and_options(tmp_path):
    body = model_client(tmp_path).get("/api/model").json()
    assert body["current"] == {"provider": "deepseek", "model": "deepseek-chat", "source": "环境变量"}
    assert [(o["id"], o["has_key"]) for o in body["options"]] == [("deepseek", True), ("google", True)]
    assert all(set(o) == {"id", "label", "has_key", "default_model"} for o in body["options"])


def test_put_model_changes_current(tmp_path):
    c = model_client(tmp_path)
    r = c.put("/api/model", json={"provider": "google", "model": " gem-2 "})
    assert r.status_code == 200
    assert r.json()["current"] == {"provider": "google", "model": "gem-2", "source": "页面选择"}
    assert c.get("/api/model").json()["current"]["model"] == "gem-2"


def test_put_model_errors(tmp_path):
    c = model_client(tmp_path, google_key="")
    assert c.put("/api/model", json={"provider": "google", "model": "m"}).status_code == 400
    assert c.put("/api/model", json={"provider": "openai", "model": "m"}).status_code == 400
    assert c.put("/api/model", json={"provider": "deepseek", "model": "  "}).status_code == 422
    assert c.get("/api/model").json()["current"]["source"] == "环境变量"


def test_model_routes_without_selector_are_400(tmp_path):
    c = make_client(tmp_path)
    assert c.get("/api/model").status_code == 400
    assert c.put("/api/model", json={"provider": "deepseek", "model": "m"}).status_code == 400


def test_static_files_are_revalidated_every_time(tmp_path):
    c = make_client(tmp_path)
    for path in ("/", "/index.html", "/css/tokens.css"):
        r = c.get(path)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    etag = r.headers["ETag"]
    r304 = c.get("/css/tokens.css", headers={"If-None-Match": etag})
    assert r304.status_code == 304 and r304.headers["Cache-Control"] == "no-cache"
    assert c.get("/api/novels").status_code == 200


# ---- 书架、总览、继续上次 ----


def new_novel(client, title="书"):
    return client.post("/api/novels", json={"title": title}).json()["novel_id"]


def cast_client(tmp_path):
    """世界观指导文件里有两个默认派系（主角派系、敌对派系），用来测派系和人物。"""
    return TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE, plan_guide=PLAN_GUIDE)))


def first_volume(client, nid):
    return client.get(f"/api/novels/{nid}/volumes").json()[0]["id"]


def add_card(client, nid, body="# 初见\n卡的正文", position="开头", volume=None):
    volume = volume or first_volume(client, nid)
    r = client.post(f"/api/novels/{nid}/volumes/{volume}/cards", json={"position": position, "body": body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def card_url(client, nid, cid, volume=None, tail=""):
    volume = volume or first_volume(client, nid)
    return f"/api/novels/{nid}/volumes/{volume}/cards/{cid}{tail}"


def recent_changes(client, nid):
    return client.get(f"/api/novels/{nid}/overview").json()["changes"]


def faction_text(client, nid, name="主角派系"):
    return next(d["text"] for d in client.get(f"/api/novels/{nid}/docs").json() if d["name"] == name)


def test_get_novel_returns_title_and_created_at(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert set(client.get(f"/api/novels/{nid}").json()) == {"title", "created_at", "genres"}


def test_shelf_progress_and_last_position(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    (item,) = client.get("/api/novels").json()
    assert item["novel_id"] == nid and item["title"] == "书" and item["created_at"]
    assert item["progress"] == {"world_done": 0, "world_total": 1, "volumes": 1, "cards": 0, "chapters": 0}
    assert item["last_position"] is None

    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截", volume=vol)  # 未写完的不算章数
    client.post(f"/api/novels/{nid}/volumes")
    state.mark_world_done(tmp_path, nid, "s1")
    route = f"#/n/{nid}/card/{vol}/{cid}"
    assert client.put(f"/api/novels/{nid}/last-position", json={"route": route, "label": "初见"}).json() == {"ok": True}

    (item,) = client.get("/api/novels").json()
    assert item["progress"] == {"world_done": 1, "world_total": 1, "volumes": 2, "cards": 1, "chapters": 1}
    assert item["last_position"]["route"] == route and item["last_position"]["label"] == "初见"
    assert item["last_position"]["time"]


def test_opened_endpoint_sets_last_opened_and_shelf_reports_it(tmp_path, monkeypatch):
    ticks = iter(f"2026-01-01T00:00:00.{n:06d}+00:00" for n in range(1, 100))
    monkeypatch.setattr(state, "stamp", lambda: next(ticks))  # 不依赖系统时钟精度：每次取到的时间严格递增
    client = make_client(tmp_path)
    a = new_novel(client, "甲")
    b = new_novel(client, "乙")
    assert all(i["last_opened"] is None for i in client.get("/api/novels").json())
    assert client.post(f"/api/novels/{a}/opened").json() == {"ok": True}
    assert client.post(f"/api/novels/{b}/opened").json() == {"ok": True}
    items = {i["novel_id"]: i for i in client.get("/api/novels").json()}
    assert items[b]["last_opened"] > items[a]["last_opened"]
    assert client.post(f"/api/novels/{a}/opened").status_code == 200
    items = {i["novel_id"]: i for i in client.get("/api/novels").json()}
    assert items[a]["last_opened"] > items[b]["last_opened"]


def test_opened_endpoint_validation(tmp_path):
    client = make_client(tmp_path)
    assert client.post(f"/api/novels/{'0' * 32}/opened").status_code == 404
    assert client.post("/api/novels/NOT-VALID/opened").status_code == 400


def test_shelf_item_lists_chapters_per_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    (item,) = client.get("/api/novels").json()
    assert item["volume_chapters"] == [0]
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)
    client.post(f"/api/novels/{nid}/volumes")
    (item,) = client.get("/api/novels").json()
    assert item["volume_chapters"] == [1, 0]


def test_last_position_validation(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    url = f"/api/novels/{nid}/last-position"
    for bad in (
        {},
        {"route": "#/x"},
        {"label": "x"},
        {"route": "  ", "label": "x"},
        {"route": "r" * 301, "label": "x"},
    ):
        assert client.put(url, json=bad).status_code == 422, bad
    assert client.put(url, json={"route": "#/x", "label": "l" * 101}).status_code == 422
    assert client.put(f"/api/novels/{'0' * 32}/last-position", json={"route": "#/x", "label": "x"}).status_code == 404
    assert client.put("/api/novels/NOT-VALID/last-position", json={"route": "#/x", "label": "x"}).status_code == 400
    assert client.get(f"/api/novels/{nid}/overview").json()["last_position"] is None


def test_overview_has_every_field(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client, "总览书")
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert set(out) == {
        "title",
        "created_at",
        "genres",
        "next",
        "world",
        "volumes",
        "changes",
        "usage",
        "last_position",
        "lines",
    }
    assert out["title"] == "总览书"
    assert out["next"]["primary"]["action"] == "goto" and "故事核" in out["next"]["text"]
    assert out["world"]["steps"] == [{"id": "s1", "title": "故事核", "intro": "这本书讲什么", "done": False}]
    assert out["world"]["docs"] == [
        {
            "id": doc_id(client, nid),
            "kind": "doc",
            "name": "总纲",
            "category": "故事基础",
            "has_content": False,
            "summary": "",
        },
        {
            "id": doc_id(client, nid, "主角卡"),
            "kind": "doc",
            "name": "主角卡",
            "category": "故事基础",
            "has_content": False,
            "summary": "",
        },
    ]
    assert out["volumes"] == [
        {
            "id": plan.first_volume(tmp_path, nid),
            "name": "",
            "position": 1,
            "has_outline": False,
            "cards": 0,
            "cards_done": 0,
            "cards_writing": 0,
            "chapters": 0,
            "status": "empty",
        }
    ]
    assert out["changes"] == []
    assert out["usage"] == {"today": 0, "total": 0, "by_block": {}}
    assert out["last_position"] is None


def test_overview_reflects_work_and_keeps_only_ten_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    state.mark_world_done(tmp_path, nid, "s1")
    state.append_usage(tmp_path, nid, "写章", "m", 7, 3)
    for i in range(12):
        client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": f"第{i}版"})
    client.put(f"/api/novels/{nid}/volumes/{vol}/outline", json={"body": "卷纲"})
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert out["world"]["steps"][0]["done"] is True
    assert [d["has_content"] for d in out["world"]["docs"]] == [True, False]
    assert out["volumes"][0]["has_outline"] is True
    assert out["usage"]["total"] == 10 and out["usage"]["by_block"] == {"写章": 10}
    assert out["next"]["text"] == "新增一张故事卡"
    assert len(out["changes"]) == 10
    assert out["changes"][0]["ref"] == f"outline:{vol}" and out["changes"][0]["who"] == "user"  # 新到旧
    assert out["changes"][0]["change_id"]


def test_overview_missing_and_invalid_novel(tmp_path):
    client = make_client(tmp_path)
    assert client.get(f"/api/novels/{'0' * 32}/overview").status_code == 404
    assert client.get("/api/novels/NOT-VALID/overview").status_code == 400


# ---- 设定、作者标记 ----


def test_docs_roundtrip_has_content_authors_and_change_record(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    docs = client.get(f"/api/novels/{nid}/docs").json()
    assert docs == [
        {
            "id": docs[0]["id"],
            "kind": "doc",
            "name": "总纲",
            "category": "故事基础",
            "text": "",
            "has_content": False,
            "authors": [],
        },
        {
            "id": docs[1]["id"],
            "kind": "doc",
            "name": "主角卡",
            "category": "故事基础",
            "text": "",
            "has_content": False,
            "authors": [],
        },
    ]  # 指导文件里的顺序，没写过的是空串
    assert re.fullmatch(ids.ID_PATTERN, docs[0]["id"])
    r = client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "# 总纲\n\n设定文本"})
    assert r.status_code == 200 and r.json()["ok"] is True and re.fullmatch(r"[0-9a-f]{12}", r.json()["change_id"])
    first = client.get(f"/api/novels/{nid}/docs").json()[0]
    assert first["has_content"] is True
    assert first["authors"] == [{"text": "# 总纲", "author": "user"}, {"text": "设定文本", "author": "user"}]
    assert [c["who"] for c in changes.read_changes(tmp_path, nid)] == ["user"]  # 手改走 apply_write，留改动记录
    assert (
        client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid, '主角卡')}", json={"body": "# 主角卡\n"}).status_code
        == 200
    )
    assert client.get(f"/api/novels/{nid}/docs").json()[1]["has_content"] is False  # 只有标题行不算有内容
    assert client.get(f"/api/novels/{nid}").json()["title"] == "书"


def test_docs_authors_mix_ai_and_user_paragraphs(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    changes.apply_write(tmp_path, nid, f"doc:{doc_id(client, nid)}", "甲\n\n乙", "ai", {"总纲": "故事基础"})
    client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "甲\n\n丙"})
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["authors"] == [
        {"text": "甲", "author": "ai"},
        {"text": "丙", "author": "user"},
    ]


def test_undo_of_doc_edit_and_invalid_novel_docs(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "旧"})
    change_id = client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "新"}).json()["change_id"]
    assert client.post(f"/api/novels/{nid}/undo/{change_id}").json() == {"ref": f"doc:{doc_id(client, nid)}"}
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["text"] == "旧"
    assert client.get("/api/novels/NOT-VALID/docs").status_code == 400


# ---- 派系与人物 ----


def test_create_faction_lists_it_and_can_be_undone(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    r = client.post(f"/api/novels/{nid}/factions", json={"name": "商会", "intro": "靠钱说话"})
    assert r.status_code == 200
    docs = {d["name"]: d for d in client.get(f"/api/novels/{nid}/docs").json()}
    ref = f"faction:{docs['商会']['id']}"
    assert (
        set(r.json()) == {"ref", "change_id", "id"} and r.json()["ref"] == ref and r.json()["id"] == docs["商会"]["id"]
    )
    assert docs["商会"]["category"] == "角色设计" and docs["商会"]["text"] == "靠钱说话\n"
    assert docs["商会"]["kind"] == "faction" and docs["商会"]["people"] == []
    assert recent_changes(client, nid)[0]["ref"] == ref

    client.post(f"/api/novels/{nid}/factions", json={"name": "空派系"})
    assert faction_text(client, nid, "空派系") == ""

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": ref}
    assert "商会" not in [d["name"] for d in client.get(f"/api/novels/{nid}/docs").json()]


def test_create_faction_errors(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    url = f"/api/novels/{nid}/factions"
    for bad in ({}, {"name": ""}, {"name": "  "}, {"intro": "x"}):
        assert client.post(url, json=bad).status_code == 422, bad
    for name in ("主角派系", "总纲", "a/b", ".."):  # 与已有设定重名、不能作文件名
        assert client.post(url, json={"name": name}).status_code == 400, name
    assert client.post(f"/api/novels/{'0' * 32}/factions", json={"name": "新"}).status_code == 404
    assert changes.read_changes(tmp_path, nid) == []  # 被拒的都没有记录


def test_create_and_edit_person(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    base = f"/api/novels/{nid}/docs/{fid}/people"
    r = client.post(base, json={"name": "蕾亚", "body": "标签：主角、主角团\n\n银发的剑士"})
    pid = r.json()["id"]
    assert r.status_code == 200 and r.json()["ref"] == f"person:{pid}" and r.json()["change_id"]
    assert faction_text(client, nid) == "## 蕾亚\n标签：主角、主角团\n\n银发的剑士\n"
    entry = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["name"] == "主角派系")
    assert entry["people"] == [
        {
            "id": pid,
            "name": "蕾亚",
            "tags": ["主角", "主角团"],
            "body": "银发的剑士",
            "line_ids": [],
            "resource_count": 0,
            "stance": "",
        }
    ]

    r = client.put(f"{base}/{pid}", json={"body": "标签：配角\n\n后来改投商会"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert faction_text(client, nid) == "## 蕾亚\n标签：配角\n\n后来改投商会\n"
    assert [c["ref"] for c in recent_changes(client, nid)] == [f"person:{pid}"] * 2

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": f"person:{pid}"}
    assert "标签：主角、主角团" in faction_text(client, nid)


def test_put_whole_faction_text_keeps_person_ids(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    r = client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "介绍\n\n## 蕾亚\n标签：主角\n\n剑士\n"})
    assert r.status_code == 200
    first = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["id"] == fid)
    client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "新介绍\n\n## 蕾亚\n标签：主角\n\n老剑士\n\n## 新人\n"})
    second = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["id"] == fid)
    assert second["people"][0]["id"] == first["people"][0]["id"] and second["people"][0]["body"] == "老剑士"
    assert [p["name"] for p in second["people"]] == ["蕾亚", "新人"]
    assert second["authors"][0] == {"text": "新介绍", "author": "user"}


def test_put_faction_intro_only_changes_the_intro_and_is_undoable(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "旧介绍\n\n## 蕾亚\n标签：主角\n\n剑士\n"})
    before = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["id"] == fid)
    r = client.put(f"/api/novels/{nid}/docs/{fid}/intro", json={"body": "新介绍"})
    assert r.status_code == 200 and r.json()["ok"] is True
    after = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["id"] == fid)
    assert after["people"] == before["people"] and after["text"].startswith("新介绍\n\n## 蕾亚")
    assert client.put(f"/api/novels/{nid}/docs/{fid}/intro", json={"body": ""}).status_code == 200  # 介绍可以清空
    cleared = next(d for d in client.get(f"/api/novels/{nid}/docs").json() if d["id"] == fid)
    assert cleared["people"] == before["people"] and cleared["text"].startswith("## 蕾亚")
    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").status_code == 400  # 之后又改过，不能直接撤销


def test_put_faction_intro_rejects_h2_and_bad_targets_in_plain_words(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "介绍\n\n## 蕾亚\n\n剑士\n"})
    r = client.put(f"/api/novels/{nid}/docs/{fid}/intro", json={"body": "含\n## 小节"})
    assert r.status_code == 400 and "派系介绍" in r.json()["detail"]
    assert (
        client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}/intro", json={"body": "x"}).status_code == 404
    )  # 是设定
    assert client.put(f"/api/novels/{nid}/docs/{fake_id('zzzz')}/intro", json={"body": "x"}).status_code == 404
    assert client.put(f"/api/novels/{nid}/docs/没有的/intro", json={"body": "x"}).status_code == 400
    assert faction_text(client, nid) == "介绍\n\n## 蕾亚\n\n剑士\n"


def test_whole_faction_text_cannot_be_blank_but_a_doc_can(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "介绍\n\n## 蕾亚\n\n剑士\n"})
    for blank in ("", "  \n"):
        r = client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": blank})
        assert r.status_code == 400 and "不能为空" in r.json()["detail"]
    assert faction_text(client, nid) == "介绍\n\n## 蕾亚\n\n剑士\n"
    assert client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": ""}).status_code == 200


def test_error_details_shown_to_the_author_have_no_ids_or_model_hints(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    vol = first_volume(client, nid)
    z, bad = fake_id("zzzz"), "没有的"
    base = f"/api/novels/{nid}"
    card = f"{base}/volumes/{vol}/cards"
    pid = client.post(f"{base}/docs/{fid}/people", json={"name": "蕾亚", "body": "描述"}).json()["id"]
    responses = [
        client.put(f"{base}/docs/{z}", json={"body": "x"}),
        client.put(f"{base}/docs/{bad}", json={"body": "x"}),
        client.put(f"{base}/docs/{pid}", json={"body": "x"}),
        client.put(f"{base}/docs/{z}/intro", json={"body": "x"}),
        client.post(f"{base}/docs/{z}/people", json={"name": "新人", "body": "x"}),
        client.post(f"{base}/docs/{bad}/people", json={"name": "新人", "body": "x"}),
        client.put(f"{base}/docs/{fid}/people/{z}", json={"body": "x"}),
        client.put(f"{base}/docs/{z}/people/{pid}", json={"body": "x"}),
        client.put(f"{base}/volumes/{z}", json={"name": "x"}),
        client.put(f"{base}/volumes/{bad}", json={"name": "x"}),
        client.get(f"{card}/{z}"),
        client.get(f"{base}/volumes/{z}/cards"),
        client.put(f"{card}/{z}/chapters/{z}", json={"title": "t", "body": "b"}),
        client.post(f"{base}/undo/{z[:-1]}"),
        client.post(f"{base}/undo/{'0' * 12}"),
        client.get(f"/api/novels/{'0' * 32}"),
        client.get("/api/novels/NOT-VALID-ID"),
    ]
    for r in responses:
        assert r.status_code in (400, 404), r.request.url
        detail = r.json()["detail"]
        assert not re.search(r"[0-9a-z]{12}", detail), detail
        assert "ref" not in detail.lower() and "重试" not in detail, detail


def test_person_errors(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid, other = doc_id(client, nid, "主角派系"), doc_id(client, nid, "敌对派系")
    base = f"/api/novels/{nid}/docs/{fid}/people"
    pid = client.post(base, json={"name": "蕾亚", "body": "描述"}).json()["id"]
    assert client.post(base, json={"name": "蕾亚", "body": "又一次"}).status_code == 400  # 同派系重名
    assert client.post(base, json={"name": "新人", "body": ""}).status_code == 400  # 模板要求有描述
    assert client.post(base, json={"name": "新人", "body": "含\n## 小节\n"}).status_code == 400
    assert client.post(base, json={"name": "新人"}).status_code == 422
    assert client.post(base, json={"name": "", "body": "x"}).status_code == 422
    new = {"name": "新人", "body": "x"}
    assert (
        client.post(f"/api/novels/{nid}/docs/{doc_id(client, nid)}/people", json=new).status_code == 404
    )  # 是设定不是派系
    assert client.post(f"/api/novels/{nid}/docs/{fake_id('zzzz')}/people", json=new).status_code == 404
    assert client.post(f"/api/novels/{nid}/docs/没有的/people", json=new).status_code == 400  # 形状不对
    assert client.put(f"{base}/{fake_id('zzzz')}", json={"body": "x"}).status_code == 404  # PUT 不新建
    assert client.put(f"{base}/蕾亚", json={"body": "x"}).status_code == 400  # 名字不是 id
    assert client.put(f"{base}/{pid}", json={}).status_code == 422
    assert client.put(f"{base}/{pid}", json={"body": "含\n## 小节"}).status_code == 400
    assert client.put(f"/api/novels/{nid}/docs/{fake_id('zzzz')}/people/{pid}", json={"body": "x"}).status_code == 404
    assert client.put(f"/api/novels/{nid}/docs/没有的/people/{pid}", json={"body": "x"}).status_code == 400
    assert (
        client.put(f"/api/novels/{nid}/docs/{other}/people/{pid}", json={"body": "x"}).status_code == 404
    )  # 不在这个派系
    assert faction_text(client, nid) == "## 蕾亚\n\n描述\n"  # 被拒的没有改动


def test_docs_path_accepts_doc_or_faction_id_but_not_a_person_id(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    pid = client.post(f"/api/novels/{nid}/docs/{fid}/people", json={"name": "蕾亚", "body": "描述"}).json()["id"]
    assert client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "设定"}).status_code == 200
    assert client.put(f"/api/novels/{nid}/docs/{fid}", json={"body": "介绍"}).status_code == 200
    assert client.put(f"/api/novels/{nid}/docs/{pid}", json={"body": "x"}).status_code == 404


# ---- 卷与卷纲 ----


def test_volumes_create_list_and_rename(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    first = first_volume(client, nid)
    second = client.post(base).json()["id"]
    assert re.fullmatch(ids.ID_PATTERN, second) and second != first
    assert client.put(f"{base}/{second}", json={"name": " 风起 "}).json() == {"ok": True}
    vols = client.get(base).json()
    assert [(v["id"], v["name"], v["position"]) for v in vols] == [(first, "", 1), (second, "风起", 2)]
    fields = {"id", "name", "position", "has_outline", "cards", "cards_done", "cards_writing", "chapters", "status"}
    assert all(set(v) == fields for v in vols)
    assert client.put(f"{base}/{second}", json={"name": ""}).json() == {"ok": True}  # 空串清除卷名
    assert client.get(base).json()[1]["name"] == ""


def test_volume_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    vol = first_volume(client, nid)
    assert client.put(f"{base}/{fake_id('zzzz')}", json={"name": "x"}).status_code == 404  # 没建过的卷
    assert client.put(f"{base}/1", json={"name": "x"}).status_code == 400
    assert client.put(f"{base}/01", json={"name": "x"}).status_code == 400  # 旧的两位卷号
    assert client.put(f"{base}/{vol}", json={"name": "x" * 31}).status_code == 400
    assert client.put(f"{base}/{vol}", json={"name": "两\n行"}).status_code == 400
    assert client.put(f"{base}/{vol}", json={}).status_code == 422
    assert client.get(base).json()[0]["name"] == ""
    assert client.get(f"/api/novels/{'0' * 32}/volumes").status_code == 404
    assert client.post(f"/api/novels/{'0' * 32}/volumes").status_code == 404


def test_outline_first_creation_edit_and_undo(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    url = f"/api/novels/{nid}/volumes/{vol}/outline"
    assert client.get(url).json() == {
        "text": "",
        "preview": "",
        "authors": [],
        "idea": "",
        "tone": "",
        "line_ids": [],
    }

    created = client.put(url, json={"body": "# 卷纲\n\n第一卷讲入山。\n\n第二段"}).json()
    assert created["ok"] is True and created["change_id"]
    got = client.get(url).json()
    assert got["text"].startswith("# 卷纲") and got["preview"] == "第一卷讲入山。"
    assert [a["author"] for a in got["authors"]] == ["user"] * 3
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["has_outline"] is True

    edited = client.put(url, json={"body": "改后的卷纲"}).json()
    assert client.get(url).json()["text"] == "改后的卷纲"
    assert client.post(f"/api/novels/{nid}/undo/{edited['change_id']}").json() == {"ref": f"outline:{vol}"}
    assert client.get(url).json()["text"].startswith("# 卷纲")
    assert [c["summary"] for c in recent_changes(client, nid)][-1:] == [f"新建了 outline:{vol}"]  # 第一次是新建


def test_first_outline_creation_can_be_undone_to_nothing(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    url = f"/api/novels/{nid}/volumes/{vol}/outline"
    change_id = client.put(url, json={"body": "卷纲"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/undo/{change_id}")
    assert client.get(url).json()["text"] == ""
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["has_outline"] is False


def test_outline_on_second_volume_and_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    second = client.post(f"/api/novels/{nid}/volumes").json()["id"]
    assert client.put(f"/api/novels/{nid}/volumes/{second}/outline", json={"body": "二卷"}).status_code == 200
    first = f"/api/novels/{nid}/volumes/{vol}/outline"
    assert client.get(first).json()["text"] == ""  # 卷之间互不影响
    client.put(first, json={"body": "一卷"})
    for blank in ("", "  \n"):
        assert client.put(first, json={"body": blank}).status_code == 400
    assert client.put(first, json={}).status_code == 422
    assert client.get(first).json()["text"] == "一卷"
    assert client.get(f"/api/novels/{nid}/volumes/{fake_id('zzzz')}/outline").status_code == 404
    assert client.put(f"/api/novels/{nid}/volumes/{fake_id('zzzz')}/outline", json={"body": "x"}).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/1/outline").status_code == 400
    assert not (tmp_path / nid / "规划" / "卷09").exists()


# ---- 故事卡 ----


def test_post_card_lists_it_with_counts_and_records_change(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    base = f"/api/novels/{nid}/volumes/{vol}/cards"
    r = client.post(base, json={"position": "开头", "body": "# 初遇\n林风遇见陈玄"})
    assert r.status_code == 200
    cid = r.json()["id"]
    assert re.fullmatch(ids.ID_PATTERN, cid) and re.fullmatch(r"[0-9a-f]{12}", r.json()["change_id"])
    (card,) = client.get(base).json()
    assert {k: card[k] for k in ("id", "position", "title", "body", "status", "source")} == {
        "id": cid,
        "position": "开头",
        "title": "初遇",
        "body": "# 初遇\n林风遇见陈玄",
        "status": "施工中",
        "source": "self",
    }
    assert card["created"] and card["preview"]
    assert (card["chapters"], card["partial_chapters"], card["has_new"]) == (0, 0, False)
    assert recent_changes(client, nid)[0]["ref"] == f"card:{cid}"

    other = client.post(base, json={"body": "\n\n## 无位置\n内容"}).json()["id"]  # position 不填
    by_id = {c["id"]: c for c in client.get(base).json()}
    assert by_id[other]["position"] == "" and by_id[other]["title"] == "无位置"


def test_get_card_gives_story_why_and_body_without_why(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    base = f"/api/novels/{nid}/volumes/{vol}/cards"
    new = "# 卡\n## 核心\n核心句。\n## 故事介绍\n故事。\n## 为什么这样写\n因为。"
    old = "# 旧卡\n只有一段文字"
    a = client.post(base, json={"body": new}).json()["id"]
    b = client.post(base, json={"body": old}).json()["id"]
    got = client.get(f"{base}/{a}").json()
    assert (got["preview"], got["story"], got["why"]) == ("核心句。", "故事。", "因为。")
    assert got["body"] == new and got["body_shown"] == "# 卡\n## 核心\n核心句。\n## 故事介绍\n故事。"
    got = client.get(f"{base}/{b}").json()
    assert (got["story"], got["why"], got["body_shown"]) == ("", "", old)
    assert {c["id"]: c["why"] for c in client.get(base).json()} == {a: "因为。", b: ""}


def test_post_card_can_be_undone_which_deletes_it(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    r = client.post(f"/api/novels/{nid}/volumes/{vol}/cards", json={"body": "# 卡\n正文"}).json()
    assert client.post(f"/api/novels/{nid}/undo/{r['change_id']}").json() == {"ref": f"card:{r['id']}"}
    assert client.get(card_url(client, nid, r["id"])).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json() == []


def test_post_card_validation(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    base = f"/api/novels/{nid}/volumes/{vol}/cards"
    assert client.post(base, json={"position": "中间", "body": "正文"}).status_code == 400
    for blank in ("", "   ", "\n\t"):
        assert client.post(base, json={"body": blank}).status_code == 422, blank
    assert client.post(base, json={"position": "开头"}).status_code == 422
    assert client.post(f"/api/novels/{nid}/volumes/{fake_id('zzzz')}/cards", json={"body": "x"}).status_code == 404
    assert client.post(f"/api/novels/{nid}/volumes/7/cards", json={"body": "x"}).status_code == 400
    assert client.get(base).json() == []  # 被拒的都没有落盘
    assert recent_changes(client, nid) == []


def test_cards_are_ordered_by_position_and_scoped_to_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    for pos in ("", "卷末尾", "卷中部", "开头"):
        add_card(client, nid, body=f"卡-{pos or '未指定'}", position=pos)
    second = client.post(f"/api/novels/{nid}/volumes").json()["id"]
    add_card(client, nid, body="二卷的卡", volume=second)
    positions = [c["position"] for c in client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()]
    assert positions == ["开头", "卷中部", "卷末尾", ""]
    assert [c["title"] for c in client.get(f"/api/novels/{nid}/volumes/{second}/cards").json()] == ["二卷的卡"]
    assert [v["cards"] for v in client.get(f"/api/novels/{nid}/volumes").json()] == [4, 1]


def test_card_detail_has_authors_target_words_and_endpoint(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    body = "# 夜宴\n\n村长设宴。\n\n## 章节安排\n1. 入席：主角发现不对\n2. 逃跑"
    cid = add_card(client, nid, body=body)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截", volume=vol)
    card = client.get(card_url(client, nid, cid)).json()
    assert card["target_words"] == next(t for t in PLAN_GUIDE["targets"] if t["id"] == "chapter")["target_words"]
    assert "chapter_plan" not in card and card["endpoint"] == ""  # 章计划不再从卡纲文字里解析
    assert (card["chapters"], card["partial_chapters"], card["planned_chapters"]) == (1, 1, 0)
    assert card["authors"][0] == {"text": "# 夜宴", "author": "user"} and len(card["authors"]) == 3
    assert card["body"] == body and card["status"] == "施工中" and card["has_new"] is True


def test_card_without_plan_guide_has_no_target_words(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, [], plan_guide=None)[0]))
    nid = new_novel(client)
    cid = add_card(client, nid)
    assert client.get(card_url(client, nid, cid)).json()["target_words"] is None


def test_get_single_card_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert client.get(card_url(client, nid, fake_id("zzz"))).status_code == 404
    assert client.get(card_url(client, nid, "AB")).status_code == 400
    assert client.get(card_url(client, nid, fake_id("zzz"), volume=fake_id("zzzz"))).status_code == 404
    assert client.get(card_url(client, nid, fake_id("zzz"), volume="3")).status_code == 400


def test_put_card_updates_text_and_position_and_undo_keeps_position(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="旧", position="开头")
    r = client.put(card_url(client, nid, cid), json={"position": "卷末尾", "body": "# 新标题\n新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["change_id"]
    card = client.get(card_url(client, nid, cid)).json()
    assert (card["position"], card["title"], card["body"]) == ("卷末尾", "新标题", "# 新标题\n新正文")
    assert card["status"] == "施工中"
    assert recent_changes(client, nid)[0]["ref"] == f"card:{cid}"

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": f"card:{cid}"}
    card = client.get(card_url(client, nid, cid)).json()
    assert card["body"] == "旧" and card["position"] == "卷末尾"  # 位置变更不记撤销


def test_put_card_keeps_status_source_and_chapters(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)
    client.put(card_url(client, nid, cid, tail="/status"), json={"status": "已完成"})
    client.put(card_url(client, nid, cid), json={"position": "卷末尾", "body": "# 改了\n新正文"})
    card = client.get(card_url(client, nid, cid)).json()
    assert card["status"] == "已完成" and card["source"] == "self" and card["created"] and card["chapters"] == 1


def test_put_card_errors_leave_card_untouched(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="原文", position="开头")
    assert client.put(card_url(client, nid, fake_id("zzz")), json={"body": "x"}).status_code == 404
    assert client.put(card_url(client, nid, cid), json={"position": "中间", "body": "x"}).status_code == 400
    assert client.put(card_url(client, nid, "AB"), json={"body": "x"}).status_code == 400
    for blank in ("", "  "):
        assert client.put(card_url(client, nid, cid), json={"body": blank}).status_code == 422
    assert client.put(card_url(client, nid, cid), json={"position": "开头"}).status_code == 422
    card = client.get(card_url(client, nid, cid)).json()
    assert (card["body"], card["position"]) == ("原文", "开头")
    assert len(recent_changes(client, nid)) == 1  # 只有创建那一条


def test_delete_card_removes_chapters_and_seen(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)["id"]
    client.post(card_url(client, nid, cid, tail="/seen"))
    assert state.get_seen(tmp_path, nid, cid) == {chapter_id}
    assert client.delete(card_url(client, nid, cid)).json() == {"ok": True}
    assert client.get(card_url(client, nid, cid, tail="/chapters")).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json() == []
    assert state.get_seen(tmp_path, nid, cid) == set()
    with pytest.raises(NotFound):
        plan.find_chapter(tmp_path, nid, chapter_id)
    assert client.delete(card_url(client, nid, cid)).status_code == 404
    assert client.delete(card_url(client, nid, "AB")).status_code == 400
    assert client.delete(card_url(client, nid, cid, volume=fake_id("zzzz"))).status_code == 404


def test_card_status_roundtrip_and_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/status")
    assert client.put(url, json={"status": "已完成"}).json() == {"ok": True}
    assert client.get(card_url(client, nid, cid)).json()["status"] == "已完成"
    assert [c["status"] for c in client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()] == ["已完成"]
    assert client.put(url, json={"status": "施工中"}).json() == {"ok": True}
    for bad in ({"status": "进行中"}, {"status": ""}, {}):
        assert client.put(url, json=bad).status_code == 422, bad
    assert (
        client.put(card_url(client, nid, fake_id("zzz"), tail="/status"), json={"status": "已完成"}).status_code == 404
    )
    assert client.put(card_url(client, nid, "AB", tail="/status"), json={"status": "已完成"}).status_code == 400
    assert client.get(card_url(client, nid, cid)).json()["status"] == "施工中"


def test_seen_controls_has_new(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    list_url = f"/api/novels/{nid}/volumes/{vol}/cards"
    a = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    b = plan.add_card_chapter(tmp_path, nid, cid, "二", "正文", volume=vol)["id"]
    plan.write_chapter_partial(tmp_path, nid, cid, "三", "半截", volume=vol)  # 未写完的不算新章
    assert client.get(list_url).json()[0]["has_new"] is True
    assert client.post(card_url(client, nid, cid, tail="/seen")).json() == {
        "ok": True
    }  # 没有请求体：现有写完的章都算看过
    assert state.get_seen(tmp_path, nid, cid) == {a, b}
    assert client.get(list_url).json()[0]["has_new"] is False
    assert client.get(card_url(client, nid, cid)).json()["has_new"] is False
    plan.add_card_chapter(tmp_path, nid, cid, "四", "正文", volume=vol)
    assert client.get(list_url).json()[0]["has_new"] is True


def test_seen_with_focus_clears_ai_touched_of_the_card_and_its_chapters(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, _) = planned_card(client, nid)
    with novels.session(tmp_path, nid) as s:
        s.get(Card, cid).ai_touched = True
        s.get(Chapter, first).ai_touched = True
    url = card_url(client, nid, cid, tail="/seen")
    client.post(url)  # 只是进了卡页：标记还在
    assert client.get(card_url(client, nid, cid)).json()["ai_touched"] is True
    assert client.post(url, params={"focus": "true"}).json() == {"ok": True}
    assert client.get(card_url(client, nid, cid)).json()["ai_touched"] is False
    assert not any(c["ai_touched"] for c in client.get(card_url(client, nid, cid, tail="/chapters")).json())


def test_seen_marks_only_finished_chapters_and_a_card_with_no_chapters_is_fine(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/seen")
    assert client.post(url).json() == {"ok": True}
    assert state.get_seen(tmp_path, nid, cid) == set()
    done = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)
    client.post(url)
    assert state.get_seen(tmp_path, nid, cid) == {done}


def test_seen_also_marks_the_card_as_entered_and_the_list_carries_it(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    list_url = f"/api/novels/{nid}/volumes/{vol}/cards"
    before = client.get(list_url).json()[0]
    assert (before["entered"], before["pending"], before["progress"]) == (False, "", "not_started")
    assert client.post(card_url(client, nid, cid, tail="/seen")).json() == {"ok": True}  # 没有单独的 enter 接口
    after = client.get(list_url).json()[0]
    assert after["entered"] is True
    assert client.get(card_url(client, nid, cid)).json()["entered"] is True


def test_seen_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert client.post(card_url(client, nid, fake_id("zzz"), tail="/seen")).status_code == 404
    assert client.post(card_url(client, nid, "AB", tail="/seen")).status_code == 400
    assert state.get_seen(tmp_path, nid, fake_id("zzz")) == set()


# ---- 章 ----


def test_chapters_list_includes_partial_and_authors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    assert client.get(url).json() == []
    first_id = plan.add_card_chapter(tmp_path, nid, cid, "第一章", "第一段\n\n第二段", volume=vol)["id"]
    second_id = plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截", volume=vol)
    first, second = client.get(url).json()
    assert set(first) == {
        "id",
        "position",
        "title",
        "body",
        "partial",
        "authors",
        "seeds",
        "status",
        *CHAPTER_PLAN_FIELDS,
    }
    assert (first["id"], first["position"], first["title"], first["body"], first["partial"]) == (
        first_id,
        1,
        "第一章",
        "第一段\n\n第二段",
        False,
    )
    assert [a["author"] for a in first["authors"]] == ["user"] * 2  # 两段正文（标题行不算）；没有标记的当作者自己写的
    assert (second["id"], second["position"], second["partial"]) == (second_id, 2, True)


def test_chapter_authors_follow_ai_writes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "第一章", "原文", volume=vol)["id"]
    ref = f"chapter:{chapter_id}"
    changes.apply_write(tmp_path, nid, ref, plan.chapter_text("第一章", "AI 的正文"), "ai", {})
    client.put(
        card_url(client, nid, cid, tail=f"/chapters/{chapter_id}"),
        json={"title": "第一章", "body": "AI 的正文\n\n我加的"},
    )
    (chapter,) = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert [(a["text"], a["author"]) for a in chapter["authors"]] == [
        ("AI 的正文", "ai"),
        ("我加的", "user"),
    ]


def test_chapters_missing_or_invalid_card(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert (
        client.get(card_url(client, nid, fake_id("zzz"), tail="/chapters")).status_code == 404
    )  # 不能和"还没有章"混成 200
    assert client.get(card_url(client, nid, "AB", tail="/chapters")).status_code == 400
    assert (
        client.get(card_url(client, nid, fake_id("zzz"), volume=fake_id("zzzz"), tail="/chapters")).status_code == 404
    )


def test_put_chapter_edits_records_and_undoes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "旧题", "旧正文", volume=vol)["id"]
    url = card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")
    r = client.put(url, json={"title": "新题", "body": "新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True
    (chapter,) = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"], chapter["partial"]) == ("新题", "新正文", False)
    assert recent_changes(client, nid)[0]["ref"] == f"chapter:{chapter_id}"
    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": f"chapter:{chapter_id}"}
    (chapter,) = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"]) == ("旧题", "旧正文")


def test_put_chapter_rejects_partial_missing_and_bad_input(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    first = plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)["id"]
    partial = plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截", volume=vol)
    ok = {"title": "改", "body": "改后"}
    r = client.put(card_url(client, nid, cid, tail=f"/chapters/{partial}"), json=ok)
    assert r.status_code == 400 and "没写完" in r.json()["detail"]
    assert client.get(card_url(client, nid, cid, tail="/chapters")).json()[1]["partial"] is True  # 仍是未写完
    assert client.put(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzzz')}"), json=ok).status_code == 404
    assert (
        client.put(card_url(client, nid, cid, tail="/chapters/1"), json=ok).status_code == 404
    )  # 旧的章号不再是章的名字
    assert client.put(card_url(client, nid, fake_id("zzz"), tail=f"/chapters/{first}"), json=ok).status_code == 404
    assert client.put(card_url(client, nid, "AB", tail=f"/chapters/{first}"), json=ok).status_code == 400
    other = add_card(client, nid)
    assert client.put(card_url(client, nid, other, tail=f"/chapters/{first}"), json=ok).status_code == 404  # 别的卡的章
    for bad in ({"title": "t"}, {"body": "b"}, {"title": "t", "body": "  "}):
        assert client.put(card_url(client, nid, cid, tail=f"/chapters/{first}"), json=bad).status_code == 422, bad
    assert client.get(card_url(client, nid, cid, tail="/chapters")).json()[0]["body"] == "正文"
    assert len(recent_changes(client, nid)) == 2  # 只有创建两张卡的两条


# ---- 删章 ----


def test_delete_chapter_removes_everything_about_it_and_later_chapters_move_up(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    ids = [plan.add_card_chapter(tmp_path, nid, cid, t, f"{t}的正文", volume=vol)["id"] for t in ("一", "二", "三")]
    for chapter_id in ids:  # 三章都改过：有作者标记、有撤销条目
        client.put(
            card_url(client, nid, cid, tail=f"/chapters/{chapter_id}"), json={"title": "改", "body": "改后的正文"}
        )
    client.post(card_url(client, nid, cid, tail="/seen"))
    changes_before = len(recent_changes(client, nid))

    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{ids[1]}")).json() == {"ok": True}

    assert not (tmp_path / nid / "chapters" / f"{ids[1]}.md").exists()
    listed = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert [(c["id"], c["position"]) for c in listed] == [(ids[0], 1), (ids[2], 2)]  # 后面的章前移一位，id 不变
    marks = all_marks(tmp_path, nid)
    assert f"chapter:{ids[1]}" not in marks and {f"chapter:{ids[0]}", f"chapter:{ids[2]}"} <= set(marks)
    assert f"chapter:{ids[1]}" not in {e.ref for e in undo._store[nid].values()}
    assert state.get_seen(tmp_path, nid, cid) == {ids[0], ids[2]}
    assert len(recent_changes(client, nid)) == changes_before  # 删除不记改动、不能撤销
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{ids[1]}")).status_code == 404  # 删过了


def test_delete_chapter_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    other = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzzz')}")).status_code == 404
    assert client.delete(card_url(client, nid, cid, tail="/chapters/1")).status_code == 400  # 形状不对
    assert client.delete(card_url(client, nid, other, tail=f"/chapters/{chapter_id}")).status_code == 404  # 别的卡的章
    assert client.delete(card_url(client, nid, fake_id("zzz"), tail=f"/chapters/{chapter_id}")).status_code == 404
    assert client.delete(card_url(client, nid, "AB", tail=f"/chapters/{chapter_id}")).status_code == 400
    assert (
        client.delete(card_url(client, nid, cid, volume=fake_id("zzzz"), tail=f"/chapters/{chapter_id}")).status_code
        == 404
    )
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, cid, volume=vol)] == [chapter_id]


def test_delete_chapter_is_refused_while_the_card_is_being_written(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    svc = client.app.state.service
    handle = svc.writers.start((nid, vol, cid))
    r = client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}"))
    assert r.status_code == 400 and "正在写" in r.json()["detail"]
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, cid, volume=vol)] == [chapter_id]
    svc.writers.release(handle)
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")).json() == {"ok": True}


# ---- 撤销 ----


def test_undo_bad_shape_unknown_repeat_and_stale(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    for bad in ("xyz", "A" * 12, "a" * 11, "a" * 13, "g" * 12):
        assert client.post(f"/api/novels/{nid}/undo/{bad}").status_code == 400, bad
    assert client.post(f"/api/novels/{nid}/undo/{'a' * 12}").status_code == 404  # 形状对但没有这条
    first = client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "一"}).json()["change_id"]
    second = client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "二"}).json()["change_id"]
    assert client.post(f"/api/novels/{nid}/undo/{first}").status_code == 400  # 之后又被改过，不覆盖
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["text"] == "二"
    assert client.post(f"/api/novels/{nid}/undo/{second}").status_code == 200
    assert client.post(f"/api/novels/{nid}/undo/{second}").status_code == 404  # 撤销过的不能再撤
    assert client.post(f"/api/novels/{nid}/undo/{first}").status_code == 200  # 现在轮到它了
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["text"] == ""
    assert client.post(f"/api/novels/{'0' * 32}/undo/{first}").status_code == 404


def test_undo_is_logged_in_recent_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    change_id = client.put(f"/api/novels/{nid}/docs/{doc_id(client, nid)}", json={"body": "一"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/undo/{change_id}")
    assert recent_changes(client, nid)[0]["summary"] == f"撤销了对 doc:{doc_id(client, nid)} 的改动"


# ---- 模板、旧路由 ----


def test_templates_route(tmp_path):
    body = make_client(tmp_path).get("/api/templates").json()
    assert {t["id"] for t in body["templates"]} >= {"world", "category", "faction", "doc", "person", "volume", "card"}
    assert body["category_children"]["角色设计"] == "faction"
    assert {t["accent"] for t in body["templates"]} == {"graphite"}


def test_old_plan_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    for method, path in (
        ("GET", "plan"),
        ("PUT", "plan/outline"),
        ("GET", "plan/cards"),
        ("POST", "plan/cards"),
        ("GET", "plan/cards/abc"),
        ("PUT", "plan/cards/abc"),
        ("DELETE", "plan/cards/abc"),
        ("PUT", "plan/cards/abc/status"),
        ("GET", "plan/cards/abc/chapters"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405), path
    assert client.get("/api/plan/cards").status_code == 404


# ---- 章计划：终点、待写章、章计划、转折点、写章组件 ----


def planned_card(client, nid, tasks=("入席", "逃跑")):
    """一张带待写章的卡：返回 (卡 id, [章 id])。"""
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    return cid, [client.post(url, json={"task": task}).json()["id"] for task in tasks]


def test_card_detail_shows_endpoint_and_the_plan_as_text(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, _ = planned_card(client, nid)
    assert client.get(card_url(client, nid, cid)).json()["plan_text"] == "## 章节安排\n1. 入席\n2. 逃跑"
    assert client.put(card_url(client, nid, cid, tail="/endpoint"), json={"text": "魔物扑上来"}).json() == {"ok": True}
    card = client.get(card_url(client, nid, cid)).json()
    assert card["endpoint"] == "魔物扑上来" and card["plan_text"].endswith("## 结束时的状态\n魔物扑上来")
    assert card["planned_chapters"] == 2 and card["chapters"] == 0
    bare = add_card(client, nid)  # 没有章计划的卡：没有这两节
    assert client.get(card_url(client, nid, bare)).json()["plan_text"] == ""


def test_chapter_list_has_planned_chapters_with_status_expanded_needs_and_no_authors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid, (planned,) = planned_card(client, nid, tasks=("入席",))
    done = plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文", volume=vol)["id"]
    doc = doc_id(client, nid)
    plan.update_chapter(tmp_path, nid, cid, planned, {"needs": [f"doc:{doc}"], "end_state": "停在门口"}, volume=vol)
    first, second = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (first["id"], first["status"], first["partial"]) == (planned, "planned", False)
    assert first["authors"] == [] and (first["title"], first["body"]) == ("", "")
    assert first["task"] == "入席" and first["end_state"] == "停在门口"
    assert first["needs"] == [{"ref": f"doc:{doc}", "name": "总纲"}]
    assert (second["id"], second["status"], second["task"]) == (done, "done", "") and second["authors"]
    plan.write_chapter_partial(tmp_path, nid, cid, "第三章", "半截", volume=vol)
    assert [c["status"] for c in client.get(card_url(client, nid, cid, tail="/chapters")).json()] == [
        "planned",
        "done",
        "partial",
    ]


def test_get_plan_returns_chapters_shifts_and_warnings(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, _) = planned_card(client, nid)
    shift = client.post(card_url(client, nid, cid, tail="/shifts"), json={"kind": "plot", "content": "被赶出城"})
    assert shift.status_code == 200
    got = client.get(card_url(client, nid, cid, tail="/plan")).json()
    assert got["endpoint"] == "" and got["chapters"][0]["id"] == first
    assert got["shifts"][0]["content"] == "被赶出城" and got["shifts"][0]["chapter_id"] is None
    assert got["warnings"] == ["转折点「被赶出城」没有对应的章"]  # 终点只存卡上，最后一章章末为空不再算问题
    assert client.get(card_url(client, nid, fake_id("zzz"), tail="/plan")).status_code == 404
    assert client.get(card_url(client, nid, "AB", tail="/plan")).status_code == 400


def test_put_endpoint_rejects_bad_values_and_unknown_cards(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/endpoint")
    assert client.put(url, json={"text": "字" * 501}).status_code == 400
    assert client.put(url, json={}).status_code == 422
    assert client.put(card_url(client, nid, fake_id("zzz"), tail="/endpoint"), json={"text": "x"}).status_code == 404
    assert client.put(url, json={"text": "终点"}).status_code == 200
    assert client.put(url, json={"text": ""}).status_code == 200  # 空串清除
    assert client.get(card_url(client, nid, cid)).json()["endpoint"] == ""


def test_post_chapter_adds_a_planned_chapter_at_the_end_up_to_the_limit(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    made = client.post(url, json={}).json()  # task 可空
    assert (made["status"], made["task"], made["position"], made["authors"]) == ("planned", "", 1, [])
    assert client.post(url, json={"task": "字" * 501}).status_code == 400
    for _ in range(plan.MAX_CHAPTERS - 1):
        assert client.post(url, json={"task": "再来一章"}).status_code == 200
    over = client.post(url, json={"task": "多了"})
    assert over.status_code == 400 and "最多" in over.json()["detail"]
    assert client.post(card_url(client, nid, fake_id("zzz"), tail="/chapters"), json={}).status_code == 404


def test_put_chapter_plan_edits_fields_and_rejects_bad_ones(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid, (first, second) = planned_card(client, nid)
    url = card_url(client, nid, cid, tail=f"/chapters/{first}/plan")
    withheld = [{"name": "蕾亚", "type": "人物", "keywords": ["蕾亚"]}]
    body = {"task": "新任务", "end_state": "新章末", "needs": [f"doc:{doc_id(client, nid)}"], "withheld": withheld}
    assert client.put(url, json=body).json() == {"ok": True}
    got = client.get(card_url(client, nid, cid, tail="/plan")).json()["chapters"][0]
    assert (got["task"], got["end_state"], got["needs"], got["withheld"]) == (
        "新任务",
        "新章末",
        [f"doc:{doc_id(client, nid)}"],
        withheld,
    )
    assert client.put(url, json={"summary": "摘要"}).status_code == 200  # 没给的字段不动
    assert client.get(card_url(client, nid, cid, tail="/plan")).json()["chapters"][0]["task"] == "新任务"
    assert client.put(url, json={"bundle": {"x": 1}}).status_code == 422  # 快照、检测结果不开放
    assert client.put(url, json={"check": {"x": 1}}).status_code == 422
    assert client.put(url, json={"needs": [f"doc:{fake_id('zzzz')}"]}).status_code == 404  # 设定不存在
    assert client.put(url, json={"needs": ["outline:" + vol]}).status_code == 400  # 只能是设定、派系、人物
    assert client.put(url, json={"task": "字" * 501}).status_code == 400
    assert client.put(url, json={"withheld": [{"name": "x"}]}).status_code == 400
    assert client.put(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzz')}/plan"), json={}).status_code == 404
    other = add_card(client, nid)
    assert client.put(card_url(client, nid, other, tail=f"/chapters/{second}/plan"), json={}).status_code == 404
    plan.add_card_chapter(tmp_path, nid, cid, "写完的", "正文", volume=vol)
    done = plan.read_card_chapters(tmp_path, nid, cid, volume=vol)[0]["id"]
    locked = client.put(card_url(client, nid, cid, tail=f"/chapters/{done}/plan"), json={"task": "改"})
    assert locked.status_code == 400 and "已经写完" in locked.json()["detail"]
    assert (
        client.put(card_url(client, nid, cid, tail=f"/chapters/{done}/plan"), json={"summary": "改摘要"}).status_code
        == 200
    )


def test_shifts_can_be_added_changed_and_deleted(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, second) = planned_card(client, nid)
    url = card_url(client, nid, cid, tail="/shifts")
    plot = client.post(url, json={"kind": "plot", "content": "魔物太强", "chapter_id": second, "tag": "铺垫"}).json()
    assert (plot["kind"], plot["chapter_id"], plot["tag"], plot["position"]) == ("plot", second, "铺垫", 1)
    assert client.put(f"{url}/{plot['id']}", json={"chapter_id": first, "tag": ""}).json() == {"ok": True}
    shifts = client.get(card_url(client, nid, cid, tail="/plan")).json()["shifts"]
    assert [(s["chapter_id"], s["tag"]) for s in shifts] == [(first, "")]
    assert client.put(f"{url}/{plot['id']}", json={"chapter_id": None}).status_code == 200  # 解除对应的章
    assert client.delete(f"{url}/{plot['id']}").json() == {"ok": True}
    assert client.get(card_url(client, nid, cid, tail="/plan")).json()["shifts"] == []
    assert client.delete(f"{url}/{plot['id']}").status_code == 404


def test_shift_requests_are_checked_at_the_door(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, _) = planned_card(client, nid)
    other_card, (foreign,) = planned_card(client, nid, tasks=("别的卡的章",))
    url = card_url(client, nid, cid, tail="/shifts")
    assert client.post(url, json={}).status_code == 400  # 没有类型
    assert client.post(url, json={"kind": "bogus"}).status_code == 400
    assert client.post(url, json={"kind": "person", "after": "死"}).status_code == 400  # 人物状态变化要指明人物
    assert client.post(url, json={"kind": "person", "person_id": fake_id("nobody")}).status_code == 404
    assert client.post(url, json={"kind": "plot", "tag": "兑现"}).status_code == 400
    assert client.post(url, json={"kind": "plot", "chapter_id": foreign}).status_code == 404  # 别的卡的章
    assert client.post(url, json={"kind": "plot", "content": "字" * 501}).status_code == 400
    assert client.post(card_url(client, nid, fake_id("zzz"), tail="/shifts"), json={"kind": "plot"}).status_code == 404
    shift = client.post(url, json={"kind": "plot", "content": "x", "chapter_id": first}).json()["id"]
    assert client.put(f"{url}/{shift}", json={"kind": "person"}).status_code == 400  # 类型建了就不能改
    assert client.put(f"{url}/{fake_id('zzz')}", json={"content": "y"}).status_code == 404
    assert (
        client.put(card_url(client, nid, other_card, tail=f"/shifts/{shift}"), json={"content": "y"}).status_code == 404
    )
    assert client.get(card_url(client, nid, cid, tail="/plan")).json()["shifts"][0]["content"] == "x"


def test_structure_writes_are_refused_while_the_card_is_being_written_and_log_no_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid, (first, _) = planned_card(client, nid)
    shift = client.post(card_url(client, nid, cid, tail="/shifts"), json={"kind": "plot", "content": "x"}).json()["id"]
    logged = len(recent_changes(client, nid))  # 只有建卡那一条：这些新写接口不进改动记录
    calls = [
        ("PUT", "/endpoint", {"text": "终点"}),
        ("POST", "/chapters", {"task": "加"}),
        ("PUT", f"/chapters/{first}/plan", {"task": "改"}),
        ("POST", "/shifts", {"kind": "plot", "content": "y"}),
        ("PUT", f"/shifts/{shift}", {"content": "y"}),
        ("DELETE", f"/shifts/{shift}", None),
    ]
    svc = client.app.state.service
    handle = svc.writers.start((nid, vol, cid))
    for method, tail, body in calls:
        r = client.request(method, card_url(client, nid, cid, tail=tail), json=body)
        assert r.status_code == 400 and "正在写" in r.json()["detail"], (method, tail)
    assert client.get(card_url(client, nid, cid, tail="/plan")).status_code == 200  # 读不受影响
    svc.writers.release(handle)
    for method, tail, body in calls:
        assert client.request(method, card_url(client, nid, cid, tail=tail), json=body).status_code == 200, (
            method,
            tail,
        )
    assert len(recent_changes(client, nid)) == logged
    other = add_card(client, nid)  # 别的卡不受影响
    handle = svc.writers.start((nid, vol, cid))
    assert client.post(card_url(client, nid, other, tail="/chapters"), json={}).status_code == 200
    svc.writers.release(handle)


def test_bundle_of_a_planned_chapter_is_assembled_now_and_of_a_written_one_is_the_snapshot(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid, (first, second) = planned_card(client, nid, tasks=("入席", "逃跑"))
    plan.update_chapter(tmp_path, nid, cid, first, {"end_state": "停在门口"}, volume=vol)
    bundle_url = card_url(client, nid, cid, tail=f"/chapters/{first}/bundle")
    preview = client.get(bundle_url).json()
    assert preview["source"] == "preview" and preview["is_last"] is False
    assert preview["preview"] is True and "不含模型挑选" in preview["preview_note"]
    assert "一张卡的第一章" in preview["derived_switches"] and set(preview["skill_names"]) == {
        "always",
        "picked",
        "switched",
    }
    sections = {s["key"]: s["text"] for s in preview["sections"]}
    assert sections["task"] == "入席" and sections["end_state"] == "停在门口" and "endpoint" not in sections
    # 写完的章给开写时存下的那一份，不事后重拼
    snapshot = {
        "sections": [{"key": "task", "title": "本章任务", "text": "当时发的"}],
        "withheld": [],
        "is_last": False,
    }
    plan.write_chapter_partial(tmp_path, nid, cid, "半", "半截", chapter_id=first, volume=vol)
    plan.update_chapter(tmp_path, nid, cid, first, {"bundle": snapshot, "task": "后来改的任务"}, volume=vol)
    assert client.get(bundle_url).json() == {**snapshot, "source": "snapshot"}  # 写到一半的也是快照
    plan.finish_chapter(tmp_path, nid, cid, first, "标题", "正文", volume=vol)
    assert client.get(bundle_url).json() == {**snapshot, "source": "snapshot"}
    # 这个功能之前写的章没有快照；找不到的章、别的卡的章
    old = plan.add_card_chapter(tmp_path, nid, cid, "旧章", "正文", volume=vol)["id"]
    assert client.get(card_url(client, nid, cid, tail=f"/chapters/{old}/bundle")).status_code == 404
    assert client.get(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzz')}/bundle")).status_code == 404
    other = add_card(client, nid)
    assert client.get(card_url(client, nid, other, tail=f"/chapters/{second}/bundle")).status_code == 404
    assert client.get(card_url(client, nid, cid, tail="/chapters/AB/bundle")).status_code == 400


def test_manual_edit_of_a_planned_chapter_says_it_is_not_written_yet(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, _) = planned_card(client, nid)
    r = client.put(card_url(client, nid, cid, tail=f"/chapters/{first}"), json={"title": "标题", "body": "正文"})
    assert r.status_code == 400 and "这一章还没写" in r.json()["detail"]
    assert client.get(card_url(client, nid, cid, tail="/chapters")).json()[0]["status"] == "planned"


# ---- 固定的"未分配"派系（真实的指导文件） ----


def test_a_new_book_has_only_the_fixed_unassigned_faction_and_its_entries_are_closed(tmp_path):
    from pathlib import Path

    from novel_platform.llm.parsing import parse_guide

    path = Path(__file__).resolve().parents[1] / "src/novel_platform/prompts/worldbuild_guide.json"
    client = TestClient(create_app(Service(tmp_path, lambda: None, parse_guide(path.read_text(encoding="utf-8")))))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    base = f"/api/novels/{nid}"
    factions = [d for d in client.get(f"{base}/docs").json() if d["kind"] == "faction"]
    assert [(f["name"], f["fixed"], f["people"]) for f in factions] == [("未分配", True, [])]
    fid = factions[0]["id"]
    assert client.put(f"{base}/docs/{fid}/intro", json={"body": "介绍"}).status_code == 400  # 没有介绍
    assert client.put(f"{base}/docs/{fid}", json={"body": "介绍\n\n## 罗兰\n标签：主角\n\n商人"}).status_code == 400
    assert client.post(f"{base}/factions", json={"name": "未分配"}).status_code == 400  # 别的派系不得叫这个名字
    made = client.post(f"{base}/docs/{fid}/people", json={"name": "罗兰", "body": "商人"})  # 人物照常能加进来
    assert made.status_code == 200
    assert client.post(f"{base}/factions", json={"name": "北境"}).status_code == 200  # 聊天和页面照常能建别的派系
    names = [d["name"] for d in client.get(f"{base}/docs").json() if d["kind"] == "faction"]
    assert names == ["北境", "未分配"]  # 固定的永远排最后


# ---- 资源的数量（单位、增减量） ----


def test_resource_amount_goes_through_the_api_and_negative_totals_are_rejected(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    fid = doc_id(client, nid, "主角派系")
    pid = client.post(f"/api/novels/{nid}/docs/{fid}/people", json={"name": "蕾亚", "body": "剑士"}).json()["id"]
    base = f"/api/novels/{nid}"
    res = client.post(f"{base}/people/{pid}/resources", json={"name": "现金", "unit": "镑"}).json()
    assert res["unit"] == "镑" and "amount" not in res
    got = client.post(f"{base}/resources/{res['id']}/changes", json={"kind": "获得", "delta": 2962}).json()
    assert got["delta"] == 2962
    spent = client.post(f"{base}/resources/{res['id']}/changes", json={"kind": "使用", "delta": -53}).json()
    [row] = client.get(f"{base}/people/{pid}/sheet").json()["resources"]
    assert (row["amount"], row["unit"]) == (2909, "镑")

    over = client.post(f"{base}/resources/{res['id']}/changes", json={"kind": "使用", "delta": -3000})
    assert over.status_code == 400 and "不能小于 0" in over.json()["detail"]
    assert client.put(f"{base}/resource-changes/{got['id']}", json={"delta": 10}).status_code == 400
    assert client.put(f"{base}/resource-changes/{spent['id']}", json={"delta": None}).status_code == 200  # 清掉增减量
    assert client.put(f"{base}/resource-changes/{spent['id']}", json={"note": None}).status_code == 400
    assert client.put(f"{base}/resources/{res['id']}", json={"unit": None}).status_code == 400
    assert client.put(f"{base}/resources/{res['id']}", json={"unit": "枚"}).json()["unit"] == "枚"
    [row] = client.get(f"{base}/people/{pid}/sheet").json()["resources"]
    assert row["amount"] == 2962


def _ai_chapter(tmp_path, client, body="甲段\n\n乙段"):
    nid = new_novel(client)
    vol = plan.first_volume(tmp_path, nid)
    cid = add_card(client, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "旧章名", "原文", volume=vol)["id"]
    changes.apply_write(tmp_path, nid, f"chapter:{chapter_id}", plan.chapter_text("旧章名", body), "ai", {})
    url = card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")
    list_url = card_url(client, nid, cid, tail="/chapters")
    return nid, chapter_id, url, lambda: client.get(list_url).json()[0]


def test_rename_chapter_only_keeps_authors(tmp_path):
    client = make_client(tmp_path)
    _, _, url, read = _ai_chapter(tmp_path, client)
    assert client.put(url, json={"title": "新章名", "body": "甲段\n\n乙段"}).status_code == 200
    chapter = read()
    assert chapter["title"] == "新章名"
    assert [(a["text"], a["author"]) for a in chapter["authors"]] == [("甲段", "ai"), ("乙段", "ai")]


def test_edit_one_paragraph_marks_only_it_and_authors_match_body(tmp_path):
    client = make_client(tmp_path)
    _, _, url, read = _ai_chapter(tmp_path, client)
    client.put(url, json={"title": "旧章名", "body": "甲段\n\n乙段改"})
    chapter = read()
    assert [(a["text"], a["author"]) for a in chapter["authors"]] == [("甲段", "ai"), ("乙段改", "user")]
    assert len(chapter["authors"]) == len([p for p in chapter["body"].split("\n\n") if p.strip()])


def test_rename_and_edit_body_title_does_not_matter(tmp_path):
    client = make_client(tmp_path)
    _, _, url, read = _ai_chapter(tmp_path, client)
    client.put(url, json={"title": "新章名", "body": "甲段改\n\n乙段"})
    assert [(a["text"], a["author"]) for a in read()["authors"]] == [("甲段改", "user"), ("乙段", "ai")]


def test_old_marks_with_title_still_read_and_realign(tmp_path):
    client = make_client(tmp_path)
    nid, chapter_id, url, read = _ai_chapter(tmp_path, client)
    ref = f"chapter:{chapter_id}"
    old = [{"h": changes._hash(p), "a": "ai"} for p in ("# 旧章名", "甲段", "乙段")]  # 旧版本：标题也记了一段
    changes.restore_marks(tmp_path, nid, ref, old)
    assert [(a["text"], a["author"]) for a in read()["authors"]] == [("甲段", "ai"), ("乙段", "ai")]
    client.put(url, json={"title": "新章名", "body": "甲段\n\n乙段"})
    assert [a["author"] for a in read()["authors"]] == ["ai", "ai"]
    assert [m["a"] for m in changes.marks_snapshot(tmp_path, nid, ref)] == ["ai", "ai"]


def test_genres_are_set_over_http_from_the_whitelist_and_shown_on_the_shelf(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.get(f"/api/novels/{nid}").json()["genres"] == []
    assert client.put(f"/api/novels/{nid}/genres", json={"genres": ["悬疑", "不存在的词"]}).status_code == 400
    assert client.put(f"/api/novels/{nid}/genres", json={"genres": ["悬疑", "悬疑", "升级流"]}).json() == {
        "genres": ["悬疑", "升级流"]
    }
    assert client.get(f"/api/novels/{nid}").json()["genres"] == ["悬疑", "升级流"]
    assert client.get("/api/novels").json()[0]["genres"] == ["悬疑", "升级流"]
    four = ["悬疑", "升级流", "言情", "都市"]
    assert client.put(f"/api/novels/{nid}/genres", json={"genres": four}).status_code == 400
    assert client.get(f"/api/novels/{nid}").json()["genres"] == ["悬疑", "升级流"]  # 被拒的不改


def test_skill_switch_and_genre_lists_are_served(tmp_path):
    client = make_client(tmp_path)
    assert "打斗戏" in client.get("/api/skill-switches").json()
    assert "悬疑" in client.get("/api/genres").json()
