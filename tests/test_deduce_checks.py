"""推演里不碰库、不调模型的两块：程序的九条检查（每条一个会犯的、一个不犯的例子），和下一件该做什么。"""

import pytest
from fake_story import Teller
from tale import AIMS, Tale

from novel_platform.deduce import checks
from novel_platform.deduce.next_action import MAX_ROUNDS, Do, Progress, Stretch, next_action
from novel_platform.storage import kinds, route
from novel_platform.storage.route import Route

HERO, KNIFE, KID = "person:hero", "entry:knife", "person:kid"
COINS = route.hold_ref(HERO, "资源", "银币")
SETTINGS = {
    HERO: {"name": "岑野", "state": "", "hinders": False, "from_step": "", "elsewhere": False},
    KNIFE: {
        "name": "断刀", "state": "pending", "hinders": False, "from_step": "s1", "elsewhere": False,
        "kind_id": kinds.THING,
    },
    KID: {"name": "弟弟豆芽", "state": "pending", "hinders": False, "from_step": "s1", "elsewhere": False},
    "entry:boat": {
        "name": "红星号", "state": "pending", "hinders": False, "from_step": "s1", "elsewhere": False,
        "kind_id": kinds.PLACE,
    },
}  # fmt: skip


def coins(delta: float) -> dict:
    empty = {"to": None, "unit": "枚", "value": None, "power": None, "status": "", "good": None, "ended": False}
    return {"ref": COINS, "who": HERO, "column": "资源", "name": "银币", "delta": float(delta), **empty}


def step(**cells) -> dict:
    usual = {
        "event": "桥断了", "choice": "绕路", "choice_by": "ai", "options": [{"text": "硬闯"}], "done": True,
        "result": "到了", "situation": "", "situation_good": None, "uses": [], "leans": [], "new": [], "changes": [],
        "plants": [], "closes": [], "follows": [], "line_id": None, "touched": [],
    }  # fmt: skip
    return usual | cells


def card(*steps: dict, coins_at_start: float = 30) -> Route:
    listed = [{**x, "id": f"s{n}", "n": n} for n, x in enumerate(steps, 1)]
    return Route("card", [], listed, [], {COINS: [coins(coins_at_start) | {"n": 0}]}, SETTINGS)


def using(ref: str) -> dict:
    return {"uses": [{"ref": ref, "name": SETTINGS[ref]["name"], "pending": False}]}


BORN = {"new": [{"ref": KNIFE, "name": "断刀", "pending": True, "hinders": False}]}
KID_BORN = {"new": [{"ref": KID, "name": "弟弟豆芽", "pending": True, "hinders": False}]}
BOAT = {"new": [{"ref": "entry:boat", "name": "红星号", "pending": True, "hinders": False}]}
FLAT = step(event="", options=[])
GOOD = step(situation="有人搭话", situation_good=True)

CASES = {
    "一 没填全": (
        checks.unfilled,
        [step(options=[])],
        [step(), FLAT, step(options=[], choice_by="user"), step(options=[], touched=["event"])],
    ),
    "一 没有结果": (checks.unfilled, [step(done=None, result="")], [step()]),
    "一 新情况没说好坏": (checks.unfilled, [step(situation="天黑了")], [GOOD]),
    "三 后面没用上": (checks.unused, [step(**BORN), step()], [step(**BORN), step(**using(KNIFE))]),
    "三 地点不算": (checks.unused, [step(**BORN), step()], [step(**BOAT), step()]),
    "三 只写了半个名字": (
        checks.unused,
        [step(**KID_BORN), step()],
        [step(**KID_BORN), step(choice="抱着弟弟绕过去")],
    ),
    "四 前面提过没登记": (
        checks.sudden,
        [step(), step(**BORN, **using(KNIFE))],
        [step(result="墙上挂着一把断刀"), step(**BORN, **using(KNIFE))],
    ),
    "四 就是这一步的意外": (
        checks.sudden,
        [step(), step(**BORN, **using(KNIFE))],
        [step(), step(event="老葛掏出断刀", **BORN, **using(KNIFE))],
    ),
    "四 前面没见过": (
        checks.sudden,
        [step(), step(**BORN, **using(KNIFE)), FLAT],
        [step(**BORN, **using(KNIFE)), step(**using(KNIFE))],
    ),
    "六 花多了": (
        checks.overspent,
        [step(changes=[coins(-20)]), step(changes=[coins(-20)])],
        [step(changes=[coins(-20)]), step(changes=[coins(15), coins(-20)])],
    ),
    "六 单位不一样": (
        checks.mixed_units,
        [step(changes=[coins(-3) | {"unit": "箱"}])],
        [step(changes=[coins(-3)]), step(changes=[coins(-3) | {"unit": ""}])],
    ),
    "八 太像": (checks.monotonous, [GOOD] * 4, [GOOD, GOOD, step(done=False), GOOD]),
    "八 太平": (checks.monotonous, [FLAT] * 3, [FLAT, FLAT, GOOD, FLAT]),
}


