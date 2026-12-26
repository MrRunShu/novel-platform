import re

import builders
import pytest
from conftest import all_marks, fake_id, make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import NotFound
from novel_platform.storage import (
    authors,
    changes,
    chapterstore,
    ids,
    kinds,
    marks,
    mdsections,
    novels,
    state,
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
        ("POST", "chapters/review"),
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
    for path in ("/", "/index.html", "/css/ui/tokens.css"):
        r = c.get(path)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    etag = r.headers["ETag"]
    r304 = c.get("/css/ui/tokens.css", headers={"If-None-Match": etag})
    assert r304.status_code == 304 and r304.headers["Cache-Control"] == "no-cache"
    assert c.get("/api/novels").status_code == 200


# ---- 书架、总览、继续上次 ----


def new_novel(client, title="书"):
    return client.post("/api/novels", json={"title": title}).json()["novel_id"]


def new_volume(client, nid):
    return client.post(f"/api/novels/{nid}/volumes", json={"premise": "这一卷讲什么"}).json()["id"]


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


def volumes_of(client, nid):
    """书下那一列里的卷，带各自的卡。"""
    return [x for x in client.get(f"/api/novels/{nid}/shelf").json() if x["kind"] == "volume"]


def chapters_of(client, nid, cid):
    root, every = client.app.state.service.root, chapterstore.CHAPTER_STATUSES
    return chapterstore.read_card_chapters(root, nid, cid, statuses=every)


def recent_changes(client, nid):
    return changes.read_changes(client.app.state.service.root, nid)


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
    builders.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    builders.write_partial(tmp_path, nid, cid, "第二章", "半截")  # 未写完的不算章数
    client.post(f"/api/novels/{nid}/volumes", json={"premise": "这一卷讲什么"})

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
    builders.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.post(f"/api/novels/{nid}/volumes", json={"premise": "这一卷讲什么"})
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
        "words",
        "usage",
        "lines",
    }
    assert out["title"] == "总览书"
    assert out["next"]["kind"] == "world" and out["next"]["target"] == "page:world"
    assert out["world"] == {"count": 0, "pending": 0, "last_changed": ""}
    assert out["usage"] == {"today": 0, "total": 0, "by_task": {}}


def test_overview_reflects_work(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid)
    state.append_usage(tmp_path, nid, "写章", "m", 7, 3, task="writing")
    for i in range(12):
        client.post(f"/api/novels/{nid}/world/entries", json={"kind_id": kinds.PLACE, "name": f"第{i}处"})
    change_id = client.put(f"/api/novels/{nid}/volumes/{vol}", json={"premise": "卷纲"}).json()["change_id"]
    out = client.get(f"/api/novels/{nid}/overview").json()
    assert out["world"]["count"] == 12
    assert out["usage"]["total"] == 10 and out["usage"]["by_task"] == {"writing": 10}
    assert out["next"]["kind"] == "first_card"
    [latest] = recent_changes(client, nid)[:1]
    assert latest["ref"] == f"volume:{vol}" and latest["who"] == "user"  # 新到旧
    assert latest["change_id"] == change_id
    client.post(f"/api/novels/{nid}/changes/{change_id}/undo")
    assert recent_changes(client, nid)[0]["summary"] == "撤销：改了卷纲"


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
        client.get(f"{base}/volumes/{z}"),
        client.put(f"{card}/{z}/chapters/{z}/outline", json={"title": "t"}),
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
    second = client.post(base, json={"premise": "二"}).json()["id"]
    assert re.fullmatch(ids.ID_PATTERN, second) and second != first
    assert client.put(f"{base}/{second}", json={"name": " 风起 "}).json()["change_id"]
    assert [(v["id"], v["name"]) for v in volumes_of(client, nid)] == [(first, ""), (second, "风起")]  # 按故事的先后
    assert client.put(f"{base}/{second}", json={"name": ""}).json()["change_id"]  # 空串清除卷名
    assert volumes_of(client, nid)[1]["name"] == ""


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
    assert client.put(f"{base}/{vol}", json={"premise": " "}).status_code == 400  # 梗概不能清空
    assert client.post(base, json={"name": "没有梗概"}).status_code == 422
    assert volumes_of(client, nid)[0]["name"] == ""
    assert client.post(f"/api/novels/{'0' * 32}/volumes", json={"premise": "x"}).status_code == 404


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
    assert (card["chapters"], card["partial_chapters"], card["planned_chapters"]) == (0, 0, 0)
    assert recent_changes(client, nid)[0]["ref"] == f"card:{cid}"

    vol = new_volume(client, nid)
    other = client.post(base, json={"body": "\n\n## 卷里的卡\n内容", "volume_id": vol}).json()["id"]
    [inside] = volumes_of(client, nid)[0]["cards"]
    assert (inside["id"], inside["volume_id"], inside["title"]) == (other, vol, "卷里的卡")
    assert [c["id"] for c in loose_cards(client, nid)] == [cid]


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
    titles = [[c["title"] for c in v["cards"]] for v in volumes_of(client, nid)]
    assert titles == [["卡-甲", "卡-乙", "卡-丙", "卡-丁"], ["二卷的卡"]]
    assert [c["title"] for c in loose_cards(client, nid)] == ["不在卷里的卡"]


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
    builders.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")
    client.put(card_url(client, nid, cid), json={"body": "# 改了\n新正文"})
    [card] = loose_cards(client, nid)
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


