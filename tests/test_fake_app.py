"""tests/fake_app.py（浏览器验收用的假模型服务）能建出来、预置的数据在、脚本回复按角色给。"""

import json
import time

import fake_app
import pytest
from fastapi.testclient import TestClient

from novel_platform.llm.parsing import (
    parse_beats,
    parse_beats_check,
    parse_direction_beats,
    parse_directions,
)
from novel_platform.storage import beats, cardplan, chat_sessions, docs, lines, novels, plan, seeds, stages, state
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


def test_replies_follow_the_role_and_change_on_every_call():
    first = parse_directions(fake_app.reply_for("plan_outline_directions", ""))
    second = parse_directions(fake_app.reply_for("plan_outline_directions", ""))
    assert first != second
    assert json.loads(fake_app.reply_for("skill_pick", "")) == {"names": []}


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


def test_seed_stage_table_has_an_earlier_column_and_clash_and_merge_relations(tmp_path):
    _, made = fake_app.build(tmp_path)
    table = stages.stage_table(tmp_path, made["novel_id"])
    assert [c["kind"] for c in table["columns"]] == ["earlier", "stage"]
    rows = {r["name"]: r for r in table["rows"]}
    assert "二十年前的旧员工" not in rows  # 参照线不进阶段表
    relations = {
        (rel["relation"], rel["direction"])
        for row in rows.values()
        for cell in row["cells"]
        for rec in cell
        for rel in rec["related"]
    }
    assert {("clash", "out"), ("clash", "in"), ("merge", "out"), ("merge", "in")} <= relations


# ---- 节拍表的预置数据（第 7 轮 ③，给整卷页节拍表、卡页方向的真实页面验收用）----


def test_seed_has_four_beats_one_on_a_line_one_free_one_pending_and_one_in_a_suggested_card(tmp_path):
    _, made = fake_app.build(tmp_path)
    got = beats.list_beats(tmp_path, made["novel_id"], made["volume"])
    assert [b["id"] for b in got] == made["beat_ids"]
    assert [bool(b["line"]) for b in got] == [True, False, False, False]
    assert [b["state"] for b in got] == ["", "", "pending", ""]
    assert [b["card"] and b["card"]["pending"] for b in got] == [None, None, None, plan.PENDING_NEW]
    assert got[0]["line"]["id"] == made["lines"]["main"]


def test_seed_has_an_empty_card_in_the_volume_without_beats(tmp_path):
    _, made = fake_app.build(tmp_path)
    assert beats.list_beats(tmp_path, made["novel_id"], made["volume2"]) == []
    card = plan.read_card(tmp_path, made["novel_id"], made["empty_card"], volume=made["volume2"])
    assert plan.card_title(card["body"]) == "空卡"


def test_beats_check_reply_is_valid_for_the_ids_in_the_prompt(tmp_path):
    _, made = fake_app.build(tmp_path)
    from novel_platform.llm.context import beats_check_input

    text = beats_check_input(beats.list_beats(tmp_path, made["novel_id"], made["volume"]))
    result = parse_beats_check(fake_app.reply_for("beats_check", text), set(made["beat_ids"]))
    assert len(result["items"]) == 4 and [x["link"] for x in result["links"]] == ["所以", "但是", "所以"]
    assert not result["items"][1]["exposes_gap"] and result["items"][1]["reasons"]["exposes_gap"]


def test_beats_reply_parses_and_directions_reply_only_suggests_beats_for_a_volume_without_a_table():
    got = parse_beats(fake_app.reply_for("beats", ""), {}, {})
    assert len(got) == 1 and got[0]["line_id"] is None
    plain = fake_app.reply_for("plan_outline_directions", "输入")
    assert len(parse_directions(plain)) == 3 and parse_direction_beats(plain, {}) == []
    with_table = fake_app.reply_for("plan_outline_directions", "这一卷还没有节拍表")
    assert len(parse_direction_beats(with_table, {"查清手册多出的三页": "x" * 12})) == 2


def test_role_of_recognises_the_beat_prompts():
    from novel_platform.llm.client import load_prompt

    assert [fake_app.role_of(load_prompt(n)) for n in ("beats", "beats_check", "plan_outline_directions")] == [
        "beats",
        "beats_check",
        "plan_outline_directions",
    ]


