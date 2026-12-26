"""写章材料里的设定、写后更新的校验和落库、写章时的写后更新（重写、回到待写时的清理）、
聊天的线目录和设定目录、卡的想法。全部用假模型。"""

from typing import Any

import builders
import pytest
from conftest import PLAN_GUIDE, UPDATE, FakeChat, fake_id, update_reply
from fake_models import FakeModels
from sqlalchemy import select

from novel_platform.chat.tools import build_tools
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm import context, trace
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_chapter_update
from novel_platform.service import Service
from novel_platform.storage import (
    abilities,
    card_proposals,
    cardstore,
    changes,
    chapterstore,
    characters,
    checks,
    db,
    issues,
    kinds,
    lines,
    novels,
    pending,
    proposals,
    route,
    seeds,
    setting_changes,
    setting_view,
    shelf,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card, Character, Line, LineRecord, PersonItem, Seed, SettingChange
from novel_platform.writing import write_chapter
from novel_platform.writing.bundle import Material
from novel_platform.writing.chapter_update import _span, update_chapter
from novel_platform.writing.desk import Desk
from novel_platform.writing.draft import UNFINISHED

CA, CB = fake_id("carda"), fake_id("cardb")
PER = fake_id("per")
NEW_LINE_DEFAULTS = {"main_impact": "", "planned_clash": "", "people_note": "", "is_main": False, "is_long": False}
CHAPTER = "# 入席\n\n第一段正文。罗兰卖掉了股份。\n\n第二段正文。"
BODY = "第一段正文。罗兰卖掉了股份。\n\n第二段正文。"


def _reply(**parts) -> str:
    return update_reply(**parts)


@pytest.fixture
def svc(tmp_path):
    return Service(tmp_path, FakeModels(lambda: FakeChat(responses=[])), plan_guide=PLAN_GUIDE)


@pytest.fixture
def nid(svc):
    return svc.create_novel("书")


@pytest.fixture
def world(svc, nid):
    """卡 A（第 1 卷第 1 张，三个待写章）、卡 B（第 2 张，一个待写章）；人物罗兰 PER。返回 {A: [章 id], B: [章 id]}。"""
    with db.session(svc.root, nid) as s:
        s.add(Character(id=PER, name="罗兰", identity="一个做买卖的商人。"))
    out = {}
    for card, count in ((CA, 3), (CB, 1)):
        shelf.add_card(svc.root, nid, card, f"# {card[:5]}\n正文")
        out[card] = []
        for n in range(1, count + 1):
            chapter_id = builders.planned_chapter(svc.root, nid, card, story=f"功能{n}", end_state=f"章末{n}")
            out[card].append(chapter_id)
    cardstore.set_card_endpoint(svc.root, nid, CA, "终点")
    return out


def _record(svc, nid, line, chapter, text, state="", card=CA, closes_line=False):
    return lines.add_record(
        svc.root, nid, line["id"], text, chapter_id=chapter, card_id=card, state=state, closes_line=closes_line
    )


def _material(svc, nid, chapter, card=CA) -> Material:
    return Material(svc.root, nid, card, chapter, svc.chapter_task)


def _sections(svc, nid, chapter, card=CA) -> dict[str, str]:
    return {s["key"]: s["text"] for s in _material(svc, nid, chapter, card).sections()}


# ---- 写章组件：设定只给这一章开始时的样子，看不到的一处都没有 ----


def _give(svc, nid, column, name, place, **more):
    return builders.change(svc.root, nid, PER, column, name, place, **more)


def _done(svc, nid, *texts):
    """卡 A 后面接几章写完的。"""
    return [chapterstore.add_card_chapter(svc.root, nid, CA, "章", x)["id"] for x in texts]


def test_the_writer_gets_the_needed_settings_and_nothing_from_later(svc, nid, world):
    """B8、B9、B23：点了名的给全文，是这一章开始时的样子；其余的名单上一句话；秘密、打算、没点头的、后面的变化都没有。
    查全文的工具用同一份：猜中了名字也看不到。"""
    before, here, after = _done(svc, nid, "甲", "乙", "丙")
    town = builders.entry(svc.root, nid, kinds.PLACE, "灰河镇", intro="没有路灯的小镇", rules=["天黑关门"])
    law = builders.entry(svc.root, nid, kinds.LAW, "不得复活", intro="死者不能复活")
    builders.entry(svc.root, nid, kinds.SECRET, "镇长是凶手", intro="他杀了前任")
    builders.entry(svc.root, nid, kinds.PLACE, "备用的山洞", spare=True)
    builders.entry(svc.root, nid, kinds.PLACE, "AI 想的港口", pending=True)
    with novels.session(svc.root, nid) as s:
        person = s.get(Character, PER)
        person.secret, person.later, person.last_resort = "他是逃犯", "以后会当上议员", "袖子里有把枪"
    _give(svc, nid, fields.ABILITY, "序列", setting_changes.OPENING, value="序列 9")
    _give(svc, nid, fields.ABILITY, "序列", after, value="序列 7")  # 先记后面的
    _give(svc, nid, fields.ABILITY, "序列", before, value="序列 8")  # 再补前面的
    _give(svc, nid, fields.ABILITY, "序列", before, value="序列 6", pending=True)
    _give(svc, nid, fields.STATE, "左臂断了", before, good=False)
    _give(svc, nid, fields.STATE, "中毒", after, good=False)
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3, unit="份")
    _give(svc, nid, fields.RESOURCE, "怀表", after)
    sells = {"who": f"person:{PER}", "column": "资源", "name": "股份", "delta": -1}
    steps = builders.steps(svc.root, nid, CA, {"event": "进镇", "uses": [town], "changes": [sells]}, "出镇")
    with novels.session(svc.root, nid) as s:
        route.set_chapters(s, CA, {world[CA][0]: steps[:1], here: steps[:1]})

    sections = _sections(svc, nid, here)
    assert "灰河镇（地点）：没有路灯的小镇\n- 天黑关门" in sections["settings"]
    assert "序列：序列 8" in sections["settings"] and "左臂断了" in sections["settings"]
    assert "股份：3 份" in sections["settings"] and "袖子里有把枪" in sections["settings"]
    whole = load_prompt("chapter_write") + _material(svc, nid, here).text()
    for hidden in (
        "镇长",
        "前任",
        "逃犯",
        "议员",
        "山洞",
        "港口",
        "序列 9",
        "序列 7",
        "序列 6",
        "中毒",
        "怀表",
    ):
        assert hidden not in whole, hidden
    assert "- 不得复活（力量与规则）：死者不能复活" in sections["roster"]
    assert "灰河镇" not in sections["roster"]  # 给了全文的不再列
    material = _material(svc, nid, here)
    asked = material.look_up(["镇长是凶手", "备用的山洞", "AI 想的港口", "不得复活"])
    assert asked.startswith("不得复活（力量与规则）：死者不能复活")
    assert "前任" not in asked and asked.count("名单上没有") == 3
    assert [x["name"] for x in material.looked] == ["不得复活"]  # 查过的，动笔时照样给全文
    assert "不得复活" in material.text("settings") and "不得复活" not in material.text("roster")
    for title in ("当前状态", "人物状态变化", "用到的资源"):
        assert title not in whole
    assert "序列：序列 9" in _sections(svc, nid, world[CA][0])["settings"]  # 更前面的章拿到更早的样子
    assert law not in whole  # 引用不发给写章


def test_a_book_without_settings_has_no_setting_sections(svc, nid, world):
    with db.session(svc.root, nid) as s:
        s.delete(s.get(Character, PER))
    assert "settings" not in _sections(svc, nid, world[CA][0])


# ---- 回复的校验：每条一个失败用例 ----

