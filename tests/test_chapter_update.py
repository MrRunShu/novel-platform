"""写章材料里的设定、写后更新的校验和落库、写章时的写后更新（重写、回到待写时的清理）、
聊天的线目录和设定目录、卡的想法。全部用假模型。"""

from typing import Any

import builders
import pytest
from conftest import UPDATE, FakeChat, chat_tools, fake_id, update_reply
from fake_models import FakeModels
from sqlalchemy import select

from novel_platform import inbox
from novel_platform.chat import page
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm import trace
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_chapter_update
from novel_platform.service import Service
from novel_platform.storage import (
    abilities,
    changes,
    chapterstore,
    characters,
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
    stage_end,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Character, Line, PersonItem, Seed, SettingChange
from novel_platform.writing import write_chapter
from novel_platform.writing.bundle import Material
from novel_platform.writing.chapter_update import clear_if_gone, update_chapter
from novel_platform.writing.desk import Desk
from novel_platform.writing.draft import UNFINISHED

CA, CB = fake_id("carda"), fake_id("cardb")
PER = fake_id("per")
CHAPTER = "# 入席\n\n第一段正文。罗兰卖掉了股份。\n\n第二段正文。"
BODY = "第一段正文。罗兰卖掉了股份。\n\n第二段正文。"


def _reply(**parts) -> str:
    return update_reply(**parts)


@pytest.fixture
def svc(tmp_path):
    return Service(tmp_path, FakeModels(lambda: FakeChat(responses=[])))


@pytest.fixture
def nid(svc):
    return builders.book(svc.root, "书")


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
    builders.endpoint(svc.root, nid, CA, "终点")
    return out


def _material(svc, nid, chapter, card=CA) -> Material:
    return Material(svc.root, nid, card, chapter)


def _sections(svc, nid, chapter, card=CA) -> dict[str, str]:
    return {s["key"]: s["text"] for s in _material(svc, nid, chapter, card).sections()}


# ---- 写章组件：设定只给这一章开始时的样子，看不到的一处都没有 ----


def _give(svc, nid, column, name, place, **more):
    return builders.change(svc.root, nid, PER, column, name, place, **more)


def _done(svc, nid, *texts):
    """卡 A 后面接几章写完的。"""
    return [builders.add_card_chapter(svc.root, nid, CA, "章", x)["id"] for x in texts]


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
    _give(svc, nid, fields.ABILITY, "序列", after, value="序列 6", pending=True)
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
    "旧线": {"盗笔记", "收了的线"},
    "步": {1: "", 2: "盗笔记", 3: "别的线"},
    "打算": 0,
}
SOLD = "罗兰卖掉了股份。"
BAD = _reply(线=[{"第几步": 99, "线": "盗笔记"}])  # 没有这一步：格式错，重问用尽后失败


def _change(**more) -> dict:
    return {"谁": "罗兰", "栏": "资源", "什么": "股份", "原文": SOLD, **more}


def _parse(**parts):
    return parse_chapter_update(_reply(**parts), BODY, NAMES)


def test_valid_update_parses_into_names_and_empty_is_fine():
    ok = _parse(
        线=[{"第几步": 2, "线": "盗笔记", "有了结果": True}, {"第几步": 1, "线": "新线"}],
        变化=[_change(增减=-2, 为什么="托人卖")],
        新开的线=[{"名称": "新线", "作用": "到哪里"}],
    )
    assert ok["on_lines"] == [
        {"number": 2, "line": "盗笔记", "ended": True},
        {"number": 1, "line": "新线", "ended": False},
    ]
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
    assert ok["new_lines"] == [{"name": "新线", "role": "到哪里"}]
    assert _parse() == {
        "summary": "概述",
        "planned": [],
        "changes": [],
        "arrived": [],
        "on_lines": [],
        "new_lines": [],
        "asides": [],
        "planted": [],
        "closed": [],
        "wants": [],
        "scenes": [],
    }


