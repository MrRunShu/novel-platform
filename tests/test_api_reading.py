"""正文页的目录、一章的正文和它带了什么、书架上写到哪、开着的别的窗口知道书改过了、放书的文件夹。"""

import json
import os

import builders
import pytest
from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.api import opening_asks
from novel_platform.app import create_app
from novel_platform.storage import authors, chapterstore, deduction, kinds, novels, refs, route, volumes


@pytest.fixture
def env(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = novels.create(tmp_path, "书")
    return svc, TestClient(create_app(svc)), nid, tmp_path


def test_toc_numbers_the_written_chapters_and_lists_what_is_missing(env):
    _, client, nid, root = env
    volume = builders.volume(root, nid, "第一卷")
    inside = builders.card(root, nid, volume, "# 进城\n\n## 核心\n他进了城")
    one = builders.chapter(root, nid, inside, title="城门")
    for _ in range(2):
        builders.planned_chapter(root, nid, inside, story="待写")
    four = builders.chapter(root, nid, inside, title="酒馆")
    builders.card(root, nid, body="# 还没分章的")

    shown, loose = client.get(f"/api/novels/{nid}/toc").json()

    assert (shown["type"], shown["name"]) == ("volume", "第一卷")
    [card] = shown["cards"]
    assert (card["name"], card["premise"]) == ("进城", "他进了城")
    assert card["chapters"] == [
        {"id": one, "no": 1, "card_no": 1, "title": "城门"},
        {"id": four, "no": 4, "card_no": 4, "title": "酒馆"},
    ]
    assert card["missing"] == [{"from": 2, "to": 3}]
    assert (loose["type"], loose["chapters"], loose["missing"]) == ("card", [], [{"from": None, "to": None}])


def test_a_chapter_says_whether_he_changed_it_by_hand(env):
    _, client, nid, root = env
    card = builders.card(root, nid)
    chapter = builders.chapter(root, nid, card, body="他进了门。\n\n……\n\n灯灭了。")
    url, ref = f"/api/novels/{nid}/chapters/{chapter}", f"chapter:{chapter}"
    authors.mark(root, nid, ref, refs.read_ref(root, nid, ref), "ai")
    assert client.get(url).json()["hand_edited"] is False  # 只有标点的那一段不算他写的
    edit = {"chapter_id": chapter, "index": 2, "before": "灯灭了。", "value": "灯一盏盏灭了。"}
    assert client.put(f"/api/novels/{nid}/cards/{card}/paragraphs", json={"edits": [edit]}).status_code == 200
    assert client.get(url).json()["hand_edited"] is True


def test_a_chapter_comes_with_its_text_and_what_it_was_given(env):
    _, client, nid, root = env
    card = builders.card(root, nid)
    place = builders.entry(root, nid, kinds.PLACE, "灰河镇")
    chapter = builders.planned_chapter(root, nid, card, story="他到了灰河镇")
    url = f"/api/novels/{nid}/chapters/{chapter}"
    assert client.get(url).json() == {
        "id": chapter, "card_id": card, "title": "", "status": "planned", "body": "", "update_error": "", "hand_edited": False,
    }  # fmt: skip
    got = client.get(f"{url}/material").json()
    assert got["needs"] == [{"ref": place, "head": "地点", "name": "灰河镇"}]
    assert (got["withheld"], got["techniques"], got["materials"]) == ([], [], [])

    snapshot = {
        "sections": [{"key": "story", "title": "这一章要写的", "text": "他到了"}],
        "skill_names": ["开头先给钩子"],
    }
    chapterstore.update_chapter(root, nid, card, chapter, {"bundle": snapshot})
    got = client.get(f"{url}/material").json()
    assert got["techniques"] == ["开头先给钩子"] and got["materials"] == [{"label": "这一章要写的", "text": "他到了"}]
    assert client.get(f"/api/novels/{nid}/chapters/{'z' * 12}").status_code == 404


def test_the_shelf_says_how_far_each_book_is_written(env):
    _, client, nid, root = env

    def where():
        return client.get("/api/novels").json()[0]["where"]

    assert where() is None
    card = builders.card(root, nid, body="# 进城")
    assert where() == {"card": "进城", "chapter_no": 0, "chapter_title": ""}
    builders.chapter(root, nid, card, title="城门")
    builders.planned_chapter(root, nid, card, story="待写")
    assert where() == {"card": "进城", "chapter_no": 1, "chapter_title": "城门"}


def test_the_page_can_ask_which_card_a_step_a_stage_or_a_chapter_is_on(env):
    _, client, nid, root = env
    card = builders.card(root, nid)
    [step] = builders.steps(root, nid, card, "桥断了")
    chapter = builders.chapter(root, nid, card, title="城门")
    with novels.session(root, nid) as s:
        stage = route.read(s, card).stages[0]["id"]
    for ref in (f"step:{step}", f"stage:{stage}", f"chapter:{chapter}"):
        assert client.get(f"/api/novels/{nid}/card-of/{ref}").json() == {"card_id": card}
    assert client.get(f"/api/novels/{nid}/card-of/line:{step}").status_code == 400


def test_a_setting_the_author_attached_goes_into_every_chapter_of_the_card(env):
    _, client, nid, root = env
    card = builders.card(root, nid)
    chapter = builders.planned_chapter(root, nid, card, story="进城")
    entry = builders.entry(root, nid, kinds.PLACE, "夜市")
    url = f"/api/novels/{nid}/cards/{card}"
    assert client.get(f"/api/novels/{nid}/chapters/{chapter}/material").json()["needs"] == []
    made = client.post(f"{url}/settings", json={"ref": entry}).json()
    assert client.get(f"{url}/route").json()["added"] == [{"ref": entry, "name": "夜市"}]
    [need] = client.get(f"/api/novels/{nid}/chapters/{chapter}/material").json()["needs"]
    assert need["name"] == "夜市"
    assert client.post(f"{url}/settings", json={"ref": "entry:000000000000"}).status_code == 400
    client.post(f"/api/novels/{nid}/changes/{made['change_id']}/undo", json={})
    assert client.get(f"{url}/route").json()["added"] == []


def test_the_author_can_say_the_affected_steps_of_a_stage_are_fine(env):
    _, client, nid, root = env
    card = builders.card(root, nid)
    first, _second = builders.steps(root, nid, card, "捡到钥匙", "用钥匙开门")
    url = f"/api/novels/{nid}"
    with novels.session(root, nid) as s:
        stage = route.read(s, card).stages[0]["id"]
    client.put(f"{url}/cards/{card}/steps/{first}", json={"result": "钥匙断了", "done": False})
    touched = client.get(f"{url}/cards/{card}/route").json()["affected"]
    client.post(f"{url}/stages/{stage}/settle").raise_for_status()
    assert touched and client.get(f"{url}/cards/{card}/route").json()["affected"] == {}


def test_other_windows_hear_about_a_change_but_not_about_reads_or_failures(env):
    svc, client, nid, _ = env
    start = client.get(f"/api/novels/{nid}/jobs").json()["cursor"]
    client.get(f"/api/novels/{nid}/world")
    client.put(f"/api/novels/{nid}/world/kinds/bad", json={"name": "坏"})
    assert svc.jobs.feed(nid).since(start) == []
    client.put(f"/api/novels/{nid}", json={"title": "新名字"}, headers={"X-Window": "w1"})
    assert [(name, data) for _, name, data in svc.jobs.feed(nid).since(start)] == [("changed", {"by": "w1"})]
    assert client.delete(f"/api/novels/{nid}").status_code == 200  # 书没了，没有人可以告诉


def test_the_folder_of_the_books_can_be_opened(env, monkeypatch):
    _, client, nid, root = env
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append)
    assert client.get("/api/storage").json() == {"dir": str(root.resolve()), "problem": ""}
    client.post("/api/storage/open", json={})
    client.post("/api/storage/open", json={"novel_id": nid})
    assert opened == [root.resolve(), (root / nid).resolve()]
    assert client.post("/api/storage/open", json={"novel_id": "../x"}).status_code == 400


