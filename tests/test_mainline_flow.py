"""卷页固定流程的第 1 步「主线」：节拍的新三栏、一个事务存主线、线页面的计划节点、解析校验、写库被拒进出错暂停、老书升级，
以及流程扩到卷页（Service.volume_flow_state、卷页聊天交给流程、卷页按钮、卷页数据、两个范围互不干扰）。
第 2 步「卷纲」的测试在 test_outline_step.py。

图本身的部分不经 service，直接用 InMemorySaver + Command(resume=…) 驱动流程图（卷流程的 ctx 带 volume）；
经 service 和聊天的部分标 @pytest.mark.volume_flow（不标时 conftest 让卷页不走固定流程）。
"""

import dataclasses
import json
from types import SimpleNamespace

import pytest
from conftest import (
    GUIDE,
    PLAN_GUIDE,
    FakeChat,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_memory,
    chat_send,
    chat_session,
    leave_opening,
    talk_reply,
)
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import inspect, select, text

from novel_platform.app import create_app
from novel_platform.chat.opening import _drafted
from novel_platform.chat.scope import WORLD
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.tasks import mainline_task
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_beats, parse_mainline
from novel_platform.service import Service
from novel_platform.storage import beats, db, lines, novels, plan, seeds, state
from novel_platform.storage.models import Beat, Chapter, Line, Seed

CATEGORIES = {d["name"]: d["category"] for d in GUIDE["docs"]}


def node(goal, **fields) -> dict:
    """模型写的一个主线节点（中文字段名）。"""
    base = {
        "谁": "主角",
        "地点": "海上",
        "目标": goal,
        "冲突": "风浪",
        "结果": "活下来",
        "主角变化": "更能忍",
        "理由": "用了主线串剧情逐级升：先给绝境",
        "备注": "",
        "埋下": "",
        "回收伏笔": "",
    }
    return {**base, **fields}


def mainline(*nodes, line=None) -> str:
    """主线起草回复；line 为 None 表示「线」写 null（书里已有主线时）。"""
    return json.dumps({"线": line, "节点": list(nodes)}, ensure_ascii=False)


NEW_LINE = {"名字": "求生", "作用": "从海上活下来，回到陆地"}
THREE = (node("抱着木板漂在海上"), node("找到荒岛"), node("战胜区域副本 boss"))
RESPOND_DRAFT = json.dumps(
    {"say": "够了", "action": "draft", "question": "", "fixed": 0, "skipped": [{"n": 2, "reason": "作者说过卷末了"}]},
    ensure_ascii=False,
)
OPENING = {"action": "answer", "answers": {"opening": {"text": "掉在海中央，只有一块木板；卷末打赢区域 boss"}}}
SAVE = {"action": "save"}
RETRY = {"action": "retry"}
SKIP_STEP = {"action": "skip_step"}


def pv(out):
    return out["__interrupt__"][0].value


def nodes_of(*goals) -> list[dict]:
    """写库用的节点字段（parse_mainline 给 add_mainline 的样子）。"""
    return [{"goal": g} for g in goals]


@pytest.fixture
def book(tmp_path):
    nid = novels.create(tmp_path, "疯狂水世界")
    vols = [plan.create_volume(tmp_path, nid) for _ in range(2)]
    return SimpleNamespace(root=tmp_path, nid=nid, vols=vols)


class Flow:
    """一卷的主线流程：每卷一条线程，同一个假模型。"""

    def __init__(self, book, volume, fake):
        self.book, self.volume, self.fake = book, volume, fake
        ctx = {"root": book.root, "novel_id": book.nid, "categories": CATEGORIES, "source": "ai", "volume": volume}
        task = mainline_task(PLAN_GUIDE["volume_steps"][0])
        self.cfg = {"configurable": {"thread_id": f"{book.nid}:volume:{volume}"}}
        self.graph = build_flow_graph({"mainline": task}, ctx, lambda task_id: fake, InMemorySaver())

    def start(self):
        return self.graph.invoke(start_input(self.book.nid, ["mainline"]), self.cfg)

    def send(self, reply):
        return self.graph.invoke(Command(resume=reply), self.cfg)

    def to_review(self):
        v = pv(self.start())
        assert (v["kind"], v["scope"], v["question"]) == (
            "question",
            f"volume:{self.volume}",
            "这一卷开头，主角是什么处境？",
        )
        return pv(self.send(OPENING))


def main_lines(root, nid) -> list[Line]:
    with db.session(root, nid) as s:
        return list(s.scalars(select(Line).where(Line.is_main)))


# ---- B3：第一卷建主线、后面的卷只加节点 ----