# ---- 聊天对话列表的预置数据（第 7 轮 ④，给对话列表、推演、查过技巧小字的真实页面验收用）----


def test_seed_has_a_plain_and_a_deduce_chat_session_and_the_deduce_one_comes_first(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = chat_sessions.list_sessions(tmp_path, made["novel_id"])
    assert [(s["title"], s["deduce"]) for s in got] == [("示例推演", True), ("示例对话", False)]
    assert got[0]["started_on"] == f"volume:{made['volume']}"


def test_the_deduce_session_has_a_read_skill_note_without_the_skill_text(tmp_path):
    app, made = fake_app.build(tmp_path)
    got = app.state.service.chat.history(made["novel_id"], made["deduce_session"])
    notes = [m for m in got["messages"] if m["role"] == "event"]
    assert notes == [{"role": "event", "event": "skill_read", "data": {"names": [made["skill"]]}}]
    flat = json.dumps(got, ensure_ascii=False)
    marker = next(line for line in made["skill_text"].splitlines() if len(line.strip()) >= 12).strip()
    assert marker not in flat  # 技巧原文没有进历史


def test_chatting_in_the_fake_app_works_and_names_the_new_session(tmp_path):
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    nid = made["novel_id"]
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"deduce": False, "started_on": "world"}).json()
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
    sid = svc.chat.create_session(nid, deduce=False, started_on="world")["id"]
    chat_sessions.set_title(tmp_path, nid, sid, "开书")
    steps = []
    for n in range(5):
        said = list(svc.chat.send(nid, sid, "world", f"第 {n + 1} 步我想这样"))
        assert [e["event"] for e in said][-3:] == ["flow_draft", "step", "done"], said
        saved = list(svc.chat.step(nid, sid, "save"))
        steps += [e["data"] for e in saved if e["event"] == "step"]
    assert [s["phase"] for s in steps] == ["question"] * 4 + ["done"]
    assert steps[-1]["next"]["primary"]["target"] == f"#/n/{nid}/volume/{plan.first_volume(tmp_path, nid)}"
    assert "核心定位：" in docs.find_by_name(tmp_path, nid, "大纲", svc.categories)["text"]
    # 第 2 站把主角放进新派系，第 3 站（金手指）改的是那一份，没有在未分配里另抄一个主角
    crew = docs.find_by_name(tmp_path, nid, fake_app.CREW, svc.categories)
    assert [p["name"] for p in crew["people"]] == [fake_app.HERO]
    unassigned = docs.find_by_name(tmp_path, nid, "未分配", svc.categories)
    assert [p["name"] for p in unassigned["people"]] == ["反派（名字待定）"]


@pytest.mark.volume_flow
def test_a_new_volume_walks_through_the_mainline_step(tmp_path):
    """浏览器验收走的卷页两步：主线问开头 -> 答 -> 问卷末 -> 答 -> 起草 -> 看稿 -> 存下（书里有了主线、这一卷有了节拍），
    接着直接收到卷纲稿 -> 存下，这一卷有了卷纲。"""
    app, _ = fake_app.build(tmp_path)
    svc = app.state.service
    nid = svc.create_novel("")
    for step in svc.steps:  # 世界观开完书，进卷页先走主线
        state.mark_world_done(tmp_path, nid, step["id"])
    volume = plan.create_volume(tmp_path, nid)
    scope = f"volume:{volume}"
    sid = svc.chat.create_session(nid, deduce=False, started_on=scope)["id"]
    chat_sessions.set_title(tmp_path, nid, sid, "主线")

    def steps_of(events):
        return [e["data"] for e in events if e["event"] == "step"]

    asked = steps_of(list(svc.chat.send(nid, sid, scope, "入职第一夜，手册多了三页")))
    assert [s["phase"] for s in asked] == ["question"]
    assert "卷末" in asked[0]["question"]
    drafted = list(svc.chat.send(nid, sid, scope, "卷末找到写下三页的人"))
    assert [e["event"] for e in drafted][-3:] == ["flow_draft", "step", "done"], drafted
    saved = list(svc.chat.step(nid, sid, "save", scope))
    [outline_draft] = [e["data"] for e in saved if e["event"] == "flow_draft"]
    assert outline_draft["docs"][0]["name"] == "卷纲" and "preview" not in outline_draft
    [step] = steps_of(saved)
    assert (step["step_id"], step["index"], step["total"], step["phase"]) == ("outline", 1, 2, "review")
    confirmed = [b["goal"] for b in beats.list_beats(tmp_path, nid, volume) if b["state"] == ""]
    assert confirmed == ["入职第一夜活下来", "读懂手册多出的第一页", "找到写下三页的人"]
    finished = steps_of(list(svc.chat.step(nid, sid, "save", scope)))
    assert finished[-1]["phase"] == "done"
    assert plan.section_text(plan.read_outline(tmp_path, nid, volume=volume), "这一卷讲什么")
    assert svc.volume_flow_state(nid, volume) == "done"


