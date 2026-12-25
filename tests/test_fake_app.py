"""tests/fake_app.py（浏览器验收用的假模型服务）能建出来、预置的数据在、脚本回复按角色给。"""

import json
import time

import fake_app
import pytest
from fastapi.testclient import TestClient

from novel_platform.storage import cardplan, chat_sessions, docs, lines, novels, plan, seeds
from novel_platform.writing.chapter_check import HARD_LIMIT, han_count

pytestmark = pytest.mark.thinking  # 假页面服务要和真实页面一样：世界观页先想后答


def test_seed_makes_an_untitled_book_with_an_outline_and_a_planned_two_chapter_card(tmp_path):
    app, made = fake_app.build(tmp_path)
    svc = app.state.service
    nid = made["novel_id"]
    meta = novels.get_meta(tmp_path, nid)
    assert meta["title"] == "" and meta["genres"] == ["悬疑"]
    assert "卖点一句话：" in docs.find_by_name(tmp_path, nid, "大纲", svc.categories)["text"]
    chapters = cardplan.read_plan(tmp_path, nid, made["card_id"], volume=made["volume"])["chapters"]
    assert [c["task"] for c in chapters] == list(fake_app.TASKS)
    assert [c["switches"] for c in chapters] == [["打斗戏", "谈判戏"], []]


def test_the_app_serves_the_seeded_book_and_the_switch_list(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    assert client.get(f"/api/novels/{made['novel_id']}").json()["genres"] == ["悬疑"]
    assert "打斗戏" in client.get("/api/skill-switches").json()


def test_chapter_replies_are_over_the_limit_and_the_compressed_ones_are_not_always_under_it():
    long_first = fake_app.reply_for("plan_chapter_draft", f"本章任务：{fake_app.TASKS[0]}")
    long_second = fake_app.reply_for("plan_chapter_draft", f"本章任务：{fake_app.TASKS[1]}")
    assert han_count(long_first) > HARD_LIMIT and han_count(long_second) > HARD_LIMIT
    assert han_count(fake_app.reply_for("chapter_compress", long_first)) <= HARD_LIMIT
    assert han_count(fake_app.reply_for("chapter_compress", long_second)) > HARD_LIMIT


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
    panel = seeds.card_seeds(tmp_path, made["novel_id"], made["reveal_card"], volume=made["volume2"])
    assert [(s["what"], s["close_here"]) for s in panel["unclosed"]] == [("前台抽屉里上了锁的名册", True)]


def test_seed_has_a_suggested_card_without_chapters_and_an_empty_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    nid = made["novel_id"]
    suggested = plan.read_card(tmp_path, nid, made["suggested_card"], volume=made["volume"])
    assert (suggested["title"], suggested["pending"]) == ("天台上的手册", plan.PENDING_NEW)
    assert plan.chapter_index(tmp_path, nid, made["suggested_card"], volume=made["volume"]) == []
    assert plan.read_card(tmp_path, nid, made["empty_card"], volume=made["volume2"])["title"] == "空卡"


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


def test_seed_has_a_card_with_five_tension_scores(tmp_path):
    _, made = fake_app.build(tmp_path)
    chapters = cardplan.read_plan(tmp_path, made["novel_id"], made["tension_card"], volume=made["volume2"])["chapters"]
    assert [c["tension"] for c in chapters] == fake_app.TENSIONS == [2, 3, 5, 2, 4]


def test_a_new_book_walks_through_the_five_opening_steps(tmp_path):
    """浏览器验收走的那一段开书：每步说一句、看稿、点「存下，下一步」，五步走完出现进整卷的确认卡。"""
    app, _ = fake_app.build(tmp_path)
    svc = app.state.service
    nid = svc.create_novel("")
    sid = svc.chat.create_session(nid, started_on="world")["id"]
    chat_sessions.set_title(tmp_path, nid, sid, "开书")
    steps = []
    for n in range(5):
        said = list(svc.chat.send(nid, sid, "world", f"第 {n + 1} 步我想这样"))
        assert [e["event"] for e in said][-3:] == ["flow_draft", "step", "done"], said
        saved = list(svc.chat.step(nid, sid, "save"))
        steps += [e["data"] for e in saved if e["event"] == "step"]
    assert [s["phase"] for s in steps] == ["question"] * 4 + ["done"]
    assert steps[-1]["next"]["primary"]["target"] == f"#/n/{nid}/enter-volume"  # 点它才建卷（若还没有）并进上次那一卷
    assert "核心定位：" in docs.find_by_name(tmp_path, nid, "大纲", svc.categories)["text"]
    # 第 2 站把主角放进新派系，第 3 站（金手指）改的是那一份，没有在未分配里另抄一个主角
    crew = docs.find_by_name(tmp_path, nid, fake_app.CREW, svc.categories)
    assert [p["name"] for p in crew["people"]] == [fake_app.HERO]
    unassigned = docs.find_by_name(tmp_path, nid, "未分配", svc.categories)
    assert [p["name"] for p in unassigned["people"]] == ["反派（名字待定）"]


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
    assert plan.section_text(plan.read_outline(tmp_path, nid, volume=volume), "这一卷讲什么")
    card = svc.chat.history(nid, new["id"])["pending"]
    assert card["primary"]["target"] == f"#/n/{nid}/card/{volume}/new"