@pytest.mark.parametrize(
    "parts, message",
    [
        ({"线": [{"第几步": 9, "线": "盗笔记"}]}, "没有第 9 步"),
        ({"线": [{"第几步": 1, "线": "盗笔记", "有了结果": "是"}]}, "有了结果"),
        ({"线": [{"第几步": 1, "线": "不认识的线"}]}, "没有「不认识的线」这条故事线"),
        ({"线": [{"第几步": 3, "线": "盗笔记"}]}, "第 3 步已经归「别的线」了"),
        ({"新开的线": [{"名称": "收了的线", "作用": "x"}]}, "已经在故事线里了"),
        ({"新开的线": [{"名称": "新线", "作用": ""}]}, "作用"),
        ({"新开的线": [{"名称": "新线", "作用": "到哪里"}]}, "哪一步是它的"),
        ({"变化": [_change(谁="路人", 增减=-1)]}, "不在名单里"),
        ({"变化": [_change(栏="钱包", 变成="空")]}, "栏"),
        ({"变化": [_change(增减=-1, 原文="正文里没有的话")]}, "正文里找不到"),
        ({"变化": [_change()]}, "要写明是哪一样、变成了什么"),
        ({"变化": [_change(什么="不存在的东西", 增减=-1)]}, "他原来没有这一样"),
        ({"变化": [_change(什么="不存在的东西", 没了=True)]}, "他原来没有这一样"),
        ({"变化": [_change(栏="能力", 什么="序列", 增减=1)]}, "只有资源能写"),
        ({"变化": [_change(栏="关系", 什么="", 对谁="罗兰", 变成="自恋")]}, "另一个人的名字"),
        ({"变化": [_change(栏="归属", 什么="", 变成="灰河镇")]}, "没有叫「灰河镇」的势力"),
        ({"变化": [_change(栏="介绍", 什么="", 变成="烧光了")]}, "「罗兰」不在名单里"),
        ({"变化": [_change(栏="立场", 什么="", 没了=True)]}, "只写「变成」"),
    ],
)
def test_each_invalid_update_is_refused(parts, message):
    with pytest.raises(AgentOutputError, match=message):
        _parse(**parts)


def test_every_column_can_change():
    ok = _parse(
        变化=[
            _change(栏="能力", 什么="序列", 变成="序列 8"),
            _change(栏="状态", 什么="左臂断了", 有利=False),
            _change(什么="怀表", 变成="停在七点"),
            _change(栏="关系", 什么="", 对谁="小满", 变成="欠他一条命"),
            _change(栏="身份和经历", 什么="", 变成="破产的商人"),
            _change(栏="归属", 什么="", 变成="商会"),
            _change(谁="灰河镇", 栏="介绍", 什么="", 变成="烧光了"),
        ],
    )
    assert len(ok["changes"]) == 7


# ---- 落库全是待确认、位置对 ----


def _chapter(svc, nid, body=BODY):
    return builders.add_card_chapter(svc.root, nid, CA, "入席", body)["id"]


def _steps_in(svc, nid, chapter, *events):
    """这一章写的几步。"""
    ids = builders.steps(svc.root, nid, CA, *events)
    builders.do(svc.root, nid, route.set_chapters, CA, {chapter: ids})
    return ids


def _line_of(svc, nid, step_id):
    with novels.session(svc.root, nid) as s:
        return route.read(s, CA).step(step_id)["line_id"]


def _line(svc, nid, name) -> dict:
    return next(x for x in lines.list_lines(svc.root, nid) if x["name"] == name)


def _update(svc, nid, chapter, model, *, auto=False) -> dict:
    svc.models = FakeModels(lambda: model)
    with svc.jobs.hold(nid, CA, "update", "更新") as job:
        return update_chapter(Desk(job, svc, CA, trace.Job("更新"), auto), chapter)


def _propose(svc, nid, chapter, reply):
    model = FakeChat(responses=[reply])
    return _update(svc, nid, chapter, model), model


def test_everything_is_stored_pending_with_positions_that_slice_the_body(svc, nid, world):
    line = builders.create_line(svc.root, nid, "盗笔记", "作用")
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3)
    town = builders.entry(svc.root, nid, kinds.PLACE, "灰河镇", intro="安静的小镇")
    builders.character(svc.root, nid, "小满")
    chapter = _chapter(svc, nid)
    sold, second = _steps_in(svc, nid, chapter, "卖股份", "新线开头")
    reply = _reply(
        线=[{"第几步": 1, "线": "盗笔记"}, {"第几步": 2, "线": "新线"}],
        变化=[
            _change(增减=-2, 为什么="还债"),
            _change(什么="怀表", 变成="停在七点"),
            _change(栏="关系", 什么="", 对谁="小满", 变成="欠他一条命"),
            _change(谁="灰河镇", 栏="介绍", 什么="", 变成="烧光了", 原文="第二段正文。"),
        ],
        新开的线=[{"名称": "新线", "作用": "到哪里"}],
    )
    counts, model = _propose(svc, nid, chapter, reply)
    assert counts == {"settings": 4, "lines": 1}
    asked = model.calls[0][1]
    assert "罗兰卖掉了股份。" in asked and "- 盗笔记：作用" in asked  # 输入里有正文和没完的线
    assert "第 1 步（还没归哪条线）" in asked
    assert "股份：3" in asked and "一个做买卖的商人。" in asked  # 正文提到的人给全文
    assert "## 其他名字\n灰河镇、小满\n" in asked  # 没提到的只给名字

    new = _line(svc, nid, "新线")
    assert (new["state"], new["role"]) == ("pending", "到哪里")  # 归步直接生效，新开的线等作者点头
    assert (_line_of(svc, nid, sold), _line_of(svc, nid, second)) == (line["id"], new["id"])

    with novels.session(svc.root, nid) as s:
        rows = s.scalars(select(SettingChange).where(SettingChange.state == "pending")).all()
        assert [(BODY[c.start : c.end], c.chapter_id) for c in rows] == [(SOLD, chapter)] * 3 + [
            ("第二段正文。", chapter)
        ]
        view = setting_view.read(s, setting_view.PLAN, timeline.after_chapter(chapter))
        [roland] = [p for p in view.people if p["name"] == "罗兰"]
        assert next(i for i in roland["items"] if i["name"] == "股份")["amount"] == 3  # 待确认的不算进现在的样子
        assert view.full([town])[0]["intro"] == "安静的小镇"