def test_mainline_save_first_volume_creates_the_main_line_and_later_volumes_only_add_nodes(book):
    fake = FakeChat(responses=[RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    first = Flow(book, book.vols[0], fake)
    review = first.to_review()
    assert review["kind"] == "review" and [d["name"] for d in review["docs"]] == ["主线：求生"]
    out = first.send(SAVE)
    assert "__interrupt__" not in out
    [main] = main_lines(book.root, book.nid)
    assert main.name == "求生" and main.state == ""
    assert out["results"][0]["ref"] == f"line:{main.id}" and out["results"][0]["change_id"] is None

    fake.refill(RESPOND_DRAFT, mainline(node("上岸"), node("夺回船队"), line={"名字": "被忽略", "作用": "x"}))
    second = Flow(book, book.vols[1], fake)
    assert [d["name"] for d in second.to_review()["docs"]] == ["主线：求生"]
    second.send(SAVE)
    assert [x.id for x in main_lines(book.root, book.nid)] == [main.id]  # 仍只有一条主线，「线」被忽略
    for vol, goals in ((book.vols[0], [n["目标"] for n in THREE]), (book.vols[1], ["上岸", "夺回船队"])):
        got = beats.list_beats(book.root, book.nid, vol)
        assert [b["goal"] for b in got] == goals and [b["position"] for b in got] == list(range(1, len(goals) + 1))
        assert all(b["line"]["id"] == main.id and b["state"] == "" for b in got)
        assert "mainline" in plan.volume_steps_done(book.root, book.nid, vol)


# ---- B4：存盘要么全写要么全不写，重试不重复 ----


def test_mainline_atomic_add_mainline_writes_all_or_nothing_and_refuses_a_second_save(book):
    root, nid, vol = book.root, book.nid, book.vols[0]
    line = {"name": "求生", "role": "活下去"}
    bad = [*nodes_of("开头", "中间"), {"goal": "长" * 201}]
    with pytest.raises(InvalidInput):
        beats.add_mainline(root, nid, vol, bad, line)
    assert lines.list_lines(root, nid) == [] and beats.list_beats(root, nid, vol) == []
    assert "mainline" not in plan.volume_steps_done(root, nid, vol)

    saved = beats.add_mainline(root, nid, vol, nodes_of("开头", "中间", "卷末"), line)
    assert len(lines.list_lines(root, nid)) == 1 and len(beats.list_beats(root, nid, vol)) == 3
    assert saved["line"]["name"] == "求生" and [b["goal"] for b in saved["beats"]] == ["开头", "中间", "卷末"]
    assert lines.list_lines(root, nid)[0]["is_main"] is True

    with pytest.raises(InvalidInput, match="这一卷的主线已经存过了"):
        beats.add_mainline(root, nid, vol, nodes_of("开头", "卷末"), line)
    assert len(beats.list_beats(root, nid, vol)) == 3


def test_add_mainline_needs_a_line_name_when_the_book_has_no_main_line_and_reuses_the_existing_one(book):
    root, nid = book.root, book.nid
    with pytest.raises(InvalidInput):
        beats.add_mainline(root, nid, book.vols[0], nodes_of("开头", "卷末"), None)
    main = lines.create_line(root, nid, "旧主线", "作用", is_main=True)
    saved = beats.add_mainline(root, nid, book.vols[0], nodes_of("开头", "卷末"), None)
    assert saved["line"]["id"] == main["id"] and len(lines.list_lines(root, nid)) == 1


# ---- B5：解析时就校验、重问一次后进出错暂停 ----


def test_mainline_parse_bad_draft_is_asked_again_then_pauses_on_error_and_retry_reaches_review(book):
    seed = seeds.add_seed(book.root, book.nid, "猎枪")
    with db.session(book.root, book.nid) as s:
        s.get(Seed, seed["id"]).planted = True
    too_long = mainline(node("开头", 冲突="长" * 201), node("卷末"), line=NEW_LINE)
    wrong_seed = mainline(node("开头"), node("卷末", 回收伏笔="S9"), line=NEW_LINE)
    fake = FakeChat(responses=[RESPOND_DRAFT, too_long, wrong_seed])
    flow = Flow(book, book.vols[0], fake)
    v = flow.to_review()
    assert v["kind"] == "error" and len(fake.calls) == 3  # 回应一次，起草两次（不合格自动重问一次）

    good = mainline(node("开头", 备注="和卷末呼应"), node("卷末", 回收伏笔="S1"), line=NEW_LINE)
    fake.refill(good)
    r = pv(flow.send(RETRY))
    assert r["kind"] == "review" and [d["name"] for d in r["docs"]] == ["主线：求生"]
    draft = flow.graph.get_state(flow.cfg).values["draft"]
    first, last = draft["nodes"]
    assert (first["why"], first["change"], first["note"]) == ("用了主线串剧情逐级升：先给绝境", "更能忍", "和卷末呼应")
    assert last["close_seed_id"] == seed["id"]
    assert draft["line"] == {"name": "求生", "role": "从海上活下来，回到陆地"}


def test_mainline_draft_input_has_the_material_and_the_respond_input_has_the_skills_slot(book):
    main = lines.create_line(book.root, book.nid, "求生", "活下去", is_main=True)
    beats.add_beat(book.root, book.nid, book.vols[0], {"goal": "上一卷的卷末", "line_id": main["id"]})
    beats.add_beat(book.root, book.nid, book.vols[1], {"goal": "已有的场景"})
    beats.add_beat(book.root, book.nid, book.vols[1], {"goal": "待采纳的"}, state="pending")
    fake = FakeChat(responses=[RESPOND_DRAFT, mainline(node("开头"), node("卷末"))])
    Flow(book, book.vols[1], fake).to_review()
    (respond_system, respond_user), (draft_system, draft_user) = fake.calls
    assert "陪作者定这一卷的主线" in respond_system and "## 可用的技巧" in respond_user
    assert "1（已问）：这一卷开头，主角是什么处境？" in respond_user and "2（还没问）" in respond_user
    assert "主线写成一串节点" in draft_system
    for user in (respond_user, draft_user):
        assert "第 2 卷" in user and "书里已有主线「求生」" in user
        assert "## 上一卷末的主线节点\n- 第 1 个：目标：上一卷的卷末" in user
        assert "已有的场景" in user and "待采纳的" not in user
    assert "掉在海中央" in draft_user


# ---- B6、B7：解析规则 ----


def test_mainline_no_seeds_empty_plant_and_close_pass_in_one_go():
    reply = mainline(node("开头", 埋下="", 回收伏笔=""), node("卷末"), line=NEW_LINE)
    found = parse_mainline(reply, {}, set(), None)
    assert [(n["plant"], n["close_seed_id"]) for n in found["nodes"]] == [("", None)] * 2
    assert found["line"] == {"name": "求生", "role": "从海上活下来，回到陆地"}


def test_saving_an_old_draft_node_with_kind_drops_it(book):
    root, nid, vol = book.root, book.nid, book.vols[0]
    nodes = [{"goal": "开头", "kind": "伏笔"}, {"goal": "卷末", "kind": "进展"}]
    saved = beats.add_mainline(root, nid, vol, nodes, {"name": "主线", "role": ""})
    assert len(saved["beats"]) == 2
    assert all(b["line"]["id"] == saved["line"]["id"] and "kind" not in b for b in saved["beats"])
    with pytest.raises(InvalidInput, match="节拍没有这些字段：kind"):
        beats.add_beat(root, nid, vol, {"goal": "x", "kind": "进展"})


def test_mainline_name_taken_new_line_with_an_existing_name_is_rewritten():
    with pytest.raises(AgentOutputError, match="海上"):
        parse_mainline(mainline(node("开头"), node("卷末"), line={"名字": "海上", "作用": ""}), {}, {"海上"}, None)


def test_parse_mainline_rules():
    good = (node("开头"), node("卷末"))
    for bad in (
        mainline(node("只有一个"), line=NEW_LINE),  # 至少开头和卷末
        mainline(*good),  # 没有主线时要写线
        mainline(*good, line={"名字": "", "作用": ""}),
        mainline(node("开头", 理由="长" * 201), node("卷末"), line=NEW_LINE),
        mainline(node(""), node("卷末"), line=NEW_LINE),
    ):
        with pytest.raises(AgentOutputError):
            parse_mainline(bad, {}, set(), None)
    # 已有主线：「线」忽略，节点里的「线」也忽略（节点挂哪条线写库时才定）
    found = parse_mainline(mainline(node("开头", 线="别的线"), node("卷末"), line=NEW_LINE), {}, {"求生"}, "求生")
    assert found["line"] is None and list(found["docs"]) == ["主线：求生"]
    assert all(n["line_id"] is None for n in found["nodes"])


def test_mainline_doc_lists_every_filled_field_per_node_and_skips_empty_ones():
    reply = mainline(node("开头", 备注="", 埋下="木板上的刻字"), node("卷末", 回收伏笔="S1"), line=NEW_LINE)
    doc = parse_mainline(reply, {"S1": "a" * 12}, set(), None)["docs"]["主线：求生"]
    first, second = doc.split("\n\n")[1:]  # 第一段是线的作用
    assert first.splitlines()[0] == "1. 开头" and "埋下：木板上的刻字" in first and "备注" not in first
    assert "主角变化：更能忍" in first and "理由：用了主线串剧情逐级升：先给绝境" in first and "种类" not in first
    assert "回收：S1" in second
    assert doc.startswith("作用：从海上活下来，回到陆地")


# ---- B8：写库被拒进出错暂停 ----


def test_commit_error_pause_refused_write_pauses_retry_writes_once_and_skip_marks_done(book, monkeypatch):
    real = beats.add_mainline

    def refuse(*args, **kwargs):
        raise InvalidInput("测试")

    fake = FakeChat(responses=[RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    flow = Flow(book, book.vols[0], fake)
    flow.to_review()
    monkeypatch.setattr(beats, "add_mainline", refuse)
    v = pv(flow.send(SAVE))
    assert (v["kind"], v["message"]) == ("error", "测试")
    assert beats.list_beats(book.root, book.nid, book.vols[0]) == []
    monkeypatch.setattr(beats, "add_mainline", real)
    out = flow.send(RETRY)
    assert "__interrupt__" not in out
    assert len(beats.list_beats(book.root, book.nid, book.vols[0])) == 3

    fake.refill(RESPOND_DRAFT, mainline(node("开头"), node("卷末")))
    other = Flow(book, book.vols[1], fake)
    other.to_review()
    monkeypatch.setattr(beats, "add_mainline", refuse)
    assert pv(other.send(SAVE))["kind"] == "error"
    out = other.send(SKIP_STEP)
    assert "__interrupt__" not in out
    assert beats.list_beats(book.root, book.nid, book.vols[1]) == []
    assert "mainline" in plan.volume_steps_done(book.root, book.nid, book.vols[1])


# ---- B9：线页面显示节点 ----


@pytest.fixture
def api(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    vol = plan.first_volume(tmp_path, nid)
    return SimpleNamespace(client=client, root=tmp_path, nid=nid, vol=vol, base=f"/api/novels/{nid}")


def _done_card(root, nid, vol) -> str:
    card_id = plan.new_card_id(root, nid)
    plan.add_card(root, nid, card_id, "", "# 卡\n正文", volume=vol)
    plan.add_card_chapter(root, nid, card_id, "章", "正文", volume=vol)
    with db.session(root, nid) as s:
        assert {c.status for c in s.scalars(select(Chapter).where(Chapter.card_id == card_id))} == {plan.DONE}
    return card_id


def test_line_nodes_carry_every_confirmed_beat_with_its_state(api):
    root, nid, vol = api.root, api.nid, api.vol
    main = lines.create_line(root, nid, "求生", "活下去", is_main=True)
    on_main = {"line_id": main["id"]}
    first = beats.add_beat(root, nid, vol, {"goal": "漂流", "why": "先给绝境", "change": "学会忍", **on_main})
    written = beats.add_beat(root, nid, vol, {"goal": "已写完", **on_main})
    beats.add_beat(root, nid, vol, {"goal": "待采纳", **on_main}, state="pending")
    second = beats.add_beat(root, nid, vol, {"goal": "上岛", **on_main})
    card_id = _done_card(root, nid, vol)
    with db.session(root, nid) as s:
        s.get(Beat, written["id"]).card_id = card_id
    lines.add_record(root, nid, main["id"], "正文", card_id=card_id)  # 节点要在线上有记录才算写完
    before = lines.read_line(root, nid, main["id"])

    got = api.client.get(f"{api.base}/lines/{main['id']}").json()
    assert "planned" not in got
    assert [p["id"] for p in got["nodes"]] == [first["id"], written["id"], second["id"]]
    assert [p["node"] for p in got["nodes"]] == ["plan", "written", "plan"]
    assert (got["nodes"][0]["why"], got["nodes"][0]["change"]) == ("先给绝境", "学会忍")
    assert got["nodes"][0]["volume"] == {"id": vol, "position": 1, "name": ""}
    assert got["records"] == before["records"]


# ---- B10：节拍新三栏 ----


def test_beat_why_change_note_round_trip_through_the_api_and_beat_proposals(api):
    vbase = f"{api.base}/volumes/{api.vol}"
    made = api.client.post(f"{vbase}/beats", json={"goal": "漂流", "why": "绝境", "change": "学会忍", "note": "备一句"})
    assert made.status_code == 200, made.text
    assert (made.json()["why"], made.json()["change"], made.json()["note"]) == ("绝境", "学会忍", "备一句")
    r = api.client.put(f"{api.base}/beats/{made.json()['id']}", json={"why": "换个理由", "note": ""})
    assert r.status_code == 200, r.text
    [got] = api.client.get(f"{vbase}/beats").json()
    assert (got["why"], got["change"], got["note"]) == ("换个理由", "学会忍", "")
    plain = api.client.post(f"{vbase}/beats", json={"goal": "不带三栏"}).json()
    assert (plain["why"], plain["change"], plain["note"]) == ("", "", "")
    too_long = api.client.post(f"{vbase}/beats", json={"goal": "x", "why": "长" * 201})
    assert too_long.status_code == 400

    with_three = {"目标": "上岛", "理由": "换场景", "主角变化": "有了落脚点", "备注": "可删"}
    [found] = parse_beats(json.dumps({"beats": [with_three]}, ensure_ascii=False), {}, {})
    assert (found["why"], found["change"], found["note"]) == ("换场景", "有了落脚点", "可删")
    [bare] = parse_beats(json.dumps({"beats": [{"目标": "上岛"}]}, ensure_ascii=False), {}, {})
    assert (bare["why"], bare["change"], bare["note"]) == ("", "", "")


# ---- B11：老书升级 ----


def _volume_columns(conn) -> set[str]:
    return {c["name"] for c in inspect(conn).get_columns("volumes")}


def test_mainline_upgrade_marks_used_volumes_done_and_is_idempotent(tmp_path):
    """_add_mainline 再 _add_volume_steps：有卷纲的卷两步都记做完，只有节拍的卷只记主线，什么都没有的卷不记；旧列删掉。"""
    nid = novels.create(tmp_path, "老书")
    with_outline, with_beat, title_only = (plan.create_volume(tmp_path, nid) for _ in range(3))
    plan.write_outline(tmp_path, nid, "# 第一卷\n主角落海。", volume=with_outline)
    beat = beats.add_beat(tmp_path, nid, with_beat, {"goal": "漂流"})
    plan.write_outline(tmp_path, nid, "# 第三卷\n\n## 这一卷讲什么\n", volume=title_only)
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        for column in ("why", "change", "note"):
            conn.execute(text(f'ALTER TABLE beats DROP COLUMN "{column}"'))
        conn.execute(text("ALTER TABLE volumes DROP COLUMN steps_done"))
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_mainline) + 1}"))  # 21

    for _ in range(2):  # 第二次升级不报错、结果不变
        db.ensure_schema(engine)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
            assert {"why", "change", "note"} <= {c["name"] for c in inspect(conn).get_columns("beats")}
            assert "steps_done" in _volume_columns(conn) and "mainline_done" not in _volume_columns(conn)
        done = [plan.volume_steps_done(tmp_path, nid, v) for v in (with_outline, with_beat, title_only)]
        assert done == [["mainline", "outline"], ["mainline"], []]
        [got] = beats.list_beats(tmp_path, nid, with_beat)
        assert got["id"] == beat["id"] and (got["why"], got["change"], got["note"]) == ("", "", "")


def test_mainline_upgrade_also_marks_a_volume_with_a_card_done(tmp_path):
    """只有故事卡的卷：升级后只记主线做完，卷纲一步还要走；再升一遍结果不变。"""
    nid = novels.create(tmp_path, "老书")
    vol = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, plan.new_card_id(tmp_path, nid), "", "# 卡\n正文", volume=vol)
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE volumes DROP COLUMN steps_done"))
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_mainline) + 1}"))
    for _ in range(2):
        db.ensure_schema(engine)
        assert plan.volume_steps_done(tmp_path, nid, vol) == ["mainline"]
        with engine.connect() as conn:
            assert "mainline_done" not in _volume_columns(conn)
    with engine.begin() as conn:  # 按新模型建的表再跑一遍：什么都不改
        db._add_volume_steps(conn)
    assert plan.volume_steps_done(tmp_path, nid, vol) == ["mainline"]


