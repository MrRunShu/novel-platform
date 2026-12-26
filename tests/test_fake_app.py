"""tests/fake_app.py（浏览器验收用的假模型服务）能建出来、预置的数据在、脚本回复按角色给。"""

import json
import time

import builders
import fake_app
import pytest
from fastapi.testclient import TestClient

from novel_platform.storage import (
    cardstore,
    chapterstore,
    chat_sessions,
    lines,
    mdsections,
    novels,
    seeds,
    volumestore,
)
from novel_platform.writing.check import HARD_LIMIT, han_count

pytestmark = pytest.mark.thinking  # 假页面服务要和真实页面一样：世界观页先想后答


def test_seed_makes_an_untitled_book_with_a_planned_two_chapter_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    meta = novels.get_meta(tmp_path, nid)
    assert meta["title"] == "" and meta["tags"][0] == "悬疑"
    rows = chapterstore.read_card_chapters(tmp_path, nid, made["card_id"], statuses=chapterstore.CHAPTER_STATUSES)
    assert [c["story"] for c in rows] == list(fake_app.TASKS)


def test_the_app_serves_the_seeded_book(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    assert client.get(f"/api/novels/{made['novel_id']}").json()["tags"][0] == "悬疑"


def _finish(client, url: str, answer) -> dict:
    """等一件后台活结束，返回它最后的样子。"""
    assert answer.status_code == 200, answer.text
    job = answer.json()["job"]
    for _ in range(600):
        [row] = [x for x in client.get(f"{url}/jobs").json()["jobs"] if x["id"] == job["id"]]
        if row["state"] != "running":
            assert row["state"] == "done", row
            return row
        time.sleep(0.05)
    raise AssertionError("一直没结束")


def test_the_whole_writing_chain_runs_on_the_fake_model(tmp_path):
    """建卡、推几步、分章、写完整张卡（自己改、更新、连读）、交意见改一段、撤销，没有一个请求出错。"""
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    book = f"/api/novels/{made['novel_id']}"
    card = f"{book}/cards/{made['route_card']}"
    _finish(client, book, client.post(f"{card}/chapter-plan", json={}))
    row = _finish(client, book, client.post(f"{card}/chapters/write", json={"rest": True}))
    chapters = client.get(f"{card}/chapters").json()
    assert row["detail"]["wrote"] == len(chapters) == 2 and all(c["status"] == "done" for c in chapters)
    work = client.get(f"{card}/chapters/{chapters[0]['id']}/work").json()
    assert work["thought"] and [x["scope"] for x in work["rounds"]] == ["chapter"]
    assert [x["wrong"] for x in work["rounds"][0]["problems"]] == [True, False] and work["rounds"][0]["skills"]
    scopes = {x["scope"] for c in chapters for x in client.get(f"{card}/chapters/{c['id']}/work").json()["rounds"]}
    assert scopes == {"chapter"}  # 每章都改过，连读没再挑出毛病
    assert all(c["summary"] and not c["update_error"] for c in chapters)

    before = chapters[1]["body"].split("\n\n")[2]
    note = {"chapter_id": chapters[1]["id"], "index": 2, "before": before, "text": "再短一点"}
    done = _finish(client, book, client.post(f"{card}/rework", json={"notes": [note]}))
    [edit] = done["detail"]["result"]["edits"]
    said = {**{k: edit[k] for k in ("chapter_id", "index", "before")}, "value": edit["after"]}
    saved = client.put(f"{card}/paragraphs", json={"edits": [said]})
    assert saved.status_code == 200
    assert client.get(f"{card}/chapters").json()[1]["body"].split("\n\n")[2] == fake_app.FIXED + before
    assert client.post(f"{book}/changes/{saved.json()['change_id']}/undo", json={}).json()["done"]
    assert client.get(f"{card}/chapters").json()[1]["body"] == chapters[1]["body"]


def test_an_overlong_chapter_is_cut_and_one_of_the_two_stays_over_the_limit(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    book = f"/api/novels/{made['novel_id']}"
    card = f"{book}/cards/{made['card_id']}"
    _finish(client, book, client.post(f"{card}/chapters/write", json={"rest": True}))
    lengths = [han_count(c["body"]) for c in client.get(f"{card}/chapters").json()]
    assert lengths[0] <= HARD_LIMIT < lengths[1]


def test_role_of_recognises_the_system_prompts():
    from novel_platform.llm.client import load_prompt

    assert fake_app.role_of(load_prompt("chat_title")) == "chat_title"
    assert fake_app.role_of("不是任何提示词") == ""


# ---- 线和伏笔的预置数据（第 7 轮 ②，给线库三视图、卡页伏笔胶囊的真实页面验收用）----


def _lines_by_name(tmp_path, nid):
    return {r["name"]: r for r in lines.list_lines(tmp_path, nid)}


def test_seed_has_a_main_line_a_long_line_a_reference_line_and_a_line_absent_for_six_chapters(tmp_path):
    _, made = fake_app.build(tmp_path)
    got = _lines_by_name(tmp_path, made["novel_id"])
    assert [n for n, r in got.items() if r["is_main"]] == ["查清手册多出的三页"]
    assert [n for n, r in got.items() if r["is_long"]] == ["公司的真正主人"]
    assert [n for n, r in got.items() if r["is_reference"]] == ["二十年前的旧员工"]
    assert got["红衣前台"]["absent_chapters"] == 6 >= got["红衣前台"]["absent_notice"]
    assert got["公司的真正主人"]["absent_chapters"] is None and got["二十年前的旧员工"]["absent_chapters"] is None
    assert got["同期入职的老周"]["open"] is False  # 线库「已收」分组里有一条线


def test_seed_has_two_planted_seeds_one_closed_and_a_planned_one_without_closing_the_line(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    status = {s["what"]: s["status"] for s in seeds.list_seeds(tmp_path, nid)}
    assert status == {
        "手册第十三条后面多出三页空白": "closed",
        "前台抽屉里上了锁的名册": "planted",
        "档案柜里少了一格": "planned",
    }
    assert _lines_by_name(tmp_path, nid)["查清手册多出的三页"]["open"]  # 收的是伏笔，线没完


def test_seed_has_a_planned_card_with_plant_and_close_in_its_chapters(tmp_path):
    _, made = fake_app.build(tmp_path)
    first, second = (seeds.seeds_of_chapter(tmp_path, made["novel_id"], c) for c in made["reveal_chapters"])
    assert [s["what"] for s in first["plant"]] == ["档案柜里少了一格"]
    assert [s["what"] for s in second["close"]] == ["前台抽屉里上了锁的名册"]
    panel = seeds.card_seeds(tmp_path, made["novel_id"], made["reveal_card"])
    assert [(s["what"], s["close_here"]) for s in panel["unclosed"]] == [("前台抽屉里上了锁的名册", True)]


def test_seed_has_a_suggested_card_without_chapters_and_an_empty_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    suggested = cardstore.read_card(tmp_path, nid, made["suggested_card"])
    assert (suggested["title"], suggested["pending"]) == ("天台上的手册", cardstore.PENDING_NEW)
    assert chapterstore.chapter_index(tmp_path, nid, made["suggested_card"]) == []
    assert cardstore.read_card(tmp_path, nid, made["empty_card"])["title"] == "空卡"


# ---- 聊天对话列表的预置数据（第 7 轮 ④，给对话列表、查过技巧小字的真实页面验收用）----


def test_seed_has_a_world_and_a_volume_chat_session_and_the_later_one_comes_first(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = chat_sessions.list_sessions(tmp_path, made["novel_id"])
    assert [s["title"] for s in got] == ["女骑士的悲剧", "示例对话"]
    assert got[0]["started_on"] == f"volume:{made['volume']}"


def test_the_volume_session_has_a_find_skills_note_without_the_skill_text(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = app.state.service.chat.history(made["novel_id"], made["volume_session"])
    notes = [m for m in got["messages"] if m["role"] == "event"]
    assert notes == [{"role": "event", "event": "skill_read", "data": {"names": made["skills"]}}]
    flat = json.dumps(got, ensure_ascii=False)
    marker = next(line for line in made["skill_text"].splitlines() if len(line.strip()) >= 12).strip()
    assert marker not in flat  # 技巧原文没有进历史


def test_chatting_in_the_fake_app_works_and_names_the_new_session(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    nid = made["novel_id"]
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": "world"}).json()
    sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json={"page_scope": "world", "text": "你好"})
    blocks = sent.text.split(chr(10) * 2)
    tokens = [json.loads(b.split("data: ", 1)[1]) for b in blocks if b.startswith("event: token")]
    assert sent.status_code == 200 and "假模型" in "".join(t["text"] for t in tokens)  # 回复来自脚本化的假模型

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not chat_sessions.get(tmp_path, nid, new["id"])["title"]:
        time.sleep(0.02)
    assert chat_sessions.get(tmp_path, nid, new["id"])["title"].startswith("第")


def test_the_seeded_route_can_be_split_and_split_again(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    url = f"/api/novels/{made['novel_id']}/cards/{made['route_card']}"

    def split():
        assert client.post(f"{url}/chapter-plan", json={}).status_code == 200
        builders.finish_jobs(app.state.service, made["novel_id"])

    split()
    assert [len(c["step_ids"]) for c in client.get(f"{url}/route").json()["chapters"]] == [2, 2]
    split()
    assert client.get(f"{url}/chapter-plan").json()["state"] == "ready"
    assert client.post(f"{url}/chapter-plan/accept").status_code == 200
    assert [len(c["step_ids"]) for c in client.get(f"{url}/route").json()["chapters"]] == [1, 1, 1, 1]


# ---- 聊整卷的脚本（第 7 轮 ㉓）----


def test_the_volume_script_drafts_and_saves_an_outline_then_points_to_the_new_card_page(tmp_path):
    app, made = fake_app.build(tmp_path)
    svc = app.state.service
    client = TestClient(app)
    nid, volume = made["novel_id"], made["volume2"]
    scope = f"volume:{volume}"
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": scope}).json()
    chat_sessions.set_title(tmp_path, nid, new["id"], "测试")

    def say(text):
        body = {"page_scope": scope, "text": text}
        sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json=body)
        return [b.split("\n", 1)[0].removeprefix("event: ") for b in sent.text.split("\n\n") if b]

    names = say("就这么写")
    assert "draft" in names and "changed" not in names
    names = say("写进去")
    assert {"changed", "card"} <= set(names) and "error" not in names
    assert mdsections.section_text(volumestore.read_outline(tmp_path, nid, volume), "这一卷讲什么")
    card = svc.chat.history(nid, new["id"])["pending"]
    assert card["primary"]["target"] == f"#/n/{nid}/card/new?volume={volume}"