def test_an_ability_change_is_seen_by_the_next_chapter_until_he_refuses_it(svc, nid, world):
    """B24：写后更新提一条能力变化，不等作者点头，下一章就接着写；更早的章还是原来的；他不要，就退回去。"""
    _give(svc, nid, fields.ABILITY, "序列", setting_changes.OPENING, value="序列 9")
    chapter = _chapter(svc, nid)
    following = builders.planned_chapter(svc.root, nid, CA, story="罗兰接着往前走")
    chapterstore.edit_outline(svc.root, nid, CA, world[CA][0], story="罗兰上路")
    _propose(svc, nid, chapter, _reply(变化=[_change(栏="能力", 什么="序列", 变成="序列 8", 为什么="喝了魔药")]))
    [item] = builders.waiting_in(svc.root, nid, chapter)
    assert item == {
        "id": item["id"],
        "kind": "setting",
        "name": "罗兰 · 序列",
        "tag": "能力",
        "text": "序列 8",
        "note": "喝了魔药",
    }
    assert "序列：序列 8" in _sections(svc, nid, following)["settings"]
    assert "序列：序列 9" in _sections(svc, nid, world[CA][0])["settings"]
    pending.reject(svc.root, nid, item["id"])
    assert "序列：序列 9" in _sections(svc, nid, following)["settings"]
    assert builders.waiting_in(svc.root, nid, chapter) == []


def _stage_of_three(svc, nid) -> list[str]:
    """一个阶段三步，一步一章，都还没写。"""
    chapters = [builders.planned_chapter(svc.root, nid, CA, story="罗兰往前走") for _ in range(3)]
    steps = builders.steps(svc.root, nid, CA, "遇袭", "装死", "反杀")
    with novels.session(svc.root, nid) as s:
        route.set_chapters(s, CA, {c: [step] for c, step in zip(chapters, steps)})
    return chapters


def _write(svc, nid, chapter, *changes) -> None:
    chapterstore._put_chapter(svc.root, nid, CA, chapter, "一章", BODY, chapterstore.DONE, "ai")
    _propose(svc, nid, chapter, _reply(变化=list(changes)))


def _asked(svc, nid) -> list[dict]:
    return [x for x in inbox.listing(svc, nid) if x["id"].startswith("pending:")]


def test_he_is_asked_once_when_the_stage_ends_and_not_about_what_went_back(svc, nid, world):
    """胳膊断了又长回来，阶段末等于没变：不问。中间几章照样知道它断着。"""
    first, second, third = _stage_of_three(svc, nid)
    _write(svc, nid, first, _change(栏="状态", 什么="左臂", 变成="断了", 有利=False), _change(什么="油", 增减=5))
    assert _asked(svc, nid) == []
    assert "左臂：断了" in _sections(svc, nid, second)["settings"]
    _write(svc, nid, second, _change(什么="油", 增减=-2))
    assert _asked(svc, nid) == []
    with novels.session(svc.root, nid) as s:
        s.get(Chapter, third).ends_stage = True
        stage_end.end_with(s, third)
    _write(svc, nid, third, _change(栏="状态", 什么="左臂", 变成="长回来了", 没了=True))
    [item] = _asked(svc, nid)
    [oil] = [x for g in item["groups"] for x in g["items"]]
    assert oil["name"] == "罗兰 · 油" and " → " in oil["text"] and oil["text"].count("第 ") == 2
    with novels.session(svc.root, nid) as s:
        arm = s.scalars(select(SettingChange).join(PersonItem, PersonItem.id == SettingChange.item_id))
        assert [x.auto for x in arm if s.get(PersonItem, x.item_id).name == "左臂"] == [True, True]
    said = []
    svc.chat.tell = lambda novel_id, event, data: said.append((event, data))
    inbox.act(svc, nid, item["id"], inbox.Reply("no"))
    assert _asked(svc, nid) == []
    [report] = [data for event, data in said if event == "report"]
    assert [x["link"] for x in report["sections"][0]["rows"]] == [f"read:{c}" for c in (first, second, third)]


def test_something_gained_can_be_used_up_later_in_the_same_reply(svc, nid, world):
    chapter = _chapter(svc, nid)
    counts, _ = _propose(svc, nid, chapter, _reply(变化=[_change(什么="油", 增减=5), _change(什么="油", 增减=-2)]))
    assert counts["settings"] == 2
    gone = [_change(什么="油", 增减=5), _change(什么="油", 没了=True), _change(什么="油", 增减=-2)]
    with pytest.raises(AgentOutputError, match="他原来没有这一样"):
        _parse(变化=gone)