def test_mark_volume_step_done_and_new_volumes_start_undone(book):
    assert plan.volume_steps_done(book.root, book.nid, book.vols[0]) == []
    plan.mark_volume_step_done(book.root, book.nid, book.vols[0], "mainline")
    plan.mark_volume_step_done(book.root, book.nid, book.vols[0], "mainline")  # 重复记不重复加
    assert plan.volume_steps_done(book.root, book.nid, book.vols[0]) == ["mainline"]
    assert plan.volume_steps_done(book.root, book.nid, book.vols[1]) == []
    with pytest.raises(InvalidInput):
        plan.mark_volume_step_done(book.root, book.nid, book.vols[0], "chapter")


# ---- 流程扩到卷页：经 Service 和聊天 ----

Q1 = PLAN_GUIDE["volume_steps"][0]["questions"][0]["question"]
SKILLS = PLAN_GUIDE["volume_steps"][0]["skills"]
FOLLOW_UP = json.dumps({"say": "好", "action": "ask", "question": "他为什么落海？", "fixed": 0, "skipped": []})
ASK_ENDING = json.dumps({"say": "好", "action": "ask", "question": "", "fixed": 2, "skipped": []})
ALL_ASKED = json.dumps({"say": "够了", "action": "draft", "question": "", "fixed": 0, "skipped": []})
VOLUME_CHAT = "## 现在在聊这一卷"  # chat_volume.md 的标题：卷页自由聊天的系统提示里有它