NAMES = {
    "人物": {"罗兰": f"person:{PER}", "小满": "person:x"},
    "设定": {"灰河镇": "entry:town", "商会": "entry:guild"},
    "势力": {"商会": "entry:guild"},
    "各项": {"罗兰": {"能力": ["序列"], "状态": [], "资源": ["股份"], "关系": []}, "小满": {}},
    "线": {"盗笔记": fake_id("line")},
    "待批线": {},
    "打算": 0,
}
SOLD = "罗兰卖掉了股份。"


def _change(**more) -> dict:
    return {"谁": "罗兰", "哪一栏": "资源", "名称": "股份", "原文": SOLD, **more}


def _parse(**parts):
    return parse_chapter_update(_reply(**parts), BODY, NAMES)


def test_valid_update_parses_into_names_and_empty_is_fine():
    ok = _parse(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "新线", "原文": "第二段正文。"},
        ],
        变化=[_change(数量增减=-2, 为什么="托人卖")],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    assert ok["records"][0] == {
        "line": "盗笔记",
        "text": "罗兰卖掉了股份。",
        "note": "卖股份",
        "closes_line": False,
    }
    assert ok["changes"] == [
        {
            "who": "罗兰",
            "column": "资源",
            "name": "股份",
            "to": "",
            "delta": -2,
            "good": None,
            "ended": False,
            "why": "托人卖",
            "quote": SOLD,
        }
    ]
    assert ok["new_lines"] == [{**NEW_LINE_DEFAULTS, "name": "新线", "role": "到哪里"}]
    assert _parse() == {
        "summary": "概述",
        "planned": [],
        "changes": [],
        "arrived": [],
        "records": [],
        "new_lines": [],
    }


@pytest.mark.parametrize(
    "parts, message",
    [
        ({"线记录": [{"线": "盗笔记", "原文": "正文里没有的话"}]}, "正文里找不到"),
        ({"线记录": [{"线": "盗笔记", "原文": "罗兰卖掉了股份。", "收了这条线": "是"}]}, "收了这条线"),
        ({"线记录": [{"线": "不认识的线", "原文": "罗兰卖掉了股份。"}]}, "既不在线库里"),
        ({"新线候选": [{"名称": "盗笔记", "作用": "x"}]}, "重名"),
        ({"新线候选": [{"名称": "新线", "作用": ""}]}, "作用不能是空的"),
        ({"新线候选": [{"名称": "新线", "作用": "到哪里"}]}, "没有对应的记录"),
        ({"变化": [_change(谁="路人", 数量增减=-1)]}, "不在名单里"),
        ({"变化": [_change(哪一栏="钱包", 变成="空")]}, "哪一栏"),
        ({"变化": [_change(数量增减=-1, 原文="正文里没有的话")]}, "正文里找不到"),
        ({"变化": [_change()]}, "要写明是哪一样、变成了什么"),
        ({"变化": [_change(名称="不存在的东西", 数量增减=-1)]}, "他原来没有这一样"),
        ({"变化": [_change(名称="不存在的东西", 没有了=True)]}, "他原来没有这一样"),
        ({"变化": [_change(哪一栏="能力", 名称="序列", 数量增减=1)]}, "只有资源能写"),
        ({"变化": [_change(哪一栏="关系", 名称="罗兰", 变成="自恋")]}, "另一个人的名字"),
        ({"变化": [_change(哪一栏="归属", 名称="", 变成="灰河镇")]}, "没有叫「灰河镇」的势力"),
        ({"变化": [_change(哪一栏="介绍", 名称="", 变成="烧光了")]}, "「罗兰」不在名单里"),
        ({"变化": [_change(哪一栏="立场", 名称="", 没有了=True)]}, "只写「变成」"),
    ],
)
def test_each_invalid_update_is_refused(parts, message):
    with pytest.raises(AgentOutputError, match=message):
        _parse(**parts)


def test_every_column_can_change_and_a_record_may_use_a_candidate_line():
    ok = _parse(
        变化=[
            _change(哪一栏="能力", 名称="序列", 变成="序列 8"),
            _change(哪一栏="状态", 名称="左臂断了", 有利=False),
            _change(名称="怀表", 变成="停在七点"),
            _change(哪一栏="关系", 名称="小满", 变成="欠他一条命"),
            _change(哪一栏="身份和经历", 名称="", 变成="破产的商人"),
            _change(哪一栏="归属", 名称="", 变成="商会"),
            _change(谁="灰河镇", 哪一栏="介绍", 名称="", 变成="烧光了"),
        ],
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    assert len(ok["changes"]) == 7 and ok["records"][0]["line"] == "新线"


# ---- 落库全是待确认、位置对 ----


def _chapter(svc, nid, body=BODY):
    return chapterstore.add_card_chapter(svc.root, nid, CA, "入席", body)["id"]


def _update(svc, nid, chapter, model, *, auto=False) -> dict:
    svc.models = FakeModels(lambda: model)
    with svc.jobs.hold(nid, CA, "update", "更新") as job:
        return update_chapter(Desk(job, svc, CA, trace.Job("更新"), auto), chapter)


def _propose(svc, nid, chapter, reply):
    model = FakeChat(responses=[reply])
    return _update(svc, nid, chapter, model), model


def test_everything_is_stored_pending_with_positions_that_slice_the_body(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3)
    town = builders.entry(svc.root, nid, kinds.PLACE, "灰河镇", intro="安静的小镇")
    builders.character(svc.root, nid, "小满")
    chapter = _chapter(svc, nid)
    reply = _reply(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "新线", "原文": "第二段正文。", "说明": "新线开头"},
        ],
        变化=[
            _change(数量增减=-2, 为什么="还债"),
            _change(名称="怀表", 变成="停在七点"),
            _change(哪一栏="关系", 名称="小满", 变成="欠他一条命"),
            _change(谁="灰河镇", 哪一栏="介绍", 名称="", 变成="烧光了", 原文="第二段正文。"),
        ],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    counts, model = _propose(svc, nid, chapter, reply)
    assert counts == {"records": 2, "settings": 4, "lines": 1}
    asked = model.calls[0][1]
    assert "罗兰卖掉了股份。" in asked and "盗笔记" in asked  # 输入里有正文和线库
    assert "股份：3" in asked and "一个做买卖的商人。" in asked  # 正文提到的人给全文
    assert "## 其他名字\n灰河镇、小满\n" in asked  # 没提到的只给名字

    got = lines.read_line(svc.root, nid, line["id"])["records"]
    assert [(r["state"], r["closes_line"]) for r in got] == [("pending", False)]
    assert BODY[got[0]["start"] : got[0]["end"]] == "罗兰卖掉了股份。"
    assert (got[0]["card_id"], got[0]["chapter_id"]) == (CA, chapter)
    new = next(x for x in lines.list_lines(svc.root, nid) if x["name"] == "新线")
    assert new["state"] == "pending" and new["role"] == "到哪里"
    [rec] = lines.read_line(svc.root, nid, new["id"])["records"]
    assert BODY[rec["start"] : rec["end"]] == "第二段正文。" and rec["state"] == "pending"

    with novels.session(svc.root, nid) as s:
        rows = s.scalars(select(SettingChange).where(SettingChange.state == "pending")).all()
        assert [(BODY[c.start : c.end], c.chapter_id) for c in rows] == [(SOLD, chapter)] * 3 + [
            ("第二段正文。", chapter)
        ]
        view = setting_view.read(s, setting_view.PLAN, timeline.after_chapter(chapter))
        [roland] = [p for p in view.people if p["name"] == "罗兰"]
        assert next(i for i in roland["items"] if i["name"] == "股份")["amount"] == 3  # 待确认的不算进现在的样子
        assert view.full([town])[0]["intro"] == "安静的小镇"