def test_rewriting_a_chapter_does_not_count_an_accepted_change_twice(svc, nid, world):
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3)
    chapter = _chapter(svc, nid)
    again = _reply(变化=[_change(增减=-1), _change(增减=-1)])  # 一模一样的也只算一次
    assert _propose(svc, nid, chapter, again)[0]["settings"] == 1
    [item] = builders.waiting_in(svc.root, nid, chapter)
    pending.accept(svc.root, nid, item["id"])
    with db.session(svc.root, nid) as s:
        assert s.scalar(select(SettingChange.start).where(SettingChange.id == item["id"])) is not None
        proposals.drop_proposals(s, [chapter], clear_positions=True)  # 重写：点过头的留着，旧正文里的位置不算了
        assert s.scalar(select(SettingChange.start).where(SettingChange.id == item["id"])) is None
    assert _propose(svc, nid, chapter, again)[0]["settings"] == 0
    _propose(svc, nid, chapter, _reply(变化=[_change(增减=-2, 为什么="还债")]))
    [item] = builders.waiting_in(svc.root, nid, chapter)
    assert item["note"] == "还债；这一章已经记过：少了 1"


def test_namesakes_are_told_apart_and_the_input_says_how_to_call_them(svc, nid, world):
    second = builders.character(svc.root, nid, "罗兰", identity="第二个")[7:]
    chapter = _chapter(svc, nid)
    reply = _reply(变化=[_change(谁="罗兰（人物2）", 栏="状态", 什么="中毒", 变成="中毒")])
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
    _propose(svc, nid, chapter, _reply(变化=[_change(栏="能力", 什么="途径等级", 变成="序列 8")]))
    with novels.session(svc.root, nid) as s:
        [change] = s.scalars(select(SettingChange).where(SettingChange.state == "pending"))
        assert change.power == [saved["id"], path["id"], eight]


def test_an_unusable_reply_is_asked_three_times_and_stores_nothing(svc, nid, world):
    builders.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    model = FakeChat(responses=[BAD, BAD, BAD])
    with pytest.raises(AgentOutputError):
        _update(svc, nid, chapter, model)
    assert len(model.calls) == 3
    assert chapterstore.read_chapter(svc.root, nid, chapter)["summary"] == ""


def test_a_store_failure_leaves_no_half_proposal(svc, nid, world, monkeypatch):
    chapter = _chapter(svc, nid)

    def boom(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(lines, "new_line", boom)
    _steps_in(svc, nid, chapter, "一")
    reply = _reply(
        线=[{"第几步": 1, "线": "新线"}],
        变化=[_change(什么="怀表", 变成="停在七点")],
        新开的线=[{"名称": "新线", "作用": "到哪里"}],
    )
    with pytest.raises(InvalidInput):
        _propose(svc, nid, chapter, reply)
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(Line)).all() == []
        assert s.scalars(select(PersonItem)).all() == [] and s.scalars(select(SettingChange)).all() == []


def test_steps_go_on_their_lines_and_a_line_ends_where_the_text_ends_it(svc, nid, world):
    old, done = (builders.create_line(svc.root, nid, x, "作用")["id"] for x in ("盗笔记", "收了的线"))
    waiting = builders.create_line(svc.root, nid, "红祭司", "查清仪式", state=lines.PENDING)["id"]
    builders.create_line(svc.root, nid, "以后再说", "x", state=lines.CANDIDATE)
    chapter = _chapter(svc, nid)
    a, b, c, d = _steps_in(svc, nid, chapter, "一", "二", "三", "四")
    builders.do(svc.root, nid, route.assign_line, [a], old)
    builders.do(svc.root, nid, route.assign_line, [c], done)
    builders.do(svc.root, nid, lines.end, done, c)
    builders.do(svc.root, nid, route.assign_line, [d], old)
    builders.do(svc.root, nid, route.assign_line, [d], None)  # 作者说过不归哪条线
    told = [
        {"第几步": 1, "线": "盗笔记", "有了结果": True},
        {"第几步": 2, "线": "红祭司"},
        {"第几步": 4, "线": "红祭司"},
    ]
    counts, model = _propose(svc, nid, chapter, _reply(线=told))
    asked = model.calls[0][1]
    assert "第 1 步（归「盗笔记」）" in asked and "- 红祭司：查清仪式" in asked
    assert (
        "第 3 步" not in asked and "收了的线" not in asked and "- 以后再说（候选，还没开始写）：x" in asked
    )  # 完结了的不用看
    assert counts == {"settings": 0, "lines": 0}
    assert [_line_of(svc, nid, x) for x in (a, b, c, d)] == [old, waiting, done, None]
    assert _line(svc, nid, "盗笔记")["end_step_id"] == a
    pending.reject(svc.root, nid, waiting)
    assert _line_of(svc, nid, b) is None


# ---- 写章里的"写完后更新" ----


