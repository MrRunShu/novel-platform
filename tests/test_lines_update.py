"""第 3 步：写章组件里的"涉及的线／用到的资源／规则"、人物状态并进设定、line_update 的校验和落库、
写章里的"写完后更新"（重写、回到待写时的清理）、聊天的线目录和人物目录、set_card_idea。全部用假模型。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id
from sqlalchemy import select

from novel_platform.chat.agent import Page
from novel_platform.writing import bundle as bundle_mod
from novel_platform.writing import write_chapter as wc
from novel_platform.chat.tools import build_tools
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.writing.lines_update import _span, propose_updates
from novel_platform.llm import context
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_line_update
from novel_platform.service import Service
from novel_platform.storage import abilities, changes, db, lines, pending, plan, refs, resources, seeds
from novel_platform.storage.models import Card, Faction, Line, LineRecord, Person, Resource, ResourceChange, Seed

CA, CB = fake_id("carda"), fake_id("cardb")
PER = fake_id("per")
EMPTY = '{"线记录": [], "资源变化": [], "新线候选": []}'
NEW_LINE_DEFAULTS = {"main_impact": "", "planned_clash": "", "people_note": "", "is_main": False, "is_long": False}
CHAPTER = "# 入席\n\n第一段正文。罗兰卖掉了股份。\n\n第二段正文。"
BODY = "第一段正文。罗兰卖掉了股份。\n\n第二段正文。"


def _reply(**parts) -> str:
    return json.dumps({"线记录": [], "资源变化": [], "新线候选": [], **parts}, ensure_ascii=False)


@pytest.fixture
def svc(tmp_path):
    return Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE, check_chapter_end=False)


@pytest.fixture
def nid(svc):
    return svc.create_novel("书")


@pytest.fixture
def vol(svc, nid):
    return plan.first_volume(svc.root, nid)


@pytest.fixture
def world(svc, nid, vol):
    """卡 A（第 1 卷第 1 张，三个待写章）、卡 B（第 2 张，一个待写章）；人物罗兰 PER。返回 {A: [章 id], B: [章 id]}。"""
    with db.session(svc.root, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=PER, faction_id=fake_id("fac"), position=1, name="罗兰", body="一个做买卖的商人。"))
    out = {}
    for card, count in ((CA, 3), (CB, 1)):
        plan.add_card(svc.root, nid, card, "", f"# {card[:5]}\n正文", volume=vol)
        out[card] = []
        for n in range(1, count + 1):
            row = plan.add_planned_chapter(svc.root, nid, card, volume=vol, task=f"功能{n}")
            plan.update_chapter(svc.root, nid, card, row["id"], {"end_state": f"章末{n}"}, volume=vol)
            out[card].append(row["id"])
    plan.set_card_endpoint(svc.root, nid, CA, "终点", volume=vol)
    return out


def _use(svc, nid, vol, chapter, line, note=""):
    plan.update_chapter(svc.root, nid, CA, chapter, {"lines": [{"line_id": line["id"], "note": note}]}, volume=vol)


def _record(svc, nid, line, chapter, text, state="", card=CA, closes_line=False):
    return lines.add_record(
        svc.root, nid, line["id"], text, chapter_id=chapter, card_id=card, state=state, closes_line=closes_line
    )


def _bundle(svc, nid, vol, chapter, card=CA) -> dict:
    return bundle_mod.assemble_bundle(
        svc.root, nid, vol, card, chapter, guide=svc.chapter_task, categories=svc.categories
    )


def _sections(svc, nid, vol, chapter, card=CA) -> dict[str, str]:
    return {s["key"]: s["text"] for s in _bundle(svc, nid, vol, chapter, card)["sections"]}


def _text(svc, nid, vol, chapter, card=CA) -> str:
    return context.chapter_bundle(_bundle(svc, nid, vol, chapter, card)["sections"])


# ---- 写章组件：涉及的线 ----


def test_lines_section_has_only_earlier_confirmed_records_and_never_the_role(svc, nid, vol, world):
    c1, c2, c3 = world[CA]
    (d1,) = world[CB]
    line = lines.create_line(svc.root, nid, "盗笔记", "这条线最终要拿到晋升信息")
    _record(svc, nid, line, c1, "第一章埋下的伏笔")
    _record(svc, nid, line, c1, "还没确认的记录", state=lines.PENDING)
    _record(svc, nid, line, c2, "本章自己的旧记录")
    _record(svc, nid, line, c3, "第三章的收线原文", closes_line=True)
    _record(svc, nid, line, d1, "下一张卡的记录", card=CB)
    _use(svc, nid, vol, c2, line, "本章推进它")

    section = _sections(svc, nid, vol, c2)["lines"]
    assert "### 盗笔记" in section and "本章要做：本章推进它" in section
    assert "- 第 1 卷《" in section and "第一章埋下的伏笔" in section
    whole = _text(svc, nid, vol, c2)
    for absent in (
        "还没确认的记录",
        "本章自己的旧记录",
        "第三章的收线原文",
        "下一张卡的记录",
        "这条线最终要拿到晋升信息",
    ):
        assert absent not in whole  # pending、本章和之后的记录、线的作用（它是终点）都不发


def test_closing_record_is_sent_only_to_chapters_after_it(svc, nid, vol, world):
    c1, c2, c3 = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _record(svc, nid, line, c2, "第二章收了线", closes_line=True)
    for chapter in (c1, c2, c3):
        _use(svc, nid, vol, chapter, line)
    assert "第二章收了线" not in _text(svc, nid, vol, c1) and "第二章收了线" not in _text(svc, nid, vol, c2)
    assert "第二章收了线" in _sections(svc, nid, vol, c3)["lines"]  # 之后的章当然该知道它已经收了


def test_pending_line_and_a_line_without_earlier_records(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    candidate = lines.create_line(svc.root, nid, "候选线", "还没批准", state=lines.PENDING)
    _use(svc, nid, vol, c1, candidate)
    assert "lines" not in _sections(svc, nid, vol, c1)  # 待确认的线一概不发，段也就不出现
    fresh = lines.create_line(svc.root, nid, "新线", "作用")
    _use(svc, nid, vol, c2, fresh, "第一次抛出")
    assert "在这之前这条线还没有记录。" in _sections(svc, nid, vol, c2)["lines"]


# ---- 写章组件：资源、规则、人物状态 ----


def test_resources_section_has_status_and_the_planned_change(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    stock = resources.add_resource(svc.root, nid, PER, "股份")
    resources.add_change(svc.root, nid, stock["id"], "获得", chapter_id=c1)
    resources.add_change(svc.root, nid, stock["id"], "变化", result="待卖", chapter_id=c1)
    resources.add_resource(svc.root, nid, PER, "待认的宝物", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).planned_resources = [
            {"person_id": PER, "resource": "股份", "kind": "使用", "chapter_id": c2, "note": "抵押出去"},
            {"person_id": PER, "resource": "收信地址", "kind": "获得", "chapter_id": c2, "note": ""},
            {"person_id": PER, "resource": "待认的宝物", "kind": "使用", "chapter_id": c2, "note": ""},
            {"person_id": PER, "resource": "别章的东西", "kind": "获得", "chapter_id": c1, "note": ""},
        ]
    section = _sections(svc, nid, vol, c2)["resources"]
    assert "- 罗兰：股份（现在：待卖）；本章计划：使用——抵押出去" in section
    assert "- 罗兰：收信地址（现在还没有）；本章计划：获得" in section
    assert "待认的宝物（现在还没有）" in section  # 还没确认的资源当没有
    assert "别章的东西" not in section


def test_rules_go_into_every_chapter_and_the_section_is_absent_without_rules(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    assert "rules" not in _sections(svc, nid, vol, c1)
    abilities.put_abilities(svc.root, nid, {"rules": [{"name": "不得复活", "text": "死者不能复活"}]})
    for chapter in (c1, c2):
        assert _sections(svc, nid, vol, chapter)["rules"] == "- 不得复活：死者不能复活"


def test_person_state_is_merged_into_that_persons_setting_and_empty_sections_stay_out(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    plan.update_chapter(svc.root, nid, CA, c2, {"needs": [f"person:{PER}"]}, volume=vol)
    resources.set_state(svc.root, nid, PER, "立场", "中立")
    resources.set_state(svc.root, nid, PER, "立场", "友方", chapter_id=c1)
    sections = _sections(svc, nid, vol, c2)
    assert "### 罗兰" in sections["settings"] and "当前状态：\n- 立场：友方（第 1 章）" in sections["settings"]
    assert "中立" not in sections["settings"]  # 旧值不进写章
    assert {"lines", "resources", "rules"}.isdisjoint(sections)


# ---- line_update 的校验：每条一个失败用例 ----

NAMES = {"人物": {"罗兰": f"person:{PER}"}, "资源": {"罗兰": ["股份"]}, "线": {"盗笔记": fake_id("line")}}


def _parse(**parts):
    return parse_line_update(_reply(**parts), BODY, NAMES)


def test_valid_update_parses_into_names_and_empty_is_fine():
    ok = _parse(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "新线", "原文": "第二段正文。"},
        ],
        资源变化=[{"人物": "罗兰", "资源": "股份", "变化": "变化", "结果": "待卖", "说明": "托人卖"}],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    assert ok["records"][0] == {
        "line": "盗笔记",
        "text": "罗兰卖掉了股份。",
        "note": "卖股份",
        "closes_seed": "",
        "closes_line": False,
    }
    assert ok["resource_changes"][0]["result"] == "待卖"
    assert ok["new_lines"] == [{**NEW_LINE_DEFAULTS, "name": "新线", "role": "到哪里"}]
    assert _parse() == {"records": [], "resource_changes": [], "new_lines": [], "seed_check": [], "knowing_check": []}


@pytest.mark.parametrize(
    "parts, message",
    [
        ({"线记录": [{"线": "盗笔记", "原文": "正文里没有的话"}]}, "正文里找不到"),
        ({"线记录": [{"线": "盗笔记", "原文": "罗兰卖掉了股份。", "收了这条线": "是"}]}, "收了这条线"),
        ({"线记录": [{"线": "不认识的线", "原文": "罗兰卖掉了股份。"}]}, "既不在线库里"),
        ({"新线候选": [{"名称": "盗笔记", "作用": "x"}]}, "重名"),
        ({"新线候选": [{"名称": "新线", "作用": ""}]}, "作用不能是空的"),
        ({"新线候选": [{"名称": "新线", "作用": "到哪里"}]}, "没有对应的记录"),
        ({"资源变化": [{"人物": "路人", "资源": "股份", "变化": "使用"}]}, "不在人物名单里"),
        ({"资源变化": [{"人物": "罗兰", "资源": "股份", "变化": "丢失"}]}, "种类只能是"),
        ({"资源变化": [{"人物": "罗兰", "资源": "不存在的东西", "变化": "使用"}]}, "不是他已有的"),
        (
            {
                "资源变化": [
                    {"人物": "罗兰", "资源": "股份", "变化": "消耗"},
                    {"人物": "罗兰", "资源": "股份", "变化": "使用"},
                ]
            },
            "不是他已有的",
        ),
    ],
)
def test_each_invalid_update_is_refused(parts, message):
    with pytest.raises(AgentOutputError, match=message):
        _parse(**parts)


def test_a_resource_acquired_in_the_same_reply_can_be_used_and_a_record_may_use_a_candidate_line():
    ok = _parse(
        资源变化=[
            {"人物": "罗兰", "资源": "怀表", "变化": "获得"},
            {"人物": "罗兰", "资源": "怀表", "变化": "使用"},
        ],
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    assert len(ok["resource_changes"]) == 2 and ok["records"][0]["line"] == "新线"


# ---- propose_updates：落库全是待确认、位置对 ----


def _chapter(svc, nid, vol, body=BODY):
    return plan.add_card_chapter(svc.root, nid, CA, "入席", body, volume=vol)["id"]


def _propose(svc, nid, vol, chapter, reply, body=BODY):
    model = FakeChat(responses=[reply])
    return propose_updates(svc.root, nid, vol, CA, chapter, body, model, svc.categories), model


def test_everything_is_stored_pending_with_positions_that_slice_the_body(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    stock = resources.add_resource(svc.root, nid, PER, "股份")
    chapter = _chapter(svc, nid, vol)
    reply = _reply(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "新线", "原文": "第二段正文。", "说明": "新线开头"},
        ],
        资源变化=[
            {"人物": "罗兰", "资源": "股份", "变化": "变化", "结果": "待卖", "说明": "托人卖"},
            {"人物": "罗兰", "资源": "怀表", "变化": "获得", "说明": "得到"},
        ],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    counts, model = _propose(svc, nid, vol, chapter, reply)
    assert counts == {"records": 2, "resources": 2, "lines": 1}
    assert "罗兰卖掉了股份。" in model.calls[0][1] and "盗笔记" in model.calls[0][1]  # 输入里有正文和线库

    got = lines.read_line(svc.root, nid, line["id"])["records"]
    assert [(r["state"], r["closes_line"]) for r in got] == [("pending", False)]
    assert BODY[got[0]["start"] : got[0]["end"]] == "罗兰卖掉了股份。"
    assert (got[0]["card_id"], got[0]["chapter_id"]) == (CA, chapter)
    new = next(x for x in lines.list_lines(svc.root, nid) if x["name"] == "新线")
    assert new["state"] == "pending" and new["role"] == "到哪里"
    [rec] = lines.read_line(svc.root, nid, new["id"])["records"]
    assert BODY[rec["start"] : rec["end"]] == "第二段正文。" and rec["state"] == "pending"

    sheet = resources.read_person_sheet(svc.root, nid, PER)
    by_name = {r["name"]: r for r in sheet["resources"]}
    assert by_name["怀表"]["state"] == "pending" and by_name["股份"]["state"] == ""
    assert [(c["kind"], c["result"], c["state"]) for c in by_name["股份"]["changes"]] == [("变化", "待卖", "pending")]
    assert by_name["股份"]["status"] == "持有"  # 待确认的变化不改资源状态
    assert stock["id"] == by_name["股份"]["id"]


def test_a_quote_that_cannot_be_located_is_stored_without_a_position(svc, nid, vol, world):
    assert _span(BODY, "第二段正文。") == (BODY.index("第二段"), BODY.index("第二段") + 6)
    assert _span(BODY, "正文里没有") == (None, None)
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    lines.add_record(svc.root, nid, line["id"], "无位置", chapter_id=chapter, state=lines.PENDING)
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert rec["start"] is None and rec["end"] is None


def test_an_unusable_reply_is_asked_three_times_and_stores_nothing(svc, nid, vol, world):
    lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    bad = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的一句"}])
    model = FakeChat(responses=[bad, bad, bad])
    with pytest.raises(AgentOutputError):
        propose_updates(svc.root, nid, vol, CA, chapter, BODY, model, svc.categories)
    assert len(model.calls) == 3
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(LineRecord)).all() == []


def test_a_same_named_pending_line_is_reused_not_duplicated(svc, nid, vol, world):
    existing = lines.create_line(svc.root, nid, "新线", "规划时建的候选", state=lines.PENDING)
    chapter = _chapter(svc, nid, vol)
    reply = _reply(线记录=[{"线": "新线", "原文": "第二段正文。"}], 新线候选=[{"名称": "新线", "作用": "到哪里"}])
    counts, _ = _propose(svc, nid, vol, chapter, reply)
    assert counts["lines"] == 0 and len(lines.read_line(svc.root, nid, existing["id"])["records"]) == 1
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["新线"]


def test_a_pending_candidate_line_of_this_card_is_shown_and_recorded_without_relisting(svc, nid, vol, world):
    made = lines.create_line(svc.root, nid, "红祭司", "查清仪式", state=lines.PENDING)
    other = lines.create_line(svc.root, nid, "别卡的线", "别处", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).candidate_lines = [made["id"]]
    chapter = _chapter(svc, nid, vol)
    reply = _reply(线记录=[{"线": "红祭司", "原文": "第二段正文。", "说明": "仪式"}])
    counts, model = _propose(svc, nid, vol, chapter, reply)
    prompt = model.calls[0][1]
    assert "等待作者批准的新线" in prompt and "红祭司；作用：查清仪式" in prompt and "别卡的线" not in prompt
    assert counts == {"records": 1, "resources": 0, "lines": 0}
    assert sorted(x["name"] for x in lines.list_lines(svc.root, nid)) == ["别卡的线", "红祭司"]
    [rec] = lines.read_line(svc.root, nid, made["id"])["records"]
    assert rec["state"] == "pending" and lines.read_line(svc.root, nid, other["id"])["records"] == []


def test_a_rejected_candidate_line_is_no_longer_a_legal_name(svc, nid, vol, world):
    made = lines.create_line(svc.root, nid, "红祭司", "查清仪式", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).candidate_lines = [made["id"]]
    lines.reject(svc.root, nid, made["id"])
    chapter = _chapter(svc, nid, vol)
    bad = _reply(线记录=[{"线": "红祭司", "原文": "第二段正文。"}])
    model = FakeChat(responses=[bad, bad, bad])
    with pytest.raises(AgentOutputError):
        propose_updates(svc.root, nid, vol, CA, chapter, BODY, model, svc.categories)


def test_a_store_failure_leaves_no_half_proposal(svc, nid, vol, world, monkeypatch):
    chapter = _chapter(svc, nid, vol)

    def boom(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(resources, "add_change", boom)
    reply = _reply(
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        资源变化=[{"人物": "罗兰", "资源": "怀表", "变化": "获得"}],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    with pytest.raises(InvalidInput):
        _propose(svc, nid, vol, chapter, reply)
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(LineRecord)).all() == [] and s.scalars(select(Line)).all() == []
        assert s.scalars(select(Resource)).all() == [] and s.scalars(select(ResourceChange)).all() == []


# ---- 写章里的"写完后更新" ----


def _writer(tmp_path, *responses):
    model = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE, check_chapter_end=False)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=PER, faction_id=fake_id("fac"), position=1, name="罗兰"))
    plan.add_card(tmp_path, nid, CA, "", "# 卡\n\n正文", volume=vol)
    row = plan.add_planned_chapter(tmp_path, nid, CA, volume=vol, task="功能")
    plan.update_chapter(tmp_path, nid, CA, row["id"], {"end_state": "章末"}, volume=vol)
    line = lines.create_line(tmp_path, nid, "盗笔记", "作用")
    return svc, model, nid, vol, row["id"], line


def _events(svc, nid, vol, **kw):
    return list(wc.write_chapter(svc, nid, vol, CA, **{"mode": "new", **kw}))


PROPOSAL = _reply(
    线记录=[
        {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
        {"线": "新线", "原文": "第二段正文。"},
    ],
    资源变化=[{"人物": "罗兰", "资源": "怀表", "变化": "获得"}],
    新线候选=[{"名称": "新线", "作用": "到哪里"}],
)


def test_writing_proposes_after_the_chapter_is_saved_and_tells_the_chat_the_counts(tmp_path):
    svc, _, nid, vol, chapter, line = _writer(tmp_path, CHAPTER, "概述", PROPOSAL)
    events = _events(svc, nid, vol)
    names = [e["event"] for e in events]
    assert names[-3:] == ["summary", "proposed", "done"]
    proposed = events[-2]["data"]
    assert proposed == {"records": 2, "resources": 1, "lines": 1}  # 那一句话由前端按数生成，事件只带条数
    assert events[-1]["data"]["proposed"] == {"records": 2, "resources": 1, "lines": 1}
    assert plan.read_chapter(svc.root, nid, chapter)["status"] == plan.DONE
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert rec["state"] == "pending" and plan.read_chapter(svc.root, nid, chapter)["body"][rec["start"] :].startswith(
        "罗兰卖掉了股份。"
    )


def test_nothing_proposed_sends_no_chat_event_and_zero_counts_in_done(tmp_path):
    svc, _, nid, vol, _, _ = _writer(tmp_path, CHAPTER, "概述", EMPTY)
    events = _events(svc, nid, vol)
    assert "proposed" not in [e["event"] for e in events]
    assert events[-1]["data"]["proposed"] == {"records": 0, "resources": 0, "lines": 0}


def test_a_failing_update_never_blocks_the_chapter(tmp_path, caplog):
    bad = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的"}])
    svc, _, nid, vol, chapter, line = _writer(tmp_path, CHAPTER, "概述", bad)
    events = _events(svc, nid, vol)
    assert events[-1]["event"] == "done" and events[-1]["data"]["proposed"] == {
        "records": 0,
        "resources": 0,
        "lines": 0,
    }
    assert plan.read_chapter(svc.root, nid, chapter)["status"] == plan.DONE
    assert "写完后更新失败" in caplog.text
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []


def test_a_stopped_writer_skips_the_update(tmp_path):
    handle = wc.Handle(("n", "v", "c"))
    handle.stop.set()
    model = FakeChat(responses=[])
    assert wc._propose(None, handle, model, BODY) == {"records": 0, "resources": 0, "lines": 0}
    assert model.calls == []


def test_rewriting_drops_pending_proposals_and_clears_positions_of_confirmed_ones(tmp_path):
    svc, _, nid, vol, chapter, line = _writer(
        tmp_path, CHAPTER, "概述", PROPOSAL, "# 新\n\n全新的正文。", "概述", EMPTY
    )
    _events(svc, nid, vol)
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    lines.accept(svc.root, nid, rec["id"])  # 已确认
    extra = lines.add_record(
        svc.root, nid, line["id"], "另一条", chapter_id=chapter, state=lines.PENDING, start=0, end=3
    )
    assert lines.read_line(svc.root, nid, line["id"])["records"][0]["start"] is not None

    _events(svc, nid, vol, mode="rewrite", chapter_id=chapter)
    after = lines.read_line(svc.root, nid, line["id"])["records"]
    assert [(r["id"], r["start"], r["end"]) for r in after] == [(rec["id"], None, None)]  # 待确认的没了
    assert extra["id"] not in [r["id"] for r in after]
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["盗笔记"]  # 待确认记录挂的新线候选也清了
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(Resource).where(Resource.state == "pending")).all() == []


def test_resetting_or_undoing_a_written_chapter_clears_its_proposals(tmp_path):
    svc, _, nid, vol, _, line = _writer(tmp_path, CHAPTER, "概述", PROPOSAL)
    _events(svc, nid, vol)
    assert lines.read_line(svc.root, nid, line["id"])["records"]
    changes.undo_change(svc.root, nid, changes.read_changes(svc.root, nid)[0]["change_id"], svc.categories)  # 撤销写章
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["盗笔记"]

    svc2, _, nid2, vol2, chapter2, line2 = _writer(tmp_path / "二", CHAPTER, "概述", PROPOSAL)
    _events(svc2, nid2, vol2)
    svc2.reset_chapter(nid2, vol2, CA, chapter2)  # 停止并丢弃走的也是这里
    assert lines.read_line(svc2.root, nid2, line2["id"])["records"] == []
    with db.session(svc2.root, nid2) as s:
        assert s.scalars(select(ResourceChange)).all() == []


# ---- 聊天：目录和工具 ----


def test_chat_directory_lists_confirmed_lines_and_people_only(svc, nid, vol, world):
    open_line = lines.create_line(svc.root, nid, "没完的线", "要到哪里")
    done_line = lines.create_line(svc.root, nid, "收了的线", "了结作用")
    _record(svc, nid, done_line, world[CA][0], "收了", closes_line=True)
    lines.create_line(svc.root, nid, "候选线", "待批准", state=lines.PENDING)
    prompt = svc.chat._turn_material(nid, Page("world"), svc.chat._mode(nid, Page("world"), False))
    assert f"- 没完的线（line:{open_line['id']}）：要到哪里；没完" in prompt
    assert "收了的线" in prompt and "了结作用；已收" in prompt
    assert f"- 罗兰（person:{PER}）：一个做买卖的商人。" in prompt
    assert "候选线" not in prompt


def test_chat_directory_is_absent_in_a_book_without_lines_or_people(svc, nid, vol):
    assert svc.chat._system_prompt(nid) == load_prompt("chat_system")


def _tool(svc, nid, name):
    return next(t for t in build_tools(svc.chat._tool_context(nid, Page("world"))) if t.name == name)


def test_read_line_tool_gives_role_and_confirmed_records_only(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "拿到晋升信息")
    _record(svc, nid, line, world[CA][0], "已确认的伏笔")
    _record(svc, nid, line, world[CA][1], "待确认的记录", state=lines.PENDING)
    out = _tool(svc, nid, "read_line").invoke({"line": f"line:{line['id']}"})
    assert "拿到晋升信息" in out and "已确认的伏笔" in out and "待确认的记录" not in out
    candidate = lines.create_line(svc.root, nid, "候选", "x", state=lines.PENDING)
    assert (
        _tool(svc, nid, "read_line")
        .invoke({"line": f"line:{candidate['id']}"})
        .startswith("失败，库里什么都没改：读不了")
    )
    assert _tool(svc, nid, "read_line").invoke({"line": f"person:{PER}"}).startswith("失败，库里什么都没改：读不了")


def test_read_person_sheet_tool_gives_states_resources_and_lines(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    resources.set_state(svc.root, nid, PER, "立场", "中立")
    resources.set_state(svc.root, nid, PER, "立场", "友方", chapter_id=c1)
    stock = resources.add_resource(svc.root, nid, PER, "股份", "公司的股份")
    resources.add_change(svc.root, nid, stock["id"], "变化", result="待卖", chapter_id=c2, note="托人卖")
    resources.add_change(svc.root, nid, stock["id"], "使用", chapter_id=c2, state=lines.PENDING, note="待确认的变化")
    resources.add_resource(svc.root, nid, PER, "待认资源", state=lines.PENDING)
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    plan.update_chapter(
        svc.root,
        nid,
        CA,
        c2,
        {"needs": [f"person:{PER}"], "lines": [{"line_id": line["id"], "note": ""}]},
        volume=vol,
    )
    out = _tool(svc, nid, "read_person_sheet").invoke({"person": f"person:{PER}"})
    assert "立场：友方（第 1 章）；以前：中立" in out
    assert "股份（待卖）：公司的股份；变化（第 2 章）：托人卖" in out
    assert "待确认的变化" not in out and "待认资源" not in out
    assert "相关的线：盗笔记" in out
    assert (
        _tool(svc, nid, "read_person_sheet")
        .invoke({"person": "line:" + "a" * 12})
        .startswith("失败，库里什么都没改：读不了")
    )


def test_chat_tool_texts_use_the_new_word_function_instead_of_turning_points(svc, nid):
    tools = {t.name: t for t in build_tools(svc.chat._tool_context(nid, Page(f"card:{CA}")))}
    assert {"read_line", "read_person_sheet"} <= set(tools)
    description = tools["plan_card_chapters"].description
    assert "转折点" not in description and "本章任务" not in description and "功能" in description
    text = load_prompt("chat_system")
    assert "转折点" not in text and "本章任务" not in text


# ---- set_card_idea ----


def test_set_card_idea_marks_touched_only_for_the_author(svc, nid, vol, world):
    plan.set_card_idea(svc.root, nid, CA, "我想写一场宴会", volume=vol, by_author=False)
    assert plan.read_planning_inputs(svc.root, nid, vol, CA)["idea"] == "我想写一场宴会"
    with db.session(svc.root, nid) as s:
        assert "idea" not in s.get(Card, CA).touched  # AI 的路径不算作者改过
    plan.set_card_idea(svc.root, nid, CA, "  改成一场审判  ", volume=vol)
    plan.set_card_idea(svc.root, nid, CA, "再改一次", volume=vol)
    with db.session(svc.root, nid) as s:
        assert s.get(Card, CA).idea == "再改一次" and s.get(Card, CA).touched.count("idea") == 1
    plan.set_card_idea(svc.root, nid, CA, "", volume=vol)  # 空串清除
    assert plan.read_planning_inputs(svc.root, nid, vol, CA)["idea"] == ""
    with pytest.raises(InvalidInput):
        plan.set_card_idea(svc.root, nid, CA, "长" * (plan.IDEA_MAX + 1), volume=vol)
    assert refs.LINE == "line"


# ---- 第二刀审阅后的修正 ----


def test_deleting_a_chapter_clears_only_its_own_pending_items(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    candidate = lines.create_line(svc.root, nid, "候选", "x", state=lines.PENDING)
    mine = _record(svc, nid, line, c2, "本章待确认", state=lines.PENDING)
    lines.set_entries(svc.root, nid, mine["id"], [(line["id"],)])
    _record(svc, nid, candidate, c2, "候选的伏笔", state=lines.PENDING)
    other = _record(svc, nid, line, c1, "别章待确认", state=lines.PENDING)
    kept = _record(svc, nid, line, c2, "本章已确认")
    stock = resources.add_resource(svc.root, nid, PER, "股份")
    resources.add_change(svc.root, nid, stock["id"], "使用", chapter_id=c2, state=lines.PENDING)
    resources.add_change(svc.root, nid, stock["id"], "使用", chapter_id=c1, state=lines.PENDING)
    new = resources.add_resource(svc.root, nid, PER, "新东西", state=lines.PENDING)
    resources.add_change(svc.root, nid, new["id"], "获得", chapter_id=c2, state=lines.PENDING)
    resources.add_resource(svc.root, nid, PER, "别处提的", state=lines.PENDING)

    plan.delete_chapter(svc.root, nid, vol, CA, c2)

    with db.session(svc.root, nid) as s:
        assert {r.id for r in s.scalars(select(LineRecord))} == {
            other["id"],
            kept["id"],
        }  # 本章待确认的没了，已确认的留下
        assert {x.name for x in s.scalars(select(Line))} == {"盗笔记"}  # 只挂在本章待确认记录上的候选线也没了
        changes = s.scalars(select(ResourceChange)).all()
        assert [(c.chapter_id, c.state) for c in changes] == [(c1, "pending")]
        names = {r.name for r in s.scalars(select(Resource))}
        assert names == {"股份", "别处提的"}  # 本章提出的新资源没了；别处没有变化的待确认资源不碰


def test_deleting_a_card_clears_its_pending_items_and_candidate_lines(svc, nid, vol, world):
    c1, _, _ = world[CA]
    (d1,) = world[CB]
    candidate = lines.create_line(svc.root, nid, "规划候选", "x", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).candidate_lines = [candidate["id"]]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _record(svc, nid, line, c1, "A 的待确认", state=lines.PENDING)
    stays = _record(svc, nid, line, d1, "B 的待确认", card=CB, state=lines.PENDING)
    stock = resources.add_resource(svc.root, nid, PER, "股份")
    resources.add_change(svc.root, nid, stock["id"], "使用", card_id=CA, state=lines.PENDING)
    resources.add_change(svc.root, nid, stock["id"], "使用", chapter_id=d1, state=lines.PENDING)

    svc.delete_card(nid, CA, volume=vol)

    with db.session(svc.root, nid) as s:
        assert {r.id for r in s.scalars(select(LineRecord))} == {stays["id"]}
        assert {x.name for x in s.scalars(select(Line))} == {"盗笔记"}
        assert [c.chapter_id for c in s.scalars(select(ResourceChange))] == [d1]


def test_service_drop_chapter_clears_pending_too(svc, nid, vol, world):
    c1, _, _ = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _record(svc, nid, line, c1, "待确认", state=lines.PENDING)
    svc.drop_chapter(nid, vol, CA, c1)
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []


def test_one_quote_moving_several_lines_is_one_record_with_several_entries(svc, nid, vol, world):
    a = lines.create_line(svc.root, nid, "盗笔记", "作用")
    b = lines.create_line(svc.root, nid, "旧账", "作用")
    chapter = _chapter(svc, nid, vol)
    reply = _reply(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "旧账", "收了这条线": True, "原文": "罗兰卖掉了股份。", "说明": "账清了"},
            {"线": "旧账", "原文": "罗兰卖掉了股份。"},  # 同一条线重复写：只留先写的
            {"线": "盗笔记", "原文": "第二段正文。"},
        ]
    )
    counts, _ = _propose(svc, nid, vol, chapter, reply)
    assert counts["records"] == 2
    with db.session(svc.root, nid) as s:
        assert len(s.scalars(select(LineRecord)).all()) == 2
    [first, _] = lines.read_line(svc.root, nid, a["id"])["records"]
    assert sorted((e["line_name"], e["closes_line"]) for e in first["entries"]) == [("旧账", True), ("盗笔记", False)]
    [only] = lines.read_line(svc.root, nid, b["id"])["records"]
    assert only["id"] == first["id"] and only["closes_line"] is True and only["state"] == "pending"


def test_a_record_without_any_place_is_never_sent_to_the_writer(svc, nid, vol, world):
    c1, c2, _ = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    lines.add_record(svc.root, nid, line["id"], "手动记的，没有位置")
    _record(svc, nid, line, c1, "有位置的")
    _use(svc, nid, vol, c2, line)
    section = _sections(svc, nid, vol, c2)["lines"]
    assert "有位置的" in section and "手动记的" not in section


def test_writer_input_only_has_states_and_resource_status_from_before_this_chapter(svc, nid, vol, world):
    c1, c2, c3 = world[CA]
    plan.update_chapter(svc.root, nid, CA, c2, {"needs": [f"person:{PER}"]}, volume=vol)
    resources.set_state(svc.root, nid, PER, "立场", "中立")  # 没有章：当旧事
    resources.set_state(svc.root, nid, PER, "立场", "友方", chapter_id=c1)
    resources.set_state(svc.root, nid, PER, "立场", "敌对", chapter_id=c3)  # 后面章才发生的
    resources.set_state(svc.root, nid, PER, "等级", "序列 8", chapter_id=c3)
    stock = resources.add_resource(svc.root, nid, PER, "股份")
    resources.add_change(svc.root, nid, stock["id"], "获得", chapter_id=c1)
    resources.add_change(svc.root, nid, stock["id"], "消耗", chapter_id=c3)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).planned_resources = [
            {"person_id": PER, "resource": "股份", "kind": "使用", "chapter_id": c2, "note": ""}
        ]
    sections = _sections(svc, nid, vol, c2)
    assert "立场：友方（第 1 章）" in sections["settings"]
    assert "敌对" not in sections["settings"] and "序列 8" not in sections["settings"]
    assert "股份（现在：持有）" in sections["resources"]  # 第 3 章才用完，写第 2 章时它还在
    assert resources.current_states(svc.root, nid, PER)[0]["value"] == "敌对"  # 不给章就是全部，人物页不受影响


# ---- 写完后更新失败：记在章上、章页可重试 ----

BAD = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的"}])  # 原文不在正文里：格式错，重问用尽后失败


def _failed_chapter(tmp_path):
    """写完一章、写完后更新失败（模型连着给了三次坏回复）。"""
    svc, model, nid, vol, chapter, line = _writer(tmp_path, CHAPTER, "概述", BAD, BAD, BAD)
    events = _events(svc, nid, vol)
    return svc, model, nid, vol, chapter, line, events


def _error_of(svc, nid, chapter) -> str:
    return plan.read_chapter(svc.root, nid, chapter)["update_error"]


def _retry(svc, nid, vol, chapter):
    from fastapi.testclient import TestClient

    from novel_platform.app import create_app

    url = f"/api/novels/{nid}/volumes/{vol}/cards/{CA}/chapters/{chapter}/update/retry"
    return TestClient(create_app(svc)).post(url)


def test_a_failed_update_is_stored_on_the_chapter_while_the_chapter_itself_is_written(tmp_path):
    svc, _, nid, _vol, chapter, _, events = _failed_chapter(tmp_path)
    assert events[-1]["event"] == "done" and plan.read_chapter(svc.root, nid, chapter)["status"] == plan.DONE
    assert _error_of(svc, nid, chapter) != ""


def test_a_success_leaves_no_error(tmp_path):
    svc, _, nid, vol, chapter, _ = _writer(tmp_path, CHAPTER, "概述", EMPTY)
    _events(svc, nid, vol)
    assert _error_of(svc, nid, chapter) == ""


def test_the_error_text_is_the_platform_errors_own_words_and_anything_else_is_a_fixed_sentence(tmp_path, monkeypatch):
    from novel_platform.writing import lines_update
    from novel_platform.errors import LLMError

    svc, _, nid, vol, chapter, _ = _writer(tmp_path, CHAPTER, "概述", EMPTY)
    _events(svc, nid, vol)
    model = FakeChat(responses=[])
    for exc, expected in (
        (LLMError("模型没有回应，请检查网络"), "模型没有回应，请检查网络"),
        (KeyError("secret_field"), None),
    ):

        def boom(*args, _exc=exc, **kwargs):
            raise _exc

        monkeypatch.setattr(lines_update, "propose_updates", boom)
        counts, error = lines_update.propose_for_chapter(svc, nid, vol, CA, chapter, BODY, model)
        assert counts == {"records": 0, "resources": 0, "lines": 0}
        assert error == (expected or "更新失败，请稍后重试") and _error_of(svc, nid, chapter) == error
        assert "secret_field" not in error


def test_retrying_success_clears_the_error_and_creates_the_pending_items(tmp_path):
    svc, model, nid, vol, chapter, line, _ = _failed_chapter(tmp_path)
    model.refill(PROPOSAL)
    got = _retry(svc, nid, vol, chapter)
    assert got.status_code == 200 and got.json() == {
        "proposed": {"records": 2, "resources": 1, "lines": 1},
        "error": "",
    }
    assert _error_of(svc, nid, chapter) == ""
    assert len(lines.read_line(svc.root, nid, line["id"])["records"]) == 1


def test_retrying_that_fails_again_keeps_the_error_and_is_not_an_http_error(tmp_path):
    svc, model, nid, vol, chapter, _, _ = _failed_chapter(tmp_path)
    model.refill(BAD, BAD, BAD)
    got = _retry(svc, nid, vol, chapter)
    assert got.status_code == 200 and got.json()["error"] != "" and _error_of(svc, nid, chapter) == got.json()["error"]


def test_retry_is_refused_for_unfinished_chapters_chapters_without_an_error_and_a_card_that_is_writing(tmp_path):
    svc, _model, nid, vol, chapter, _ = _writer(tmp_path, CHAPTER, "概述", EMPTY)
    assert _retry(svc, nid, vol, chapter).status_code == 400  # 待写章
    _events(svc, nid, vol)
    assert _retry(svc, nid, vol, chapter).status_code == 400  # 写完了但没有失败的更新
    with db.session(svc.root, nid) as s:
        from novel_platform.storage.models import Chapter

        s.get(Chapter, chapter).update_error = "更新失败，请稍后重试"
    handle = svc.writers.start((nid, vol, CA))  # 这张卡正在写章
    assert _retry(svc, nid, vol, chapter).status_code == 400
    svc.writers.release(handle)


def test_a_second_click_while_the_update_is_running_proposes_only_once(tmp_path):
    svc, model, nid, vol, chapter, _, _ = _failed_chapter(tmp_path)
    calls_before = len(model.calls)
    with svc._updating_chapter(nid, chapter):  # 第一次点击还在跑
        got = _retry(svc, nid, vol, chapter)
        assert got.status_code == 400 and "正在更新" in got.json()["detail"]
        with pytest.raises(InvalidInput):  # 重试期间点重写也挡住
            wc.write_chapter(svc, nid, vol, CA, mode="rewrite", chapter_id=chapter)
    assert len(model.calls) == calls_before


def test_the_error_is_cleared_when_the_chapter_is_rewritten_or_reset_and_not_writable_through_the_plan_api(tmp_path):
    svc, model, nid, vol, chapter, _, _ = _failed_chapter(tmp_path)
    assert _error_of(svc, nid, chapter) != ""
    model.refill("# 新\n\n全新的正文。", "概述", EMPTY)
    _events(svc, nid, vol, mode="rewrite", chapter_id=chapter)
    assert _error_of(svc, nid, chapter) == ""

    svc2, _, nid2, vol2, chapter2, _, _ = _failed_chapter(tmp_path / "二")
    svc2.reset_chapter(nid2, vol2, CA, chapter2)
    assert _error_of(svc2, nid2, chapter2) == ""

    from fastapi.testclient import TestClient

    from novel_platform.app import create_app

    put = TestClient(create_app(svc)).put(
        f"/api/novels/{nid}/volumes/{vol}/cards/{CA}/chapters/{chapter}/plan", json={"update_error": "伪造"}
    )
    assert put.status_code == 422 and _error_of(svc, nid, chapter) == ""


def test_a_discarded_rewrite_brings_the_old_error_back_so_the_chapter_can_still_be_retried(tmp_path):
    svc, model, nid, vol, chapter, _, _ = _failed_chapter(tmp_path)
    old = _error_of(svc, nid, chapter)
    model.refill("# 新\n\n新正文。")
    events = wc.write_chapter(svc, nid, vol, CA, mode="rewrite", chapter_id=chapter)
    next(events)  # prepare
    next(events)  # start
    handle = svc.writers._tasks[(nid, vol, CA)]
    handle.discard = True
    handle.stop.set()
    list(events)  # 开写时清掉旧错误，第一块输出就收到停止并丢弃：章原样恢复，旧错误也回来
    assert _error_of(svc, nid, chapter) == old


# ---- 伏笔：写后更新只对照规划时记下的清单 ----

SEED_NAMES = {
    **NAMES,
    "伏笔": {"plant": {"猎枪": [fake_id("seedA")], "鱼竿": [fake_id("seedB")]}, "close": {"旧箱子": fake_id("seedC")}},
}


def _seed_parse(**parts):
    return parse_line_update(_reply(**parts), BODY, SEED_NAMES)


def test_seed_check_and_closed_seed_parse_into_names_and_default_to_empty():
    ok = _seed_parse(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "收的伏笔": "旧箱子"}],
        伏笔对照=[{"内容": "猎枪", "写出来了": True, "原文": "罗兰卖掉了股份。"}, {"内容": "鱼竿", "写出来了": False}],
    )
    assert ok["records"][0]["closes_seed"] == "旧箱子"
    assert ok["seed_check"] == [
        {"what": "猎枪", "written": True, "text": "罗兰卖掉了股份。"},
        {"what": "鱼竿", "written": False, "text": ""},
    ]
    assert _parse()["seed_check"] == [] and _parse()["records"] == []  # 不写这两项也行（旧回复照常通过）


@pytest.mark.parametrize(
    "parts, message",
    [
        ({"伏笔对照": [{"内容": "清单外的伏笔", "写出来了": True}]}, "不在本章计划埋的伏笔清单里"),
        ({"伏笔对照": [{"内容": "猎枪", "写出来了": True, "原文": "正文里没有的话"}]}, "正文里找不到"),
        (
            {"线记录": [{"线": "盗笔记", "原文": "第二段正文。", "收的伏笔": "旧箱子", "收了这条线": True}]},
            "一个节点只能收一样",
        ),
        (
            {"线记录": [{"线": "盗笔记", "原文": "第二段正文。", "收的伏笔": "清单外的"}]},
            "不在本章计划收的伏笔清单里",
        ),
    ],
)
def test_each_invalid_seed_reply_is_refused(parts, message):
    with pytest.raises(AgentOutputError, match=message):
        _seed_parse(**parts)


def _planted_seed(svc, nid, line, what="旧箱子"):
    """一笔早就埋下的伏笔（线上有一条已确认的记录埋下了它），返回 (伏笔, 所在章)。"""
    earlier = plan.add_card_chapter(svc.root, nid, CA, "旧章", "旧章正文。", volume=plan.first_volume(svc.root, nid))[
        "id"
    ]
    record = lines.add_record(svc.root, nid, line["id"], "旧章正文。", chapter_id=earlier)
    return seeds.add_seed(svc.root, nid, what, line_id=line["id"], record_id=record["id"]), earlier


def _seed_rows(svc, nid) -> dict[str, Seed]:
    with db.session(svc.root, nid) as s:
        rows = {x.what: x for x in s.scalars(select(Seed))}
        s.expunge_all()
        return rows


def test_seed_input_lists_this_chapters_planned_seeds_and_closes(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", plan_close="第三卷", chapter_id=chapter)
    old, _ = _planted_seed(svc, nid, line)
    seeds.edit_seed(svc.root, nid, old["id"], close_chapter_id=chapter)
    seeds.add_seed(svc.root, nid, "别的章的伏笔", chapter_id=world[CA][0])
    _, model = _propose(svc, nid, vol, chapter, EMPTY)
    user = model.calls[0][1]
    assert "- 猎枪（打算在哪收：第三卷）" in user and "- 旧箱子" in user
    assert "别的章的伏笔" not in user


def test_seed_check_marks_written_seeds_planted_and_points_at_the_candidate_fable_record(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    seeds.add_seed(svc.root, nid, "鱼竿", chapter_id=chapter)
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        伏笔对照=[
            {"内容": "猎枪", "写出来了": True, "原文": "第二段正文。"},
            {"内容": "鱼竿", "写出来了": False},
        ],
    )
    _propose(svc, nid, vol, chapter, reply)
    rows = _seed_rows(svc, nid)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert (rows["猎枪"].planted, rows["猎枪"].record_id, rows["猎枪"].chapter_id) == (True, record["id"], chapter)
    assert (rows["鱼竿"].planted, rows["鱼竿"].record_id) == (False, None)  # 没写出来的仍是计划
    assert rows["猎枪"].card_name  # 埋下的位置快照也记了


def test_rejecting_the_candidate_record_keeps_the_seed_planted_and_clears_its_record_id(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        伏笔对照=[{"内容": "猎枪", "写出来了": True, "原文": "第二段正文。"}],
    )
    _propose(svc, nid, vol, chapter, reply)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert _seed_rows(svc, nid)["猎枪"].record_id == record["id"]
    lines.reject(svc.root, nid, record["id"])
    row = _seed_rows(svc, nid)["猎枪"]
    assert (
        row.planted is True and row.record_id is None and row.chapter_id == chapter
    )  # 拒绝的是那条记录，不是"这一章没埋"


def _accepted_record_with_a_written_plan_seed(svc, nid, vol):
    """计划伏笔「猎枪」经写完后更新指向一条候选记录，作者采纳了它。返回 (线, 记录, 章)。"""
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter, plan_close="第三卷")
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        伏笔对照=[{"内容": "猎枪", "写出来了": True, "原文": "第二段正文。"}],
    )
    _propose(svc, nid, vol, chapter, reply)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    pending.accept(svc.root, nid, record["id"])
    return line, record, chapter


def test_deleting_a_record_keeps_the_plan_seed_it_pointed_at_and_takes_its_own_plants(svc, nid, vol, world):
    line, record, chapter = _accepted_record_with_a_written_plan_seed(svc, nid, vol)
    lines.set_marks(
        svc.root,
        nid,
        record["id"],
        line["id"],
        plants=[{"id": _seed_rows(svc, nid)["猎枪"].id, "what": "猎枪"}, {"what": "自己埋的"}],
        closes=None,
    )
    lines.delete_record(svc.root, nid, record["id"])
    rows = _seed_rows(svc, nid)
    assert "自己埋的" not in rows  # 节点自己埋下的跟着记录走
    kept = rows["猎枪"]  # 规划里的计划伏笔留着，只是不再指向那条记录
    assert (kept.planted, kept.record_id, kept.chapter_id, kept.plan_close) == (True, None, chapter, "第三卷")


def test_deleting_a_line_keeps_plan_seeds_too(svc, nid, vol, world):
    line, record, _ = _accepted_record_with_a_written_plan_seed(svc, nid, vol)
    lines.set_marks(svc.root, nid, record["id"], line["id"], plants=[{"what": "自己埋的"}], closes=None)
    lines.delete_line(svc.root, nid, line["id"])
    rows = _seed_rows(svc, nid)
    assert "自己埋的" not in rows and rows["猎枪"].planted is True and rows["猎枪"].record_id is None


def test_taking_a_plan_seed_off_a_node_only_unlinks_it(svc, nid, vol, world):
    line, record, _ = _accepted_record_with_a_written_plan_seed(svc, nid, vol)
    lines.set_marks(svc.root, nid, record["id"], line["id"], plants=[], closes=None)
    row = _seed_rows(svc, nid)["猎枪"]
    assert row.planted is True and row.record_id is None


def test_a_written_seed_without_a_matching_fable_record_stays_unlinked(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    reply = _reply(伏笔对照=[{"内容": "猎枪", "写出来了": True, "原文": "第二段正文。"}])
    _propose(svc, nid, vol, chapter, reply)
    row = _seed_rows(svc, nid)["猎枪"]
    assert row.planted is True and row.record_id is None


def test_a_seed_is_not_marked_when_a_later_record_fails_to_store(svc, nid, vol, world, monkeypatch):
    chapter = _chapter(svc, nid, vol)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    resources.add_resource(svc.root, nid, PER, "股份")

    def boom(*args, **kwargs):
        raise RuntimeError("落库中途出错")

    monkeypatch.setattr(resources, "add_change", boom)
    reply = _reply(
        资源变化=[{"人物": "罗兰", "资源": "股份", "变化": "使用", "说明": "x"}],
        伏笔对照=[{"内容": "猎枪", "写出来了": True}],
    )
    with pytest.raises(RuntimeError):
        _propose(svc, nid, vol, chapter, reply)
    assert _seed_rows(svc, nid)["猎枪"].planted is False  # 伏笔放在最后一步，前面失败它就没动


def test_a_seed_closure_is_stored_on_the_entry_and_closes_the_seed_not_the_line_once_accepted(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    old, _ = _planted_seed(svc, nid, line)
    seeds.edit_seed(svc.root, nid, old["id"], close_chapter_id=chapter)
    reply = _reply(线记录=[{"线": "盗笔记", "原文": "第二段正文。", "收的伏笔": "旧箱子"}])
    _propose(svc, nid, vol, chapter, reply)
    pending_record = next(r for r in lines.read_line(svc.root, nid, line["id"])["records"] if r["state"] == "pending")
    assert [e["closes_seed"]["id"] for e in pending_record["entries"]] == [old["id"]]
    assert next(x for x in seeds.list_seeds(svc.root, nid) if x["id"] == old["id"])["status"] == "planted"  # 待确认不算
    pending.accept(svc.root, nid, pending_record["id"])
    assert next(x for x in seeds.list_seeds(svc.root, nid) if x["id"] == old["id"])["status"] == "closed"
    assert next(x for x in lines.list_lines(svc.root, nid) if x["id"] == line["id"])["open"] is True


def test_a_record_that_closes_the_line_is_stored_with_closes_line(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    _propose(svc, nid, vol, chapter, _reply(线记录=[{"线": "盗笔记", "收了这条线": True, "原文": "第二段正文。"}]))
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    pending.accept(svc.root, nid, record["id"])
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert (record["closes_line"], record["closes_seed"]) == (True, None)
    assert next(x for x in lines.list_lines(svc.root, nid) if x["id"] == line["id"])["open"] is False


def test_writing_both_closes_is_asked_again(svc, nid, vol, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid, vol)
    old, _ = _planted_seed(svc, nid, line)
    seeds.edit_seed(svc.root, nid, old["id"], close_chapter_id=chapter)
    both = {"线": "盗笔记", "原文": "第二段正文。", "收的伏笔": "旧箱子", "收了这条线": True}
    good = {"线": "盗笔记", "原文": "第二段正文。", "收了这条线": True}
    model = FakeChat(responses=[_reply(线记录=[both]), _reply(线记录=[good])])
    propose_updates(svc.root, nid, vol, CA, chapter, BODY, model, svc.categories)
    assert len(model.calls) == 2
    pending_records = [r for r in lines.read_line(svc.root, nid, line["id"])["records"] if r["state"] == "pending"]
    assert len(pending_records) == 1 and pending_records[0]["closes_line"] is True


def test_reference_line_is_hidden_from_the_update_input_and_cannot_take_records(svc, nid, vol, world):
    lines.create_line(svc.root, nid, "盗笔记", "作用")
    hidden = lines.create_line(svc.root, nid, "只给规划看的线", "参照作用", is_reference=True)
    _use(svc, nid, vol, world[CA][0], hidden)  # 章计划里写给它的那句话也不发
    chapter = _chapter(svc, nid, vol)
    bad = _reply(线记录=[{"线": "只给规划看的线", "原文": "第二段正文。"}])
    good = _reply(线记录=[{"线": "盗笔记", "原文": "第二段正文。"}])
    model = FakeChat(responses=[bad, good])
    propose_updates(svc.root, nid, vol, CA, chapter, BODY, model, svc.categories)
    assert "只给规划看的线" not in model.calls[0][1] and "参照作用" not in model.calls[0][1]
    assert "既不在线库里" in model.calls[1][1]  # 模型硬要记到参照线上，当格式错误重问
    assert lines.read_line(svc.root, nid, hidden["id"])["records"] == []


def test_the_candidate_line_keeps_its_marks_for_when_the_author_accepts_it(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    reply = _reply(
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        新线候选=[{"名称": "新线", "作用": "到哪里", "是否长线": "是", "是否主线": "是", "怎么影响主线": "拖后腿"}],
    )
    _propose(svc, nid, vol, chapter, reply)
    new = next(x for x in lines.list_lines(svc.root, nid) if x["name"] == "新线")
    assert (new["is_main"], new["is_long"], new["main_impact"], new["state"]) == (True, True, "拖后腿", "pending")


def test_chat_directory_marks_main_long_reference_and_absent_lines(svc, nid, vol, world):
    main = lines.create_line(svc.root, nid, "主线甲", "作用", is_main=True, is_long=True)
    reference = lines.create_line(svc.root, nid, "参照乙", "作用", is_reference=True)
    gone = lines.create_line(svc.root, nid, "离场丙", "作用")
    chapters = [world[CA][0], *(_chapter(svc, nid, vol) for _ in range(5))]
    _record(svc, nid, gone, chapters[0], "最后一次出现")
    for line in (main, reference):
        _record(svc, nid, line, chapters[0], "出现")
    directory = context.chat_directory([{**x, "ref": f"line:{x['id']}"} for x in lines.list_lines(svc.root, nid)], [])
    assert "；没完（主线）（长线）" in directory and "；没完（参照线）" in directory
    assert f"- 离场丙（line:{gone['id']}）：作用；没完；5 章没出现" in directory
    assert directory.count("没出现") == 1  # 长线、参照线不提醒


# ---- 信息账本的知情对照 ----

LEDGER_NAMES = {**NAMES, "知情": [("账本被调包", "读者"), ("账本被调包", "罗兰")]}


def _ledger_parse(**parts):
    return parse_line_update(_reply(**parts), BODY, LEDGER_NAMES)


def test_ledger_knowing_check_parses_and_defaults_to_empty():
    ok = _ledger_parse(
        知情对照=[
            {"事实": "账本被调包", "谁": "读者", "写出来了": True},
            {"事实": "账本被调包", "谁": "罗兰", "写出来了": False},
        ]
    )
    assert ok["knowing_check"] == [
        {"fact": "账本被调包", "who": "读者", "written": True},
        {"fact": "账本被调包", "who": "罗兰", "written": False},
    ]
    assert _ledger_parse()["knowing_check"] == []  # 非悬疑的回复不写这一项，照常通过


def test_ledger_knowing_check_outside_the_planned_list_is_refused():
    with pytest.raises(AgentOutputError, match="不在本章计划让谁知道的清单里"):
        _ledger_parse(知情对照=[{"事实": "账本被调包", "谁": "路人", "写出来了": True}])


def test_ledger_knowing_check_is_dropped_without_error_when_the_ledger_is_not_enabled():
    ok = _parse(知情对照=[{"事实": "清单外", "谁": "路人", "写出来了": True}, {"乱": "写"}])
    assert ok["knowing_check"] == []


def _ledger_book(svc, nid, chapter, *, reference=True):
    """给这一章登记两条计划：读者、罗兰知道「账本被调包」；另一章（world 里的第一章）登记了读者知道「掌柜是内鬼」。"""
    from novel_platform.storage.models import Fact, Knowing

    if reference:
        lines.create_line(svc.root, nid, "真相", "调包案的真相", is_reference=True)
    other = plan.read_card_chapters(
        svc.root, nid, CA, statuses=plan.CHAPTER_STATUSES, volume=plan.first_volume(svc.root, nid)
    )[0]["id"]
    with db.session(svc.root, nid) as s:
        s.add_all([Fact(id=fake_id("fa"), text="账本被调包"), Fact(id=fake_id("fb"), text="掌柜是内鬼")])
        s.flush()
        s.add_all(
            [
                Knowing(id=fake_id("ka"), fact_id=fake_id("fa"), who="读者", chapter_id=chapter),
                Knowing(id=fake_id("kb"), fact_id=fake_id("fa"), who="罗兰", chapter_id=chapter),
                Knowing(id=fake_id("kc"), fact_id=fake_id("fb"), who="读者", chapter_id=other),
            ]
        )


def _done_flags(svc, nid) -> dict[str, bool]:
    from novel_platform.storage.models import Knowing

    with db.session(svc.root, nid) as s:
        return {k.id: k.done for k in s.scalars(select(Knowing))}


def test_ledger_input_lists_only_this_chapters_planned_knowings_and_only_with_a_reference_line(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    _ledger_book(svc, nid, chapter)
    _, model = _propose(svc, nid, vol, chapter, EMPTY)
    user = model.calls[0][1]
    assert "本章计划让谁知道什么" in user and "- 读者知道：账本被调包" in user and "- 罗兰知道：账本被调包" in user
    assert "掌柜是内鬼" not in user  # 别的章登记的不给


def test_ledger_input_has_no_knowing_section_without_a_reference_line(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    _ledger_book(svc, nid, chapter, reference=False)
    _, model = _propose(svc, nid, vol, chapter, EMPTY)
    assert "本章计划让谁知道什么" not in model.calls[0][1]


def test_ledger_knowing_check_marks_only_the_written_entries_done(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    _ledger_book(svc, nid, chapter)
    reply = _reply(
        知情对照=[
            {"事实": "账本被调包", "谁": "读者", "写出来了": True},
            {"事实": "账本被调包", "谁": "罗兰", "写出来了": False},
        ]
    )
    _propose(svc, nid, vol, chapter, reply)
    assert _done_flags(svc, nid) == {fake_id("ka"): True, fake_id("kb"): False, fake_id("kc"): False}


def test_ledger_knowing_check_is_ignored_when_the_book_has_no_reference_line(svc, nid, vol, world):
    chapter = _chapter(svc, nid, vol)
    _ledger_book(svc, nid, chapter, reference=False)
    _propose(svc, nid, vol, chapter, _reply(知情对照=[{"事实": "账本被调包", "谁": "读者", "写出来了": True}]))
    assert not any(_done_flags(svc, nid).values())


def test_ledger_entries_are_not_marked_done_when_an_earlier_record_fails_to_store(svc, nid, vol, world, monkeypatch):
    chapter = _chapter(svc, nid, vol)
    _ledger_book(svc, nid, chapter)
    resources.add_resource(svc.root, nid, PER, "股份")

    def boom(*args, **kwargs):
        raise RuntimeError("落库中途出错")

    monkeypatch.setattr(resources, "add_change", boom)
    reply = _reply(
        资源变化=[{"人物": "罗兰", "资源": "股份", "变化": "使用", "说明": "x"}],
        知情对照=[{"事实": "账本被调包", "谁": "读者", "写出来了": True}],
    )
    with pytest.raises(RuntimeError):
        _propose(svc, nid, vol, chapter, reply)
    assert not any(_done_flags(svc, nid).values())