def test_an_ability_change_is_seen_by_the_next_chapter_once_accepted(svc, nid, world):
    """B24：写后更新提一条能力变化，作者点收下，下一章按位置取得到；这一章和更早的章还是原来的。"""
    _give(svc, nid, fields.ABILITY, "序列", setting_changes.OPENING, value="序列 9")
    chapter = _chapter(svc, nid)
    following = builders.planned_chapter(svc.root, nid, CA, story="罗兰接着往前走")
    chapterstore.edit_outline(svc.root, nid, CA, world[CA][0], story="罗兰上路")
    _propose(svc, nid, chapter, _reply(变化=[_change(哪一栏="能力", 名称="序列", 变成="序列 8", 为什么="喝了魔药")]))
    [item] = card_proposals.chapter_pending_items(svc.root, nid, CA, chapter)
    assert item == {
        "id": item["id"],
        "kind": "setting",
        "name": "罗兰 · 序列",
        "tag": "能力",
        "text": "序列 8",
        "note": "喝了魔药",
    }
    assert "序列：序列 9" in _sections(svc, nid, following)["settings"]
    pending.accept(svc.root, nid, item["id"])
    assert "序列：序列 8" in _sections(svc, nid, following)["settings"]
    assert "序列：序列 9" in _sections(svc, nid, world[CA][0])["settings"]
    assert card_proposals.chapter_pending_items(svc.root, nid, CA, chapter) == []


def test_something_gained_can_be_used_up_later_in_the_same_reply(svc, nid, world):
    chapter = _chapter(svc, nid)
    counts, _ = _propose(
        svc, nid, chapter, _reply(变化=[_change(名称="油", 数量增减=5), _change(名称="油", 数量增减=-2)])
    )
    assert counts["settings"] == 2
    gone = [_change(名称="油", 数量增减=5), _change(名称="油", 没有了=True), _change(名称="油", 数量增减=-2)]
    with pytest.raises(AgentOutputError, match="他原来没有这一样"):
        _parse(变化=gone)


def test_rewriting_a_chapter_does_not_count_an_accepted_change_twice(svc, nid, world):
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3)
    chapter = _chapter(svc, nid)
    again = _reply(变化=[_change(数量增减=-1), _change(数量增减=-1)])  # 一模一样的也只算一次
    assert _propose(svc, nid, chapter, again)[0]["settings"] == 1
    [item] = card_proposals.chapter_pending_items(svc.root, nid, CA, chapter)
    pending.accept(svc.root, nid, item["id"])
    with db.session(svc.root, nid) as s:
        assert s.scalar(select(SettingChange.start).where(SettingChange.id == item["id"])) is not None
        proposals.drop_proposals(s, [chapter], clear_positions=True)  # 重写：点过头的留着，旧正文里的位置不算了
        assert s.scalar(select(SettingChange.start).where(SettingChange.id == item["id"])) is None
    assert _propose(svc, nid, chapter, again)[0]["settings"] == 0
    _propose(svc, nid, chapter, _reply(变化=[_change(数量增减=-2, 为什么="还债")]))
    [item] = card_proposals.chapter_pending_items(svc.root, nid, CA, chapter)
    assert item["note"] == "还债；这一章已经记过：少了 1"


def test_namesakes_are_told_apart_and_the_input_says_how_to_call_them(svc, nid, world):
    second = builders.character(svc.root, nid, "罗兰", identity="第二个")[7:]
    chapter = _chapter(svc, nid)
    reply = _reply(变化=[_change(谁="罗兰（人物2）", 哪一栏="状态", 名称="中毒", 变成="中毒")])
    _, model = _propose(svc, nid, chapter, reply)
    assert "（输出里写成「罗兰（人物2）」）\n罗兰\n身份和经历：第二个" in model.calls[0][1]
    with db.session(svc.root, nid) as s:
        assert s.scalar(select(PersonItem.person_id).where(PersonItem.name == "中毒")) == second


def test_a_changed_grade_follows_the_power_system(svc, nid, world):
    with novels.session(svc.root, nid) as s:
        system = {
            "name": "非凡",
            "layers": [{"name": "途径"}, {"name": "序列"}],
            "items": [{"name": "占卜家", "children": [{"name": "序列 9"}, {"name": "序列 8"}]}],
        }
        saved = abilities.put_system(s, system)
    [path] = saved["items"]
    nine, eight = (x["id"] for x in path["children"])
    _give(svc, nid, fields.ABILITY, "途径等级", setting_changes.OPENING, power=[saved["id"], path["id"], nine])
    chapter = _chapter(svc, nid)
    _propose(svc, nid, chapter, _reply(变化=[_change(哪一栏="能力", 名称="途径等级", 变成="序列 8")]))
    with novels.session(svc.root, nid) as s:
        [change] = s.scalars(select(SettingChange).where(SettingChange.state == "pending"))
        assert change.power == [saved["id"], path["id"], eight]


def test_a_quote_that_cannot_be_located_is_stored_without_a_position(svc, nid, world):
    assert _span(BODY, "第二段正文。") == (BODY.index("第二段"), BODY.index("第二段") + 6)
    assert _span(BODY, "正文里没有") == (None, None)
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    lines.add_record(svc.root, nid, line["id"], "无位置", chapter_id=chapter, state=lines.PENDING)
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert rec["start"] is None and rec["end"] is None


def test_an_unusable_reply_is_asked_three_times_and_stores_nothing(svc, nid, world):
    lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    bad = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的一句"}])
    model = FakeChat(responses=[bad, bad, bad])
    with pytest.raises(AgentOutputError):
        _update(svc, nid, chapter, model)
    assert len(model.calls) == 3
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(LineRecord)).all() == []


def test_a_same_named_pending_line_is_reused_not_duplicated(svc, nid, world):
    existing = lines.create_line(svc.root, nid, "新线", "规划时建的候选", state=lines.PENDING)
    chapter = _chapter(svc, nid)
    reply = _reply(线记录=[{"线": "新线", "原文": "第二段正文。"}], 新线候选=[{"名称": "新线", "作用": "到哪里"}])
    counts, _ = _propose(svc, nid, chapter, reply)
    assert counts["lines"] == 0 and len(lines.read_line(svc.root, nid, existing["id"])["records"]) == 1
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["新线"]


def test_a_pending_candidate_line_of_this_card_is_shown_and_recorded_without_relisting(svc, nid, world):
    made = lines.create_line(svc.root, nid, "红祭司", "查清仪式", state=lines.PENDING)
    other = lines.create_line(svc.root, nid, "别卡的线", "别处", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).attached_lines = [made["id"]]
    chapter = _chapter(svc, nid)
    reply = _reply(线记录=[{"线": "红祭司", "原文": "第二段正文。", "说明": "仪式"}])
    counts, model = _propose(svc, nid, chapter, reply)
    prompt = model.calls[0][1]
    assert "## 等作者批准的新线" in prompt and "红祭司；作用：查清仪式" in prompt and "别卡的线" not in prompt
    assert counts == {"records": 1, "settings": 0, "lines": 0}
    assert sorted(x["name"] for x in lines.list_lines(svc.root, nid)) == ["别卡的线", "红祭司"]
    [rec] = lines.read_line(svc.root, nid, made["id"])["records"]
    assert rec["state"] == "pending" and lines.read_line(svc.root, nid, other["id"])["records"] == []