def test_delete_card_removes_its_chapters(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")["id"]
    assert client.delete(card_url(client, nid, cid)).json() == {"ok": True}
    assert client.get(card_url(client, nid, cid, tail="/route")).status_code == 404
    assert client.get(f"/api/novels/{nid}/shelf").json() == []
    with pytest.raises(NotFound):
        chapterstore.read_chapter(tmp_path, nid, chapter_id)
    assert client.delete(card_url(client, nid, cid)).status_code == 404
    assert client.delete(card_url(client, nid, "AB")).status_code == 400


# ---- 章 ----


def _authors(root, nid, chapter_id):
    """这一章每段正文是谁写的 [(文字, 谁)]。"""
    got = chapterstore.read_chapter(root, nid, chapter_id)
    text = mdsections.chapter_text(got["title"], got["body"])
    return [(x["text"], x["author"]) for x in authors.paragraph_authors(root, nid, f"chapter:{chapter_id}", text)]


def test_chapter_authors_follow_ai_writes(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "第一章", "原文")["id"]
    ref = f"chapter:{chapter_id}"
    changes.apply_write(tmp_path, nid, ref, mdsections.chapter_text("第一章", "AI 的正文"), "ai")
    changes.apply_write(tmp_path, nid, ref, mdsections.chapter_text("第一章", "AI 的正文\n\n我加的"), "user")
    assert _authors(tmp_path, nid, chapter_id) == [
        ("AI 的正文", "ai"),
        ("我加的", "user"),
    ]


# ---- 删章 ----


def test_delete_chapter_removes_everything_about_it_and_later_chapters_move_up(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    ids = [builders.add_card_chapter(tmp_path, nid, cid, t, f"{t}的正文")["id"] for t in ("一", "二", "三")]
    for chapter_id in ids:  # 三章都改过：有作者标记
        changes.apply_write(tmp_path, nid, f"chapter:{chapter_id}", "# 改\n\n改后的正文", "user")
    changes_before = len(recent_changes(client, nid))

    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{ids[1]}")).json() == {"ok": True}

    assert not (tmp_path / nid / "chapters" / f"{ids[1]}.md").exists()
    listed = chapters_of(client, nid, cid)
    assert [(c["id"], c["position"]) for c in listed] == [(ids[0], 1), (ids[2], 2)]  # 后面的章前移一位，id 不变
    marks = all_marks(tmp_path, nid)
    assert f"chapter:{ids[1]}" not in marks and {f"chapter:{ids[0]}", f"chapter:{ids[2]}"} <= set(marks)
    assert len(recent_changes(client, nid)) == changes_before  # 删除不记改动、不能撤销
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{ids[1]}")).status_code == 404  # 删过了


def test_delete_chapter_errors(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    other = add_card(client, nid)
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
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
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    svc = client.app.state.service
    handle = builders.busy_card(svc, nid, cid)
    r = client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}"))
    assert r.status_code == 409 and "正在写" in r.json()["detail"]
    assert [c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, cid)] == [chapter_id]
    handle.close()
    assert client.delete(card_url(client, nid, cid, tail=f"/chapters/{chapter_id}")).json() == {"ok": True}


# ---- 撤销 ----


def test_undo_unknown_repeat_and_stale(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    vol = builders.volume(tmp_path, nid, "风起")
    url = f"/api/novels/{nid}/volumes/{vol}"
    text = lambda: client.get(url).json()["ending"]["text"]  # noqa: E731
    assert client.post(f"/api/novels/{nid}/changes/{'a' * 12}/undo").status_code == 404
    first = client.put(url, json={"ending": "一"}).json()["change_id"]
    second = client.put(url, json={"ending": "二"}).json()["change_id"]
    asked = client.post(f"/api/novels/{nid}/changes/{first}/undo").json()  # 之后又被改过：先说会丢什么，不动
    assert asked["done"] is False and "风起" in asked["lost"][0]["name"] and text() == "二"
    assert client.post(f"/api/novels/{nid}/changes/{second}/undo").status_code == 200
    assert client.post(f"/api/novels/{nid}/changes/{second}/undo").status_code == 400  # 撤销过的不能再撤
    assert client.post(f"/api/novels/{nid}/changes/{first}/undo").json()["done"]  # 现在轮到它了
    assert text() == ""
    assert client.post(f"/api/novels/{nid}/changes/{first}/redo").json()["done"]
    assert text() == "一"
    assert client.post(f"/api/novels/{'0' * 32}/changes/{first}/undo").status_code == 404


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


# ---- 待写章、章纲 ----


def planned_card(client, nid, tasks=("入席", "逃跑")):
    """一张带待写章的卡：返回 (卡 id, [章 id])。"""
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    return cid, [client.post(url, json={"story": task}).json()["id"] for task in tasks]


def test_chapter_list_has_planned_chapters_and_never_says_where_a_chapter_stops(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    planned = builders.planned_chapter(tmp_path, nid, cid, story="这一章要让他入席。", title="入席", end_state="门口")
    done = builders.add_card_chapter(tmp_path, nid, cid, "第一章", "正文")["id"]
    first, second = client.get(card_url(client, nid, cid, tail="/route")).json()["chapters"]
    assert (first["id"], first["status"], first["title"]) == (planned, "planned", "入席")
    assert first["story"] == "这一章要让他入席。" and (second["id"], second["status"]) == (done, "done")
    pages = [client.get(f"/api/novels/{nid}/chapters/{x}").json() for x in (planned, done)]
    assert [x["body"] for x in pages] == ["", "正文"]
    for page in (first, second, *pages):
        assert "end_state" not in page and "门口" not in str(page)


def test_the_author_adds_and_edits_a_chapter_and_each_can_be_undone(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/chapters")
    steps = builders.steps(tmp_path, nid, cid, "桥断了", "上了船")
    made = client.post(url, json={"title": "断桥", "story": "桥断了。", "step_ids": steps[:1]}).json()
    outline = f"{url}/{made['id']}/outline"
    change = client.put(outline, json={"story": "桥断了，他得找船。"}).json()["change_id"]

    def read():
        [chapter] = client.get(card_url(client, nid, cid, tail="/route")).json()["chapters"]
        return chapter["title"], chapter["story"], chapter["step_ids"]

    assert read() == ("断桥", "桥断了，他得找船。", steps[:1])  # 没给的不动
    assert client.post(f"/api/novels/{nid}/changes/{change}/undo").json()["done"]
    assert read()[1] == "桥断了。"
    assert client.put(outline, json={"story": "字" * 2001, "title": "新名"}).status_code == 400
    assert client.put(outline, json={"title": "新名", "step_ids": ["nosuchstep00"]}).status_code == 404
    assert read() == ("断桥", "桥断了。", steps[:1])  # 有一样不行就都不改
    assert client.put(outline, json={"end_state": "门口"}).status_code == 422
    assert client.put(f"{url}/{fake_id('zzz')}/outline", json={}).status_code == 404
    other = add_card(client, nid)
    assert client.put(card_url(client, nid, other, tail=f"/chapters/{made['id']}/outline"), json={}).status_code == 404


def test_renaming_a_written_chapter_keeps_its_text(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    done = builders.add_card_chapter(tmp_path, nid, cid, "旧名", "正文\n\n第二段")["id"]
    client.put(
        card_url(client, nid, cid, tail=f"/chapters/{done}/outline"), json={"title": "新名", "story": "讲了什么"}
    )
    got = chapterstore.read_chapter(tmp_path, nid, done)
    assert (got["title"], got["body"], got["status"]) == ("新名", "正文\n\n第二段", "done")
    assert (tmp_path / nid / "chapters" / f"{done}.md").read_text(encoding="utf-8").startswith("# 新名\n\n正文")


def test_structure_writes_are_refused_while_the_card_is_being_written(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid, (first, _) = planned_card(client, nid)
    [step] = builders.steps(tmp_path, nid, cid, "桥断了")
    calls = [
        ("POST", "/chapters", {"story": "加"}),
        ("PUT", f"/chapters/{first}/outline", {"story": "改"}),
        ("POST", "/steps", {"event": "上了船"}),
        ("PUT", f"/steps/{step}", {"event": "桥塌了"}),
        ("DELETE", f"/steps/{step}", None),
    ]
    with builders.busy_card(client.app.state.service, nid, cid):
        for method, tail, body in calls:
            r = client.request(method, card_url(client, nid, cid, tail=tail), json=body)
            assert r.status_code == 409 and "正在写" in r.json()["detail"], (method, tail)
        assert client.get(card_url(client, nid, cid, tail="/route")).status_code == 200  # 读不受影响
        other = add_card(client, nid)  # 别的卡不受影响
        assert client.post(card_url(client, nid, other, tail="/chapters"), json={}).status_code == 200
    for method, tail, body in calls:
        assert client.request(method, card_url(client, nid, cid, tail=tail), json=body).status_code == 200, tail


def test_steps_can_be_added_changed_deleted_and_undone(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    cid = add_card(client, nid)
    url = card_url(client, nid, cid, tail="/steps")
    first = client.post(url, json={"event": "桥断了"}).json()["id"]
    client.post(url, json={"event": "上了船", "choice": "付钱", "done": True, "result": "过河"})
    client.put(f"{url}/{first}", json={"choice": "找船家"})

    def events():
        got = client.get(card_url(client, nid, cid, tail="/route")).json()
        return [(x["event"], x["choice"]) for x in got["steps"]]

    assert events() == [("桥断了", "找船家"), ("上了船", "付钱")]
    gone = client.delete(f"{url}/{first}").json()["change_id"]
    assert events() == [("上了船", "付钱")]
    assert client.post(f"/api/novels/{nid}/changes/{gone}/undo").json()["done"] and len(events()) == 2
    assert client.post(url, json={"nope": 1}).status_code == 422
    other = add_card(client, nid)
    assert client.delete(card_url(client, nid, other, tail=f"/steps/{first}")).status_code == 404


def _ai_chapter(tmp_path, body="甲段\n\n乙段"):
    """AI 写好的一章；edit 是作者整章改过，read 是现在每段是谁写的。"""
    nid = novels.create(tmp_path, "书")
    cid = builders.card(tmp_path, nid)
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "旧章名", "原文")["id"]
    ref = f"chapter:{chapter_id}"
    changes.apply_write(tmp_path, nid, ref, mdsections.chapter_text("旧章名", body), "ai")

    def edit(title, text):
        changes.apply_write(tmp_path, nid, ref, mdsections.chapter_text(title, text), "user")

    return nid, ref, edit, lambda: _authors(tmp_path, nid, chapter_id)


def test_rename_chapter_only_keeps_authors(tmp_path):
    _, _, edit, read = _ai_chapter(tmp_path)
    edit("新章名", "甲段\n\n乙段")
    assert read() == [("甲段", "ai"), ("乙段", "ai")]


def test_edit_one_paragraph_marks_only_it(tmp_path):
    _, _, edit, read = _ai_chapter(tmp_path)
    edit("旧章名", "甲段\n\n乙段改")
    assert read() == [("甲段", "ai"), ("乙段改", "user")]


def test_rename_and_edit_body_title_does_not_matter(tmp_path):
    _, _, edit, read = _ai_chapter(tmp_path)
    edit("新章名", "甲段改\n\n乙段")
    assert read() == [("甲段改", "user"), ("乙段", "ai")]


def test_old_marks_with_title_still_read_and_realign(tmp_path):
    nid, ref, edit, read = _ai_chapter(tmp_path)
    old = [{"h": authors._hash(p), "a": "ai"} for p in ("# 旧章名", "甲段", "乙段")]  # 旧版本：标题也记了一段
    with novels.session(tmp_path, nid) as s:
        marks.put(s, ref, old)
    assert read() == [("甲段", "ai"), ("乙段", "ai")]
    edit("新章名", "甲段\n\n乙段")
    assert [who for _, who in read()] == ["ai", "ai"]
    assert [m["a"] for m in all_marks(tmp_path, nid)[ref]] == ["ai", "ai"]


# ---- 书下那一列：卡和卷混排、升格、撤销升格、删卷、挪动 ----


def _shelf(client, nid):
    return [(x["kind"], x["id"]) for x in client.get(f"/api/novels/{nid}/shelf").json()]


def test_shelf_lists_loose_cards_and_volumes_in_story_order_with_card_counts(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    first = add_card(client, nid, body="# 甲\n正文")
    vol = new_volume(client, nid)
    inner = add_card(client, nid, body="# 乙\n正文", volume=vol)
    builders.add_card_chapter(tmp_path, nid, inner, "一", "正文")

    got = client.get(f"/api/novels/{nid}/shelf").json()

    assert [(x["kind"], x["id"]) for x in got] == [("card", first), ("volume", vol)]
    assert (got[0]["title"], got[0]["chapters"], got[0]["progress"]) == ("甲", 0, "not_started")
    assert [(c["id"], c["chapters"], c["progress"]) for c in got[1]["cards"]] == [(inner, 1, "done")]
    assert client.get(f"/api/novels/{'0' * 32}/shelf").status_code == 404


def promote(client, root, nid, card, name="") -> str:
    """升级，不等 AI 写卷纲；返回新卷。"""
    job = client.post(card_url(client, nid, card, "/promote"), json={"name": name, "mode": "plain"}).json()["job"]
    assert client.app.state.service.jobs.wait(job["id"], 20)
    return client.app.state.service.jobs.read(nid, job["id"])["detail"]["volume_id"]


def test_promote_then_demote_puts_the_card_back_where_it_was(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    a, b, c = (add_card(client, nid, body=f"# {name}\n正文") for name in "甲乙丙")
    chapter = builders.add_card_chapter(tmp_path, nid, b, "一", "正文")["id"]

    made = promote(client, tmp_path, nid, b, "升出来的卷")

    assert _shelf(client, nid) == [("card", a), ("volume", made), ("card", c)]
    assert client.get(card_url(client, nid, b)).json()["volume_id"] == made
    assert volumes_of(client, nid)[0]["name"] == "升出来的卷"
    assert client.post(card_url(client, nid, b, "/promote"), json={}).status_code == 400  # 已经在一卷里

    assert client.post(f"/api/novels/{nid}/volumes/{made}/demote", json={"confirm": True}).json()["card_id"] == b

    assert _shelf(client, nid) == [("card", a), ("card", b), ("card", c)]
    assert volumes_of(client, nid) == []
    assert [x["id"] for x in chapters_of(client, nid, b)] == [chapter]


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
    assert len(volumes_of(client, nid)[0]["cards"]) == 2


def test_delete_volume_takes_its_cards_and_chapter_files_and_stops_nothing_else(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    kept = add_card(client, nid)
    vol = new_volume(client, nid)
    gone = add_card(client, nid, volume=vol)
    chapter = builders.add_card_chapter(tmp_path, nid, gone, "一", "正文")["id"]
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
    assert [c["id"] for c in volumes_of(client, nid)[0]["cards"]] == [b]
    assert client.post(move, json={"id": b, "before_id": a}).status_code == 200
    assert _shelf(client, nid) == [("volume", vol), ("card", b), ("card", a)]
    assert client.post(move, json={"id": vol, "volume_id": vol}).status_code == 400  # 卷不能放进卷
    assert client.post(move, json={"id": fake_id("zzz")}).status_code == 404


def test_new_volume_can_be_named_and_placed_before_something(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    card = add_card(client, nid)
    vol = client.post(
        f"/api/novels/{nid}/volumes", json={"premise": "从头说起", "name": "序卷", "before_id": card}
    ).json()["id"]
    assert _shelf(client, nid) == [("volume", vol), ("card", card)]
    assert volumes_of(client, nid)[0]["name"] == "序卷"


def test_demote_over_http_asks_for_confirmation_before_dropping_the_outline(tmp_path):
    client = make_client(tmp_path)
    nid = new_novel(client)
    card = add_card(client, nid)
    vol = promote(client, tmp_path, nid, card)
    assert client.put(f"/api/novels/{nid}/volumes/{vol}", json={"ending": "他回到老家"}).status_code == 200
    url = f"/api/novels/{nid}/volumes/{vol}/demote"

    refused = client.post(url)
    assert (
        refused.status_code == 400 and "完结条件" in refused.json()["detail"] and "找不回来" in refused.json()["detail"]
    )
    assert client.post(url, json={"confirm": False}).status_code == 400
    assert client.get(f"/api/novels/{nid}/volumes/{vol}").json()["ending"] == {"text": "他回到老家", "by": "user"}

    assert client.post(url, json={"confirm": True}).json()["card_id"] == card
    assert _shelf(client, nid) == [("card", card)]