def systems(chat) -> list[str]:
    return [seen[0].content for seen in chat.seen]


def events_named(events, name) -> list[dict]:
    return [e["data"] for e in events if e["event"] == name]


class Page:
    """一本书的第一卷，卷页的聊天、按钮和接口都从这里发。opened 为真时世界观已开完书。
    outline_done 为真时建卷后就把第 2 步「卷纲」记为做完：只测主线的测试存下或跳过主线后流程就结束，不用给卷纲的回复。"""

    def __init__(self, tmp_path, script=(), *, opened=True, plan_guide=PLAN_GUIDE, outline_done=True):
        self.chat = FakeToolChat(script=[ai_message(x) for x in script])
        self.svc = Service(tmp_path, lambda: self.chat, GUIDE, plan_guide=plan_guide)
        self.client = TestClient(create_app(self.svc))
        self.root, self.nid = tmp_path, self.svc.create_novel("书")
        if opened:
            leave_opening(self.svc, self.nid)
        self.vol = plan.first_volume(tmp_path, self.nid)
        if outline_done:
            plan.mark_volume_step_done(tmp_path, self.nid, self.vol, "outline")
        self.scope = f"volume:{self.vol}"
        self.base = f"/api/novels/{self.nid}"

    def send(self, text="聊聊这一卷") -> list[dict]:
        return list(chat_send(self.svc, self.nid, self.scope, text))

    def press(self, move) -> list[dict]:
        return list(self.svc.chat.step(self.nid, chat_session(self.svc, self.nid, self.scope), move, self.scope))

    def outline(self) -> dict:
        got = self.client.get(f"{self.base}/volumes/{self.vol}/outline")
        assert got.status_code == 200, got.text
        return got.json()

    def pending(self) -> dict:
        return self.svc.pending_flow(self.nid, self.scope)