def test_a_rejected_candidate_line_is_no_longer_a_legal_name(svc, nid, world):
    made = lines.create_line(svc.root, nid, "红祭司", "查清仪式", state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        s.get(Card, CA).attached_lines = [made["id"]]
    lines.reject(svc.root, nid, made["id"])
    chapter = _chapter(svc, nid)
    bad = _reply(线记录=[{"线": "红祭司", "原文": "第二段正文。"}])
    model = FakeChat(responses=[bad, bad, bad])
    with pytest.raises(AgentOutputError):
        _update(svc, nid, chapter, model)


def test_a_store_failure_leaves_no_half_proposal(svc, nid, world, monkeypatch):
    chapter = _chapter(svc, nid)

    def boom(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(characters, "record", boom)
    reply = _reply(
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        变化=[_change(名称="怀表", 变成="停在七点")],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
    )
    with pytest.raises(InvalidInput):
        _propose(svc, nid, chapter, reply)
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(LineRecord)).all() == [] and s.scalars(select(Line)).all() == []
        assert s.scalars(select(PersonItem)).all() == [] and s.scalars(select(SettingChange)).all() == []


# ---- 写章里的"写完后更新" ----


def _writer(tmp_path, *responses):
    model = FakeChat(responses=list(responses))
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    with db.session(tmp_path, nid) as s:
        s.add(Character(id=PER, name="罗兰"))
    shelf.add_card(tmp_path, nid, CA, "# 卡\n\n正文")
    chapter_id = builders.planned_chapter(tmp_path, nid, CA, story="功能", end_state="章末")
    line = lines.create_line(tmp_path, nid, "盗笔记", "作用")
    return svc, model, nid, chapter_id, line


def _events(svc, nid, **kw):
    """写一章并等它结束，见 builders.Written。"""
    return builders.write(svc, nid, CA, **kw)


PROPOSAL = _reply(
    线记录=[
        {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
        {"线": "新线", "原文": "第二段正文。"},
    ],
    变化=[_change(名称="怀表", 变成="停在七点")],
    新线候选=[{"名称": "新线", "作用": "到哪里"}],
)


def test_writing_proposes_after_the_chapter_is_saved_and_tells_the_chat_the_counts(tmp_path):
    svc, _, nid, chapter, line = _writer(tmp_path, CHAPTER, PROPOSAL)
    events = _events(svc, nid)
    assert events.state == "done" and "updating" in events.steps
    # 那一句话由前端按数生成，这里只带条数
    assert events.done["proposed"] == {"records": 2, "settings": 1, "lines": 1}
    assert chapterstore.read_chapter(svc.root, nid, chapter)["status"] == chapterstore.DONE
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert rec["state"] == "pending" and chapterstore.read_chapter(svc.root, nid, chapter)["body"][
        rec["start"] :
    ].startswith("罗兰卖掉了股份。")


def test_nothing_proposed_gives_zero_counts_in_done(tmp_path):
    svc, _, nid, _, _ = _writer(tmp_path, CHAPTER, UPDATE)
    events = _events(svc, nid)
    assert events.done["proposed"] == {"records": 0, "settings": 0, "lines": 0}


def test_a_failing_update_never_blocks_the_chapter(tmp_path, caplog):
    bad = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的"}])
    svc, _, nid, chapter, line = _writer(tmp_path, CHAPTER, bad)
    events = _events(svc, nid)
    assert events.state == "done" and events.done["proposed"] == {
        "records": 0,
        "settings": 0,
        "lines": 0,
    }
    assert chapterstore.read_chapter(svc.root, nid, chapter)["status"] == chapterstore.DONE
    assert "写完后的检查或更新失败" in caplog.text
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []


class _StopOnUpdate(FakeChat):
    """写完后更新那一次调用（第 1 次，从 0 数）进行到一半时，作者点了停止。"""

    stop: Any = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[0].content == load_prompt("chapter_update") and len(self.calls) == 1:
            self.stop()
        return super()._call(messages, stop, run_manager, **kwargs)


def test_stopping_during_the_update_leaves_the_chapter_written_undoable_and_marked_for_retry(tmp_path):
    svc, _, nid, chapter, line = _writer(tmp_path)
    model = _StopOnUpdate(responses=[CHAPTER, PROPOSAL, PROPOSAL])
    svc.models = FakeModels(lambda: model)
    model.stop = lambda: builders.stop_card(svc, nid, CA)
    events = _events(svc, nid)
    assert events.state == "stopped" and events.steps[-1] == "updating"
    saved = chapterstore.read_chapter(svc.root, nid, chapter)
    assert saved["status"] == chapterstore.DONE and saved["summary"] == ""
    assert saved["update_error"] == UNFINISHED  # 不是「失败」：没做完，章页能补
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []  # 更新的结果回来得晚，没人收
    record = changes.read_changes(svc.root, nid)[0]  # 最新一条是写章
    assert record["change_id"] == events.detail["change_id"]
    got = _retry(svc, nid, chapter)  # 补做：查过了，只做写后更新
    assert got.json() == {"proposed": {"records": 2, "settings": 1, "lines": 1}, "error": ""}
    assert _error_of(svc, nid, chapter) == "" and len(model.calls) == 3
    assert svc.undo_change(nid, record["change_id"])["done"]  # 撤掉写章，补做时提的也一起撤
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []


def test_rewriting_drops_pending_proposals_and_clears_positions_of_confirmed_ones(tmp_path):
    svc, _, nid, chapter, line = _writer(tmp_path, CHAPTER, PROPOSAL, "# 新\n\n全新的正文。", UPDATE)
    _events(svc, nid)
    [rec] = lines.read_line(svc.root, nid, line["id"])["records"]
    lines.accept(svc.root, nid, rec["id"])  # 已确认
    extra = lines.add_record(
        svc.root, nid, line["id"], "另一条", chapter_id=chapter, state=lines.PENDING, start=0, end=3
    )
    assert lines.read_line(svc.root, nid, line["id"])["records"][0]["start"] is not None

    _events(svc, nid, mode="rewrite", chapter_id=chapter)
    after = lines.read_line(svc.root, nid, line["id"])["records"]
    assert [(r["id"], r["start"], r["end"]) for r in after] == [(rec["id"], None, None)]  # 待确认的没了
    assert extra["id"] not in [r["id"] for r in after]
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["盗笔记"]  # 待确认记录挂的新线候选也清了
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(PersonItem)).all() == [] and s.scalars(select(SettingChange)).all() == []


def test_undoing_a_written_chapter_clears_its_proposals(tmp_path):
    svc, _, nid, _, line = _writer(tmp_path, CHAPTER, PROPOSAL)
    _events(svc, nid)
    assert lines.read_line(svc.root, nid, line["id"])["records"]
    changes.undo(svc.root, nid, changes.read_changes(svc.root, nid)[0]["change_id"])  # 撤销写章
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["盗笔记"]
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(SettingChange)).all() == []


# ---- 聊天：目录和工具 ----


def test_chat_directory_lists_confirmed_lines_and_settings(svc, nid, world):
    open_line = lines.create_line(svc.root, nid, "没完的线", "要到哪里")
    done_line = lines.create_line(svc.root, nid, "收了的线", "了结作用")
    _record(svc, nid, done_line, world[CA][0], "收了", closes_line=True)
    lines.create_line(svc.root, nid, "候选线", "待批准", state=lines.PENDING)
    prompt = svc.chat._turn_material(nid, "world", svc.chat._mode("world"), svc.chat._settings(nid))
    assert f"- 没完的线（line:{open_line['id']}）：要到哪里；没完" in prompt
    assert "收了的线" in prompt and "了结作用；已收" in prompt
    assert f"- 罗兰（person:{PER}，人物）：一个做买卖的商人。" in prompt
    assert "候选线" not in prompt


