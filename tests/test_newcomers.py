"""梗概里的新内容：建好故事卡先认一遍，一样都不替他选；放着、没问成都不挡路，答过不用的不再提。模型一律是假的。"""

import json

import builders
import pytest
from conftest import chat_tools
from test_outline import stage_reply
from test_story_loop import Loop

from novel_platform.storage import kinds, novels
from novel_platform.storage.models import Character, Entry


def found(*things: dict) -> str:
    rows = [{"是什么": "人物", "有名字": True, "一句话": "一句话", **x} for x in things]
    return json.dumps({"新的": rows}, ensure_ascii=False)


BOSS = {"名字": "顾长川", "档位": "次要人物", "主要归属": "盐帮", "立场": "要收他的船"}
MAID = {"名字": "船家的女儿", "有名字": False}
RULE = {"是什么": "规矩", "名字": "夜里不行船", "对不上": "「渡口通宵开着」"}


@pytest.fixture
def b(tmp_path):
    loop = Loop(tmp_path)
    loop.model.sides["newcomers"] = found(BOSS, MAID, RULE)
    return loop


def begin(b, wish: str = "") -> dict | None:
    """建好故事卡，点「定阶段卡」。"""
    b.call("POST", f"/cards/{b.card}/outline", {"kind": "stage", "wish": wish})
    b.wait()
    return next(iter(b.items("new:")), None)


def book(b) -> dict[str, str]:
    with novels.session(b.root, b.nid) as s:
        rows = [*s.query(Character), *s.query(Entry)]
        return {x.name: x.state for x in rows}


def test_what_the_premise_brings_is_shown_first_with_nothing_picked(b):
    builders.entry(b.root, b.nid, kinds.PLACE, "渡口")
    item = begin(b)
    assert (item["type"], item["title"], item["no"]) == ("newcomers", "梗概里有 3 样书里还没有的", "先放着")
    assert "parked" not in item and all("do" not in x and "state" not in x for x in item["things"])
    boss, maid, rule = item["things"]
    assert (boss["tier"], boss["main"], boss["main_new"], boss["stance"]) == ("次要人物", "", "盐帮", "要收他的船")
    assert (maid["named"], rule["kind"], rule["clash"], rule["tier"]) == (False, "规矩", "「渡口通宵开着」", "")
    assert b.items("idea:") == [] and b.next()["kind"] == "answer" and book(b) == {"渡口": ""}
    assert "- 渡口（地点）" in b.model.asked("newcomers")[0] and "一个人过江" in b.model.asked("newcomers")[0]


def test_he_builds_one_notes_one_and_leaves_one(b):
    boss, maid, _ = begin(b)["things"]
    [item] = b.items("new:")
    given = [
        {"id": boss["id"], "do": "build", "intro": "收船的", "tier": "主要人物"},
        {"id": maid["id"], "do": "name", "name": "阿月"},
    ]
    done = b.act(item, "yes", body={"things": given})
    assert done["job"]["kind"] == "outline" and b.idea()["type"] == "stage_card"  # 接着出阶段卡
    assert b.items("new:") == [] and book(b) == {"顾长川": "", "阿月": "", "盐帮": ""}
    with novels.session(b.root, b.nid) as s:
        rows = {x.name: x for x in s.query(Character)}
        gang = s.query(Entry).one()
        assert (rows["顾长川"].tier, rows["顾长川"].intro, rows["顾长川"].stance) == (
            "主要人物",
            "收船的",
            "要收他的船",
        )
        assert rows["顾长川"].main == f"entry:{gang.id}" and gang.kind_id == kinds.FACTION
        assert (rows["阿月"].tier, rows["阿月"].main) == ("", None)
    b.call("POST", f"/changes/{done['change_id']}/undo", {"confirm": True})
    assert book(b) == {}


def test_what_he_did_not_want_is_not_brought_up_again(b):
    b.act(begin(b), "yes", body={})
    assert book(b) == {} and b.items("new:") == []
    b.act(b.idea(), "yes")
    b.call("POST", f"/cards/{b.card}/newcomers")
    b.wait()
    assert b.items("new:") == [] and "## 提过的\n顾长川、船家的女儿、夜里不行船" in b.model.asked("newcomers")[-1]