@pytest.mark.volume_flow
def test_mainline_first_message_on_a_new_volume_goes_to_the_flow(tmp_path):
    page = Page(tmp_path, [FOLLOW_UP])
    events = page.send("掉在海中央，只有一块木板")
    assert systems(page.chat) == [load_prompt("mainline_respond")]  # 不是卷页自由聊天的 chat_volume
    [step] = events_named(events, "step")
    assert (step["step_id"], step["phase"], step["question"], step["total"]) == (
        "mainline",
        "question",
        "他为什么落海？",
        2,
    )
    assert "掉在海中央" in page.chat.seen[0][-1].content  # 作者第一句话是对第 1 题的回答


@pytest.mark.volume_flow
def test_mainline_respond_follow_up_limit_and_skills_are_found_before_every_answer(book, monkeypatch):
    real = PROMPTS_DIR / "skills"
    if not all((real / "03_卷纲" / f"{name}.md").exists() for name in SKILLS):
        pytest.skip("技巧库不在仓库里（.gitignore），本机没有这四条")
    monkeypatch.setenv("SKILLS_DIR", str(real))
    picked = SKILLS[:3]
    pick = json.dumps({"names": picked}, ensure_ascii=False)
    replies = [
        pick,
        FOLLOW_UP,
        pick,
        FOLLOW_UP,
        pick,
        FOLLOW_UP,
        pick,
        ALL_ASKED,
        pick,
        mainline(*THREE, line=NEW_LINE),
    ]
    fake = FakeChat(responses=replies)
    flow = Flow(book, book.vols[0], fake)
    flow.start()
    follow = {"action": "answer", "answers": {"followup": {"text": "被人推下去的"}}}
    kinds = [pv(flow.send(OPENING)), pv(flow.send(follow)), pv(flow.send(follow))]
    assert [(v["kind"], v["question_id"]) for v in kinds] == [
        ("question", "followup"),
        ("question", "followup"),
        ("question", "ending"),  # 追问到上限，改问第 2 个固定问题
    ]
    review = pv(flow.send({"action": "answer", "answers": {"ending": {"text": "打赢区域 boss"}}}))
    assert review["kind"] == "review" and len(fake.calls) == 10
    for n, (system, user) in enumerate(fake.calls):
        if n % 2 == 0:  # 挑技巧：目录就是这一步的四条名单
            assert system == load_prompt("skill_pick") and all(f"- {name}：" in user for name in SKILLS)
        else:  # 回应和起草：带着挑出的三条全文
            assert all(f"### {name}\n" in user for name in picked)
    assert [c[0] for c in fake.calls[1::2]] == [load_prompt("mainline_respond")] * 4 + [load_prompt("mainline_draft")]