def _writer(tmp_path, *responses):
    model = FakeChat(responses=list(responses))
    svc = Service(tmp_path, FakeModels(lambda: model))
    nid = builders.book(svc.root, "书")
    with db.session(tmp_path, nid) as s:
        s.add(Character(id=PER, name="罗兰"))
    shelf.add_card(tmp_path, nid, CA, "# 卡\n\n正文")
    chapter_id = builders.planned_chapter(tmp_path, nid, CA, story="功能", end_state="章末")
    steps = builders.steps(tmp_path, nid, CA, "卖股份", "出门")
    builders.do(tmp_path, nid, route.set_chapters, CA, {chapter_id: steps})
    line = builders.create_line(tmp_path, nid, "盗笔记", "作用")
    return svc, model, nid, chapter_id, line


def _events(svc, nid, **kw):
    """写一章并等它结束，见 builders.Written。"""
    return builders.write(svc, nid, CA, **kw)


PROPOSAL = _reply(
    线=[{"第几步": 1, "线": "盗笔记"}, {"第几步": 2, "线": "新线"}],
    变化=[_change(什么="怀表", 变成="停在七点")],
    新开的线=[{"名称": "新线", "作用": "到哪里"}],
)


def test_writing_proposes_after_the_chapter_is_saved_and_tells_the_chat_the_counts(tmp_path):
    svc, _, nid, chapter, line = _writer(tmp_path, CHAPTER, PROPOSAL)
    events = _events(svc, nid)
    assert events.state == "done" and "updating" in events.steps
    # 那一句话由前端按数生成，这里只带条数
    assert events.done["proposed"] == {"settings": 1, "lines": 1}
    assert chapterstore.read_chapter(svc.root, nid, chapter)["status"] == chapterstore.DONE
    assert len(lines.read_line(svc.root, nid, line["id"])["steps"]) == 1


def test_nothing_proposed_gives_zero_counts_in_done(tmp_path):
    svc, _, nid, _, _ = _writer(tmp_path, CHAPTER, UPDATE)
    events = _events(svc, nid)
    assert events.done["proposed"] == {"settings": 0, "lines": 0}


def test_a_failing_update_never_blocks_the_chapter(tmp_path, caplog):
    svc, _, nid, chapter, line = _writer(tmp_path, CHAPTER, BAD)
    events = _events(svc, nid)
    assert events.state == "done" and events.done["proposed"] == {
        "settings": 0,
        "lines": 0,
    }
    assert chapterstore.read_chapter(svc.root, nid, chapter)["status"] == chapterstore.DONE
    assert "写完后的检查或更新失败" in caplog.text
    assert lines.read_line(svc.root, nid, line["id"])["steps"] == []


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
    assert lines.read_line(svc.root, nid, line["id"])["steps"] == []  # 更新的结果回来得晚，没人收
    record = changes.read_changes(svc.root, nid)[0]  # 最新一条是写章
    assert record["change_id"] == events.detail["change_id"]
    got = builders.retry_update(svc, nid, CA, chapter)  # 补做：查过了，只做写后更新
    assert got == {"proposed": {"settings": 1, "lines": 1}, "error": ""}
    assert _error_of(svc, nid, chapter) == "" and len(model.calls) == 3
    assert svc.undo_change(nid, record["change_id"])["done"]  # 撤掉写章，补做时提的也一起撤
    assert lines.read_line(svc.root, nid, line["id"])["steps"] == []


def test_undoing_a_written_chapter_clears_its_proposals(tmp_path):
    svc, _, nid, _, line = _writer(tmp_path, CHAPTER, PROPOSAL)
    _events(svc, nid)
    assert lines.read_line(svc.root, nid, line["id"])["steps"]
    changes.undo(svc.root, nid, changes.read_changes(svc.root, nid)[0]["change_id"])  # 撤销写章
    assert lines.read_line(svc.root, nid, line["id"])["steps"] == []
    assert [x["name"] for x in lines.list_lines(svc.root, nid)] == ["盗笔记"]
    with db.session(svc.root, nid) as s:
        assert s.scalars(select(SettingChange)).all() == []


# ---- 聊天：目录和工具 ----


def test_chat_directory_lists_confirmed_lines_and_settings(svc, nid, world):
    open_line = builders.create_line(svc.root, nid, "没完的线", "要到哪里")
    done_line = builders.create_line(svc.root, nid, "收了的线", "了结作用")
    [step] = builders.steps(svc.root, nid, CA, "收了")
    builders.do(svc.root, nid, route.assign_line, [step], done_line["id"])
    builders.do(svc.root, nid, lines.end, done_line["id"], step)
    builders.create_line(svc.root, nid, "候选线", "待批准", state=lines.PENDING)
    prompt = "\n".join(page.material(svc, nid, page.Page(page.LINES), []).values())
    assert f"- 没完的线（line:{open_line['id']}）：要到哪里；没完" in prompt
    assert "收了的线" in prompt and "了结作用；已收" in prompt
    assert f"- 罗兰（person:{PER}，人物）：一个做买卖的商人。" in prompt
    assert "候选线" not in prompt


