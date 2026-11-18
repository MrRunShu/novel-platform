"""storage/cardplan.py 与 planview.py：整体规划落笔、转折点和人物状态变化、计划警告、文字版。"""

import pytest
from conftest import fake_id
from sqlalchemy import select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, db, novels, plan, planview
from novel_platform.storage.models import Chapter, Doc, Faction, Person, Shift

CARD = fake_id("abc")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def card(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", volume=vol)
    return CARD


@pytest.fixture
def person(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=fake_id("per"), faction_id=fake_id("fac"), position=1, name="罗兰"))
    return fake_id("per")


def _plan(chapters=2, **extra):
    return {
        "endpoint": "逃进黑森林",
        "chapters": [{"task": f"任务{n}", "end_state": f"章末{n}"} for n in range(1, chapters + 1)],
        **extra,
    }


def _read(tmp_path, nid, vol):
    return cardplan.read_plan(tmp_path, nid, CARD, volume=vol)


# ---- replace_plan ----


def test_replace_plan_writes_endpoint_chapters_and_shifts_in_one_go(tmp_path, nid, vol, card, person):
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id=fake_id("doc"), name="魔法", category="世界设定"))
    shifts = [
        {"kind": "plot", "chapter_no": 2, "content": "被赶出城", "tag": "铺垫"},
        {"kind": "person", "chapter_no": 1, "person_id": person, "before": "天真", "after": "多疑"},
    ]
    chapters = [
        {"task": "入席", "end_state": "被怀疑", "needs": [f"doc:{fake_id('doc')}"], "withheld": []},
        {"task": "出逃", "end_state": "进森林"},
    ]
    cardplan.replace_plan(
        tmp_path, nid, CARD, {"endpoint": "逃进黑森林", "chapters": chapters, "shifts": shifts}, volume=vol
    )

    got = _read(tmp_path, nid, vol)
    assert got["endpoint"] == "逃进黑森林"
    assert [(c["position"], c["status"], c["task"]) for c in got["chapters"]] == [
        (1, "planned", "入席"),
        (2, "planned", "出逃"),
    ]
    assert got["chapters"][0]["needs"] == [f"doc:{fake_id('doc')}"]
    assert [(s["kind"], s["chapter_id"]) for s in got["shifts"]] == [
        ("plot", got["chapters"][1]["id"]),
        ("person", got["chapters"][0]["id"]),
    ]
    assert got["shifts"][0]["tag"] == "铺垫" and got["shifts"][1]["person_id"] == person
    assert got["warnings"] == []


@pytest.mark.parametrize("count", [0, 1, 11])
def test_replace_plan_enforces_the_chapter_count(tmp_path, nid, vol, card, count):
    with pytest.raises(InvalidInput):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(count), volume=vol)
    assert _read(tmp_path, nid, vol)["chapters"] == []


def test_replace_plan_refuses_a_card_that_already_has_chapters(tmp_path, nid, vol, card):
    plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol, task="作者写的")
    with pytest.raises(InvalidInput, match="已经有章"):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(), volume=vol)
    assert [c["task"] for c in _read(tmp_path, nid, vol)["chapters"]] == ["作者写的"]
    assert _read(tmp_path, nid, vol)["endpoint"] == ""


def test_replace_plan_failing_midway_writes_nothing(tmp_path, nid, vol, card):
    bad_shift = {"kind": "plot", "chapter_no": 3, "content": "越界"}  # 只有 2 章
    with pytest.raises(InvalidInput):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(shifts=[bad_shift]), volume=vol)
    bad_chapter = _plan()
    bad_chapter["chapters"][1]["needs"] = [f"doc:{fake_id('none')}"]  # 库里没有
    with pytest.raises(NotFound):
        cardplan.replace_plan(tmp_path, nid, CARD, bad_chapter, volume=vol)
    got = _read(tmp_path, nid, vol)
    assert (got["endpoint"], got["chapters"], got["shifts"]) == ("", [], [])
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Chapter)).all() == [] and s.scalars(select(Shift)).all() == []