@pytest.mark.volume_flow
def test_mainline_parse_failure_reaches_the_chat_as_an_error_and_the_next_message_retries(tmp_path):
    too_long = mainline(node("开头", 冲突="长" * 201), node("卷末"), line=NEW_LINE)
    wrong_seed = mainline(node("开头"), node("卷末", 回收伏笔="S9"), line=NEW_LINE)
    page = Page(tmp_path, [RESPOND_DRAFT, too_long, wrong_seed, mainline(node("开头"), node("卷末"), line=NEW_LINE)])
    first = page.send("掉在海中央")
    assert events_named(first, "error") and page.pending()["kind"] == "error"
    again = page.send("再来一次")
    assert not events_named(again, "error")
    [draft] = events_named(again, "flow_draft")
    assert [d["name"] for d in draft["docs"]] == ["主线：求生"]
    assert page.pending()["kind"] == "review"


@pytest.mark.volume_flow
def test_commit_error_pause_in_the_chat_then_retry_writes_once(tmp_path, monkeypatch):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    page.send("掉在海中央")
    real = beats.add_mainline

    def refuse(*args, **kwargs):
        raise InvalidInput("测试")

    monkeypatch.setattr(beats, "add_mainline", refuse)
    refused = page.press("save")
    assert events_named(refused, "error") == [{"message": "测试"}]
    assert page.pending()["kind"] == "error" and beats.list_beats(page.root, page.nid, page.vol) == []
    monkeypatch.setattr(beats, "add_mainline", real)
    retried = page.send("再试一次")
    [step] = events_named(retried, "step")
    assert step["phase"] == "done" and step["next"] is None
    assert events_named(retried, "token")[-1]["text"] == "这一卷的主线定好了，接着聊吧。"
    assert len(beats.list_beats(page.root, page.nid, page.vol)) == 3
    assert page.svc.volume_flow_state(page.nid, page.vol) == "done"


@pytest.mark.volume_flow
def test_mainline_skip_calls_no_model_and_the_volume_page_goes_back_to_free_chat(tmp_path):
    page = Page(tmp_path, ["好，聊卷纲"])
    skipped = page.press("skip_step")
    assert page.chat.seen == []  # 跳过不调模型
    [step] = events_named(skipped, "step")
    assert step["phase"] == "done" and step["next"] is None and step["total"] == 2
    assert events_named(skipped, "token")[0]["text"] == "主线这一步先跳过，接着聊吧。"
    assert "mainline" in plan.volume_steps_done(page.root, page.nid, page.vol)
    page.send()
    [system] = systems(page.chat)
    assert VOLUME_CHAT in system


def test_volume_material_beats_shows_confirmed_beats_with_their_reason(tmp_path):
    page = Page(tmp_path, ["好"])
    plan.mark_volume_step_done(page.root, page.nid, page.vol, "mainline")
    beats.add_beat(page.root, page.nid, page.vol, {"goal": "漂流", "why": "加压力"})
    beats.add_beat(page.root, page.nid, page.vol, {"goal": "上岛"})
    beats.add_beat(page.root, page.nid, page.vol, {"goal": "AI 提的"}, state="pending")
    page.send()
    said = [m.content for m in page.chat.seen[0] if m.type == "human"][-1]
    section = said.split("### 本卷节拍表（按顺序，含主线节点）\n", 1)[1]
    assert "目标：漂流" in section and "理由：加压力" in section and "目标：上岛" in section
    assert "AI 提的" not in said


@pytest.mark.volume_flow
def test_no_plan_guide_volume_page_chats_freely_and_refuses_a_volume_flow(tmp_path):
    page = Page(tmp_path, ["好"], plan_guide=None)
    assert page.svc.volume_flow_state(page.nid, page.vol) == "off"
    page.send()
    assert VOLUME_CHAT in systems(page.chat)[0]
    with pytest.raises(InvalidInput):
        page.svc.start_flow(page.nid, page.scope, ["mainline"])


@pytest.mark.volume_flow
def test_mainline_waits_opening_until_the_world_is_done(tmp_path):
    page = Page(tmp_path, ["好", FOLLOW_UP], opened=False)
    shown = page.outline()
    assert (shown["volume_flow"], shown["flow"], shown["flow_opening"]) == ("waiting", None, None)
    page.send()
    assert VOLUME_CHAT in systems(page.chat)[0]
    leave_opening(page.svc, page.nid)
    assert page.outline()["volume_flow"] == "pending"
    page.send("掉在海中央")
    assert systems(page.chat)[1] == load_prompt("mainline_respond")


@pytest.mark.volume_flow
def test_mainline_manual_start_while_the_world_is_still_opening(tmp_path):
    page = Page(tmp_path, [FOLLOW_UP], opened=False)
    body = {"scope": page.scope}
    started = page.client.post(f"{page.base}/flows/start", json=body)
    assert started.status_code == 200, started.text
    assert started.json()["pending"] is True and started.json()["question"] == Q1
    assert page.chat.seen == []  # 第 1 题问原文，不调模型
    shown = page.outline()
    assert shown["volume_flow"] == "pending" and shown["flow"]["phase"] == "question"
    page.send("掉在海中央")
    assert systems(page.chat) == [load_prompt("mainline_respond")]
    again = page.client.post(f"{page.base}/flows/start", json=body)
    assert again.status_code == 400 and "正在进行" in again.text


def _step(client, url, body) -> tuple[int, list]:
    with client.stream("POST", url, json=body) as response:
        if response.status_code != 200:
            return response.status_code, []
        events, name = [], None
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                events.append((name, json.loads(line[len("data: ") :])))
        return 200, events