def test_read_content_gives_a_line_with_its_steps(svc, nid, world):
    line = builders.create_line(svc.root, nid, "盗笔记", "拿到晋升信息")
    [step] = builders.steps(svc.root, nid, CA, "他偷到了笔记")
    builders.do(svc.root, nid, route.assign_line, [step], line["id"])
    read = chat_tools(svc, nid)["read_content"]
    out = read.invoke({"ref": f"line:{line['id']}"})
    assert "拿到晋升信息" in out and "他偷到了笔记" in out
    candidate = builders.create_line(svc.root, nid, "候选", "x", state=lines.PENDING)
    assert read.invoke({"ref": f"line:{candidate['id']}"}).startswith("失败，库里什么都没改：读不了")


# ---- 第二刀审阅后的修正 ----


def test_deleting_a_chapter_clears_only_its_own_pending_items(svc, nid, world):
    c1, c2, _ = world[CA]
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
        waiting = s.scalars(select(SettingChange).where(SettingChange.state == "pending")).all()
        assert {c.chapter_id for c in waiting} == {c1, None}
        names = {x.name for x in s.scalars(select(PersonItem))}
        assert names == {"股份", "别处提的"}  # 本章提出的新的一样没了；别处的不碰


# ---- 写完后更新失败：记在章上、章页可重试 ----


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
    assert events.state == "done" and events.done["proposed"] == {"settings": 0, "lines": 0}
    assert events.done["error"] == expected == _error_of(svc, nid, chapter)


def test_retrying_success_clears_the_error_and_creates_the_pending_items(tmp_path):
    svc, model, nid, chapter, line, _ = _failed_chapter(tmp_path)
    model.refill(PROPOSAL)
    assert builders.retry_update(svc, nid, CA, chapter) == {
        "proposed": {"settings": 1, "lines": 1},
        "error": "",
    }
    assert _error_of(svc, nid, chapter) == ""
    assert len(lines.read_line(svc.root, nid, line["id"])["steps"]) == 1


def test_retrying_that_fails_again_keeps_the_error_and_is_not_an_http_error(tmp_path):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    model.refill(BAD, BAD, BAD)
    got = builders.retry_update(svc, nid, CA, chapter)
    assert got["error"] != "" and _error_of(svc, nid, chapter) == got["error"]


def test_retry_is_refused_for_unfinished_chapters_chapters_without_an_error_and_a_card_that_is_writing(tmp_path):
    svc, _model, nid, chapter, _ = _writer(tmp_path, CHAPTER, UPDATE)
    assert _retry(svc, nid, chapter).status_code == 400  # 待写章
    _events(svc, nid)
    assert _retry(svc, nid, chapter).status_code == 400  # 写完了但没有失败的更新
    with db.session(svc.root, nid) as s:
        from novel_platform.storage.models import Chapter

        s.get(Chapter, chapter).update_error = "更新失败，请稍后重试"
    with builders.busy_card(svc, nid, CA):  # 这张卡正在写章
        assert _retry(svc, nid, chapter).status_code == 409


def test_a_second_click_while_the_update_is_running_proposes_only_once(tmp_path):
    svc, model, nid, chapter, _, _ = _failed_chapter(tmp_path)
    calls_before = len(model.calls)
    with builders.busy_card(svc, nid, CA, "更新第 1 章的记录"):  # 第一次点击还在跑
        got = _retry(svc, nid, chapter)
        assert got.status_code == 409 and "正在更新第 1 章的记录" in got.json()["detail"]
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
    """一笔早就埋下的伏笔，返回 (伏笔, 所在章)。"""
    earlier = builders.add_card_chapter(svc.root, nid, CA, "旧章", "旧章正文。")["id"]
    return {"id": builders.do(svc.root, nid, seeds.add, what, earlier, line["id"])}, earlier


def _plan_seed(svc, nid, what, chapter_id):
    """打算埋在这一章的一笔。"""
    with novels.session(svc.root, nid) as s:
        seeds.new_seed(s, what).chapter_id = chapter_id


def _close_later(svc, nid, seed_id, chapter_id):
    with novels.session(svc.root, nid) as s:
        s.get(seeds.Seed, seed_id).close_chapter_id = chapter_id


def _seed_rows(svc, nid) -> dict[str, Seed]:
    with db.session(svc.root, nid) as s:
        rows = {x.what: x for x in s.scalars(select(Seed))}
        s.expunge_all()
        return rows


def test_seed_input_lists_this_chapters_planned_seeds_and_closes(svc, nid, world):
    line = builders.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    _plan_seed(svc, nid, "猎枪", chapter)
    old, _ = _planted_seed(svc, nid, line)
    _close_later(svc, nid, old["id"], chapter)
    _plan_seed(svc, nid, "别的章的伏笔", world[CA][0])
    _, model = _propose(svc, nid, chapter, _reply(打算对照=_written(None, None)))
    user = model.calls[0][1]
    assert "1. 埋下伏笔：猎枪\n2. 收掉伏笔：旧箱子" in user
    assert "别的章的伏笔" not in user


