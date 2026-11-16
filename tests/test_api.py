import re

import pytest
from conftest import PLAN_GUIDE, make_service
from fastapi.testclient import TestClient
from test_flow_graph import CAST_GUIDE

from novel_platform.storage import changes, plan
from novel_platform.app import create_app
from novel_platform.service import Service


def make_client(tmp_path, responses=()):
    return TestClient(create_app(make_service(tmp_path, responses)[0]))


def test_create_edit_docs_roundtrip(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    assert client.get(f"/api/novels/{nid}/docs").json() == [
        {"name": "总纲", "category": "故事基础", "text": ""},
        {"name": "主角卡", "category": "故事基础", "text": ""},
    ]  # 指导文件里的顺序，没写过的是空串
    assert client.put(f"/api/novels/{nid}/docs/总纲", json={"body": "设定文本"}).json() == {"ok": True}
    assert [(d["name"], d["text"]) for d in client.get(f"/api/novels/{nid}/docs").json()] == [
        ("总纲", "设定文本"),
        ("主角卡", ""),
    ]
    assert [c["who"] for c in changes.read_changes(tmp_path, nid)] == ["user"]  # 手改走 apply_write，留改动记录
    assert client.get(f"/api/novels/{nid}").json() == {"title": "书"}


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
    assert client.get(f"/api/novels/{nid}/plan").json()["outline"] == "这一卷讲主角入山。"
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


def test_delete_card_route_removes_chapters(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    assert client.delete(f"{base}/cards/{cid}").json() == {"ok": True}
    assert client.get(f"{base}/cards/{cid}/chapters").status_code == 404
    assert client.get(base).json()["cards"] == []


def test_put_card_status_roundtrip_and_chapters_survive_edits(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    plan.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    assert client.put(f"{base}/cards/{cid}/status", json={"status": "已完成"}).json() == {"ok": True}
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "已完成"
    client.put(f"{base}/cards/{cid}", json={"position": "卷末尾", "body": "# 改了\n新正文"})
    card = client.get(f"{base}/cards/{cid}").json()
    assert card["status"] == "已完成" and card["position"] == "卷末尾" and card["title"] == "改了"
    assert [c["status"] for c in client.get(base).json()["cards"]] == ["已完成"]
    assert len(client.get(f"{base}/cards/{cid}/chapters").json()) == 1
    assert client.put(f"{base}/cards/{cid}/status", json={"status": "施工中"}).json() == {"ok": True}
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "施工中"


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


def plan_novel(client):
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return nid, f"/api/novels/{nid}/plan"


def test_get_plan_empty_missing_and_invalid_novel(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.get(base).json() == {"outline": "", "cards": []}
    assert client.get(f"/api/novels/{'0' * 32}/plan").status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID/plan").status_code == 400


def test_post_card_then_get_plan_lists_it(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    r = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初遇\n林风遇见陈玄"})
    assert r.status_code == 200
    card_id = r.json()["id"]
    assert set(r.json()) == {"id"} and re.fullmatch(r"[0-9a-z]{3}", card_id)
    (card,) = client.get(base).json()["cards"]
    assert {k: card[k] for k in ("id", "position", "title", "body", "status")} == {
        "id": card_id,
        "position": "开头",
        "title": "初遇",
        "body": "# 初遇\n林风遇见陈玄",
        "status": "施工中",
    }
    assert card["source"] == "self" and card["created"] and card["preview"]

    r = client.post(f"{base}/cards", json={"body": "\n\n## 无位置\n内容"})  # position 不填
    other = r.json()["id"]
    by_id = {c["id"]: c for c in client.get(base).json()["cards"]}
    assert by_id[other]["position"] == "" and by_id[other]["title"] == "无位置"


def test_post_card_validation(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.post(f"{base}/cards", json={"position": "中间", "body": "正文"}).status_code == 400
    for blank in ("", "   ", "\n\t"):
        assert client.post(f"{base}/cards", json={"body": blank}).status_code == 422, blank
    assert client.post(f"{base}/cards", json={"position": "开头"}).status_code == 422
    assert client.get(base).json()["cards"] == []  # 被拒的都没有落盘


def test_cards_are_ordered_by_position(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    for pos in ("", "卷末尾", "卷中部", "开头"):
        client.post(f"{base}/cards", json={"position": pos, "body": f"卡-{pos or '未指定'}"})
    assert [c["position"] for c in client.get(base).json()["cards"]] == ["开头", "卷中部", "卷末尾", ""]


def test_put_card_updates_text_and_position(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    card_id = client.post(f"{base}/cards", json={"position": "开头", "body": "旧"}).json()["id"]

    r = client.put(f"{base}/cards/{card_id}", json={"position": "卷末尾", "body": "# 新标题\n新正文"})
    assert r.json() == {"ok": True}
    (card,) = client.get(base).json()["cards"]
    assert {k: card[k] for k in ("id", "position", "title", "body", "status")} == {
        "id": card_id,
        "position": "卷末尾",
        "title": "新标题",
        "body": "# 新标题\n新正文",
        "status": "施工中",
    }

    assert client.put(f"{base}/cards/zzz", json={"body": "x"}).status_code == 404
    assert client.put(f"{base}/cards/{card_id}", json={"position": "中间", "body": "x"}).status_code == 400
    assert client.put(f"{base}/cards/AB", json={"body": "x"}).status_code == 400
    assert client.get(base).json()["cards"][0]["body"] == "# 新标题\n新正文"  # 被拒的没有改动


def test_put_outline_roundtrip_and_blank_is_400(tmp_path):
    client = make_client(tmp_path)
    nid, base = plan_novel(client)
    assert client.put(f"{base}/outline", json={"body": "# 卷纲\n第一卷"}).json() == {"ok": True}
    assert client.get(base).json()["outline"] == "# 卷纲\n第一卷"
    for blank in ("", "  \n"):
        assert client.put(f"{base}/outline", json={"body": blank}).status_code == 400
    assert client.put(f"{base}/outline", json={}).status_code == 422
    assert client.get(base).json()["outline"] == "# 卷纲\n第一卷"


def plan_client(tmp_path, responses=()):
    svc, fake = make_service(tmp_path, responses)
    client = TestClient(create_app(svc))
    nid, base = plan_novel(client)
    return client, fake, nid, base


def test_get_and_delete_single_card(tmp_path):
    client, _, nid, base = plan_client(tmp_path)
    card_id = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初遇\n林风"}).json()["id"]

    card = client.get(f"{base}/cards/{card_id}").json()
    assert {k: card[k] for k in ("id", "position", "title", "body", "status")} == {
        "id": card_id,
        "position": "开头",
        "title": "初遇",
        "body": "# 初遇\n林风",
        "status": "施工中",
    }
    assert client.get(f"{base}/cards/zzz").status_code == 404
    assert client.get(f"{base}/cards/AB").status_code == 400

    assert client.delete(f"{base}/cards/{card_id}").json() == {"ok": True}
    assert client.get(f"{base}/cards/{card_id}").status_code == 404
    assert card_id not in [c["id"] for c in client.get(base).json()["cards"]]
    assert client.delete(f"{base}/cards/{card_id}").status_code == 404
    assert client.delete(f"{base}/cards/AB").status_code == 400


def test_rename_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    created = client.get("/api/novels").json()[0]["created_at"]
    assert client.put(f"/api/novels/{nid}", json={"title": " 新名 "}).json() == {"ok": True}
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新名"
    assert client.get("/api/novels").json() == [{"novel_id": nid, "title": "新名", "created_at": created}]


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
    for path in ("/", "/js/app.js"):
        r = c.get(path)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    etag = r.headers["ETag"]
    r304 = c.get("/js/app.js", headers={"If-None-Match": etag})
    assert r304.status_code == 304 and r304.headers["Cache-Control"] == "no-cache"
    assert c.get("/api/novels").status_code == 200


def chapter_client(tmp_path, responses=()):
    """建好小说和一张故事卡；返回 (client, fake, nid, base, 卡编号)。"""
    client, fake, nid, base = plan_client(tmp_path, responses)
    cid = client.post(f"{base}/cards", json={"position": "开头", "body": "# 初见\n卡的正文"}).json()["id"]
    return client, fake, nid, base, cid


def test_card_chapters_missing_card_is_404_and_empty_is_list(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    assert client.get(f"{base}/cards/zzz/chapters").status_code == 404  # 不能和"还没有章"混成 200
    assert client.get(f"{base}/cards/AB/chapters").status_code == 400
    r = client.get(f"{base}/cards/{cid}/chapters")
    assert r.status_code == 200 and r.json() == []


def test_put_card_status_errors(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    for bad in ({"status": "进行中"}, {"status": ""}, {}):
        assert client.put(f"{base}/cards/{cid}/status", json=bad).status_code == 422, bad
    assert client.put(f"{base}/cards/zzz/status", json={"status": "已完成"}).status_code == 404
    assert client.put(f"{base}/cards/AB/status", json={"status": "已完成"}).status_code == 400
    assert client.get(f"{base}/cards/{cid}").json()["status"] == "施工中"  # 被拒的没有改动


def test_get_plan_cards_carry_status_each(tmp_path):
    client, _, nid, base, cid = chapter_client(tmp_path)
    other = client.post(f"{base}/cards", json={"body": "# 另一张\n正文"}).json()["id"]
    client.put(f"{base}/cards/{other}/status", json={"status": "已完成"})
    status = {c["id"]: c["status"] for c in client.get(base).json()["cards"]}
    assert status == {cid: "施工中", other: "已完成"}