def test_a_folder_that_is_not_there_yet_is_made_before_it_is_opened(tmp_path, monkeypatch):
    books = tmp_path / "我的小说"
    svc, _ = make_service(books, [])
    opened = []
    monkeypatch.setattr(os, "startfile", lambda folder: opened.append((folder, folder.is_dir())))
    assert TestClient(create_app(svc)).post("/api/storage/open", json={}).json() == {"ok": True}
    assert opened == [(books.resolve(), True)]


def test_a_volume_starts_with_its_premise_and_a_step_can_say_what_else_happened(env):
    _, client, nid, root = env
    made = client.post(f"/api/novels/{nid}/volumes", json={"name": "进城", "premise": "他要在城里站住脚"}).json()["id"]
    with novels.session(root, nid) as s:
        premise = volumes.read(s, made)["cells"]["premise"]
    assert (premise["text"], premise["by"]) == ("他要在城里站住脚", "user")

    card = builders.card(root, nid)
    url = f"/api/novels/{nid}/cards/{card}"
    step = client.post(f"{url}/steps", json={"choice": "翻窗", "done": True, "result": "进去了"}).json()["id"]
    client.put(f"{url}/steps/{step}", json={"situation": "狗醒了", "situation_good": False})
    [shown] = client.get(f"{url}/route").json()["steps"]
    assert (shown["result"], shown["situation"], shown["situation_good"]) == ("进去了", "狗醒了", False)


def test_the_push_form_is_filled_by_the_ai_and_keeps_what_he_decided(tmp_path):
    reply = {"options": {"endpoint": [{"text": "箱子送到塔顶"}], "pace": [{"text": "紧张"}]}}
    svc, model = make_service(tmp_path, [json.dumps(reply, ensure_ascii=False)])
    nid = novels.create(tmp_path, "书")
    card = builders.card(tmp_path, nid, body="# 送箱子\n\n## 核心\n货是一只会说话的箱子")
    with novels.session(tmp_path, nid) as s:
        deduction.set_aims(s, card, {"opening": "欠着三天房钱"})
    client = TestClient(create_app(svc))

    made = client.post(f"/api/novels/{nid}/cards/{card}/push/aims").json()

    assert made == {"origin": "欠着三天房钱", "ending": "箱子送到塔顶", "pace": "tense"}
    sent = model.calls[0][1]
    assert "货是一只会说话的箱子" in sent and "- opening：" not in sent  # 他定过的不再问
    with novels.session(tmp_path, nid) as s:
        assert deduction.aims(s, card)["endpoint"] == ""  # 只给他看，没写进书


def test_a_question_answered_while_the_list_is_read_brings_nothing_more(env):
    svc, _, nid, _ = env
    assert opening_asks.more(svc, nid, "answered") == {}  # 一问都没有了
    asked = svc.opening.start(nid)["question"]["question"]
    assert opening_asks.more(svc, nid, "answered") == {} != asked  # 已经是下一问了