def test_chat_directory_is_absent_in_a_book_without_lines_or_people(svc, nid):
    assert svc.chat._system_prompt(nid) == load_prompt("chat_system")


def _tool(svc, nid, name):
    return next(t for t in build_tools(svc.chat._tool_context(nid, "world")) if t.name == name)


def test_read_content_gives_a_line_with_its_confirmed_records_only(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "拿到晋升信息")
    _record(svc, nid, line, world[CA][0], "已确认的伏笔")
    _record(svc, nid, line, world[CA][1], "待确认的记录", state=lines.PENDING)
    read = _tool(svc, nid, "read_content")
    out = read.invoke({"ref": f"line:{line['id']}"})
    assert "拿到晋升信息" in out and "已确认的伏笔" in out and "待确认的记录" not in out
    candidate = lines.create_line(svc.root, nid, "候选", "x", state=lines.PENDING)
    assert read.invoke({"ref": f"line:{candidate['id']}"}).startswith("失败，库里什么都没改：读不了")


# ---- 卡的「我的想法」 ----


def test_the_authors_idea_is_stored_and_marked(svc, nid, world):
    def write(text):
        cardstore.set_card_console(svc.root, nid, CA, {"idea": text})

    write("  改成一场审判  ")
    write("再改一次")
    with db.session(svc.root, nid) as s:
        assert s.get(Card, CA).idea == "再改一次" and s.get(Card, CA).touched.count("idea") == 1
    write("")  # 空串清除
    assert cardstore.read_card(svc.root, nid, CA)["idea"] == ""
    with pytest.raises(InvalidInput):
        write("长" * (checks.IDEA_MAX + 1))


# ---- 第二刀审阅后的修正 ----


def test_deleting_a_chapter_clears_only_its_own_pending_items(svc, nid, world):
    c1, c2, _ = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    candidate = lines.create_line(svc.root, nid, "候选", "x", state=lines.PENDING)
    mine = _record(svc, nid, line, c2, "本章待确认", state=lines.PENDING)
    lines.set_entries(svc.root, nid, mine["id"], [(line["id"],)])
    _record(svc, nid, candidate, c2, "候选的伏笔", state=lines.PENDING)
    other = _record(svc, nid, line, c1, "别章待确认", state=lines.PENDING)
    kept = _record(svc, nid, line, c2, "本章已确认")
    with db.session(svc.root, nid) as s:  # 变化只能记在写完的章上
        for c in (c1, c2):
            s.get(chapterstore.Chapter, c).status = chapterstore.DONE
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING)
    _give(svc, nid, fields.RESOURCE, "股份", c2, value="卖了", pending=True)
    _give(svc, nid, fields.RESOURCE, "股份", c1, value="押了", pending=True)
    _give(svc, nid, fields.RESOURCE, "新东西", c2, pending=True)
    _give(svc, nid, fields.RESOURCE, "别处提的", setting_changes.OPENING, pending=True)

    chapterstore.delete_chapter(svc.root, nid, CA, c2)

    with db.session(svc.root, nid) as s:
        assert {r.id for r in s.scalars(select(LineRecord))} == {
            other["id"],
            kept["id"],
        }  # 本章待确认的没了，已确认的留下
        assert {x.name for x in s.scalars(select(Line))} == {"盗笔记"}  # 只挂在本章待确认记录上的候选线也没了
        waiting = s.scalars(select(SettingChange).where(SettingChange.state == "pending")).all()
        assert {c.chapter_id for c in waiting} == {c1, None}
        names = {x.name for x in s.scalars(select(PersonItem))}
        assert names == {"股份", "别处提的"}  # 本章提出的新的一样没了；别处的不碰


def test_deleting_a_card_clears_its_pending_items_and_the_new_lines_they_brought(svc, nid, world):
    c1, _, _ = world[CA]
    (d1,) = world[CB]
    candidate = lines.create_line(svc.root, nid, "写完后提的", "x", state=lines.PENDING)
    _record(svc, nid, candidate, c1, "它的第一条", state=lines.PENDING)
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _record(svc, nid, line, c1, "A 的待确认", state=lines.PENDING)
    stays = _record(svc, nid, line, d1, "B 的待确认", card=CB, state=lines.PENDING)
    with db.session(svc.root, nid) as s:
        for c in (c1, d1):
            s.get(chapterstore.Chapter, c).status = chapterstore.DONE
    for c in (c1, d1):
        _give(svc, nid, fields.RESOURCE, "股份", c, value="押了", pending=True)

    svc.delete_card(nid, CA)

    with db.session(svc.root, nid) as s:
        assert {r.id for r in s.scalars(select(LineRecord))} == {stays["id"]}
        assert {x.name for x in s.scalars(select(Line))} == {"盗笔记"}
        assert [c.chapter_id for c in s.scalars(select(SettingChange))] == [d1]


def test_service_delete_chapter_clears_pending_too(svc, nid, world):
    c1, _, _ = world[CA]
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    _record(svc, nid, line, c1, "待确认", state=lines.PENDING)
    svc.delete_chapter(nid, CA, c1)
    assert lines.read_line(svc.root, nid, line["id"])["records"] == []


def test_one_quote_moving_several_lines_is_one_record_with_several_entries(svc, nid, world):
    a = lines.create_line(svc.root, nid, "盗笔记", "作用")
    b = lines.create_line(svc.root, nid, "旧账", "作用")
    chapter = _chapter(svc, nid)
    reply = _reply(
        线记录=[
            {"线": "盗笔记", "原文": "罗兰卖掉了股份。", "说明": "卖股份"},
            {"线": "旧账", "收了这条线": True, "原文": "罗兰卖掉了股份。", "说明": "账清了"},
            {"线": "旧账", "原文": "罗兰卖掉了股份。"},  # 同一条线重复写：只留先写的
            {"线": "盗笔记", "原文": "第二段正文。"},
        ]
    )
    counts, _ = _propose(svc, nid, chapter, reply)
    assert counts["records"] == 2
    with db.session(svc.root, nid) as s:
        assert len(s.scalars(select(LineRecord)).all()) == 2
    [first, _] = lines.read_line(svc.root, nid, a["id"])["records"]
    assert sorted((e["line_name"], e["closes_line"]) for e in first["entries"]) == [("旧账", True), ("盗笔记", False)]
    [only] = lines.read_line(svc.root, nid, b["id"])["records"]
    assert only["id"] == first["id"] and only["closes_line"] is True and only["state"] == "pending"


# ---- 写完后更新失败：记在章上、章页可重试 ----

BAD = _reply(线记录=[{"线": "盗笔记", "原文": "凭空编的"}])  # 原文不在正文里：格式错，重问用尽后失败


def _failed_chapter(tmp_path):
    """写完一章、写完后更新失败（模型连着给了三次坏回复）。"""
    svc, model, nid, chapter, line = _writer(tmp_path, CHAPTER, BAD, BAD, BAD)
    events = _events(svc, nid)
    return svc, model, nid, chapter, line, events


def _error_of(svc, nid, chapter) -> str:
    return chapterstore.read_chapter(svc.root, nid, chapter)["update_error"]


def _retry(svc, nid, chapter):
    from fastapi.testclient import TestClient

    from novel_platform.app import create_app

    url = f"/api/novels/{nid}/cards/{CA}/chapters/{chapter}/update/retry"
    return TestClient(create_app(svc)).post(url)


def test_a_failed_update_is_stored_on_the_chapter_while_the_chapter_itself_is_written(tmp_path):
    svc, _, nid, chapter, _, events = _failed_chapter(tmp_path)
    assert events.state == "done" and chapterstore.read_chapter(svc.root, nid, chapter)["status"] == chapterstore.DONE
    assert _error_of(svc, nid, chapter) != ""