def test_replace_plan_rejects_a_person_shift_without_a_person(tmp_path, nid, vol, card):
    with pytest.raises(InvalidInput, match="人物"):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(shifts=[{"kind": "person", "chapter_no": 1}]), volume=vol)


# ---- 转折点、人物状态变化 ----


def test_add_write_and_delete_shift(tmp_path, nid, vol, card, person):
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(), volume=vol)
    first_chapter = _read(tmp_path, nid, vol)["chapters"][0]["id"]
    plot = cardplan.add_shift(
        tmp_path, nid, CARD, {"kind": "plot", "content": "起", "chapter_id": first_chapter}, volume=vol
    )
    state = cardplan.add_shift(
        tmp_path, nid, CARD, {"kind": "person", "person_id": person, "after": "多疑"}, volume=vol
    )
    assert (plot["position"], state["position"], state["chapter_id"]) == (1, 2, None)

    cardplan.write_shift(tmp_path, nid, CARD, plot["id"], {"content": "转", "tag": "铺垫"}, volume=vol)
    cardplan.write_shift(tmp_path, nid, CARD, state["id"], {"chapter_id": first_chapter, "before": "天真"}, volume=vol)
    got = {s["id"]: s for s in _read(tmp_path, nid, vol)["shifts"]}
    assert (got[plot["id"]]["content"], got[plot["id"]]["tag"]) == ("转", "铺垫")
    assert (got[state["id"]]["chapter_id"], got[state["id"]]["before"]) == (first_chapter, "天真")

    cardplan.delete_shift(tmp_path, nid, CARD, plot["id"], volume=vol)
    assert [s["id"] for s in _read(tmp_path, nid, vol)["shifts"]] == [state["id"]]
    again = cardplan.add_shift(tmp_path, nid, CARD, {"kind": "plot", "content": "新"}, volume=vol)
    assert again["position"] == 3  # 位置只增不复用，删掉一条不会让新的撞上旧的


@pytest.mark.parametrize(
    "fields, error",
    [
        ({"kind": "nope"}, InvalidInput),
        ({"kind": "person"}, InvalidInput),  # 缺人物
        ({"kind": "plot", "person_id": fake_id("per")}, InvalidInput),  # 情节转折不带人物
        ({"kind": "person", "person_id": fake_id("zzz")}, NotFound),
        ({"kind": "plot", "chapter_id": fake_id("zzz")}, NotFound),
        ({"kind": "plot", "tag": "伏笔"}, InvalidInput),
        ({"kind": "plot", "content": 5}, InvalidInput),
        ({"kind": "plot", "mystery": "x"}, InvalidInput),
    ],
)
def test_add_shift_validates_every_field(tmp_path, nid, vol, card, person, fields, error):
    with pytest.raises(error):
        cardplan.add_shift(tmp_path, nid, CARD, fields, volume=vol)
    assert _read(tmp_path, nid, vol)["shifts"] == []


def test_a_shift_cannot_point_at_another_cards_chapter(tmp_path, nid, vol, card):
    plan.add_card(tmp_path, nid, fake_id("def"), "", "# 别的卡\n正文", volume=vol)
    other = plan.add_planned_chapter(tmp_path, nid, fake_id("def"), volume=vol)["id"]
    with pytest.raises(NotFound):
        cardplan.add_shift(tmp_path, nid, CARD, {"kind": "plot", "chapter_id": other}, volume=vol)


def test_write_shift_cannot_change_kind_or_clear_the_person(tmp_path, nid, vol, card, person):
    state = cardplan.add_shift(tmp_path, nid, CARD, {"kind": "person", "person_id": person}, volume=vol)
    with pytest.raises(InvalidInput):
        cardplan.write_shift(tmp_path, nid, CARD, state["id"], {"kind": "plot"}, volume=vol)
    with pytest.raises(InvalidInput):
        cardplan.write_shift(tmp_path, nid, CARD, state["id"], {"person_id": None}, volume=vol)
    with pytest.raises(NotFound):
        cardplan.write_shift(tmp_path, nid, CARD, fake_id("zzz"), {"after": "x"}, volume=vol)