def test_seed_check_marks_only_the_written_seeds_planted(svc, nid, world):
    chapter = _chapter(svc, nid)
    _plan_seed(svc, nid, "猎枪", chapter)
    _plan_seed(svc, nid, "鱼竿", chapter)
    reply = _reply(打算对照=_written("第二段正文。", None))
    _propose(svc, nid, chapter, reply)
    rows = _seed_rows(svc, nid)
    assert (rows["猎枪"].planted, rows["猎枪"].chapter_id, rows["鱼竿"].planted) == (True, chapter, False)


def test_a_seed_is_not_marked_when_a_later_record_fails_to_store(svc, nid, world, monkeypatch):
    chapter = _chapter(svc, nid)
    _plan_seed(svc, nid, "猎枪", chapter)

    def boom(*args, **kwargs):
        raise RuntimeError("落库中途出错")

    monkeypatch.setattr(characters, "record", boom)
    reply = _reply(
        变化=[_change(什么="怀表", 变成="停在七点")],
        打算对照=_written("第二段正文。"),
    )
    with pytest.raises(RuntimeError):
        _propose(svc, nid, chapter, reply)
    assert _seed_rows(svc, nid)["猎枪"].planted is False  # 要么全落库，要么一条都不留


def test_a_planned_closure_counts_once_the_text_has_it_and_goes_back_when_a_rewrite_drops_it(svc, nid, world):
    line = builders.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    old, _ = _planted_seed(svc, nid, line)
    _close_later(svc, nid, old["id"], chapter)

    def closed_in():
        return _seed_rows(svc, nid)["旧箱子"].closed_chapter_id

    _propose(svc, nid, chapter, _reply(打算对照=_written(None)))
    assert closed_in() is None
    _propose(svc, nid, chapter, _reply(打算对照=_written("第二段正文。")))
    assert closed_in() == chapter
    _propose(svc, nid, chapter, _reply(打算对照=_written(None)))  # 重写以后又没写到
    assert closed_in() is None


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
    _, model = _propose(svc, nid, later, UPDATE)  # 前一章已经埋下，后一章不再问，只列在没收的里
    assert "埋下伏笔" not in model.calls[0][1] and "- F1：墙上的猎枪" in model.calls[0][1]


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
    said = _reply(打算对照=_written(SOLD), 变化=[_change(增减=-1, 为什么="又提了一遍")])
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


def test_a_number_the_text_never_mentions_is_pointed_out_once_the_step_is_written(svc, nid, world):
    """得到、用掉多少，正文一句没提：提醒他一声；那一步还有章没写时先不说。"""
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter)
    for reply, listed in ((_written(None), 1), (_written(SOLD), 0)):
        _propose(svc, nid, chapter, _reply(打算对照=reply))
        found = [x for x in inbox.listing(svc, nid) if x["title"] == "第 4 章有数目没写到"]
        assert len(found) == listed
        if found:
            assert "「股份」少了 1" in found[0]["body"] and found[0]["kind"] == "tip"
            assert [x["key"] for x in found[0]["options"]] == ["ignore"]


def test_a_number_that_may_still_come_in_the_next_chapter_is_not_pointed_out(svc, nid, world):
    [first] = _done(svc, nid, BODY)
    _sell(svc, nid, first, world[CA][0])
    _propose(svc, nid, first, _reply(打算对照=_written(None)))
    assert [x for x in inbox.listing(svc, nid) if "数目" in x["title"]] == []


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
    spent = _change(增减=-3, 为什么="全卖了")
    _propose(svc, nid, chapter, _reply(打算对照=_written(None), 变化=[spent]))
    assert _shares(svc, nid) == (3, ["少了 3 份"])
    with novels.session(svc.root, nid) as s:
        [issue], [step] = issues.unsolved(s, CA), route.read(s, CA).steps
    assert issue["step_id"] == step["id"] and "少了 1" in issue["text"] and "全卖了" in issue["text"]
    _again(svc, nid, chapter, _reply(打算对照=_written(SOLD)))
    with novels.session(svc.root, nid) as s:
        assert issues.unsolved(s, CA) == []


def test_a_plan_told_otherwise_is_settled_by_following_the_text(svc, nid, world):
    """照正文改剧情：那一步登记的换成正文写的，正文记下的算他点了头，这一章不会因此算过时；能整件撤。"""
    chapter = _chapter(svc, nid)
    _sell(svc, nid, chapter)
    _propose(svc, nid, chapter, _reply(打算对照=_written(None), 变化=[_change(增减=-3, 为什么="全卖了")]))
    [item] = [x for x in inbox.listing(svc, nid) if x["id"].startswith("issue:")]
    assert (item["title"], [x["key"] for x in item["options"]]) == ("第 1 步没照打算写", ["fix", "text", "ignore"])
    done = inbox.act(svc, nid, item["id"], inbox.Reply("fix"))
    with novels.session(svc.root, nid) as s:
        found = route.read(s, CA)
        assert issues.unsolved(s, CA) == []
    [step] = found.steps
    assert [x["delta"] for x in step["changes"]] == [-3] and "正文里写的是：全卖了" in step["result"]
    assert not any(x["out_of_date"] for x in found.chapters) and _shares(svc, nid) == (0, [])
    assert svc.undo_change(nid, done["change_id"])["done"] and _shares(svc, nid) == (3, ["少了 3 份"])


