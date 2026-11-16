import re

import pytest
from conftest import PLAN_GUIDE, make_service
from fastapi.testclient import TestClient
from test_flow_graph import CAST_GUIDE

from novel_platform.storage import changes, plan, state
from novel_platform.app import create_app
from novel_platform.service import Service


def make_client(tmp_path, responses=()):
    return TestClient(create_app(make_service(tmp_path, responses)[0]))


def test_broken_novel_json_does_not_break_the_list(tmp_path):
    client = make_client(tmp_path)
    good = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    bad = tmp_path / ("1" * 32)
    bad.mkdir()
    (bad / "novel.json").write_text("not json", encoding="utf-8")
    assert [n["novel_id"] for n in client.get("/api/novels").json()] == [good]


def test_errors_map_to_http_status(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/novels/" + "0" * 32).status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID").status_code == 400
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for bad in ("title", "world", "seed", "created_at"):  # 只有指导文件登记的和作者新增的设定能写
        assert client.put(f"/api/novels/{nid}/docs/{bad}", json={"body": "x"}).status_code == 404
    assert client.put(f"/api/novels/{nid}/docs/a:b", json={"body": "x"}).status_code == 400  # 不能作文件名
    assert client.put(f"/api/novels/{nid}/docs/总纲", json={}).status_code == 422
    assert [d["text"] for d in client.get(f"/api/novels/{nid}/docs").json()] == ["", ""]  # 被拒的名字没有写进任何东西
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


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_required_text_is_422(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.post("/api/novels", json={"title": blank}).status_code == 422


def test_docs_gbk_file_is_400_not_500(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    d = tmp_path / nid / "设定" / "故事基础"
    d.mkdir(parents=True)
    (d / "总纲.md").write_bytes("中文设定".encode("gbk"))
    r = client.get(f"/api/novels/{nid}/docs")
    assert r.status_code == 400
    assert "UTF-8" in r.json()["detail"]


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
    r = client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"], "idea": "想法"})
    assert r.status_code == 200
    first = r.json()
    assert first["pending"] and first["kind"] == "question" and first["task"] == "s1" and first["scope"] == "world"
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == first
    assert client.get(f"{base}/pending", params={"scope": "volume:01"}).json() == {"pending": False}

    r = client.post(f"{base}/reply", params={"scope": "world"}, json=GENRE)
    assert r.status_code == 200
    done = r.json()
    assert done["done"] is True and done["discarded"] is False
    assert [x["ref"] for x in done["results"]] == ["doc:总纲"]
    assert done["next"]["primary"]["action"] == "goto" and done["next"]["secondary"]["action"] == "dismiss"
    assert client.get(f"{base}/pending", params={"scope": "world"}).json() == {"pending": False}
    docs = {d["name"]: d["text"] for d in client.get(f"/api/novels/{nid}/docs").json()}
    assert docs["总纲"] == "总纲一稿"


def test_outline_flow_over_http_uses_volume_scope(tmp_path):
    client = make_client(tmp_path, [DONE, "这一卷讲主角入山。"])
    nid, base = novel(client)
    out = client.post(f"{base}/start", json={"scope": "volume:01", "queue": ["outline"]}).json()
    assert out["pending"] and out["scope"] == "volume:01" and out["task"] == "outline"
    done = client.post(f"{base}/reply", params={"scope": "volume:01"}, json=OUTLINE_ANSWER).json()
    assert done["done"] and done["results"][0]["ref"] == "outline:01"
    assert client.get(f"/api/novels/{nid}/volumes/01/outline").json()["text"] == "这一卷讲主角入山。"
    assert done["next"]["primary"]["target"] == f"#/n/{nid}/card/01/new"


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
    client.post(f"{base}/start", json={"scope": "volume:01", "queue": ["card"]})
    done = client.post(f"{base}/reply", params={"scope": "volume:01"}, json={"action": "discard"}).json()
    assert done["done"] and done["discarded"] is True and done["results"] == []
    assert client.post(f"{base}/start", json={"scope": "volume:01", "queue": ["card"]}).status_code == 200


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
    assert client.post(f"{base}/start", json={"scope": "world", "queue": ["s1"]}).json()["pending"]
    assert client.post(f"{base}/start", json={"scope": "volume:01", "queue": ["outline"]}).json()["pending"]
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


def test_post_novel_creates_default_faction_files_listed_by_docs(tmp_path):
    client = TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    docs = client.get(f"/api/novels/{nid}/docs").json()
    assert [(d["name"], d["category"], d["text"]) for d in docs] == [
        ("总纲", "故事基础", ""),
        ("主角派系", "角色设计", ""),
        ("敌对派系", "角色设计", ""),
    ]
    assert (tmp_path / nid / "设定" / "角色设计" / "主角派系.md").stat().st_size == 0


def test_rename_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    created = client.get("/api/novels").json()[0]["created_at"]
    assert client.put(f"/api/novels/{nid}", json={"title": " 新名 "}).json() == {"ok": True}
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新名"
    shelf = client.get("/api/novels").json()
    assert [(n["novel_id"], n["title"], n["created_at"]) for n in shelf] == [(nid, "新名", created)]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_rename_blank_is_422_and_keeps_title(tmp_path, blank):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    assert client.put(f"/api/novels/{nid}", json={"title": blank}).status_code == 422
    assert client.put(f"/api/novels/{nid}", json={}).status_code == 422
    assert client.get(f"/api/novels/{nid}").json()["title"] == "旧名"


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
    client.put(f"/api/novels/{a}/docs/总纲", json={"body": "设定"})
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
    assert (svc.root / b / "novel.json").is_file()


def model_client(tmp_path, google_key="gk"):
    from novel_platform.config import Settings
    from novel_platform.llm import ModelSelector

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


def add_card(client, nid, body="# 初见\n卡的正文", position="开头", volume="01"):
    r = client.post(f"/api/novels/{nid}/volumes/{volume}/cards", json={"position": position, "body": body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def card_url(nid, cid, volume="01", tail=""):
    return f"/api/novels/{nid}/volumes/{volume}/cards/{cid}{tail}"


def recent_changes(client, nid):
    return client.get(f"/api/novels/{nid}/overview").json()["changes"]


def faction_text(client, nid, name="主角派系"):
    return next(d["text"] for d in client.get(f"/api/novels/{nid}/docs").json() if d["name"] == name)


def test_get_novel_returns_title_and_created_at(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert set(client.get(f"/api/novels/{nid}").json()) == {"title", "created_at"}


def test_shelf_progress_and_last_position(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    (item,) = client.get("/api/novels").json()
    assert item["novel_id"] == nid and item["title"] == "书" and item["created_at"]
    assert item["progress"] == {"world_done": 0, "world_total": 1, "volumes": 1, "cards": 0, "chapters": 0}
    assert item["last_position"] is None

    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")  # 未写完的不算章数
    client.post(f"/api/novels/{nid}/volumes")
    state.mark_world_done(tmp_path, nid, "s1")
    route = f"#/n/{nid}/card/01/{cid}"
    assert client.put(f"/api/novels/{nid}/last-position", json={"route": route, "label": "初见"}).json() == {"ok": True}

    (item,) = client.get("/api/novels").json()
    assert item["progress"] == {"world_done": 1, "world_total": 1, "volumes": 2, "cards": 1, "chapters": 1}
    assert item["last_position"]["route"] == route and item["last_position"]["label"] == "初见"
    assert item["last_position"]["time"]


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
    assert set(out) == {"title", "next", "world", "volumes", "changes", "usage", "last_position"}
    assert out["title"] == "总览书"
    assert out["next"]["primary"]["action"] == "goto" and "故事核" in out["next"]["text"]
    assert out["world"]["steps"] == [{"id": "s1", "title": "故事核", "done": False}]
    assert out["world"]["docs"] == [
        {"name": "总纲", "category": "故事基础", "has_content": False},
        {"name": "主角卡", "category": "故事基础", "has_content": False},
    ]
    assert out["volumes"] == [{"id": "01", "name": "", "has_outline": False, "cards": 0, "chapters": 0}]
    assert out["changes"] == []
    assert out["usage"] == {"today": 0, "total": 0, "by_block": {}}
    assert out["last_position"] is None


def test_overview_reflects_work_and_keeps_only_ten_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    state.mark_world_done(tmp_path, nid, "s1")
    state.append_usage(tmp_path, nid, "写章", "m", 7, 3)
    for i in range(12):
        client.put(f"/api/novels/{nid}/docs/总纲", json={"body": f"第{i}版"})
    client.put(f"/api/novels/{nid}/volumes/01/outline", json={"body": "卷纲"})
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert out["world"]["steps"][0]["done"] is True
    assert [d["has_content"] for d in out["world"]["docs"]] == [True, False]
    assert out["volumes"][0]["has_outline"] is True
    assert out["usage"]["total"] == 10 and out["usage"]["by_block"] == {"写章": 10}
    assert out["next"]["text"] == "新增一张故事卡"
    assert len(out["changes"]) == 10
    assert out["changes"][0]["ref"] == "outline:01" and out["changes"][0]["who"] == "user"  # 新到旧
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
        {"name": "总纲", "category": "故事基础", "text": "", "has_content": False, "authors": []},
        {"name": "主角卡", "category": "故事基础", "text": "", "has_content": False, "authors": []},
    ]  # 指导文件里的顺序，没写过的是空串
    r = client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "# 总纲\n\n设定文本"})
    assert r.status_code == 200 and r.json()["ok"] is True and re.fullmatch(r"[0-9a-f]{12}", r.json()["change_id"])
    first = client.get(f"/api/novels/{nid}/docs").json()[0]
    assert first["has_content"] is True
    assert first["authors"] == [{"text": "# 总纲", "author": "user"}, {"text": "设定文本", "author": "user"}]
    assert [c["who"] for c in changes.read_changes(tmp_path, nid)] == ["user"]  # 手改走 apply_write，留改动记录
    assert client.put(f"/api/novels/{nid}/docs/主角卡", json={"body": "# 主角卡\n"}).status_code == 200
    assert client.get(f"/api/novels/{nid}/docs").json()[1]["has_content"] is False  # 只有标题行不算有内容
    assert client.get(f"/api/novels/{nid}").json()["title"] == "书"


def test_docs_authors_mix_ai_and_user_paragraphs(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲\n\n乙", "ai", {"总纲": "故事基础"})
    client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "甲\n\n丙"})
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["authors"] == [
        {"text": "甲", "author": "ai"},
        {"text": "丙", "author": "user"},
    ]


def test_undo_of_doc_edit_and_invalid_novel_docs(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "旧"})
    change_id = client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "新"}).json()["change_id"]
    assert client.post(f"/api/novels/{nid}/undo/{change_id}").json() == {"ref": "doc:总纲"}
    assert client.get(f"/api/novels/{nid}/docs").json()[0]["text"] == "旧"
    assert client.get("/api/novels/NOT-VALID/docs").status_code == 400