@pytest.mark.volume_flow
def test_step_page_scope_picks_which_flow_the_button_acts_on(tmp_path):
    page = Page(tmp_path, opened=False)  # 世界观还在开书
    page.svc.start_flow(page.nid, page.scope, ["mainline"])  # 作者在卷页手动开始了主线
    url = f"{page.base}/chat/{chat_session(page.svc, page.nid, page.scope)}/step"
    status, events = _step(page.client, url, {"move": "skip_step", "page_scope": page.scope})
    assert status == 200 and [d["phase"] for n, d in events if n == "step"] == ["done"]
    assert "mainline" in plan.volume_steps_done(page.root, page.nid, page.vol)

    status, events = _step(page.client, url, {"move": "skip_step"})  # 不给 page_scope：世界观页的开书
    assert status == 200
    [step] = [d for n, d in events if n == "step"]
    assert (step["step_id"], step["phase"]) == ("s1", "done") and step["next"] is not None  # 开书的确认卡
    assert "s1" in state.world_done(page.root, page.nid)

    status, _ = _step(page.client, url, {"move": "skip_step", "page_scope": "x" * 201})
    assert status == 422


@pytest.mark.volume_flow
def test_step_on_a_volume_without_a_pending_mainline_is_refused(tmp_path):
    page = Page(tmp_path, opened=False)  # 世界观没开完、也没手动开始：waiting
    with pytest.raises(InvalidInput, match="没有进行中的固定步骤"):
        page.press("skip_step")


@pytest.mark.volume_flow
def test_outline_flow_state_survives_a_reload(tmp_path):
    page = Page(tmp_path, [ASK_ENDING])
    first = page.outline()
    opening = {"step_id": "mainline", "title": "主线", "index": 0, "total": 2, "phase": "question", "question": Q1}
    assert (first["volume_flow"], first["flow"], first["flow_opening"]) == ("pending", None, opening)
    page.send("掉在海中央")
    second = page.outline()
    assert second["flow"]["phase"] == "question" and second["flow"]["step_id"] == "mainline"
    assert second["flow"]["question"] == PLAN_GUIDE["volume_steps"][0]["questions"][1]["question"]
    assert second["flow_opening"] is None
    page.press("skip_step")
    third = page.outline()
    assert (third["volume_flow"], third["flow"], third["flow_opening"]) == ("done", None, None)


@pytest.mark.volume_flow
def test_flow_scopes_world_and_volume_do_not_mix_and_deleting_the_book_takes_every_flow_lock(tmp_path):
    page = Page(tmp_path, opened=False)
    svc, nid = page.svc, page.nid
    world = svc.start_flow(nid, "world", ["s1"])
    volume = svc.start_flow(nid, page.scope, ["mainline"])
    assert (world["task"], world["scope"]) == ("s1", "world")
    assert (volume["task"], volume["scope"], volume["question"]) == ("mainline", page.scope, Q1)
    assert svc.pending_flow(nid, "world") == world and svc.pending_flow(nid, page.scope) == volume
    got = page.client.get(f"{page.base}/flows/pending", params={"scope": page.scope}).json()
    assert got["question"] == Q1
    with pytest.raises(InvalidInput):
        svc.start_flow(nid, page.scope, ["s1"])  # 卷范围不看给的队列，这一卷的流程正在进行
    assert (
        page.client.post(f"{page.base}/flows/start", json={"scope": "volume:" + "a" * 12, "queue": []}).status_code
        == 404
    )
    assert page.client.delete(page.base).status_code == 200
    assert {f"{nid}:world", f"{nid}:{page.scope}"} <= set(svc._flow_locks)
    assert nid not in [b["id"] for b in page.client.get("/api/novels").json()]


# ---- B22–B27：新书不再自带第一卷 ----


def zero_volume_app(tmp_path):
    svc = Service(tmp_path, lambda: FakeToolChat(script=[]), GUIDE, plan_guide=PLAN_GUIDE)
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    return svc, client, nid


@pytest.mark.no_auto_volume
def test_new_book_no_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    assert client.get(f"/api/novels/{nid}/volumes").json() == []


@pytest.mark.no_auto_volume
def test_overview_no_volume_suggests_creating_the_first_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    leave_opening(svc, nid)
    got = client.get(f"/api/novels/{nid}/overview")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["next"]["text"] == "还没有卷，先新建第一卷"
    assert body["next"]["primary"] == {"label": "去新建", "action": "goto", "target": f"#/n/{nid}"}
    assert body["volumes"] == []


@pytest.mark.no_auto_volume
def test_opening_done_no_volume_points_to_creating_the_first_volume(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    session = chat_session(svc, nid, "world")
    events = list(svc.chat.step(nid, session, "skip_step"))  # GUIDE 只有一站：跳过它就开完书
    assert events_named(events, "error") == []
    step = events_named(events, "step")[-1]
    assert step["phase"] == "done"
    assert step["next"]["primary"] == {"label": "去新建第一卷", "action": "goto", "target": f"#/n/{nid}"}
    assert step["next"]["text"] == "世界观补完了，先新建第一卷吧？"

    other = client.post("/api/novels", json={"title": "另一本"}).json()["novel_id"]
    svc.start_flow(other, "world", ["s1"])
    out = svc.reply_flow(other, "world", {"action": "skip_step"})
    assert out["next"] == client.get(f"/api/novels/{other}/overview").json()["next"]
    assert out["next"]["text"] == "还没有卷，先新建第一卷"


@pytest.mark.no_auto_volume
def test_delete_no_volume_book(tmp_path):
    svc, client, nid = zero_volume_app(tmp_path)
    assert client.delete(f"/api/novels/{nid}").status_code == 200
    assert nid not in [b["id"] for b in client.get("/api/novels").json()]


def test_auto_first_volume_switch_gives_new_books_one_volume(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    assert len(plan.list_volumes(tmp_path, svc.create_novel("书"))) == 1


@pytest.mark.no_auto_volume
def test_auto_first_volume_switch_off_and_old_books_keep_their_volume(tmp_path):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)
    assert plan.list_volumes(tmp_path, svc.create_novel("书")) == []
    old = novels.create(tmp_path, "旧书")  # 改动前建的书：建书时自带了第一卷
    plan.create_volume(tmp_path, old)
    engine = db.engine_for(tmp_path, old)
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_mainline) + 1}"))
    db.ensure_schema(engine)
    assert len(plan.list_volumes(tmp_path, old)) == 1