def test_a_success_leaves_no_error(tmp_path):
    svc, _, nid, chapter, _ = _writer(tmp_path, CHAPTER, UPDATE)
    _events(svc, nid)
    assert _error_of(svc, nid, chapter) == ""


@pytest.mark.parametrize(
    "exc, expected",
    [
        (LLMError("模型没有回应，请检查网络"), "模型没有回应，请检查网络"),
        (KeyError("secret_field"), "更新失败，请稍后重试"),
    ],
)
def test_the_error_text_is_the_platform_errors_own_words_and_anything_else_is_a_fixed_sentence(
    tmp_path, monkeypatch, exc, expected
):
    svc, _, nid, chapter, _ = _writer(tmp_path, CHAPTER)

    def boom(*args, **kwargs):
        raise exc

    monkeypatch.setattr(write_chapter, "update_chapter", boom)
    events = _events(svc, nid)
    assert events.state == "done" and events.done["proposed"] == {"records": 0, "settings": 0, "lines": 0}
    assert events.done["error"] == expected == _error_of(svc, nid, chapter)


def test_retrying_success_clears_the_error_and_creates_the_pending_items(tmp_path):
    svc, model, nid, chapter, line, _ = _failed_chapter(tmp_path)
    model.refill(PROPOSAL)
    got = _retry(svc, nid, chapter)
    assert got.status_code == 200 and got.json() == {
        "proposed": {"records": 2, "settings": 1, "lines": 1},
        "error": "",
    }
    assert _error_of(svc, nid, chapter) == ""
    assert len(lines.read_line(svc.root, nid, line["id"])["records"]) == 1


def test_retrying_that_fails_again_keeps_the_error_and_is_not_an_http_error(tmp_path):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    model.refill(BAD, BAD, BAD)
    got = _retry(svc, nid, chapter)
    assert got.status_code == 200 and got.json()["error"] != "" and _error_of(svc, nid, chapter) == got.json()["error"]


def test_retry_is_refused_for_unfinished_chapters_chapters_without_an_error_and_a_card_that_is_writing(tmp_path):
    svc, _model, nid, chapter, _ = _writer(tmp_path, CHAPTER, UPDATE)
    assert _retry(svc, nid, chapter).status_code == 400  # 待写章
    _events(svc, nid)
    assert _retry(svc, nid, chapter).status_code == 400  # 写完了但没有失败的更新
    with db.session(svc.root, nid) as s:
        from novel_platform.storage.models import Chapter

        s.get(Chapter, chapter).update_error = "更新失败，请稍后重试"
    with builders.busy_card(svc, nid, CA):  # 这张卡正在写章
        assert _retry(svc, nid, chapter).status_code == 400


def test_a_second_click_while_the_update_is_running_proposes_only_once(tmp_path):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    calls_before = len(model.calls)
    with builders.busy_card(svc, nid, CA, "更新第 1 章的记录"):  # 第一次点击还在跑
        got = _retry(svc, nid, chapter)
        assert got.status_code == 400 and "正在更新第 1 章的记录" in got.json()["detail"]
        with pytest.raises(InvalidInput):  # 重试期间点重写也挡住
            builders.start_write(svc, nid, CA, mode="rewrite", chapter_id=chapter)
    assert len(model.calls) == calls_before


def test_the_error_is_cleared_when_the_chapter_is_rewritten_and_not_writable_through_the_outline_api(tmp_path):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    assert _error_of(svc, nid, chapter) != ""
    model.refill("# 新\n\n全新的正文。", UPDATE)
    _events(svc, nid, mode="rewrite", chapter_id=chapter)
    assert _error_of(svc, nid, chapter) == ""

    from fastapi.testclient import TestClient

    from novel_platform.app import create_app

    put = TestClient(create_app(svc)).put(
        f"/api/novels/{nid}/cards/{CA}/chapters/{chapter}/outline", json={"update_error": "伪造"}
    )
    assert put.status_code == 422 and _error_of(svc, nid, chapter) == ""


# ---- 打算写在这一章的事：伏笔 ----


def _written(*texts: str | None) -> list[dict]:
    """「打算对照」：按编号给原文，None 是没写出来。"""
    return [{"编号": n, "写出来了": x is not None, "原文": x or ""} for n, x in enumerate(texts, 1)]


@pytest.mark.parametrize(
    "said, message",
    [
        (_written("第二段正文。"), "把 1 到 2 每一条都写一次"),
        (_written("第二段正文。", None, None), "把 1 到 2 每一条都写一次"),
        (_written("正文里没有的话", None), "打算第 1 条的原文必须是正文里的原句"),
        (_written("", None), "打算第 1 条的原文必须是正文里的原句"),
    ],
)
def test_each_plan_is_answered_once_with_a_real_quote(said, message):
    with pytest.raises(AgentOutputError, match=message):
        parse_chapter_update(_reply(打算对照=said), BODY, {**NAMES, "打算": 2})


def _planted_seed(svc, nid, line, what="旧箱子"):
    """一笔早就埋下的伏笔（线上有一条已确认的记录埋下了它），返回 (伏笔, 所在章)。"""
    earlier = chapterstore.add_card_chapter(svc.root, nid, CA, "旧章", "旧章正文。")["id"]
    record = lines.add_record(svc.root, nid, line["id"], "旧章正文。", chapter_id=earlier)
    return seeds.add_seed(svc.root, nid, what, line_id=line["id"], record_id=record["id"]), earlier


def _seed_rows(svc, nid) -> dict[str, Seed]:
    with db.session(svc.root, nid) as s:
        rows = {x.what: x for x in s.scalars(select(Seed))}
        s.expunge_all()
        return rows


def test_seed_input_lists_this_chapters_planned_seeds_and_closes(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", plan_close="第三卷", chapter_id=chapter)
    old, _ = _planted_seed(svc, nid, line)
    seeds.edit_seed(svc.root, nid, old["id"], close_chapter_id=chapter)
    seeds.add_seed(svc.root, nid, "别的章的伏笔", chapter_id=world[CA][0])
    _, model = _propose(svc, nid, chapter, _reply(打算对照=_written(None, None)))
    user = model.calls[0][1]
    assert "1. 埋下伏笔：猎枪\n2. 收掉伏笔：旧箱子" in user
    assert "别的章的伏笔" not in user


def test_seed_check_marks_written_seeds_planted_and_points_at_the_candidate_fable_record(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    seeds.add_seed(svc.root, nid, "鱼竿", chapter_id=chapter)
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        打算对照=_written("第二段正文。", None),
    )
    _propose(svc, nid, chapter, reply)
    rows = _seed_rows(svc, nid)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert (rows["猎枪"].planted, rows["猎枪"].record_id, rows["猎枪"].chapter_id) == (True, record["id"], chapter)
    assert (rows["鱼竿"].planted, rows["鱼竿"].record_id) == (False, None)  # 没写出来的仍是计划


def test_rejecting_the_candidate_record_keeps_the_seed_planted_and_clears_its_record_id(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        打算对照=_written("第二段正文。"),
    )
    _propose(svc, nid, chapter, reply)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert _seed_rows(svc, nid)["猎枪"].record_id == record["id"]
    lines.reject(svc.root, nid, record["id"])
    row = _seed_rows(svc, nid)["猎枪"]
    assert (
        row.planted is True and row.record_id is None and row.chapter_id == chapter
    )  # 拒绝的是那条记录，不是"这一章没埋"


def _accepted_record_with_a_written_plan_seed(svc, nid):
    """计划伏笔「猎枪」经写完后更新指向一条候选记录，作者采纳了它。返回 (线, 记录, 章)。"""
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter, plan_close="第三卷")
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": "第二段正文。", "说明": "墙上的猎枪"}],
        打算对照=_written("第二段正文。"),
    )
    _propose(svc, nid, chapter, reply)
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    pending.accept(svc.root, nid, record["id"])
    return line, record, chapter