def test_putting_it_off_goes_straight_to_the_stage_card_and_it_waits(b):
    done = b.act(begin(b, wish="慢一点"), "no")
    assert done["job"] and b.idea()["type"] == "stage_card"
    [item] = b.items("new:")
    assert item["parked"] is True and len(item["things"]) == 3
    b.act(b.idea(), "yes")
    assert b.next()["kind"] == "chapter"
    done = b.act(item, "yes", body={"things": [{"id": item["things"][0]["id"], "do": "build"}]})
    assert "job" not in done and "顾长川" in book(b)


@pytest.mark.parametrize("reply", ["坏的", '{"新的": []}', ""])
def test_nothing_found_or_nothing_understood_does_not_stand_in_the_way(b, reply):
    b.model.sides["newcomers"] = reply
    assert begin(b, wish="慢一点") is None
    assert b.idea()["type"] == "stage_card" and "慢一点" in b.model.asked("stage_card")[-1]
    assert b.items("job:") == []
    b.act(b.idea(), "no")
    begin(b)
    assert len(b.model.asked("newcomers")) == (2 if reply == "坏的" else 1)  # 认过一遍的不再认（坏的那次重问了一回）


def test_an_answer_that_does_not_fit_builds_nothing(b):
    item = begin(b)
    boss = item["things"][0]["id"]
    for body in ({"things": [{"id": "没有", "do": "build"}]}, {"things": [{"id": boss, "do": "也许"}]}, {"x": 1}):
        b.act(item, "yes", 400, body=body)
    b.act(
        item, "yes", 404, body={"things": [{"id": boss, "do": "build", "main": "entry:aaaaaaaaaaaa", "main_new": ""}]}
    )
    assert b.items("new:") == [item] and book(b) == {}


def test_new_things_on_the_stage_card_join_the_same_card_once_settled(b):
    b.act(begin(b), "no")
    b.act(b.idea(), "no")
    fresh = [{"是什么": "地点", "名字": "鬼市", "一句话": "半夜开"}, {"是什么": "人物", "名字": "没写到的"}]
    b.model.sides["stage_card"] = stage_reply(处境="他困在鬼市", 新的=fresh)
    item = b.draft("stage")
    assert "fresh" not in item["draft"]["body"] and len(b.items("new:")[0]["things"]) == 3
    b.act(item, "yes")
    [new] = b.items("new:")
    assert [x["name"] for x in new["things"]][3:] == ["鬼市"] and new["things"][3]["from"] == "阶段卡"
    assert "parked" in new and new["title"] == "故事里有 4 样书里还没有的"


def test_a_review_looks_at_its_chapters_too(b):
    b.model.sides["newcomers"] = found()
    b.begin()
    b.write_next(picked=[{"n": 1}])
    b.model.sides["newcomers"] = found({"名字": "刀疤脸"})
    b.call("POST", f"/stages/{b.route()['stages'][0]['id']}/end")
    b.wait()
    [item] = b.items("new:")
    assert item["things"][0]["name"] == "刀疤脸" and item["things"][0]["from"].startswith("第 1 章")
    assert b.next()["kind"] == "stage"  # 不挡着往下定


def test_something_built_elsewhere_drops_off_the_card(b):
    begin(b)
    builders.character(b.root, b.nid, "顾长川")
    assert [x["name"] for x in b.items("new:")[0]["things"]] == ["船家的女儿", "夜里不行船"]


def test_the_chat_looks_first_as_well(b):
    tools = chat_tools(b.svc, b.nid, f"card:{b.card}", said="慢一点开始")
    assert "看梗概里有没有新的人和东西" in tools["plan_stage"].func()[0]
    b.wait()
    assert b.items("new:") and b.items("idea:") == []


def test_an_old_card_with_stages_is_never_looked_at(b):
    b.begin()
    b.write_next()
    b.call("POST", f"/stages/{b.route()['stages'][0]['id']}/end")
    b.wait()
    before = len(b.model.asked("newcomers"))
    b.draft("stage")
    assert len(b.model.asked("newcomers")) == before and b.idea()["type"] == "stage_card"