@pytest.mark.parametrize("name", CASES)
def test_each_check_catches_the_bad_card_and_passes_the_good_one(name):
    check, bad, good = CASES[name]
    found = check(card(*bad))
    assert found
    assert all(x.step_id and x.text for x in found)
    assert all(x.fix for x in found if check in (checks.unused, checks.sudden, checks.monotonous)), "说清怎么改"
    assert check(card(*good)) == []


def test_the_fifth_check_lists_who_leaned_on_the_removed_steps(tmp_path):
    knife = {"谁": "岑野", "栏": "资源", "什么": "断刀", "变成": "缺了口"}
    odd = {
        ("deduce_result", 2): {"办成": True, "结果": "捡到刀", "变化": [knife], "埋下": ["刀上的字"]},
        ("deduce_result", 4): {"办成": True, "结果": "割断绳子", "用到": ["断刀"], "收了": ["F1"]},
    }
    t = Tale(tmp_path, Teller(odd))
    t.push(steps=5)
    ids = [x["id"] for x in t.steps]
    texts = [x.text for x in checks.orphaned(t.route, ids[1], ids[1])]
    assert any("「断刀」没有了" in x and x.startswith("第 4 步") for x in texts)
    assert "第 4 步收的伏笔「刀上的字」没有埋过" in texts
    assert [x.text for x in checks.orphaned(t.route, ids[4], ids[4])] == []


def test_the_seventh_rule_holds_by_the_way_stages_are_stored(tmp_path):
    t = Tale(tmp_path, Teller())
    t.push(steps=6)
    ids = [x["id"] for x in t.steps]
    with t.session() as s:
        route.split(s, ids[2])
        route.split(s, ids[4])
        route.cut(s, ids[3], ids[3])
        order = [x["id"] for x in route.read(s, t.card).stages]
        places = [order.index(x["stage_id"]) for x in route.read(s, t.card).steps]
    assert places == sorted(places)
    assert len(places) == 5


def test_the_tenth_check_names_what_is_missing():
    assert checks.not_ready(AIMS) == []
    assert checks.not_ready(AIMS | {"pace": "", "opening": ""}) == ["起点", "节奏"]


# ---- 下一件该做什么 ----


def at(step_cells: dict | None = None, *, asks=True, **progress) -> Do:
    found = card(step(**step_cells)) if step_cells is not None else card()
    p = Progress(step_id="s1" if step_cells is not None else "", **progress)
    return next_action(found, p, asks=asks)


def test_what_comes_next_inside_a_stretch():
    going = {"stretch": Stretch(stage_id="g", room=3)}
    blank = {"choice": "", "done": None, "result": "", "options": [{"text": "硬闯"}, {"text": "等"}]}
    rule = {"new": [{"ref": KNIFE, "name": "禁令", "pending": True, "hinders": True}]}
    assert at(**going) is Do.THINK
    assert at(blank | {"options": []}, **going) is Do.THINK  # 作者只写了变故
    assert at(blank, **going) is Do.CHOOSE
    assert at(blank | rule, **going) is Do.APPROVE
    assert at(blank | rule, fork=True, **going) is Do.CHOOSE  # 有路要选，合成一问
    assert at(blank | {"options": [{"text": "只剩一条"}]}, **going) is Do.THINK
    assert at(blank | rule, asks=False, **going) is Do.CHOOSE
    assert at(blank | {"line_id": "l1"}, lines=["l1"], **going) is Do.APPROVE
    assert at({"done": None}, **going) is Do.RESULT
    assert at({}, **going) is Do.REVIEW
    assert at(stretch=Stretch(stage_id="g", room=0)) is Do.JOIN
    assert at(stretch=Stretch(stage_id="g", room=2, arrived=True)) is Do.JOIN


def test_what_comes_next_after_a_stretch():
    assert at(queue=["i1"], changed=True) is Do.ISSUE
    assert at(changed=True) is Do.STAGE
    grouped = {"staged": True, "named": True}
    assert at(changed=True, **grouped) is Do.SCAN
    assert at(changed=True, round=MAX_ROUNDS, **grouped) is Do.INGEST
    assert at(ingested=True, fresh=[KNIFE], ended="s1", **grouped) is Do.CLASH
    assert at(ingested=True, ended="s1", **grouped) is Do.RECAP
    assert at(ingested=True, ended="s1", told=True, **grouped) is Do.CLOSE
    assert at(ingested=True, ended="s1", told=True, closed=True, **grouped) is Do.DONE
    assert at(ingested=True, **grouped) is Do.DONE