def test_deleting_a_record_keeps_the_plan_seed_it_pointed_at_and_takes_its_own_plants(svc, nid, world):
    line, record, chapter = _accepted_record_with_a_written_plan_seed(svc, nid)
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


def test_deleting_a_line_keeps_plan_seeds_too(svc, nid, world):
    line, record, _ = _accepted_record_with_a_written_plan_seed(svc, nid)
    lines.set_marks(svc.root, nid, record["id"], line["id"], plants=[{"what": "自己埋的"}], closes=None)
    lines.delete_line(svc.root, nid, line["id"])
    rows = _seed_rows(svc, nid)
    assert "自己埋的" not in rows and rows["猎枪"].planted is True and rows["猎枪"].record_id is None


def test_taking_a_plan_seed_off_a_node_only_unlinks_it(svc, nid, world):
    line, record, _ = _accepted_record_with_a_written_plan_seed(svc, nid)
    lines.set_marks(svc.root, nid, record["id"], line["id"], plants=[], closes=None)
    row = _seed_rows(svc, nid)["猎枪"]
    assert row.planted is True and row.record_id is None


def test_a_written_seed_without_a_matching_fable_record_stays_unlinked(svc, nid, world):
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)
    reply = _reply(打算对照=_written("第二段正文。"))
    _propose(svc, nid, chapter, reply)
    row = _seed_rows(svc, nid)["猎枪"]
    assert row.planted is True and row.record_id is None


def test_a_seed_is_not_marked_when_a_later_record_fails_to_store(svc, nid, world, monkeypatch):
    chapter = _chapter(svc, nid)
    seeds.add_seed(svc.root, nid, "猎枪", chapter_id=chapter)

    def boom(*args, **kwargs):
        raise RuntimeError("落库中途出错")

    monkeypatch.setattr(characters, "record", boom)
    reply = _reply(
        变化=[_change(名称="怀表", 变成="停在七点")],
        打算对照=_written("第二段正文。"),
    )
    with pytest.raises(RuntimeError):
        _propose(svc, nid, chapter, reply)
    assert _seed_rows(svc, nid)["猎枪"].planted is False  # 要么全落库，要么一条都不留


def test_a_planned_closure_counts_once_the_text_has_it_and_goes_back_when_a_rewrite_drops_it(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    old, _ = _planted_seed(svc, nid, line)
    seeds.edit_seed(svc.root, nid, old["id"], close_chapter_id=chapter)

    def status():
        return next(x for x in seeds.list_seeds(svc.root, nid) if x["id"] == old["id"])["status"]

    _propose(svc, nid, chapter, _reply(打算对照=_written(None)))
    assert status() == "planted"
    _propose(svc, nid, chapter, _reply(打算对照=_written("第二段正文。")))
    assert status() == "closed"
    _propose(svc, nid, chapter, _reply(打算对照=_written(None)))  # 重写以后又没写到
    assert status() == "planted"


def test_seeds_registered_on_the_steps_are_checked_against_the_chapter(svc, nid, world):
    chapter, later = _done(svc, nid, BODY, "丙")
    steps = builders.steps(svc.root, nid, CA, "开场")
    with novels.session(svc.root, nid) as s:
        seeds.set_on_step(s, steps[0], ["墙上的猎枪"], [])
        route.set_chapters(s, CA, {chapter: steps, later: steps})  # 一步跨两章
    _, model = _propose(svc, nid, chapter, _reply(打算对照=_written("第二段正文。")))
    assert "埋下伏笔：墙上的猎枪" in model.calls[0][1]
    row = _seed_rows(svc, nid)["墙上的猎枪"]
    assert (row.planted, row.chapter_id) == (True, chapter)
    _, model = _propose(svc, nid, later, UPDATE)  # 前一章已经埋下，后一章不再问
    assert "猎枪" not in model.calls[0][1]


# ---- 打算写在这一章的事：步上登记的变化 ----


def _sell(svc, nid, *chapters, delta=-1):
    """一步「卖掉股份」，写在这几章里；手上原来有 3 份。"""
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3, unit="份")
    sells = {"who": f"person:{PER}", "column": "资源", "name": "股份", "delta": delta}
    steps = builders.steps(svc.root, nid, CA, {"event": "还债", "changes": [sells]})
    with novels.session(svc.root, nid) as s:
        route.set_chapters(s, CA, {c: steps for c in chapters})


def _shares(svc, nid) -> tuple[int, list[str]]:
    """(点过头的算下来还有几份, 待确认的各写成什么)。"""
    with novels.session(svc.root, nid) as s:
        [roland] = [p for p in setting_view.read(s, setting_view.AUTHOR, timeline.LATEST).people if p["name"] == "罗兰"]
    [item] = [i for i in roland["items"] if i["name"] == "股份"]
    return item["amount"], [x["text"] for x in item["proposals"]]


def _again(svc, nid, chapter, reply):
    """重写以后的更新：上一稿自动记下的先清掉。"""
    with novels.session(svc.root, nid) as s:
        proposals.drop_proposals(s, [chapter], clear_positions=True)
    return _propose(svc, nid, chapter, reply)


def test_a_planned_change_counts_when_written_and_is_not_proposed_again(svc, nid, world):
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter)
    said = _reply(打算对照=_written(SOLD), 变化=[_change(数量增减=-1, 为什么="又提了一遍")])
    counts, model = _propose(svc, nid, chapter, said)
    assert "1. 罗兰的资源「股份」少了 1" in model.calls[0][1]
    assert counts["settings"] == 0 and _shares(svc, nid) == (2, [])
    _again(svc, nid, chapter, said)  # 重写以后又写到：不算两遍
    assert _shares(svc, nid) == (2, [])


