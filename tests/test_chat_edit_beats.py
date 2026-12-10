"""聊天里读、改节拍（read_beats、edit_beats）：每个页面都有、改哪一卷按节拍 id 和卷号定、改好并发 beats_edited、线和伏笔的对应、失败如实说、材料里节拍带 id 和页面编号、
历史重放带 undoable。用脚本化的假模型驱动真实的聊天流程。"""

import pytest
from conftest import PLAN_GUIDE, FakeToolChat, ai_message, chat_history, chat_send, leave_opening, usable_tools

from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import beats, db, lines, plan, refs, seeds
from novel_platform.storage.models import Chapter, Seed

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))


def make(tmp_path):
    fake = FakeToolChat(script=[])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, plan.first_volume(tmp_path, nid), fake


def tools_of(svc, nid, scope, *, new_card=False):
    page = Page(scope, new_card=new_card)
    context = svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, False))
    return {t.name for t in usable_tools(context)}


def add(svc, nid, volume, goal, **fields):
    return beats.add_beat(svc.root, nid, volume, {"goal": goal, **fields})["id"]


def started_card(svc, nid, volume, beat_ids):
    card_id = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card_id, "", "# 卡\n正文", volume=volume)
    chapter = plan.add_planned_chapter(svc.root, nid, card_id, volume=volume)
    with db.session(svc.root, nid) as s:
        s.get(Chapter, chapter["id"]).status = "partial"
        for beat_id in beat_ids:
            s.get(beats.Beat, beat_id).card_id = card_id
    return card_id


def run_edit(svc, nid, volume, fake, ops, summary="改了节拍"):
    fake.script += [ai_message("", ("edit_beats", {"ops": ops, "summary": summary})), ai_message("改好了")]
    return list(chat_send(svc, nid, f"volume:{volume}", "改一下节拍"))


def edited(events):
    return [e["data"] for e in events if e["event"] == "beats_edited"]


def tool_replies(fake):
    return [m.content for m in fake.seen[-1] if m.type == "tool"]