def test_deleting_a_chapter_orphans_its_shift_and_the_plan_warns(tmp_path, nid, vol, card):
    cardplan.replace_plan(
        tmp_path, nid, CARD, _plan(3, shifts=[{"kind": "plot", "chapter_no": 3, "content": "高潮"}]), volume=vol
    )
    last = _read(tmp_path, nid, vol)["chapters"][2]["id"]
    plan.delete_chapter(tmp_path, nid, vol, CARD, last)
    got = _read(tmp_path, nid, vol)
    assert [s["chapter_id"] for s in got["shifts"]] == [None]
    assert any("高潮" in w and "没有对应的章" in w for w in got["warnings"])


def test_deleting_the_card_deletes_its_shifts(tmp_path, nid, vol, card):
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(shifts=[{"kind": "plot", "chapter_no": 1}]), volume=vol)
    plan.delete_card(tmp_path, nid, CARD, volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Shift)).all() == []


# ---- read_plan 与警告 ----


def test_read_plan_reports_needs_whose_object_was_deleted(tmp_path, nid, vol, card):
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id=fake_id("doc"), name="魔法", category="世界设定"))
    cardplan.replace_plan(
        tmp_path, nid, CARD, {"chapters": [{"needs": [f"doc:{fake_id('doc')}"]}, {"end_state": "完"}]}, volume=vol
    )
    assert _read(tmp_path, nid, vol)["chapters"][0]["missing_needs"] == []
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Doc, fake_id("doc")))
    got = _read(tmp_path, nid, vol)
    assert got["chapters"][0]["missing_needs"] == [f"doc:{fake_id('doc')}"]
    assert any("第 1 章" in w and "设定" in w for w in got["warnings"])


def test_read_plan_of_a_card_without_a_plan_is_empty_and_warns_about_the_count(tmp_path, nid, vol, card):
    got = _read(tmp_path, nid, vol)
    assert (got["endpoint"], got["chapters"], got["shifts"]) == ("", [], [])
    assert len(got["warnings"]) == 1 and "0 章" in got["warnings"][0]
    with pytest.raises(NotFound):
        cardplan.read_plan(tmp_path, nid, fake_id("zzz"), volume=vol)


def _view(*, chapters, shifts=(), endpoint=""):
    return {"endpoint": endpoint, "chapters": list(chapters), "shifts": list(shifts)}


def _ch(position, end_state="x", task="t", missing=()):
    return {"position": position, "end_state": end_state, "task": task, "missing_needs": list(missing)}


def test_plan_warnings_is_pure_and_reports_only_what_the_backend_can_judge():
    ok = _view(chapters=[_ch(1), _ch(2)])
    assert planview.plan_warnings(ok) == []
    assert "11 章" in planview.plan_warnings(_view(chapters=[_ch(n) for n in range(1, 12)]))[0]
    assert planview.plan_warnings(_view(chapters=[_ch(1), _ch(2, end_state="")])) == ["最后一章还没有写章末情形"]
    orphan = {"chapter_id": None, "content": "", "after": "多疑"}
    assert planview.plan_warnings(_view(chapters=[_ch(1), _ch(2)], shifts=[orphan])) == ["转折点「多疑」没有对应的章"]
    assert len(planview.plan_warnings(_view(chapters=[_ch(1, missing=["doc:x"]), _ch(2)]))) == 1


def test_render_sections_is_generated_from_the_chapter_table():
    view = _view(chapters=[_ch(1, task="入席"), _ch(2, task="")], endpoint="逃进黑森林")
    assert (
        planview.render_sections(view) == "## 章节安排\n1. 入席\n2. （本章任务还没填）\n\n## 结束时的状态\n逃进黑森林"
    )
    assert planview.render_sections(_view(chapters=[_ch(1, task="甲")])) == "## 章节安排\n1. 甲"  # 没终点就不出这一节
    assert planview.render_sections(_view(chapters=[], endpoint="终点")) == ""  # 旧卡没有章计划