def test_a_planned_change_the_text_does_not_have_stays_a_plan(svc, nid, world):
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter)
    _propose(svc, nid, chapter, _reply(打算对照=_written(None)))
    assert _shares(svc, nid) == (3, [])
    _propose(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    _again(svc, nid, chapter, _reply(打算对照=_written(None)))  # 重写以后没有了，上一稿记下的跟着去掉
    assert _shares(svc, nid) == (3, [])
    with novels.session(svc.root, nid) as s:
        assert route.read(s, CA).steps[0]["changes"]  # 路线图上的打算还在


def test_a_change_of_a_step_told_over_two_chapters_counts_only_once(svc, nid, world):
    first, second = _done(svc, nid, BODY, BODY)
    _sell(svc, nid, first, second)
    _propose(svc, nid, first, _reply(打算对照=_written(SOLD)))
    _, model = _propose(svc, nid, second, UPDATE)
    assert "少了 1" not in model.calls[0][1] and _shares(svc, nid) == (2, [])


def test_a_planned_change_that_does_not_add_up_waits_for_the_author(svc, nid, world):
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter, delta=-2)
    with novels.session(svc.root, nid) as s:
        [had] = s.scalars(select(SettingChange).where(SettingChange.delta == 3))
        had.delta = 1  # 推演以后，作者把原来有的改少了
    _propose(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    assert _shares(svc, nid) == (1, ["少了 2 份"])


def test_a_planned_state_that_only_says_whether_it_is_good_survives_rewrites(svc, nid, world):
    """登记时只写了「什么」和「不利」：记得下来，不利不丢，重写几次都不坏、不重。"""
    chapter = _chapter(svc, nid)
    hurt = {"who": f"person:{PER}", "column": fields.STATE, "name": "被通缉", "good": False}
    steps = builders.steps(svc.root, nid, CA, {"event": "出城", "changes": [hurt]})
    with novels.session(svc.root, nid) as s:
        route.set_chapters(s, CA, {chapter: steps})

    def recorded():
        with novels.session(svc.root, nid) as s:
            return [(x.value, x.good, x.state) for x in s.scalars(select(SettingChange))]

    before = recorded()
    _propose(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    once = recorded()
    assert len(once) == len(before) + 1 and ("被通缉", False, "") in once
    _again(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    assert sorted(recorded(), key=str) == sorted(once, key=str)
    _again(svc, nid, chapter, _reply(打算对照=_written(None)))
    assert recorded() == before


def test_a_plan_that_came_out_differently_is_recorded_as_written_and_marked_on_its_step(svc, nid, world):
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter)
    spent = _change(数量增减=-3, 为什么="全卖了")
    _propose(svc, nid, chapter, _reply(打算对照=_written(None), 变化=[spent]))
    assert _shares(svc, nid) == (3, ["少了 3 份"])
    with novels.session(svc.root, nid) as s:
        [issue], [step] = issues.unsolved(s, CA), route.read(s, CA).steps
    assert issue["step_id"] == step["id"] and "少了 1" in issue["text"] and "全卖了" in issue["text"]
    _again(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    with novels.session(svc.root, nid) as s:
        assert issues.unsolved(s, CA) == []


# ---- 新出场的人和东西 ----

ARRIVED = [
    {"名字": "阿蛮", "是什么": "人物", "档位": "工具人", "一句话": "船家的孙女"},
    {"名字": "灰河渡", "是什么": "地点", "一句话": "两岸只有这一个渡口"},
    {"名字": "罗兰", "是什么": "人物", "档位": "主角", "一句话": "已经有的人"},
]


def test_new_people_and_things_wait_for_the_author_and_go_with_a_rewrite(svc, nid, world):
    chapter = _chapter(svc, nid)
    counts, _ = _propose(svc, nid, chapter, _reply(新出场=ARRIVED))
    assert counts["settings"] == 2
    items = card_proposals.chapter_pending_items(svc.root, nid, CA, chapter)
    assert [(x["name"], x["tag"], x["text"], x["note"]) for x in items] == [
        ("阿蛮", "新人物", "船家的孙女", "工具人"),
        ("灰河渡", "新设定", "两岸只有这一个渡口", ""),
    ]
    following = builders.planned_chapter(svc.root, nid, CA, story="接着走")
    assert "阿蛮" not in _material(svc, nid, following).text()  # 没点头的写章看不到
    pending.accept(svc.root, nid, items[0]["id"])
    assert "- 阿蛮（人物）：工具人。船家的孙女" in _material(svc, nid, following).text("roster")
    assert "阿蛮" not in _material(svc, nid, world[CA][0]).text()  # 他从那一章起才有
    chapterstore.finish_chapter(svc.root, nid, CA, chapter, "入席", "阿蛮撑着船。")
    assert "- 阿蛮（人物，上一章在场）：" in _material(svc, nid, following).text("roster")
    with db.session(svc.root, nid) as s:
        proposals.drop_proposals(s, [chapter], clear_positions=True)
    assert card_proposals.chapter_pending_items(svc.root, nid, CA, chapter) == []


def test_without_asking_everything_goes_straight_in(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    reply = _reply(
        线记录=[{"线": "盗笔记", "原文": SOLD}, {"线": "新线", "原文": "第二段正文。"}],
        变化=[_change(名称="怀表", 变成="停在七点")],
        新线候选=[{"名称": "新线", "作用": "到哪里"}],
        新出场=ARRIVED,
    )
    _update(svc, nid, chapter, FakeChat(responses=[reply]), auto=True)
    assert card_proposals.chapter_pending_items(svc.root, nid, CA, chapter) == []
    assert {x["name"]: x["state"] for x in lines.list_lines(svc.root, nid)} == {"盗笔记": "", "新线": ""}
    assert [r["state"] for r in lines.read_line(svc.root, nid, line["id"])["records"]] == [""]
    following = builders.planned_chapter(svc.root, nid, CA, story="罗兰看了一眼")
    assert "怀表：停在七点" in _material(svc, nid, following).text("settings")
    assert "阿蛮" in _material(svc, nid, following).text("roster")
    with novels.session(svc.root, nid) as s:  # AI 自己收下的，不能算作者动过
        assert [x.mine for x in s.scalars(select(Character).where(Character.name == "阿蛮"))] == [""]


# ---- 线上的记录 ----


def test_a_record_that_closes_the_line_is_stored_with_closes_line(svc, nid, world):
    line = lines.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    _propose(svc, nid, chapter, _reply(线记录=[{"线": "盗笔记", "收了这条线": True, "原文": "第二段正文。"}]))
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    pending.accept(svc.root, nid, record["id"])
    [record] = lines.read_line(svc.root, nid, line["id"])["records"]
    assert (record["closes_line"], record["closes_seed"]) == (True, None)
    assert next(x for x in lines.list_lines(svc.root, nid) if x["id"] == line["id"])["open"] is False


def test_reference_line_is_hidden_from_the_update_input_and_cannot_take_records(svc, nid, world):
    lines.create_line(svc.root, nid, "盗笔记", "作用")
    hidden = lines.create_line(svc.root, nid, "只给规划看的线", "参照作用", is_reference=True)
    chapter = _chapter(svc, nid)
    bad = _reply(线记录=[{"线": "只给规划看的线", "原文": "第二段正文。"}])
    good = _reply(线记录=[{"线": "盗笔记", "原文": "第二段正文。"}])
    model = FakeChat(responses=[bad, good])
    _update(svc, nid, chapter, model)
    assert "只给规划看的线" not in model.calls[0][1] and "参照作用" not in model.calls[0][1]
    assert "既不在线库里" in model.calls[1][1]  # 模型硬要记到参照线上，当格式错误重问
    assert lines.read_line(svc.root, nid, hidden["id"])["records"] == []


def test_the_candidate_line_keeps_its_marks_for_when_the_author_accepts_it(svc, nid, world):
    chapter = _chapter(svc, nid)
    reply = _reply(
        线记录=[{"线": "新线", "原文": "第二段正文。"}],
        新线候选=[{"名称": "新线", "作用": "到哪里", "是否长线": "是", "是否主线": "是", "怎么影响主线": "拖后腿"}],
    )
    _propose(svc, nid, chapter, reply)
    new = next(x for x in lines.list_lines(svc.root, nid) if x["name"] == "新线")
    assert (new["is_main"], new["is_long"], new["main_impact"], new["state"]) == (True, True, "拖后腿", "pending")


def test_chat_directory_marks_main_long_reference_and_absent_lines(svc, nid, world):
    main = lines.create_line(svc.root, nid, "主线甲", "作用", is_main=True, is_long=True)
    reference = lines.create_line(svc.root, nid, "参照乙", "作用", is_reference=True)
    gone = lines.create_line(svc.root, nid, "离场丙", "作用")
    chapters = [world[CA][0], *(_chapter(svc, nid) for _ in range(5))]
    _record(svc, nid, gone, chapters[0], "最后一次出现")
    for line in (main, reference):
        _record(svc, nid, line, chapters[0], "出现")
    directory = context.chat_directory([{**x, "ref": f"line:{x['id']}"} for x in lines.list_lines(svc.root, nid)], [])
    assert "；没完（主线）（长线）" in directory and "；没完（参照线）" in directory
    assert f"- 离场丙（line:{gone['id']}）：作用；没完；5 章没出现" in directory
    assert directory.count("没出现") == 1  # 长线、参照线不提醒