def test_edit_beats_changes_the_table_and_sends_one_event(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    first, second = add(svc, nid, volume, "甲"), add(svc, nid, volume, "乙")
    events = run_edit(
        svc,
        nid,
        volume,
        fake,
        [{"op": "delete", "beat": first}, {"op": "edit", "beat": second, "fields": {"conflict": "撞车"}}],
        summary="删了甲，乙加了冲突",
    )
    got = beats.list_beats(svc.root, nid, volume)
    assert [(b["goal"], b["conflict"]) for b in got] == [("乙", "撞车")]
    [data] = edited(events)
    assert data["volume"] == volume and data["summary"] == "删了甲，乙加了冲突" and len(data["change_id"]) == 12
    reply = tool_replies(fake)[-1]
    assert reply.startswith("已改：删了甲，乙加了冲突") and "目标：甲" in reply and "冲突：撞车" in reply


def test_new_beats_hang_on_the_main_line_and_refs_and_seed_codes_map_to_ids(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    main = lines.create_line(svc.root, nid, "主线", "作用")
    lines.edit_line(svc.root, nid, main["id"], is_main=True)
    side = lines.create_line(svc.root, nid, "暗线", "作用")
    seed = seeds.add_seed(svc.root, nid, "猎枪")
    with db.session(svc.root, nid) as s:
        s.get(Seed, seed["id"]).planted = True
    kept = add(svc, nid, volume, "原有的")
    side_ref = refs.make_ref(refs.LINE, side["id"])
    run_edit(
        svc,
        nid,
        volume,
        fake,
        [
            {"op": "add", "after": "end", "fields": {"goal": "新的"}},
            {"op": "edit", "beat": kept, "fields": {"line": side_ref, "close_seed": "S1"}},
        ],
    )
    got = {b["goal"]: b for b in beats.list_beats(svc.root, nid, volume)}
    assert (got["新的"]["line"]["id"], got["新的"]["state"]) == (main["id"], "")
    assert got["原有的"]["line"]["id"] == side["id"] and got["原有的"]["close_seed"]["id"] == seed["id"]


def test_a_refused_batch_is_reported_and_writes_nothing(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    free, written = add(svc, nid, volume, "甲"), add(svc, nid, volume, "乙")
    started_card(svc, nid, volume, [written])
    before = beats.list_beats(svc.root, nid, volume)
    events = run_edit(svc, nid, volume, fake, [{"op": "delete", "beat": free}, {"op": "delete", "beat": written}])
    reply = tool_replies(fake)[-1]
    assert reply.startswith("失败，库里什么都没改：") and "已经开始写了" in reply
    assert edited(events) == [] and beats.list_beats(svc.root, nid, volume) == before
    run_edit(
        svc, nid, volume, fake, [{"op": "add", "after": "end", "fields": {"goal": "x", "line": "line:zzzzzzzzzzzz"}}]
    )
    assert tool_replies(fake)[-1].startswith("失败，库里什么都没改：")


def test_the_volume_material_numbers_beats_like_the_page_and_marks_started_cards(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    first = add(svc, nid, volume, "甲目标")
    beats.add_beat(svc.root, nid, volume, {"goal": "待确认目标"}, state="pending")
    third = add(svc, nid, volume, "丙目标")
    started_card(svc, nid, volume, [third])
    fake.script.append(ai_message("好"))
    list(chat_send(svc, nid, f"volume:{volume}", "聊聊"))
    said = [m.content for m in fake.seen[-1] if m.type == "human"][-1]
    assert f"- 第 1 个（id {first}）" in said and f"- 第 3 个（id {third}）" in said
    assert "待确认目标" not in said
    assert "（卡已开写，不能改）" in next(row for row in said.splitlines() if f"（id {third}）" in row)
    assert "### 没收的伏笔" in said and "### 本卷节拍表（按顺序，含主线节点）" in said


def test_history_replays_the_row_with_undoable(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    first = add(svc, nid, volume, "甲")
    add(svc, nid, volume, "乙")
    [data] = edited(run_edit(svc, nid, volume, fake, [{"op": "delete", "beat": first}]))

    def replayed():
        rows = chat_history(svc, nid, f"volume:{volume}")["messages"]
        return [m["data"] for m in rows if m.get("event") == "beats_edited"]

    assert [x["undoable"] for x in replayed()] == [True]
    beats.undo_edit(svc.root, nid, data["change_id"])
    assert [x["undoable"] for x in replayed()] == [False]


def test_fields_only_take_the_listed_keys_and_an_old_kind_is_silently_dropped(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    main = lines.create_line(svc.root, nid, "主线", "作用")
    lines.edit_line(svc.root, nid, main["id"], is_main=True)
    side = lines.create_line(svc.root, nid, "暗线", "作用")
    kept = add(svc, nid, volume, "原有的")
    before = beats.list_beats(svc.root, nid, volume)
    run_edit(svc, nid, volume, fake, [{"op": "edit", "beat": kept, "fields": {"line_id": side["id"]}}])
    reply = tool_replies(fake)[-1]
    assert reply.startswith("失败，库里什么都没改：") and "line_id" in reply
    assert beats.list_beats(svc.root, nid, volume) == before
    side_ref = refs.make_ref(refs.LINE, side["id"])
    run_edit(svc, nid, volume, fake, [{"op": "add", "after": "end", "fields": {"goal": "新的", "line": side_ref}}])
    got = beats.list_beats(svc.root, nid, volume)[-1]
    assert (got["goal"], got["line"]["id"]) == ("新的", side["id"]) and "kind" not in got
    for fields in ({"goal": "不写线"}, {"goal": "带旧栏", "kind": "进展"}):
        run_edit(svc, nid, volume, fake, [{"op": "add", "after": "end", "fields": fields}])
        assert tool_replies(fake)[-1].startswith("已改")
    added = beats.list_beats(svc.root, nid, volume)[-2:]
    assert [(b["goal"], b["line"]["id"]) for b in added] == [("不写线", main["id"]), ("带旧栏", main["id"])]
    assert all("kind" not in b for b in added)


def run_script(svc, nid, scope, fake, *calls):
    """按顺序调这些工具（每次一个），最后回一句话；返回事件。"""
    fake.script += [*(ai_message("", call) for call in calls), ai_message("好了")]
    return list(chat_send(svc, nid, scope, "改一下节拍"))


def goals(svc, nid, volume):
    return [b["goal"] for b in beats.list_beats(svc.root, nid, volume)]


def test_read_and_edit_beats_are_usable_on_every_page(tmp_path):
    svc, nid, volume, _ = make(tmp_path)
    card_id = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card_id, "", "# 卡\n正文", volume=volume)
    leave_opening(svc, nid)
    pages = [
        (f"volume:{volume}", False),
        (f"volume:{volume}", True),
        (f"card:{card_id}", False),
        ("world", False),
    ]
    for scope, new_card in pages:
        assert {"read_beats", "edit_beats"} <= tools_of(svc, nid, scope, new_card=new_card), scope
    page = Page("world")
    deduce = svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, True))
    assert {"read_beats", "edit_beats"} <= {t.name for t in usable_tools(deduce)}


def test_the_world_page_reads_a_volume_then_edits_it_by_beat_ids(tmp_path):
    svc, nid, first_volume, fake = make(tmp_path)
    leave_opening(svc, nid)
    add(svc, nid, first_volume, "第一卷的")
    second = plan.create_volume(svc.root, nid)
    gone = add(svc, nid, second, "要删的")
    beats.add_beat(svc.root, nid, second, {"goal": "待确认目标"}, state="pending")
    written = add(svc, nid, second, "开写了的")
    started_card(svc, nid, second, [written])
    events = run_script(
        svc,
        nid,
        "world",
        fake,
        ("read_beats", {"volume": 2}),
        ("edit_beats", {"ops": [{"op": "delete", "beat": gone}], "summary": "删了一个"}),
    )
    read, change = tool_replies(fake)
    assert f"- 第 1 个（id {gone}）" in read and "### 没收的伏笔" in read
    assert "（卡已开写，不能改）" in next(row for row in read.splitlines() if f"（id {written}）" in row)
    assert "还在等作者采纳" in read and "待确认目标" not in read
    assert change.startswith("已改：第 2 卷，删了一个")
    assert goals(svc, nid, second) == ["待确认目标", "开写了的"] and goals(svc, nid, first_volume) == ["第一卷的"]
    [data] = edited(events)
    assert data["volume"] == second and data["summary"].startswith("第 2 卷，")


def test_edit_beats_takes_the_volume_from_beat_ids(tmp_path):
    svc, nid, first_volume, fake = make(tmp_path)
    mine = add(svc, nid, first_volume, "甲")
    second = plan.create_volume(svc.root, nid)
    other, kept = add(svc, nid, second, "乙"), add(svc, nid, second, "丙")
    scope = f"volume:{first_volume}"
    [data] = edited(
        run_script(svc, nid, scope, fake, ("edit_beats", {"ops": [{"op": "delete", "beat": other}], "summary": "删乙"}))
    )
    assert data["volume"] == second and data["summary"].startswith("第 2 卷，")
    assert goals(svc, nid, second) == ["丙"] and goals(svc, nid, first_volume) == ["甲"]

    def refused(args) -> str:
        before = (goals(svc, nid, first_volume), goals(svc, nid, second))
        events = run_script(svc, nid, scope, fake, ("edit_beats", {"summary": "改", **args}))
        reply = tool_replies(fake)[-1]
        assert reply.startswith("失败，库里什么都没改：") and edited(events) == []
        assert (goals(svc, nid, first_volume), goals(svc, nid, second)) == before
        return reply

    both = [{"op": "delete", "beat": mine}, {"op": "delete", "beat": kept}]
    assert "一次只能改一卷" in refused({"ops": both})
    assert "volume 写的是第 1 卷" in refused({"ops": [{"op": "delete", "beat": kept}], "volume": 1})
    assert "没有这个节拍" in refused({"ops": [{"op": "delete", "beat": "zzzzzzzzzzzz"}]})


def test_volume_defaults_to_the_page_and_to_the_only_volume(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    card_id = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card_id, "", "# 卡\n正文", volume=volume)
    adding = {"ops": [{"op": "add", "after": "end", "fields": {"goal": "卡页加的"}}], "summary": "加了一个"}
    [data] = edited(run_script(svc, nid, f"card:{card_id}", fake, ("edit_beats", adding)))
    assert data["volume"] == volume and data["summary"] == "加了一个"
    leave_opening(svc, nid)
    adding = {"ops": [{"op": "add", "after": "end", "fields": {"goal": "世界观页加的"}}], "summary": "又加了一个"}
    [data] = edited(run_script(svc, nid, "world", fake, ("edit_beats", adding)))
    assert data["volume"] == volume and data["summary"] == "第 1 卷，又加了一个"
    assert goals(svc, nid, volume) == ["卡页加的", "世界观页加的"]


def test_volume_must_be_named_when_it_is_ambiguous_or_missing(tmp_path):
    svc, nid, first_volume, fake = make(tmp_path)
    leave_opening(svc, nid)
    second = plan.create_volume(svc.root, nid)
    add(svc, nid, first_volume, "甲")
    adding = [{"op": "add", "after": "end", "fields": {"goal": "新的"}}]
    calls = [
        ("edit_beats", {"ops": adding, "summary": "加"}),
        ("edit_beats", {"ops": adding, "summary": "加", "volume": 3}),
        ("read_beats", {}),
        ("read_beats", {"volume": 3}),
    ]
    run_script(svc, nid, "world", fake, *calls)
    unnamed, missing, read_unnamed, read_missing = tool_replies(fake)
    for reply in (unnamed, read_unnamed):
        assert reply.startswith("失败，库里什么都没改：") and "第 1 卷" in reply and "第 2 卷" in reply
    for reply in (missing, read_missing):
        assert reply.startswith("失败，库里什么都没改：") and "没有第 3 卷" in reply
    assert goals(svc, nid, first_volume) == ["甲"] and goals(svc, nid, second) == []


@pytest.mark.no_auto_volume
def test_a_book_without_volumes_is_told_so(tmp_path):
    fake = FakeToolChat(script=[])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    assert plan.list_volumes(svc.root, nid) == []
    leave_opening(svc, nid)
    run_script(svc, nid, "world", fake, ("read_beats", {}))
    assert "还没有卷" in tool_replies(fake)[-1]


def test_undo_from_another_page_restores_and_history_marks_it(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    leave_opening(svc, nid)
    first = add(svc, nid, volume, "甲")
    add(svc, nid, volume, "乙")
    before = beats.list_beats(svc.root, nid, volume)
    [data] = edited(
        run_script(
            svc, nid, "world", fake, ("edit_beats", {"ops": [{"op": "delete", "beat": first}], "summary": "删甲"})
        )
    )
    assert goals(svc, nid, volume) == ["乙"]
    beats.undo_edit(svc.root, nid, data["change_id"])
    assert beats.list_beats(svc.root, nid, volume) == before
    rows = chat_history(svc, nid, "world")["messages"]
    assert [m["data"]["undoable"] for m in rows if m.get("event") == "beats_edited"] == [False]


def test_the_card_page_volume_is_looked_up_only_when_needed(tmp_path, monkeypatch):
    svc, nid, volume, _ = make(tmp_path)
    card_id = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card_id, "", "# 卡\n正文", volume=volume)
    calls = []
    original = plan.card_volume

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(plan, "card_volume", counting)
    page = Page(f"card:{card_id}")
    context = svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, False))
    build_tools(context)
    assert calls == []
    assert context.page_volume() == volume and len(calls) == 1
