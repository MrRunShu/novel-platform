import re

import builders
import pytest
from conftest import PLAN_GUIDE, all_marks, fake_id, make_service, write_skill
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import NotFound
from novel_platform.storage import (
    authors,
    cardstore,
    changes,
    chapterstore,
    ids,
    kinds,
    marks,
    mdsections,
    novels,
    shelf,
    state,
)
from novel_platform.storage.models import Card, Chapter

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


def test_broken_book_db_does_not_break_the_list(tmp_path):
    client = make_client(tmp_path)
    good = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    bad = tmp_path / ("1" * 32)
    bad.mkdir()
    (bad / "book.db").write_text("not a database", encoding="utf-8")
    assert [(n["novel_id"], "problem" in n) for n in client.get("/api/novels").json()] == [
        (bad.name, True),
        (good, False),
    ]


def test_errors_map_to_http_status(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/novels/" + "0" * 32).status_code == 404
    assert client.get("/api/novels/NOT-VALID-ID").status_code == 400
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for bad in ("title", "总纲", "a:b", "ABCD", "abc"):  # 名字、旧路径、不合 id 形状的都是 400
        assert client.put(f"/api/novels/{nid}/world/entries/{bad}", json={"one": "x"}).status_code == 400, bad
    for unknown in (fake_id("zzzz"), fake_id("0000")):  # 形状对但没有这个对象
        assert client.put(f"/api/novels/{nid}/world/entries/{unknown}", json={"one": "x"}).status_code == 404, unknown
    assert client.get(f"/api/novels/{'0' * 32}/world").status_code == 404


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


def test_removed_flow_and_setting_routes_are_gone(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    for method, path in (
        ("POST", "worldbuild/start"),
        ("GET", "worldbuild/pending"),
        ("POST", "worldbuild/reply"),
        ("POST", "plan/start"),
        ("GET", "plan/pending"),
        ("POST", "plan/reply"),
        ("GET", "docs"),
        ("POST", "factions"),
        ("GET", "abilities"),
        ("PUT", "genres"),
    ):
        assert client.request(method, f"/api/novels/{nid}/{path}", json={}).status_code in (404, 405), path


def test_rename_novel_over_http(tmp_path):
    client = make_client(tmp_path)
    nid = client.post("/api/novels", json={"title": "旧名"}).json()["novel_id"]
    created = client.get("/api/novels").json()[0]["created_at"]
    assert client.put(f"/api/novels/{nid}", json={"title": " 新名 "}).json() == {"ok": True}
    assert client.get(f"/api/novels/{nid}").json()["title"] == "新名"
    listed = client.get("/api/novels").json()
    assert [(n["novel_id"], n["title"], n["created_at"]) for n in listed] == [(nid, "新名", created)]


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
    builders.entry(tmp_path, a, kinds.LAW)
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


def new_volume(client, nid):
    return client.post(f"/api/novels/{nid}/volumes").json()["id"]


def add_card(client, nid, body="# 初见\n卡的正文", volume=None):
    """建一张卡；不给卷就不属于任何卷。"""
    r = client.post(f"/api/novels/{nid}/cards", json={"body": body, "volume_id": volume})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def card_url(client, nid, cid, tail=""):
    return f"/api/novels/{nid}/cards/{cid}{tail}"


def loose_cards(client, nid):
    """不属于任何卷的故事卡，按先后（书下那一列里的卡）。"""
    return [x for x in client.get(f"/api/novels/{nid}/shelf").json() if x["kind"] == "card"]


def recent_changes(client, nid):
    return client.get(f"/api/novels/{nid}/overview").json()["changes"]


def test_get_novel_returns_title_and_created_at(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    assert set(client.get(f"/api/novels/{nid}").json()) == {"title", "created_at", "tags"}


def test_shelf_progress(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    (item,) = client.get("/api/novels").json()
    assert item["novel_id"] == nid and item["title"] == "书" and item["created_at"]
    assert item["progress"] == {"volumes": 0, "cards": 0, "chapters": 0}
    assert "last_position" not in item

    cid = add_card(client, nid)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")  # 未写完的不算章数
    client.post(f"/api/novels/{nid}/volumes")

    (item,) = client.get("/api/novels").json()
    assert item["progress"] == {"volumes": 1, "cards": 1, "chapters": 1}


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
    (item,) = client.get("/api/novels").json()
    assert item["volume_chapters"] == []
    cid = add_card(client, nid, volume=new_volume(client, nid))
    chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.post(f"/api/novels/{nid}/volumes")
    (item,) = client.get("/api/novels").json()
    assert item["volume_chapters"] == [1, 0]


def test_overview_has_every_field(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client, "总览书")
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert set(out) == {
        "title",
        "created_at",
        "tags",
        "next",
        "world",
        "volumes",
        "loose_cards",
        "changes",
        "usage",
        "lines",
    }
    assert out["title"] == "总览书"
    assert out["next"]["primary"]["target"] == f"#/n/{nid}/node/world"
    assert out["world"] == {"count": 0, "pending": 0, "last_changed": ""}
    assert out["volumes"] == [] and out["loose_cards"] == []  # 新书没有卷，也没有故事卡
    assert out["changes"] == []
    assert out["usage"] == {"today": 0, "total": 0, "by_block": {}}


def test_overview_reflects_work_and_keeps_only_ten_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
    state.append_usage(tmp_path, nid, "写章", "m", 7, 3)
    for i in range(12):
        client.post(f"/api/novels/{nid}/world/entries", json={"kind_id": kinds.PLACE, "name": f"第{i}处"})
    client.put(f"/api/novels/{nid}/volumes/{vol}/outline", json={"body": "卷纲"})
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert out["world"]["count"] == 12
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


def test_error_details_shown_to_the_author_have_no_ids_or_model_hints(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    z, bad = fake_id("zzzz"), "没有的"
    base = f"/api/novels/{nid}"
    card, world = f"{base}/cards", f"{base}/world"
    responses = [
        client.put(f"{world}/entries/{z}", json={"one": "x"}),
        client.put(f"{world}/entries/{bad}", json={"one": "x"}),
        client.put(f"{world}/people/{z}", json={"one": "x"}),
        client.delete(f"{world}/relations/{z}"),
        client.delete(f"{world}/changes/{z}"),
        client.delete(f"{world}/systems/{z}"),
        client.post(f"{world}/decide", json={"verb": "accept", "refs": [f"entry:{z}"]}),
        client.put(f"{base}/volumes/{z}", json={"name": "x"}),
        client.put(f"{base}/volumes/{bad}", json={"name": "x"}),
        client.get(f"{card}/{z}"),
        client.get(f"{base}/volumes/{z}/cards"),
        client.put(f"{card}/{z}/chapters/{z}", json={"title": "t", "body": "b"}),
        client.post(f"{base}/changes/{z[:-1]}/undo"),
        client.post(f"{base}/changes/{'0' * 12}/undo"),
        client.get(f"/api/novels/{'0' * 32}"),
        client.get("/api/novels/NOT-VALID-ID"),
    ]
    for r in responses:
        assert r.status_code in (400, 404), r.request.url
        detail = r.json()["detail"]
        assert not re.search(r"[0-9a-z]{12}", detail), detail
        assert "ref" not in detail.lower() and "重试" not in detail, detail


# ---- 卷与卷纲 ----


def test_volumes_create_list_and_rename(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    first = new_volume(client, nid)
    second = client.post(base).json()["id"]
    assert re.fullmatch(ids.ID_PATTERN, second) and second != first
    assert client.put(f"{base}/{second}", json={"name": " 风起 "}).json() == {"ok": True}
    vols = client.get(base).json()
    assert [(v["id"], v["name"]) for v in vols] == [(first, ""), (second, "风起")]  # 按故事的先后，只有名字没有卷号
    fields = {"id", "name", "has_outline", "cards", "cards_done", "cards_writing", "chapters", "status"}
    assert all(set(v) == fields for v in vols)
    assert client.put(f"{base}/{second}", json={"name": ""}).json() == {"ok": True}  # 空串清除卷名
    assert client.get(base).json()[1]["name"] == ""


def test_volume_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/volumes"
    vol = new_volume(client, nid)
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
    vol = builders.volume(tmp_path, nid)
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
    assert client.post(f"/api/novels/{nid}/changes/{edited['change_id']}/undo").json()["done"]
    assert client.get(url).json()["text"].startswith("# 卷纲")
    assert [c["summary"] for c in recent_changes(client, nid)][-1:] == [f"新建了 outline:{vol}"]  # 第一次是新建


def test_first_outline_creation_can_be_undone_to_nothing(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
    url = f"/api/novels/{nid}/volumes/{vol}/outline"
    change_id = client.put(url, json={"body": "卷纲"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/changes/{change_id}/undo")
    assert client.get(url).json()["text"] == ""
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["has_outline"] is False


def test_outline_on_second_volume_and_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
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
    base = f"/api/novels/{nid}/cards"
    r = client.post(base, json={"body": "# 初遇\n林风遇见陈玄"})  # 不填卷：不属于任何卷
    assert r.status_code == 200
    cid = r.json()["id"]
    assert re.fullmatch(ids.ID_PATTERN, cid) and re.fullmatch(r"[0-9a-f]{12}", r.json()["change_id"])
    (card,) = loose_cards(client, nid)
    assert {k: card[k] for k in ("id", "volume_id", "title", "body", "source")} == {
        "id": cid,
        "volume_id": None,
        "title": "初遇",
        "body": "# 初遇\n林风遇见陈玄",
        "source": "self",
    }
    assert card["created"] and card["preview"]
    assert (card["chapters"], card["partial_chapters"], card["has_new"]) == (0, 0, False)
    assert recent_changes(client, nid)[0]["ref"] == f"card:{cid}"

    vol = new_volume(client, nid)
    other = client.post(base, json={"body": "\n\n## 卷里的卡\n内容", "volume_id": vol}).json()["id"]
    (inside,) = client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()
    assert (inside["id"], inside["volume_id"], inside["title"]) == (other, vol, "卷里的卡")
    assert [c["id"] for c in loose_cards(client, nid)] == [cid]


def test_get_card_gives_story_why_and_body_without_why(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/cards"
    new = "# 卡\n## 核心\n核心句。\n## 故事介绍\n故事。\n## 为什么这样写\n因为。"
    old = "# 旧卡\n只有一段文字"
    a = client.post(base, json={"body": new}).json()["id"]
    b = client.post(base, json={"body": old}).json()["id"]
    got = client.get(f"{base}/{a}").json()
    assert (got["preview"], got["story"], got["why"]) == ("核心句。", "故事。", "因为。")
    assert got["body"] == new and got["body_shown"] == "# 卡\n## 核心\n核心句。\n## 故事介绍\n故事。"
    got = client.get(f"{base}/{b}").json()
    assert (got["story"], got["why"], got["body_shown"]) == ("", "", old)
    assert {c["id"]: c["why"] for c in loose_cards(client, nid)} == {a: "因为。", b: ""}


def test_post_card_can_be_undone_which_deletes_it(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    r = client.post(f"/api/novels/{nid}/cards", json={"body": "# 卡\n正文"}).json()
    assert client.post(f"/api/novels/{nid}/changes/{r['change_id']}/undo").json()["done"]
    assert client.get(card_url(client, nid, r["id"])).status_code == 404
    assert client.get(f"/api/novels/{nid}/shelf").json() == []


def test_post_card_validation(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    base = f"/api/novels/{nid}/cards"
    for blank in ("", "   ", "\n\t"):
        assert client.post(base, json={"body": blank}).status_code == 422, blank
    assert client.post(base, json={}).status_code == 422
    assert client.post(base, json={"body": "x", "volume_id": fake_id("zzzz")}).status_code == 404  # 没有这一卷
    assert client.post(base, json={"body": "x", "volume_id": "7"}).status_code == 400
    assert client.post(base, json={"body": "x", "before_id": fake_id("zzzz")}).status_code == 400  # 那一列里没有它
    assert client.get(f"/api/novels/{nid}/shelf").json() == []  # 被拒的都没有落盘
    assert recent_changes(client, nid) == []


def test_cards_are_listed_in_the_order_they_were_added_and_scoped_to_their_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = new_volume(client, nid)
    for name in ("甲", "乙", "丙", "丁"):
        add_card(client, nid, body=f"卡-{name}", volume=vol)
    second = new_volume(client, nid)
    add_card(client, nid, body="二卷的卡", volume=second)
    add_card(client, nid, body="不在卷里的卡")
    titles = [c["title"] for c in client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()]
    assert titles == ["卡-甲", "卡-乙", "卡-丙", "卡-丁"]
    assert [c["title"] for c in client.get(f"/api/novels/{nid}/volumes/{second}/cards").json()] == ["二卷的卡"]
    assert [v["cards"] for v in client.get(f"/api/novels/{nid}/volumes").json()] == [4, 1]
    assert [c["title"] for c in loose_cards(client, nid)] == ["不在卷里的卡"]
    assert client.get(f"/api/novels/{nid}/volumes/{fake_id('zzzz')}/cards").status_code == 404


def test_card_detail_has_authors_target_words_and_endpoint(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    body = "# 夜宴\n\n村长设宴。\n\n## 章节安排\n1. 入席：主角发现不对\n2. 逃跑"
    cid = add_card(client, nid, body=body)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
    card = client.get(card_url(client, nid, cid)).json()
    assert card["target_words"] == next(t for t in PLAN_GUIDE["targets"] if t["id"] == "chapter")["target_words"]
    assert "chapter_plan" not in card and card["endpoint"] == ""  # 章计划不再从卡纲文字里解析
    assert (card["chapters"], card["partial_chapters"], card["planned_chapters"]) == (1, 1, 0)
    assert card["authors"][0] == {"text": "# 夜宴", "author": "user"} and len(card["authors"]) == 3
    assert card["body"] == body and card["has_new"] is True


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


def test_put_card_updates_text_and_can_be_undone(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="旧")
    r = client.put(card_url(client, nid, cid), json={"body": "# 新标题\n新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["change_id"]
    card = client.get(card_url(client, nid, cid)).json()
    assert (card["title"], card["body"]) == ("新标题", "# 新标题\n新正文")
    assert recent_changes(client, nid)[0]["ref"] == f"card:{cid}"

    assert client.post(f"/api/novels/{nid}/changes/{r.json()['change_id']}/undo").json()["done"]
    assert client.get(card_url(client, nid, cid)).json()["body"] == "旧"


def test_put_card_keeps_source_and_chapters(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.put(card_url(client, nid, cid), json={"body": "# 改了\n新正文"})
    card = client.get(card_url(client, nid, cid)).json()
    assert card["progress"] == "done" and card["source"] == "self" and card["created"] and card["chapters"] == 1


def test_put_card_errors_leave_card_untouched(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid, body="原文")
    assert client.put(card_url(client, nid, fake_id("zzz")), json={"body": "x"}).status_code == 404
    assert client.put(card_url(client, nid, "AB"), json={"body": "x"}).status_code == 400
    for blank in ("", "  "):
        assert client.put(card_url(client, nid, cid), json={"body": blank}).status_code == 422
    assert client.put(card_url(client, nid, cid), json={}).status_code == 422
    assert client.get(card_url(client, nid, cid)).json()["body"] == "原文"
    assert len(recent_changes(client, nid)) == 1  # 只有创建那一条


def test_delete_card_removes_chapters_and_seen(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")["id"]
    client.post(card_url(client, nid, cid, tail="/seen"))
    assert state.get_seen(tmp_path, nid, cid) == {chapter_id}
    assert client.delete(card_url(client, nid, cid)).json() == {"ok": True}
    assert client.get(card_url(client, nid, cid, tail="/chapters")).status_code == 404
    assert client.get(f"/api/novels/{nid}/shelf").json() == []
    assert state.get_seen(tmp_path, nid, cid) == set()
    with pytest.raises(NotFound):
        chapterstore.find_chapter(tmp_path, nid, chapter_id)
    assert client.delete(card_url(client, nid, cid)).status_code == 404
    assert client.delete(card_url(client, nid, "AB")).status_code == 400


def test_seen_controls_has_new(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    list_url = f"/api/novels/{nid}/shelf"
    a = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    b = chapterstore.add_card_chapter(tmp_path, nid, cid, "二", "正文")["id"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "三", "半截")  # 未写完的不算新章
    assert client.get(list_url).json()[0]["has_new"] is True
    assert client.post(card_url(client, nid, cid, tail="/seen")).json() == {
        "ok": True
    }  # 没有请求体：现有写完的章都算看过
    assert state.get_seen(tmp_path, nid, cid) == {a, b}
    assert client.get(list_url).json()[0]["has_new"] is False
    assert client.get(card_url(client, nid, cid)).json()["has_new"] is False
    chapterstore.add_card_chapter(tmp_path, nid, cid, "四", "正文")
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
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/seen")
    assert client.post(url).json() == {"ok": True}
    assert state.get_seen(tmp_path, nid, cid) == set()
    done = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    client.post(url)
    assert state.get_seen(tmp_path, nid, cid) == {done}


def test_seen_also_marks_the_card_as_entered_and_the_list_carries_it(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    list_url = f"/api/novels/{nid}/shelf"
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
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    assert client.get(url).json() == []
    first_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "第一段\n\n第二段")["id"]
    second_id = chapterstore.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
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
    cid = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "原文")["id"]
    ref = f"chapter:{chapter_id}"
    changes.apply_write(tmp_path, nid, ref, mdsections.chapter_text("第一章", "AI 的正文"), "ai")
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


def test_put_chapter_edits_records_and_undoes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "旧题", "旧正文")["id"]
    url = card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")
    r = client.put(url, json={"title": "新题", "body": "新正文"})
    assert r.status_code == 200 and r.json()["ok"] is True
    (chapter,) = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"], chapter["partial"]) == ("新题", "新正文", False)
    assert recent_changes(client, nid)[0]["ref"] == f"chapter:{chapter_id}"
    assert client.post(f"/api/novels/{nid}/changes/{r.json()['change_id']}/undo").json()["done"]
    (chapter,) = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (chapter["title"], chapter["body"]) == ("旧题", "旧正文")


def test_put_chapter_rejects_partial_missing_and_bad_input(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    first = chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")["id"]
    partial = chapterstore.write_chapter_partial(tmp_path, nid, cid, "第二章", "半截")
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
    cid = add_card(client, nid)
    ids = [chapterstore.add_card_chapter(tmp_path, nid, cid, t, f"{t}的正文")["id"] for t in ("一", "二", "三")]
    for chapter_id in ids:  # 三章都改过：有作者标记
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
    assert state.get_seen(tmp_path, nid, cid) == {ids[0], ids[2]}
    assert len(recent_changes(client, nid)) == changes_before  # 删除不记改动、不能撤销
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{ids[1]}")).status_code == 404  # 删过了


def test_delete_chapter_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    other = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzzz')}")).status_code == 404
    assert client.delete(card_url(client, nid, cid, tail="/chapters/1")).status_code == 400  # 形状不对
    assert client.delete(card_url(client, nid, other, tail=f"/chapters/{chapter_id}")).status_code == 404  # 别的卡的章
    assert client.delete(card_url(client, nid, fake_id("zzz"), tail=f"/chapters/{chapter_id}")).status_code == 404
    assert client.delete(card_url(client, nid, "AB", tail=f"/chapters/{chapter_id}")).status_code == 400
    assert [c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, cid)] == [chapter_id]


def test_delete_chapter_is_refused_while_the_card_is_being_written(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    svc = client.app.state.service
    handle = builders.busy_card(svc, nid, cid)
    r = client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}"))
    assert r.status_code == 400 and "正在写" in r.json()["detail"]
    assert [c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, cid)] == [chapter_id]
    handle.close()
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")).json() == {"ok": True}


# ---- 撤销 ----


def test_undo_unknown_repeat_and_stale(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid, "风起")
    url = f"/api/novels/{nid}/volumes/{vol}/outline"
    text = lambda: client.get(url).json()["text"]  # noqa: E731
    assert client.post(f"/api/novels/{nid}/changes/{'a' * 12}/undo").status_code == 404
    first = client.put(url, json={"body": "一"}).json()["change_id"]
    second = client.put(url, json={"body": "二"}).json()["change_id"]
    asked = client.post(f"/api/novels/{nid}/changes/{first}/undo").json()  # 之后又被改过：先说会丢什么，不动
    assert asked["done"] is False and "风起" in asked["lost"][0]["name"] and text() == "二"
    assert client.post(f"/api/novels/{nid}/changes/{second}/undo").status_code == 200
    assert client.post(f"/api/novels/{nid}/changes/{second}/undo").status_code == 400  # 撤销过的不能再撤
    assert client.post(f"/api/novels/{nid}/changes/{first}/undo").json()["done"]  # 现在轮到它了
    assert text() == ""
    assert client.post(f"/api/novels/{nid}/changes/{first}/redo").json()["done"]
    assert text() == "一"
    assert client.post(f"/api/novels/{'0' * 32}/changes/{first}/undo").status_code == 404


def test_undo_is_logged_in_recent_changes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
    change_id = client.put(f"/api/novels/{nid}/volumes/{vol}/outline", json={"body": "一"}).json()["change_id"]
    client.post(f"/api/novels/{nid}/changes/{change_id}/undo")
    assert recent_changes(client, nid)[0]["summary"] == f"撤销：新建了 outline:{vol}"


# ---- 旧路由 ----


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
    cid, (planned,) = planned_card(client, nid, tasks=("入席",))
    done = chapterstore.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")["id"]
    law = builders.entry(tmp_path, nid, kinds.LAW, "天黑关门")
    chapterstore.update_chapter(tmp_path, nid, cid, planned, {"needs": [law], "end_state": "停在门口"})
    first, second = client.get(card_url(client, nid, cid, tail="/chapters")).json()
    assert (first["id"], first["status"], first["partial"]) == (planned, "planned", False)
    assert first["authors"] == [] and (first["title"], first["body"]) == ("", "")
    assert first["task"] == "入席" and first["end_state"] == "停在门口"
    assert first["needs"] == [{"ref": law, "name": "天黑关门"}]
    assert (second["id"], second["status"], second["task"]) == (done, "done", "") and second["authors"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "第三章", "半截")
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
    for _ in range(chapterstore.MAX_CHAPTERS - 1):
        assert client.post(url, json={"task": "再来一章"}).status_code == 200
    over = client.post(url, json={"task": "多了"})
    assert over.status_code == 400 and "最多" in over.json()["detail"]
    assert client.post(card_url(client, nid, fake_id("zzz"), tail="/chapters"), json={}).status_code == 404


def test_put_chapter_plan_edits_fields_and_rejects_bad_ones(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
    cid, (first, second) = planned_card(client, nid)
    url = card_url(client, nid, cid, tail=f"/chapters/{first}/plan")
    withheld = [{"name": "蕾亚", "type": "人物", "keywords": ["蕾亚"]}]
    law = builders.entry(tmp_path, nid, kinds.LAW)
    body = {"task": "新任务", "end_state": "新章末", "needs": [law], "withheld": withheld}
    assert client.put(url, json=body).json() == {"ok": True}
    got = client.get(card_url(client, nid, cid, tail="/plan")).json()["chapters"][0]
    assert (got["task"], got["end_state"], got["needs"], got["withheld"]) == (
        "新任务",
        "新章末",
        [law],
        withheld,
    )
    assert client.put(url, json={"summary": "摘要"}).status_code == 200  # 没给的字段不动
    assert client.get(card_url(client, nid, cid, tail="/plan")).json()["chapters"][0]["task"] == "新任务"
    assert client.put(url, json={"bundle": {"x": 1}}).status_code == 422  # 快照、检测结果不开放
    assert client.put(url, json={"check": {"x": 1}}).status_code == 422
    assert client.put(url, json={"needs": [f"entry:{fake_id('zzzz')}"]}).status_code == 404  # 设定不存在
    assert client.put(url, json={"needs": ["outline:" + vol]}).status_code == 400  # 只能是设定、人物、力量体系
    assert client.put(url, json={"task": "字" * 501}).status_code == 400
    assert client.put(url, json={"withheld": [{"name": "x"}]}).status_code == 400
    assert client.put(card_url(client, nid, cid, tail=f"/chapters/{fake_id('zzz')}/plan"), json={}).status_code == 404
    other = add_card(client, nid)
    assert client.put(card_url(client, nid, other, tail=f"/chapters/{second}/plan"), json={}).status_code == 404
    chapterstore.add_card_chapter(tmp_path, nid, cid, "写完的", "正文")
    done = chapterstore.read_card_chapters(tmp_path, nid, cid)[0]["id"]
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
    handle = builders.busy_card(svc, nid, cid)
    for method, tail, body in calls:
        r = client.request(method, card_url(client, nid, cid, tail=tail), json=body)
        assert r.status_code == 400 and "正在写" in r.json()["detail"], (method, tail)
    assert client.get(card_url(client, nid, cid, tail="/plan")).status_code == 200  # 读不受影响
    handle.close()
    for method, tail, body in calls:
        assert client.request(method, card_url(client, nid, cid, tail=tail), json=body).status_code == 200, (
            method,
            tail,
        )
    assert len(recent_changes(client, nid)) == logged
    other = add_card(client, nid)  # 别的卡不受影响
    handle = builders.busy_card(svc, nid, cid)
    assert client.post(card_url(client, nid, other, tail="/chapters"), json={}).status_code == 200
    handle.close()


def test_bundle_of_a_planned_chapter_is_assembled_now_and_of_a_written_one_is_the_snapshot(
    tmp_path, tmp_path_factory, monkeypatch
):
    library = tmp_path_factory.mktemp("skill_lib")
    write_skill(library, "入席怎么写")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, second) = planned_card(client, nid, tasks=("入席", "逃跑"))
    chapterstore.update_chapter(tmp_path, nid, cid, first, {"end_state": "停在门口"})
    bundle_url = card_url(client, nid, cid, tail=f"/chapters/{first}/bundle")
    preview = client.get(bundle_url).json()
    assert preview["source"] == "preview" and preview["is_last"] is False
    assert "preview" not in preview and "preview_note" not in preview  # 预览和真写用同一份检索，没有「不含…」的说明
    assert "一张卡的第一章" in preview["derived_switches"]
    assert preview["skill_names"] == ["入席怎么写"]  # 技巧标题列表（B14：预览里就有，和真写一致）
    assert "写作技巧" in [s["title"] for s in preview["sections"]]
    sections = {s["key"]: s["text"] for s in preview["sections"]}
    assert sections["task"] == "入席" and sections["end_state"] == "停在门口" and "endpoint" not in sections
    # 写完的章给开写时存下的那一份，不事后重拼
    snapshot = {
        "sections": [{"key": "task", "title": "本章任务", "text": "当时发的"}],
        "withheld": [],
        "is_last": False,
    }
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "半", "半截", chapter_id=first)
    chapterstore.update_chapter(tmp_path, nid, cid, first, {"bundle": snapshot, "task": "后来改的任务"})
    assert client.get(bundle_url).json() == {**snapshot, "source": "snapshot"}  # 写到一半的也是快照
    chapterstore.finish_chapter(tmp_path, nid, cid, first, "标题", "正文")
    assert client.get(bundle_url).json() == {**snapshot, "source": "snapshot"}
    # 这个功能之前写的章没有快照；找不到的章、别的卡的章
    old = chapterstore.add_card_chapter(tmp_path, nid, cid, "旧章", "正文")["id"]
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


def _ai_chapter(tmp_path, client, body="甲段\n\n乙段"):
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "旧章名", "原文")["id"]
    changes.apply_write(tmp_path, nid, f"chapter:{chapter_id}", mdsections.chapter_text("旧章名", body), "ai")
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
    old = [{"h": authors._hash(p), "a": "ai"} for p in ("# 旧章名", "甲段", "乙段")]  # 旧版本：标题也记了一段
    with novels.session(tmp_path, nid) as s:
        marks.put(s, ref, old)
    assert [(a["text"], a["author"]) for a in read()["authors"]] == [("甲段", "ai"), ("乙段", "ai")]
    client.put(url, json={"title": "新章名", "body": "甲段\n\n乙段"})
    assert [a["author"] for a in read()["authors"]] == ["ai", "ai"]
    assert [m["a"] for m in all_marks(tmp_path, nid)[ref]] == ["ai", "ai"]


def test_skill_switch_list_is_served(tmp_path):
    client = make_client(tmp_path)
    assert "打斗戏" in client.get("/api/skill-switches").json()


# ---- 书下那一列：卡和卷混排、升格、撤销升格、删卷、挪动 ----


def _shelf(client, nid):
    return [(x["kind"], x["id"]) for x in client.get(f"/api/novels/{nid}/shelf").json()]


def test_shelf_lists_loose_cards_and_volumes_in_story_order_with_card_counts(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    first = add_card(client, nid, body="# 甲\n正文")
    vol = new_volume(client, nid)
    inner = add_card(client, nid, body="# 乙\n正文", volume=vol)
    chapterstore.add_card_chapter(tmp_path, nid, inner, "一", "正文")

    got = client.get(f"/api/novels/{nid}/shelf").json()

    assert [(x["kind"], x["id"]) for x in got] == [("card", first), ("volume", vol)]
    assert (got[0]["title"], got[0]["chapters"], got[0]["progress"]) == ("甲", 0, "not_started")
    assert [(c["id"], c["chapters"], c["progress"]) for c in got[1]["cards"]] == [(inner, 1, "done")]
    assert client.get(f"/api/novels/{nid}/overview").json()["loose_cards"][0]["id"] == first
    assert client.get(f"/api/novels/{'0' * 32}/shelf").status_code == 404


def test_promote_then_demote_puts_the_card_back_where_it_was(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    a, b, c = (add_card(client, nid, body=f"# {name}\n正文") for name in "甲乙丙")
    chapter = chapterstore.add_card_chapter(tmp_path, nid, b, "一", "正文")["id"]

    made = client.post(card_url(client, nid, b, "/promote"), json={"name": "升出来的卷"}).json()["volume_id"]

    assert _shelf(client, nid) == [("card", a), ("volume", made), ("card", c)]
    assert client.get(card_url(client, nid, b)).json()["volume_id"] == made
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["name"] == "升出来的卷"
    assert client.post(card_url(client, nid, b, "/promote")).status_code == 400  # 已经在一卷里

    assert client.post(f"/api/novels/{nid}/volumes/{made}/demote", json={"confirm": True}).json() == {"card_id": b}

    assert _shelf(client, nid) == [("card", a), ("card", b), ("card", c)]
    assert client.get(f"/api/novels/{nid}/volumes").json() == []
    assert [x["id"] for x in client.get(card_url(client, nid, b, "/chapters")).json()] == [chapter]


def test_demote_is_refused_unless_the_volume_has_exactly_one_card(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = new_volume(client, nid)
    url = f"/api/novels/{nid}/volumes/{vol}/demote"
    assert client.post(url).status_code == 400  # 空卷
    add_card(client, nid, volume=vol)
    add_card(client, nid, volume=vol)
    refused = client.post(url)
    assert refused.status_code == 400 and "恰好一张" in refused.json()["detail"]
    assert client.post(f"/api/novels/{nid}/volumes/{fake_id('zzzz')}/demote").status_code == 404
    assert len(client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()) == 2


def test_delete_volume_takes_its_cards_and_chapter_files_and_stops_nothing_else(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    kept = add_card(client, nid)
    vol = new_volume(client, nid)
    gone = add_card(client, nid, volume=vol)
    chapter = chapterstore.add_card_chapter(tmp_path, nid, gone, "一", "正文")["id"]
    file = tmp_path / nid / "chapters" / f"{chapter}.md"

    assert client.delete(f"/api/novels/{nid}/volumes/{vol}").json() == {"ok": True}

    assert _shelf(client, nid) == [("card", kept)]
    assert client.get(card_url(client, nid, gone)).status_code == 404 and not file.exists()
    assert client.delete(f"/api/novels/{nid}/volumes/{vol}").status_code == 404


def test_move_reorders_the_shelf_and_moves_a_card_into_and_out_of_a_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    a, b = add_card(client, nid), add_card(client, nid)
    vol = new_volume(client, nid)
    move = f"/api/novels/{nid}/shelf/move"

    assert client.post(move, json={"id": vol, "before_id": a}).json() == {"ok": True}
    assert _shelf(client, nid) == [("volume", vol), ("card", a), ("card", b)]
    assert client.post(move, json={"id": b, "volume_id": vol}).status_code == 200
    assert [c["id"] for c in client.get(f"/api/novels/{nid}/volumes/{vol}/cards").json()] == [b]
    assert client.post(move, json={"id": b, "before_id": a}).status_code == 200
    assert _shelf(client, nid) == [("volume", vol), ("card", b), ("card", a)]
    assert client.post(move, json={"id": vol, "volume_id": vol}).status_code == 400  # 卷不能放进卷
    assert client.post(move, json={"id": fake_id("zzz")}).status_code == 404


def test_new_volume_can_be_named_and_placed_before_something(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    card = add_card(client, nid)
    vol = client.post(f"/api/novels/{nid}/volumes", json={"name": "序卷", "before_id": card}).json()["id"]
    assert _shelf(client, nid) == [("volume", vol), ("card", card)]
    assert client.get(f"/api/novels/{nid}/volumes").json()[0]["name"] == "序卷"


def test_suggestions_cover_the_whole_book_or_one_volume(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = new_volume(client, nid)
    loose, inner = cardstore.new_card_id(tmp_path, nid), cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, loose, "# 书下的建议\n正文", source="ai", pending="new")
    shelf.add_card(tmp_path, nid, inner, "# 卷里的建议\n正文", source="ai", pending="new", volume_id=vol)
    base = f"/api/novels/{nid}/suggestions"
    assert {x["card_id"] for x in client.get(base).json()} == {loose, inner}
    assert [x["card_id"] for x in client.get(base, params={"volume": vol}).json()] == [inner]
    assert client.get(base, params={"volume": fake_id("zzzz")}).status_code == 404


def test_demote_over_http_asks_for_confirmation_before_dropping_the_outline(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    card = add_card(client, nid)
    vol = client.post(card_url(client, nid, card, "/promote")).json()["volume_id"]
    assert client.put(f"/api/novels/{nid}/volumes/{vol}/outline", json={"body": "卷纲正文"}).status_code == 200
    url = f"/api/novels/{nid}/volumes/{vol}/demote"

    refused = client.post(url)
    assert refused.status_code == 400 and "卷纲" in refused.json()["detail"] and "找不回来" in refused.json()["detail"]
    assert client.post(url, json={"confirm": False}).status_code == 400
    assert client.get(f"/api/novels/{nid}/volumes/{vol}/outline").json()["text"] == "卷纲正文"

    assert client.post(url, json={"confirm": True}).json() == {"card_id": card}
    assert _shelf(client, nid) == [("card", card)]
