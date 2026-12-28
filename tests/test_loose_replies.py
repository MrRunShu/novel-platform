"""模型的回复有小毛病也收得下（llm/loose.py）；问到最后一次还对不上的只丢那几条，丢了什么作者看得到。模型一律是假的。"""

import json

import builders
import pytest
from conftest import chat_history, outline_reply, update_reply
from pydantic import BaseModel, Field
from test_outline import LAST, TURNING, Desk, idea, ideas_reply, said, stage_reply
from test_write_by_chapter import BODY, MARK, NAMES, SONG, TEXT, WANT, Book

from novel_platform import outline
from novel_platform.errors import AgentOutputError
from novel_platform.llm import loose
from novel_platform.llm.parsing import parse_chapter_update, read_loose
from novel_platform.storage import route, seeds
from novel_platform.storage.models import Card, Chapter, Character
from novel_platform.writing import write_chapter


@pytest.fixture
def d(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


# ---- 起草 ----

IDEAS = {
    "编号后面抄了名字": idea("甲", 用上=["F1（刀、鞘）"]),
    "编号带括号": idea("甲", 用上=["[F1]"]),
    "编号小写": idea("甲", 用上=["f1"]),
    "编号全角": idea("甲", 用上=["（Ｆ１）"]),
    "编号后面有冒号": idea("甲", 用上=["F1：刀"]),
    "编号单写": idea("甲", 用上="F1"),
    "编号连着写": idea("甲", 用上="F1、R1"),
    "空编号": idea("甲", 用上=["", "无", "F1"]),
    "真假写成字": idea("甲", 用上=["F1"], 走一步="true", 阶段完了="否"),
    "真假写成是": idea("甲", 用上=["F1"], 走一步="是"),
    "单个类型": idea("甲", 用上=["F1"], 类型="麻烦"),
    "类型连着写": idea("甲", 用上=["F1"], 类型=["麻烦、关系"]),
    "类型带括号": idea("甲", 用上=["F1"], 类型=["麻烦（有人追）"]),
    "视角写无": idea("甲", 用上=["F1"], 谁的视角="无"),
}


@pytest.mark.parametrize("wrote", IDEAS.values(), ids=IDEAS)
def test_an_idea_with_small_slips_is_taken_at_once(d, wrote):
    builders.character(d.root, d.nid, "王婆")
    seed = d.do(seeds.add, "刀", d.written("一"))
    d.begin()
    d.model.sides["chapter_ideas"] = ideas_reply(wrote, "乙", "丙")
    first = d.ask("chapter")["ideas"][0]
    assert len(d.model.asked("chapter_ideas")) == 1
    assert first["uses"][0] == f"seed:{seed}" and first["kinds"][0] == "麻烦"
    assert len(first["uses"]) == 1 + ("R1" in str(wrote)) and len(first["kinds"]) == 1 + ("关系" in str(wrote))
    assert first["advance"] is (wrote.get("走一步") in ("true", "是")) and first["ends_stage"] is False


def test_more_than_asked_is_cut_to_the_count(d):
    d.begin(turns=[{"text": "货是假的"}])
    d.model.sides["chapter_ideas"] = ideas_reply("甲", "乙", "丙", "丁")
    assert [x["text"] for x in d.ask("chapter")["ideas"]] == ["甲", "乙", "丙"]
    way = {"怎么选": "跳江", "会怎样": "货没了"}
    d.model.sides["turning_point"] = json.dumps({**json.loads(TURNING), "选法": [way] * 5}, ensure_ascii=False)
    d.finish(d.settle(turn=True)["job"])
    assert len(d.draft()["body"]["options"]) == 3
    assert [len(d.model.asked(x)) for x in ("chapter_ideas", "turning_point")] == [1, 1]


@pytest.mark.parametrize(
    ("wrote", "cells"),
    [
        ({"引用": ["F1（刀）"]}, {"refs": 1}),
        ({"引用": ["无"]}, {"refs": 0}),
        ({"引用": "F1"}, {"refs": 1}),
        ({"转折点": "无"}, {"turns": 0}),
        ({"转折点": "无。"}, {"turns": 0}),
        ({"节奏": "紧凑（有人追）"}, {"turns": 1}),
        ({"结尾": None, "上一阶段的目标": "四种里的一种"}, {"turns": 1}),
    ],
    ids=str,
)
def test_a_stage_card_with_small_slips_is_taken_at_once(d, wrote, cells):
    d.do(seeds.add, "刀", d.written("一"))
    d.model.sides["stage_card"] = stage_reply(**wrote)
    body = d.ask("stage")
    assert len(d.model.asked("stage_card")) == 1 and body["pace"] == "紧凑"
    assert {k: len(body[k]) for k in cells} == cells


def test_a_code_nobody_knows_is_never_guessed(d):
    d.do(seeds.add, "刀", d.written("一"))
    d.begin()
    d.model.sides["chapter_ideas"] = ideas_reply(idea("甲", 用上=["F9（刀）", "那把刀", "F1-F3"]), "乙", "丙")
    done = d.finish(outline.draft(d.svc, d.nid, d.card, "chapter"))
    assert len(d.model.asked("chapter_ideas")) == 3 and d.draft()["body"]["ideas"][0]["uses"] == []
    assert done["detail"]["dropped"] == ["引用的编号「F9」", "引用的编号「那把刀」", "引用的编号「F1-F3」"]


def test_on_the_last_try_only_the_bad_ideas_are_left_out_and_he_is_told(d):
    chat_history(d.svc, d.nid, f"card:{d.card}")
    d.begin()
    d.model.sides["chapter_ideas"] = ideas_reply(idea("被人打了一顿", 类型=["打架"]), "乙", "丙")
    done = d.finish(outline.draft(d.svc, d.nid, d.card, "chapter"))
    assert [x["text"] for x in d.draft()["body"]["ideas"]] == ["乙", "丙"]
    assert done["detail"]["dropped"] == ["建议「被人打了一顿」"] and len(d.model.asked("chapter_ideas")) == 3
    [report] = [
        x["data"] for x in chat_history(d.svc, d.nid, f"card:{d.card}")["messages"] if x.get("event") == "report"
    ]
    assert report["title"] == "想这一章写什么，少了几样" and "建议「被人打了一顿」" in report["body"]
    d.settle_all(picked=[{"n": 2}])
    assert d.read().steps[0]["event"] == "丙"

    d.do(lambda s: s.delete(s.get(Chapter, d.read().chapters[0]["id"])))
    d.model.sides["chapter_ideas"] = ideas_reply("只有一条")
    done = d.finish(outline.draft(d.svc, d.nid, d.card, "chapter"))
    assert done["detail"]["dropped"] == ["2 条建议"] and len(d.draft()["body"]["ideas"]) == 1


def test_a_turning_point_with_only_one_way_is_kept_and_said(d):
    d.begin(turns=[{"text": "货是假的"}])
    d.ask("chapter")
    one = {**json.loads(TURNING), "选法": {"怎么选": "跳江", "会怎样": "货没了"}}
    d.model.sides["turning_point"] = json.dumps(one, ensure_ascii=False)
    done = d.finish(d.settle(turn=True)["job"])
    assert [x["text"] for x in d.draft()["body"]["options"]] == ["跳江"]
    assert done["detail"]["dropped"] == ["另外的选法"] and len(d.model.asked("turning_point")) == 3


def test_what_cannot_do_without_is_still_a_failure(d):
    d.model.sides["stage_card"] = stage_reply(阶段目标="无")
    assert d.finish(outline.draft(d.svc, d.nid, d.card, "stage"))["state"] == "failed"
    d.model.sides["stage_card"] = stage_reply(转折点=["甲", "乙"])  # 不是必须有的一格：只去掉它
    done = d.finish(outline.draft(d.svc, d.nid, d.card, "stage"))
    assert (done["state"], done["detail"]["dropped"], d.draft()["body"]["turns"]) == ("done", ["转折点"], [])


# ---- 写完一章记的 ----


def test_an_update_with_small_slips_is_taken_at_once(b):
    b.person("船家")
    b.do(lambda s: setattr(s.get(Card, b.card), "scenes", [{"text": "雪夜渡河", "used_in": None}]))
    b.written(update=update_reply(埋下=[{"一句话": "船家欠的债", "原文": "船家收了刀。"}]))
    wrote = update_reply(
        插曲={**SONG, "类型": "关系", "原文": "「小满在岸上唱歌」"},
        埋下=[{**MARK, "原文": "刀柄上，刻着一个字，"}, {"一句话": "", "原文": "无"}],
        收了=[{"编号": "f1：船家欠的债", "怎么收的": "还了", "原文": "船家 收了刀"}],
        想要=[WANT, {"谁": "", "想要什么": ""}],
        写到的场景="第1个",
        打算对照="无",
        变化=[
            {
                "谁": "船家",
                "栏": "状态（身上）",
                "什么": "左臂",
                "变成": "断了",
                "有利": "否",
                "没了": "false",
                "原文": "船家收了刀",
            }
        ],
    )
    second = b.written("上岸", update=wrote)  # 每样都只问一次：多问一次假模型就没话了
    aside = b.points(second)[1]
    assert aside["kinds"] == ["关系"]
    quotes = b.do(route.noted_quotes, second)
    assert quotes == ["小满在岸上唱歌。", "刀柄上刻着一个字。"] and all(x in BODY for x in quotes)
    assert b.seeds()["船家欠的债"]["closed_chapter_id"] == second
    assert b.cells(Card, b.card, "scenes")[0]["used_in"] == second


def test_only_what_matches_nothing_is_dropped_and_he_is_told(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    boatman, chapter = b.person("船家"), b.plan("过河")
    wrote = update_reply(
        "写了概述",
        插曲=[{**SONG, "原文": "小满在岸边跳舞。"}, SONG],
        埋下=[MARK, {"一句话": "抄错了的", "原文": "没有这句。"}],
        想要=[WANT, {"谁": "路人", "想要什么": "钱"}],
    )
    done = b.write(outline_reply("他过了河。"), TEXT, wrote, wrote, wrote)
    assert (done.state, done.done["error"], b.cells(Chapter, chapter, "summary")) == ("done", "", "写了概述")
    assert b.events(chapter) == ["过河", "小满唱了一支歌"] and list(b.seeds()) == [MARK["一句话"]]
    assert b.cells(Character, boatman, "wants") == [{"text": "找回女儿", "chapter_id": chapter}]
    [note] = done.detail["notes"]
    assert (
        note.startswith("第 1 章埋下的伏笔「抄错了的」没记上，后面不会想着收")
        and "插曲" not in note
        and "路人" not in note
    )
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    assert note in next(x["data"]["body"] for x in rows if x.get("event") == "report")


def test_a_plan_whose_quote_is_wrong_counts_neither_as_written_nor_as_missed(b):
    names = {**NAMES, "打算": 2}
    answers = [{"编号": "1", "写出来了": "是", "原文": "没有这句"}, {"编号": 2, "写出来了": False}]
    reply = update_reply(打算对照=answers)
    with pytest.raises(AgentOutputError, match="打算第 1 条的原文"):
        parse_chapter_update(reply, BODY, names)
    dropped = []
    found = parse_chapter_update(reply, BODY, names, dropped)
    assert [x["number"] for x in found["planned"]] == [2] and dropped == ["打算写的事「第 1 条」"]


def test_retrying_the_update_also_says_what_was_dropped(b):
    chapter = b.plan("过河")
    b.write(outline_reply("他过了河。"), TEXT, "读不了", "读不了", "读不了")
    bad = update_reply(埋下=[{"一句话": "抄错了的", "原文": "没有这句。"}])
    b.model.refill(bad, bad, bad)
    job = write_chapter.start_update(b.svc, b.nid, b.card, chapter)
    assert b.svc.jobs.wait(job["id"], 20)
    assert "「抄错了的」没记上" in b.svc.jobs.read(b.nid, job["id"])["detail"]["result"]["notes"][0]


# ---- 公用的那一处 ----


class _Few(BaseModel):
    numbers: loose.Numbers = Field([], alias="数")
    codes: loose.Codes = Field([], alias="编号")
    sure: loose.Yes = Field(False, alias="真")


@pytest.mark.parametrize(
    ("wrote", "numbers", "codes"),
    [
        ({"数": "1、2"}, [1, 2], []),
        ({"数": ["第 3 步", 4.0, "５"]}, [3, 4, 5], []),
        ({"数": 1, "编号": "F1（见 R2）和 Z3"}, [1], ["F1", "Z3"]),
        ({"编号": ["f12 刀", "「S1」"]}, [], ["F12", "S1"]),
        ({"编号": "没有"}, [], []),
    ],
    ids=str,
)
def test_numbers_and_codes_in_every_shape(wrote, numbers, codes):
    found = read_loose(_Few, said(**wrote), "回复")
    assert (found.numbers, found.codes) == (numbers, codes)


@pytest.mark.parametrize("wrote", [{"真": "也许"}, {"数": "三"}, {"数": True}])
def test_what_cannot_be_read_for_sure_is_refused(wrote):
    with pytest.raises(AgentOutputError):
        read_loose(_Few, said(**wrote), "回复")


def test_a_quote_is_found_word_for_word_first_and_never_across_other_words():
    body = "他说：“走吧。”\n\n船家收了刀，没说话。"
    for wrote, found in (
        ("船家收了刀", "船家收了刀"),
        ("船家收了刀。", "船家收了刀"),
        ("他说走吧", "他说：“走吧。”"),
        ("没 说话", "没说话。"),
        ("船家没说话", ""),
        ("。", "。"),
    ):
        assert loose.quote_in(body, wrote) == found, wrote


def test_the_last_stage_is_judged_by_one_of_four_words(d):
    d.do(route.edit_stage, d.begin(), {"ended": True}, route.USER)
    for wrote, kept in (("没办成,而且更糟。", "没办成，而且更糟"), ("办成了，但有代价（丢了船）", "办成了，但有代价")):
        d.model.sides["stage_card"] = stage_reply(**{**LAST, "上一阶段的目标": wrote})
        assert d.ask("stage")["last_outcome"] == kept
    assert len(d.model.asked("stage_card")) == 2
    d.model.sides["stage_card"] = [stage_reply(**{**LAST, "上一阶段的目标": "办成了"}), stage_reply(**LAST)]
    d.ask("stage")
    assert "只能照抄四种里的一种" in d.model.asked("stage_card")[-1].partition("上次输出不合格")[2]