# ---- 派系与人物 ----


def test_create_faction_lists_it_and_can_be_undone(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    r = client.post(f"/api/novels/{nid}/factions", json={"name": "商会", "intro": "靠钱说话"})
    assert r.status_code == 200
    assert set(r.json()) == {"ref", "change_id"} and r.json()["ref"] == "doc:商会"
    docs = {d["name"]: d for d in client.get(f"/api/novels/{nid}/docs").json()}
    assert docs["商会"]["category"] == "角色设计" and docs["商会"]["text"] == "靠钱说话"
    assert recent_changes(client, nid)[0]["ref"] == "doc:商会"

    client.post(f"/api/novels/{nid}/factions", json={"name": "空派系"})
    assert faction_text(client, nid, "空派系") == ""

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": "doc:商会"}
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
    base = f"/api/novels/{nid}/docs/主角派系/people"
    r = client.post(base, json={"name": "蕾亚", "body": "标签：主角、主角团\n\n银发的剑士"})
    assert r.status_code == 200 and r.json()["ref"] == "person:主角派系:蕾亚" and r.json()["change_id"]
    assert faction_text(client, nid) == "## 蕾亚\n标签：主角、主角团\n\n银发的剑士\n"

    r = client.put(f"{base}/蕾亚", json={"body": "标签：配角\n\n后来改投商会"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert faction_text(client, nid) == "## 蕾亚\n标签：配角\n\n后来改投商会\n"
    assert [c["ref"] for c in recent_changes(client, nid)] == ["person:主角派系:蕾亚"] * 2

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": "person:主角派系:蕾亚"}
    assert "标签：主角、主角团" in faction_text(client, nid)


def test_person_errors(tmp_path):
    client = cast_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/docs/主角派系/people"
    client.post(base, json={"name": "蕾亚", "body": "描述"})
    assert client.post(base, json={"name": "蕾亚", "body": "又一次"}).status_code == 400  # 同派系重名
    assert client.post(base, json={"name": "新人", "body": ""}).status_code == 400  # 模板要求有描述
    assert client.post(base, json={"name": "新人", "body": "含\n## 小节\n"}).status_code == 400
    assert client.post(base, json={"name": "新人"}).status_code == 422
    assert client.post(base, json={"name": "", "body": "x"}).status_code == 422
    assert client.post(f"/api/novels/{nid}/docs/总纲/people", json={"name": "新人", "body": "x"}).status_code == 400
    assert client.post(f"/api/novels/{nid}/docs/没有的/people", json={"name": "新人", "body": "x"}).status_code == 400
    assert client.put(f"{base}/没这人", json={"body": "x"}).status_code == 404  # PUT 不新建
    assert client.put(f"{base}/蕾亚", json={}).status_code == 422
    assert client.put(f"{base}/蕾亚", json={"body": "含\n## 小节"}).status_code == 400
    assert client.put(f"/api/novels/{nid}/docs/没有的/people/蕾亚", json={"body": "x"}).status_code == 404
    assert faction_text(client, nid) == "## 蕾亚\n\n描述\n"  # 被拒的没有改动


# ---- 卷与卷纲 ----


def test_volumes_create_list_and_rename(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    assert client.post(base).json() == {"id": "02"}
    assert client.put(f"{base}/02", json={"name": " 风起 "}).json() == {"ok": True}
    vols = client.get(base).json()
    assert [(v["id"], v["name"]) for v in vols] == [("01", ""), ("02", "风起")]
    assert all(set(v) == {"id", "name", "has_outline", "cards", "chapters"} for v in vols)
    assert client.put(f"{base}/02", json={"name": ""}).json() == {"ok": True}  # 空串清除卷名
    assert client.get(base).json()[1]["name"] == ""


def test_volume_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    assert client.put(f"{base}/05", json={"name": "x"}).status_code == 404  # 没建过的卷
    assert client.put(f"{base}/1", json={"name": "x"}).status_code == 400
    assert client.put(f"{base}/00", json={"name": "x"}).status_code == 400
    assert client.put(f"{base}/01", json={"name": "x" * 31}).status_code == 400
    assert client.put(f"{base}/01", json={"name": "两\n行"}).status_code == 400
    assert client.put(f"{base}/01", json={}).status_code == 422
    assert client.get(base).json()[0]["name"] == ""
    assert client.get(f"/api/novels/{'0' * 32}/volumes").status_code == 404
    assert client.post(f"/api/novels/{'0' * 32}/volumes").status_code == 404


def test_outline_first_creation_edit_and_undo(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    url = f"/api/novels/{nid}/volumes/01/outline"
    assert client.get(url).json() == {"text": "", "preview": "", "authors": []}

    created = client.put(url, json={"body": "# 卷纲\n\n第一卷讲入山。\n\n第二段"}).json()
    assert created["ok"] is True and created["change_id"]
    got = client.get(url).json()
    assert got["text"].startswith("# 卷纲") and got["preview"] == "第一卷讲入山。"
    assert [a["author"] for a in got["authors"]] == ["user"] * 3
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["has_outline"] is True

    edited = client.put(url, json={"body": "改后的卷纲"}).json()
    assert client.get(url).json()["text"] == "改后的卷纲"
    assert client.post(f"/api/novels/{nid}/undo/{edited['change_id']}").json() == {"ref": "outline:01"}
    assert client.get(url).json()["text"].startswith("# 卷纲")
    assert [c["summary"] for c in recent_changes(client, nid)][-1:] == ["新建了 outline:01"]  # 第一次是新建


def test_first_outline_creation_can_be_undone_to_nothing(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    url = f"/api/novels/{nid}/volumes/01/outline"
    change_id = client.put(url, json={"body": "卷纲"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/undo/{change_id}")
    assert client.get(url).json()["text"] == ""
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["has_outline"] is False


def test_outline_on_second_volume_and_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    client.post(f"/api/novels/{nid}/volumes")
    assert client.put(f"/api/novels/{nid}/volumes/02/outline", json={"body": "二卷"}).status_code == 200
    first = f"/api/novels/{nid}/volumes/01/outline"
    assert client.get(first).json()["text"] == ""  # 卷之间互不影响
    client.put(first, json={"body": "一卷"})
    for blank in ("", "  \n"):
        assert client.put(first, json={"body": blank}).status_code == 400
    assert client.put(first, json={}).status_code == 422
    assert client.get(first).json()["text"] == "一卷"
    assert client.get(f"/api/novels/{nid}/volumes/09/outline").status_code == 404
    assert client.put(f"/api/novels/{nid}/volumes/09/outline", json={"body": "x"}).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/1/outline").status_code == 400
    assert not (tmp_path / nid / "规划" / "卷09").exists()


# ---- 故事卡 ----


def test_post_card_lists_it_with_counts_and_records_change(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes/01/cards"
    r = client.post(base, json={"position": "开头", "body": "# 初遇\n林风遇见陈玄"})
    assert r.status_code == 200
    cid = r.json()["id"]
    assert re.fullmatch(r"[0-9a-z]{3}", cid) and re.fullmatch(r"[0-9a-f]{12}", r.json()["change_id"])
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
    assert recent_changes(client, nid)[0]["ref"] == f"card:01:{cid}"

    other = client.post(base, json={"body": "\n\n## 无位置\n内容"}).json()["id"]  # position 不填
    by_id = {c["id"]: c for c in client.get(base).json()}
    assert by_id[other]["position"] == "" and by_id[other]["title"] == "无位置"


def test_post_card_can_be_undone_which_deletes_it(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    r = client.post(f"/api/novels/{nid}/volumes/01/cards", json={"body": "# 卡\n正文"}).json()
    assert client.post(f"/api/novels/{nid}/undo/{r['change_id']}").json() == {"ref": f"card:01:{r['id']}"}
    assert client.get(card_url(nid, r["id"])).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/01/cards").json() == []


def test_post_card_validation(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes/01/cards"
    assert client.post(base, json={"position": "中间", "body": "正文"}).status_code == 400
    for blank in ("", "   ", "\n\t"):
        assert client.post(base, json={"body": blank}).status_code == 422, blank
    assert client.post(base, json={"position": "开头"}).status_code == 422
    assert client.post(f"/api/novels/{nid}/volumes/07/cards", json={"body": "x"}).status_code == 404
    assert client.post(f"/api/novels/{nid}/volumes/7/cards", json={"body": "x"}).status_code == 400
    assert client.get(base).json() == []  # 被拒的都没有落盘
    assert recent_changes(client, nid) == []


def test_cards_are_ordered_by_position_and_scoped_to_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    for pos in ("", "卷末尾", "卷中部", "开头"):
        add_card(client, nid, body=f"卡-{pos or '未指定'}", position=pos)
    client.post(f"/api/novels/{nid}/volumes")
    add_card(client, nid, body="二卷的卡", volume="02")
    positions = [c["position"] for c in client.get(f"/api/novels/{nid}/volumes/01/cards").json()]
    assert positions == ["开头", "卷中部", "卷末尾", ""]
    assert [c["title"] for c in client.get(f"/api/novels/{nid}/volumes/02/cards").json()] == ["二卷的卡"]
    assert [v["cards"] for v in client.get(f"/api/novels/{nid}/volumes").json()] == [4, 1]


def test_card_detail_has_authors_target_words_and_chapter_plan(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    body = "# 夜宴\n\n村长设宴。\n\n## 章节安排\n1. 入席：主角发现不对\n2. 逃跑"
    cid = add_card(client, nid, body=body)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
    card = client.get(card_url(nid, cid)).json()
    assert card["target_words"] == next(t for t in PLAN_GUIDE["targets"] if t["id"] == "chapter")["target_words"]
    assert card["chapter_plan"] == ["入席：主角发现不对", "逃跑"]
    assert (card["chapters"], card["partial_chapters"]) == (1, 1)
    assert card["authors"][0] == {"text": "# 夜宴", "author": "user"} and len(card["authors"]) == 3
    assert card["body"] == body and card["status"] == "施工中" and card["has_new"] is True
    plain = client.get(card_url(nid, add_card(client, nid, body="# 没安排\n正文"))).json()
    assert plain["chapter_plan"] == []


def test_card_without_plan_guide_has_no_target_words(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, [], plan_guide=None)[0]))
    nid = new_novel(client)
    cid = add_card(client, nid)
    assert client.get(card_url(nid, cid)).json()["target_words"] is None


def test_get_single_card_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert client.get(card_url(nid, "zzz")).status_code == 404
    assert client.get(card_url(nid, "AB")).status_code == 400
    assert client.get(card_url(nid, "zzz", volume="03")).status_code == 404
    assert client.get(card_url(nid, "zzz", volume="3")).status_code == 400


def test_put_card_updates_text_and_position_and_undo_keeps_position(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="旧", position="开头")
    r = client.put(card_url(nid, cid), json={"position": "卷末尾", "body": "# 新标题\n新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["change_id"]
    card = client.get(card_url(nid, cid)).json()
    assert (card["position"], card["title"], card["body"]) == ("卷末尾", "新标题", "# 新标题\n新正文")
    assert card["status"] == "施工中"
    assert recent_changes(client, nid)[0]["ref"] == f"card:01:{cid}"

    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": f"card:01:{cid}"}
    card = client.get(card_url(nid, cid)).json()
    assert card["body"] == "旧" and card["position"] == "卷末尾"  # 位置变更不记撤销


def test_put_card_keeps_status_source_and_chapters(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.put(card_url(nid, cid, tail="/status"), json={"status": "已完成"})
    client.put(card_url(nid, cid), json={"position": "卷末尾", "body": "# 改了\n新正文"})
    card = client.get(card_url(nid, cid)).json()
    assert card["status"] == "已完成" and card["source"] == "self" and card["created"] and card["chapters"] == 1


def test_put_card_errors_leave_card_untouched(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="原文", position="开头")
    assert client.put(card_url(nid, "zzz"), json={"body": "x"}).status_code == 404
    assert client.put(card_url(nid, cid), json={"position": "中间", "body": "x"}).status_code == 400
    assert client.put(card_url(nid, "AB"), json={"body": "x"}).status_code == 400
    for blank in ("", "  "):
        assert client.put(card_url(nid, cid), json={"body": blank}).status_code == 422
    assert client.put(card_url(nid, cid), json={"position": "开头"}).status_code == 422
    card = client.get(card_url(nid, cid)).json()
    assert (card["body"], card["position"]) == ("原文", "开头")
    assert len(recent_changes(client, nid)) == 1  # 只有创建那一条


def test_delete_card_removes_chapters_and_seen(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.post(card_url(nid, cid, tail="/seen"), json={"n": 1})
    assert client.delete(card_url(nid, cid)).json() == {"ok": True}
    assert client.get(card_url(nid, cid, tail="/chapters")).status_code == 404
    assert client.get(f"/api/novels/{nid}/volumes/01/cards").json() == []
    assert state.get_seen(tmp_path, nid, "01", cid) == 0
    assert client.delete(card_url(nid, cid)).status_code == 404
    assert client.delete(card_url(nid, "AB")).status_code == 400
    assert client.delete(card_url(nid, cid, volume="04")).status_code == 404


def test_card_status_roundtrip_and_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(nid, cid, tail="/status")
    assert client.put(url, json={"status": "已完成"}).json() == {"ok": True}
    assert client.get(card_url(nid, cid)).json()["status"] == "已完成"
    assert [c["status"] for c in client.get(f"/api/novels/{nid}/volumes/01/cards").json()] == ["已完成"]
    assert client.put(url, json={"status": "施工中"}).json() == {"ok": True}
    for bad in ({"status": "进行中"}, {"status": ""}, {}):
        assert client.put(url, json=bad).status_code == 422, bad
    assert client.put(card_url(nid, "zzz", tail="/status"), json={"status": "已完成"}).status_code == 404
    assert client.put(card_url(nid, "AB", tail="/status"), json={"status": "已完成"}).status_code == 400
    assert client.get(card_url(nid, cid)).json()["status"] == "施工中"


def test_seen_controls_has_new(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    list_url = f"/api/novels/{nid}/volumes/01/cards"
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    plan.add_card_chapter(tmp_path, nid, cid, "二", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "三", "半截")  # 未写完的不算新章
    assert client.get(list_url).json()[0]["has_new"] is True
    assert client.post(card_url(nid, cid, tail="/seen"), json={"n": 2}).json() == {"ok": True}
    assert client.get(list_url).json()[0]["has_new"] is False
    assert client.get(card_url(nid, cid)).json()["has_new"] is False
    plan.add_card_chapter(tmp_path, nid, cid, "四", "正文")
    assert client.get(list_url).json()[0]["has_new"] is True


def test_seen_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(nid, cid, tail="/seen")
    assert client.post(url, json={"n": -1}).status_code == 400
    for bad in ({}, {"n": "x"}):
        assert client.post(url, json=bad).status_code == 422, bad
    assert client.post(card_url(nid, "zzz", tail="/seen"), json={"n": 1}).status_code == 404
    assert client.post(card_url(nid, "AB", tail="/seen"), json={"n": 1}).status_code == 400
    assert state.get_seen(tmp_path, nid, "01", "zzz") == 0


# ---- 章 ----


def test_chapters_list_includes_partial_and_authors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(nid, cid, tail="/chapters")
    assert client.get(url).json() == []
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "第一段\n\n第二段")
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
    first, second = client.get(url).json()
    assert (first["no"], first["title"], first["body"], first["partial"]) == (1, "第一章", "第一段\n\n第二段", False)
    assert [a["author"] for a in first["authors"]] == ["user"] * 3  # 标题行、两段；没有标记的当作者自己写的
    assert (second["no"], second["partial"]) == (2, True)


def test_chapter_authors_follow_ai_writes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "原文")
    ref = f"chapter:01:{cid}:1"
    changes.apply_write(tmp_path, nid, ref, plan.chapter_text("第一章", "AI 的正文"), "ai", {})
    client.put(card_url(nid, cid, tail="/chapters/1"), json={"title": "第一章", "body": "AI 的正文\n\n我加的"})
    (chapter,) = client.get(card_url(nid, cid, tail="/chapters")).json()
    assert [(a["text"], a["author"]) for a in chapter["authors"]] == [
        ("# 第一章", "user"),  # 标题行没变，沿用原来的作者
        ("AI 的正文", "ai"),
        ("我加的", "user"),
    ]


def test_chapters_missing_or_invalid_card(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert client.get(card_url(nid, "zzz", tail="/chapters")).status_code == 404  # 不能和"还没有章"混成 200
    assert client.get(card_url(nid, "AB", tail="/chapters")).status_code == 400
    assert client.get(card_url(nid, "zzz", volume="06", tail="/chapters")).status_code == 404


def test_put_chapter_edits_records_and_undoes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "旧题", "旧正文")
    url = card_url(nid, cid, tail="/chapters/1")
    r = client.put(url, json={"title": "新题", "body": "新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True
    (chapter,) = client.get(card_url(nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"], chapter["partial"]) == ("新题", "新正文", False)
    assert recent_changes(client, nid)[0]["ref"] == f"chapter:01:{cid}:1"
    assert client.post(f"/api/novels/{nid}/undo/{r.json()['change_id']}").json() == {"ref": f"chapter:01:{cid}:1"}
    (chapter,) = client.get(card_url(nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"]) == ("旧题", "旧正文")


def test_put_chapter_rejects_partial_missing_and_bad_input(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
    ok = {"title": "改", "body": "改后"}
    r = client.put(card_url(nid, cid, tail="/chapters/2"), json=ok)
    assert r.status_code == 400 and "没写完" in r.json()["detail"]
    assert client.get(card_url(nid, cid, tail="/chapters")).json()[1]["partial"] is True  # 仍是未写完
    assert client.put(card_url(nid, cid, tail="/chapters/9"), json=ok).status_code == 404
    assert client.put(card_url(nid, "zzz", tail="/chapters/1"), json=ok).status_code == 404
    assert client.put(card_url(nid, "AB", tail="/chapters/1"), json=ok).status_code == 400
    assert client.put(card_url(nid, cid, tail="/chapters/x"), json=ok).status_code == 422
    for bad in ({"title": "t"}, {"body": "b"}, {"title": "t", "body": "  "}):
        assert client.put(card_url(nid, cid, tail="/chapters/1"), json=bad).status_code == 422, bad
    assert client.get(card_url(nid, cid, tail="/chapters")).json()[0]["body"] == "正文"
    assert len(recent_changes(client, nid)) == 1  # 只有创建卡那一条


# ---- 撤销 ----


def test_undo_bad_shape_unknown_repeat_and_stale(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    for bad in ("xyz", "A" * 12, "a" * 11, "a" * 13, "g" * 12):
        assert client.post(f"/api/novels/{nid}/undo/{bad}").status_code == 400, bad
    assert client.post(f"/api/novels/{nid}/undo/{'a' * 12}").status_code == 404  # 形状对但没有这条
    first = client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "一"}).json()["change_id"]
    second = client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "二"}).json()["change_id"]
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
    change_id = client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "一"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/undo/{change_id}")
    assert recent_changes(client, nid)[0]["summary"] == "撤销了对 doc:总纲 的改动"


# ---- 模板、旧路由 ----


def test_templates_route(tmp_path):
    body = make_client(tmp_path).get("/api/templates").json()
    assert {t["id"] for t in body["templates"]} >= {"world", "category", "faction", "doc", "person", "volume", "card"}
    assert body["category_children"]["角色设计"] == "faction"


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