# ---- 主线建议卡：审稿内容带给页面画线的 preview（草稿只在断点里，不写库） ----


def _planted_seed(root, nid, what) -> dict:
    seed = seeds.add_seed(root, nid, what)
    with db.session(root, nid) as s:
        s.get(Seed, seed["id"]).planted = True
    return seed


def _line_serial(root, nid) -> int:
    with db.session(root, nid) as s:
        return novels.get_book(s, nid).line_serial


CLOSING = (node("抱着木板漂在海上"), node("找到荒岛", 回收伏笔="S1"), node("战胜区域副本 boss"))


@pytest.mark.volume_flow
def test_mainline_review_preview_reaches_the_pause_the_chat_event_and_the_outline(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*CLOSING, line=NEW_LINE)])
    _planted_seed(page.root, page.nid, "猎枪")
    events = page.send("掉在海中央")
    [drafted] = events_named(events, "flow_draft")
    for preview in (page.pending()["preview"], drafted["preview"], page.outline()["flow"]["preview"]):
        assert (preview["name"], preview["role"], preview["new"]) == ("求生", "从海上活下来，回到陆地", True)
        assert "line_id" not in preview
        assert preview["serial"] == _line_serial(page.root, page.nid) + 1
        assert preview["volume"]["id"] == page.vol and preview["volume"]["position"] == 1
        assert len(preview["nodes"]) == len(CLOSING)
        first = preview["nodes"][0]
        assert (first["goal"], first["change"], first["why"]) == (
            "抱着木板漂在海上",
            "更能忍",
            "用了主线串剧情逐级升：先给绝境",
        )
        closing = preview["nodes"][1]
        assert (closing["close"], closing["close_what"]) == ("S1", "猎枪") and "kind" not in closing
        assert (first["close"], first["close_what"]) == ("", "")
    assert lines.list_lines(page.root, page.nid) == []  # 草稿不进库


@pytest.mark.volume_flow
def test_mainline_preview_serial_is_the_colour_the_saved_line_gets(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    page.send("掉在海中央")
    serial = page.pending()["preview"]["serial"]
    page.press("save")
    [main] = main_lines(page.root, page.nid)
    assert main.serial == serial


@pytest.mark.volume_flow
def test_mainline_preview_existing_line_takes_the_main_lines_colour_and_role(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE), RESPOND_DRAFT, mainline(*THREE)])
    page.send("掉在海中央")
    page.press("save")
    [main] = main_lines(page.root, page.nid)
    page.vol = plan.create_volume(page.root, page.nid)
    page.scope = f"volume:{page.vol}"
    page.send("上了岸")
    preview = page.pending()["preview"]
    assert (preview["new"], preview["serial"], preview["role"]) == (False, main.serial, "从海上活下来，回到陆地")
    assert preview["name"] == "求生" and preview["volume"]["position"] == 2


@pytest.mark.volume_flow
def test_mainline_draft_replaced_by_a_revision_and_dropped_by_skip(tmp_path):
    revised = (node("被渔船救起"), node("卷末夺船"))
    page = Page(
        tmp_path,
        [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE), talk_reply("revise"), mainline(*revised, line=NEW_LINE)],
    )
    page.send("掉在海中央")
    page.send("换一个开头")
    preview = page.pending()["preview"]
    assert [n["goal"] for n in preview["nodes"]] == ["被渔船救起", "卷末夺船"]
    page.press("skip_step")
    assert lines.list_lines(page.root, page.nid) == [] and beats.list_beats(page.root, page.nid, page.vol) == []
    assert "mainline" in plan.volume_steps_done(page.root, page.nid, page.vol)


@pytest.mark.volume_flow
def test_review_without_preview_sends_the_draft_without_the_key(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    task = page.svc.volume_tasks["mainline"]

    def parse(reply, ctx):  # 改动前起草、停在审稿的旧稿：没有 preview
        draft = task.parse(reply, ctx)
        draft.pop("preview")
        return draft

    page.svc.volume_tasks["mainline"] = dataclasses.replace(task, parse=parse)
    [drafted] = events_named(page.send("掉在海中央"), "flow_draft")
    assert set(drafted) == {"docs", "can_revise", "scope", "task", "title", "version", "revisions"}
    assert "preview" not in page.pending() and "preview" not in page.outline()["flow"]


@pytest.mark.volume_flow
def test_mainline_drafted_note_points_to_the_suggestion_card(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE)])
    page.send("掉在海中央")
    note = "（起草了：主线：求生；稿在聊天的建议卡里，采纳后在节拍表和线页面里看到）"
    last = [m for m in chat_memory(page.svc, page.nid, page.scope) if isinstance(m, AIMessage)][-1]
    assert last.content.endswith(note)  # 摘要只留给模型
    history = chat_history(page.svc, page.nid, page.scope)["messages"]
    assert all("起草了" not in m["text"] for m in history if m["role"] == "assistant")
    # 世界观开书起草后那句不变
    assert _drafted([{"name": "总纲"}], WORLD) == "（起草了：总纲；稿在页面上，存下后可在设定里看到）"