# ---- 聊整卷、聊新故事卡的脚本（第 7 轮 ㉓）----


def test_the_volume_and_new_card_scripts_write_an_outline_with_beats_and_build_a_card(tmp_path):
    app, made = fake_app.build(tmp_path)
    svc = app.state.service
    client = TestClient(app)
    nid, volume = made["novel_id"], made["volume2"]
    scope = f"volume:{volume}"
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"deduce": False, "started_on": scope}).json()
    chat_sessions.set_title(tmp_path, nid, new["id"], "测试")

    def say(text, **page):
        body = {"page_scope": scope, "text": text, **page}
        sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json=body)
        return [b.split("\n", 1)[0].removeprefix("event: ") for b in sent.text.split("\n\n") if b]

    names = say("就这么写")
    assert "draft" in names and "changed" not in names
    names = say("写进去")
    assert {"changed", "beats_placed", "card"} <= set(names) and "error" not in names
    assert len(beats.list_beats(tmp_path, nid, volume)) == 3
    before = {c["id"] for c in plan.read_cards(tmp_path, nid, volume=volume)}
    names = say("写下班铃响之后", new_card_page=True)
    assert "card_created" in names and "error" not in names
    (card,) = [c for c in plan.read_cards(tmp_path, nid, volume=volume) if c["id"] not in before]
    assert card["pending"] == plan.PENDING_NEW
    assert len(plan.chapter_index(tmp_path, nid, card["id"], volume=volume)) == 2
    assert svc.chat.history(nid, new["id"])["pending"] is None  # 上一张确认卡因为直接说话而作废


@pytest.mark.no_auto_volume  # 和真实的假模型服务一样：预置书的第 1 卷就是 seed 建的那一卷
def test_saying_deleted_on_the_world_page_reads_and_edits_beats(tmp_path):
    """线库页（范围 world）说「删了」：先 read_beats 读第 1 卷，再删第一个没开写的节拍；撤销接口还原。"""
    app, made = fake_app.build(tmp_path)
    client = TestClient(app)
    nid, volume = made["novel_id"], made["volume"]
    before = beats.list_beats(tmp_path, nid, volume)
    new = client.post(f"/api/novels/{nid}/chat-sessions", json={"deduce": False, "started_on": "world"}).json()
    chat_sessions.set_title(tmp_path, nid, new["id"], "测试")
    body = {"page_scope": "world", "text": "把主线第一个节点删了"}
    sent = client.post(f"/api/novels/{nid}/chat/{new['id']}", json=body).text
    events = []
    for block in filter(None, sent.split("\n\n")):
        head, _, data = block.partition("\n")
        events.append((head.removeprefix("event: "), data.removeprefix("data: ")))
    names = [name for name, _ in events]
    assert "beats_edited" in names and "error" not in names, names
    assert len(beats.list_beats(tmp_path, nid, volume)) == len(before) - 1
    change = json.loads(next(data for name, data in events if name == "beats_edited"))["change_id"]
    assert client.post(f"/api/novels/{nid}/beats/undo/{change}").status_code == 200
    assert beats.list_beats(tmp_path, nid, volume) == before


@pytest.mark.volume_flow
@pytest.mark.no_auto_volume
def test_seed_volume_flow_state_is_done_for_the_first_volume_and_pending_for_the_second(tmp_path):
    app, made = fake_app.build(tmp_path)
    svc = app.state.service
    nid = made["novel_id"]
    assert svc.volume_flow_state(nid, made["volume"]) == "done"
    assert svc.volume_flow_state(nid, made["volume2"]) == "pending"