def test_an_accepted_record_whose_sentence_is_gone_can_be_dropped(svc, nid, world):
    chapter = _chapter(svc, nid)
    _give(svc, nid, fields.RESOURCE, "股份", setting_changes.OPENING, delta=3, unit="份")
    _propose(svc, nid, chapter, _reply(变化=[_change(增减=-1)]))
    [waiting] = builders.waiting_in(svc.root, nid, chapter)
    pending.accept(svc.root, nid, waiting["id"])
    chapterstore.finish_chapter(svc.root, nid, CA, chapter, "入席", "他走了。")
    with svc.jobs.hold(nid, CA, "update", "更新") as job:
        assert clear_if_gone(Desk(job, svc, CA, trace.Job("更新"), False), chapter)
    [item] = [x for x in inbox.listing(svc, nid) if x["id"].startswith("issue:")]
    assert "记过的一处，原文改掉了" in item["title"] and _shares(svc, nid) == (2, [])
    assert inbox.act(svc, nid, item["id"], inbox.Reply("fix"))["change_id"]
    assert _shares(svc, nid) == (3, [])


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
    items = builders.waiting_in(svc.root, nid, chapter)
    assert [(x["name"], x["tag"], x["text"], x["note"]) for x in items] == [
        ("阿蛮", "新人物", "船家的孙女", "工具人"),
        ("灰河渡", "新设定", "两岸只有这一个渡口", ""),
    ]
    following = builders.planned_chapter(svc.root, nid, CA, story="接着走")
    assert "阿蛮" in _material(svc, nid, following).text("roster")  # 正文里来过了，不等他点头
    pending.accept(svc.root, nid, items[0]["id"])
    assert "- 阿蛮（人物）：工具人。船家的孙女" in _material(svc, nid, following).text("roster")
    assert "阿蛮" not in _material(svc, nid, world[CA][0]).text()  # 他从那一章起才有
    chapterstore.finish_chapter(svc.root, nid, CA, chapter, "入席", "阿蛮撑着船。")
    assert "- 阿蛮（人物，上一章在场）：" in _material(svc, nid, following).text("roster")
    with db.session(svc.root, nid) as s:
        proposals.drop_proposals(s, [chapter], clear_positions=True)
    assert builders.waiting_in(svc.root, nid, chapter) == []


def test_without_asking_everything_goes_straight_in(svc, nid, world):
    builders.create_line(svc.root, nid, "盗笔记", "作用")
    chapter = _chapter(svc, nid)
    _steps_in(svc, nid, chapter, "一", "二")
    reply = _reply(
        线=[{"第几步": 1, "线": "盗笔记"}, {"第几步": 2, "线": "新线"}],
        变化=[_change(什么="怀表", 变成="停在七点")],
        新开的线=[{"名称": "新线", "作用": "到哪里"}],
        新出场=ARRIVED,
    )
    _update(svc, nid, chapter, FakeChat(responses=[reply]), auto=True)
    assert builders.waiting_in(svc.root, nid, chapter) == []
    assert {x["name"]: x["state"] for x in lines.list_lines(svc.root, nid)} == {"盗笔记": "", "新线": ""}
    following = builders.planned_chapter(svc.root, nid, CA, story="罗兰看了一眼")
    assert "怀表：停在七点" in _material(svc, nid, following).text("settings")
    assert "阿蛮" in _material(svc, nid, following).text("roster")
    with novels.session(svc.root, nid) as s:  # AI 自己收下的，不能算作者动过
        assert [x.mine for x in s.scalars(select(Character).where(Character.name == "阿蛮"))] == [""]


def test_opening_a_line_that_is_already_a_candidate_just_uses_it(svc, nid, world):
    """开书时放下的候选，写章时 AI 又想开同名的：就是那一条，不打回，也不多出一条。"""
    kept = builders.create_line(svc.root, nid, "爹去哪了", "找到爹", state=lines.CANDIDATE)["id"]
    chapter = _chapter(svc, nid)
    [step] = _steps_in(svc, nid, chapter, "收到一封信")
    reply = _reply(线=[{"第几步": 1, "线": "爹去哪了"}], 新开的线=[{"名称": "爹去哪了", "作用": "找到爹"}])
    _, model = _propose(svc, nid, chapter, reply)
    assert len(model.calls) == 1
    [line] = lines.list_lines(svc.root, nid)
    assert (line["id"], line["state"], line["used_in"]) == (kept, "", f"card:{CA}")
    assert builders.do(svc.root, nid, route.read, CA).step(step)["line_id"] == kept
