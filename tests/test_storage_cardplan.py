"""storage/cardplan.py 与 planview.py：整体规划落笔、转折点和人物状态变化、计划警告、文字版。"""

import pytest
from conftest import fake_id, force_card_status
from sqlalchemy import select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, db, ledger, lines, novels, plan, planview, seeds, units
from novel_platform.storage.models import Card, Chapter, Doc, Fact, Faction, Knowing, Line, Person, Shift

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


def test_replace_plan_puts_a_finished_card_back_to_in_progress(tmp_path, nid, vol, card):
    force_card_status(tmp_path, nid, card, plan.MERGED)
    cardplan.replace_plan(tmp_path, nid, card, _plan(), volume=vol)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["status"] == plan.WORKING


@pytest.mark.parametrize("count", [0, 1, 21])
def test_replace_plan_enforces_the_chapter_count(tmp_path, nid, vol, card, count):
    with pytest.raises(InvalidInput):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(count), volume=vol)
    assert _read(tmp_path, nid, vol)["chapters"] == []


@pytest.mark.parametrize("kind", ["partial", "done"])
def test_replace_plan_refuses_a_card_with_written_chapters(tmp_path, nid, vol, card, kind):
    if kind == "partial":
        plan.write_chapter_partial(tmp_path, nid, CARD, "半", "半截", volume=vol)
    else:
        plan.add_card_chapter(tmp_path, nid, CARD, "一", "正文", volume=vol)
    before = _read(tmp_path, nid, vol)["chapters"]
    with pytest.raises(InvalidInput, match="不能重新规划"):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(), volume=vol)
    assert _read(tmp_path, nid, vol)["chapters"] == before
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == ""


def _replan_setup(tmp_path, nid, vol, person):
    """作者自己有终点、两个待写章、一个转折点和一个人物变化；然后被 AI 重新规划。"""
    plan.set_card_endpoint(
        tmp_path, nid, CARD, "老终点", volume=vol, by_author=False
    )  # 作者改过的终点规划不覆盖，另有测试
    first = plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol, task="老任务一")
    plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol, task="老任务二")
    plan.update_chapter(tmp_path, nid, CARD, first["id"], {"switches": ["打斗戏"]}, volume=vol)
    cardplan.add_shift(
        tmp_path, nid, CARD, {"kind": "plot", "content": "老转折", "chapter_id": first["id"]}, volume=vol
    )
    cardplan.add_shift(
        tmp_path, nid, CARD, {"kind": "person", "person_id": person, "before": "甲", "after": "乙"}, volume=vol
    )
    old = _read(tmp_path, nid, vol)
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(3), volume=vol)
    return old


def test_replace_plan_swaps_planned_chapters_and_keeps_a_snapshot(tmp_path, nid, vol, card, person):
    _replan_setup(tmp_path, nid, vol, person)
    got = _read(tmp_path, nid, vol)
    assert [c["task"] for c in got["chapters"]] == ["任务1", "任务2", "任务3"]
    # 作者手加的情节转折点留着（章被换掉后失去归属），规划产出的人物状态变化清掉
    assert [(s["kind"], s["content"], s["chapter_id"]) for s in got["shifts"]] == [("plot", "老转折", None)]
    assert got["endpoint"] == "逃进黑森林"
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == "replan"
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, CARD).snapshot["endpoint"] == "老终点"


def test_replan_twice_keeps_the_earliest_snapshot(tmp_path, nid, vol, card, person):
    old = _replan_setup(tmp_path, nid, vol, person)
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(4), volume=vol)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _read(tmp_path, nid, vol) == old


# ---- reject_card / restore_rejected ----


def test_reject_a_replan_restores_endpoint_chapters_and_shifts(tmp_path, nid, vol, card, person):
    old = _replan_setup(tmp_path, nid, vol, person)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _read(tmp_path, nid, vol) == old  # 连 id 都原样回来
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == ""
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, CARD).snapshot is None


def test_reject_a_replan_drops_a_person_change_whose_person_is_gone(tmp_path, nid, vol, card, person):
    _replan_setup(tmp_path, nid, vol, person)
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Person, person))
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert [s["kind"] for s in _read(tmp_path, nid, vol)["shifts"]] == ["plot"]


def test_reject_a_new_card_hides_it_and_keeps_everything(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", source="ai", pending="new", volume=vol)
    shifts = [{"kind": "plot", "chapter_no": 1, "content": "转"}]
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(3, shifts=shifts), volume=vol)
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == "new"  # 新卡规划不变成 replan
    before = _read(tmp_path, nid, vol)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert plan.read_cards(tmp_path, nid, volume=vol) == []
    assert _read(tmp_path, nid, vol) == before
    cardplan.restore_rejected(tmp_path, nid, CARD, volume=vol)
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == "new"
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [CARD]
    assert _read(tmp_path, nid, vol) == before


@pytest.mark.parametrize("pending", ["", "rejected"])
def test_reject_needs_a_pending_card(tmp_path, nid, vol, card, pending):
    with db.session(tmp_path, nid) as s:
        s.get(Card, CARD).pending = pending
    with pytest.raises(InvalidInput, match="已经认可或开始写"):
        cardplan.reject_card(tmp_path, nid, CARD, volume=vol)


@pytest.mark.parametrize("pending", ["", "new", "replan"])
def test_restore_needs_a_rejected_card(tmp_path, nid, vol, card, pending):
    with db.session(tmp_path, nid) as s:
        s.get(Card, CARD).pending = pending
    with pytest.raises(InvalidInput, match="不需要撤销"):
        cardplan.restore_rejected(tmp_path, nid, CARD, volume=vol)


def test_an_accepted_card_cannot_be_rejected_any_more(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", source="ai", pending="new", volume=vol)
    plan.accept_card(tmp_path, nid, CARD, volume=vol)
    with pytest.raises(InvalidInput, match="已经认可或开始写"):
        cardplan.reject_card(tmp_path, nid, CARD, volume=vol)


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
    assert "21 章" in planview.plan_warnings(_view(chapters=[_ch(n) for n in range(1, 22)]))[0]
    assert (
        planview.plan_warnings(_view(chapters=[_ch(1), _ch(2, end_state="")])) == []
    )  # 最后一章章末就是终点，空不算问题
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


# ---- 单元：规划落笔清掉旧单元，拒绝时先还原单元再还原章 ----


def _with_units(tmp_path, nid, vol):
    """卡里有 2 个单元、2 个待写章（各属一个单元），返回 (单元 id 列表, 章 id 列表)。"""
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(2), volume=vol)
    with db.session(tmp_path, nid) as s:
        specs = [{"name": "甲", "phase": "起"}, {"name": "乙", "functions": ["功能"]}]
        unit_ids = [u.id for u in units.replace_units(s, CARD, specs)]
    chapter_ids = [c["id"] for c in _read(tmp_path, nid, vol)["chapters"]]
    for chapter, unit in zip(chapter_ids, unit_ids):
        plan.update_chapter(tmp_path, nid, CARD, chapter, {"unit_id": unit}, volume=vol)
    with db.session(
        tmp_path, nid
    ) as s:  # 第一次规划把卡标成待采纳；要的是已采纳的普通卡，下一次规划才会存下带单元的快照
        card = s.get(Card, CARD)
        card.pending, card.snapshot = "", None
    return unit_ids, chapter_ids


def test_replace_plan_clears_the_old_units(tmp_path, nid, vol, card, person):
    _with_units(tmp_path, nid, vol)
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(3), volume=vol)
    with db.session(tmp_path, nid) as s:
        assert units.card_units(s, CARD) == []
        assert [c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == CARD))] == [None] * 3


def test_reject_a_replan_restores_units_before_chapters_with_their_ids_and_links(tmp_path, nid, vol, card, person):
    unit_ids, chapter_ids = _with_units(tmp_path, nid, vol)
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(3), volume=vol)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)  # 外键开着：章先于单元重建就会报错
    with db.session(tmp_path, nid) as s:
        rows = units.card_units(s, CARD)
        assert [(u.id, u.name, u.phase, u.functions) for u in rows] == [
            (unit_ids[0], "甲", "起", []),
            (unit_ids[1], "乙", "", ["功能"]),
        ]
        chapters = list(s.scalars(select(Chapter).where(Chapter.card_id == CARD).order_by(Chapter.position)))
        assert [(c.id, c.unit_id) for c in chapters] == list(zip(chapter_ids, unit_ids))


def test_a_snapshot_made_before_units_existed_still_restores(tmp_path, nid, vol, card, person):
    old = _replan_setup(tmp_path, nid, vol, person)
    with db.session(tmp_path, nid) as s:
        snap = dict(s.get(Card, CARD).snapshot)
        snap.pop("units")
        s.get(Card, CARD).snapshot = snap
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _read(tmp_path, nid, vol) == old


# ---- 单元、涉及的线、资源变化、新线候选、缺信息的问题、作者改过的格子 ----


def _full_plan(person, **over):
    """2 章 2 个单元；第 1 章用已确认的线「旧线」，第 2 章用新线候选「红祭司」；一条资源变化、一个问题。"""
    base = {
        "endpoint": "逃进黑森林",
        "units": [
            {
                "name": "起",
                "phase": "起",
                "functions": ["开线"],
                "secondary": ["一笔"],
                "lines": [{"name": "红祭司", "note": "单元里", "closes_line": False}],
            },
            {"name": "合", "phase": "", "functions": ["收尾"], "secondary": [], "lines": []},
        ],
        "chapters": [
            {
                "task": "入席",
                "end_state": "被怀疑",
                "unit": 1,
                "lines": [{"name": "旧线", "note": "推一下", "closes_line": False}],
            },
            {
                "task": "出逃",
                "end_state": "进森林",
                "unit": 2,
                "lines": [{"name": "红祭司", "note": "高背椅", "closes_line": False}],
            },
        ],
        "shifts": [],
        "planned_resources": [
            {"person_id": person, "resource": "钥匙", "kind": "获得", "chapter_no": 2, "note": "拿到"}
        ],
        "new_lines": [{"name": "红祭司", "role": "查清仪式"}],
        "questions": ["小队几个人？"],
    }
    return {**base, **over}


@pytest.fixture
def old_line(tmp_path, nid):
    return lines.create_line(tmp_path, nid, "旧线", "老作用")


def _card_row(tmp_path, nid, card_id=CARD):
    with db.session(tmp_path, nid) as s:
        row = s.get(Card, card_id)
        return {
            "candidates": list(row.candidate_lines),
            "planned": list(row.planned_resources),
            "questions": list(row.questions),
            "endpoint": row.endpoint,
        }


def _line_names(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return {line.name: (line.id, line.state) for line in s.scalars(select(Line))}


def test_replace_plan_writes_units_lines_resources_candidates_and_questions_in_one_go(
    tmp_path, nid, vol, card, person, old_line
):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    known = _line_names(tmp_path, nid)
    red, red_state = known["红祭司"]
    assert red_state == "pending"  # 新线候选一律待作者批准
    with db.session(tmp_path, nid) as s:
        rows = units.card_units(s, CARD)
        assert [(u.position, u.name, u.phase, u.functions, u.secondary) for u in rows] == [
            (1, "起", "起", ["开线"], ["一笔"]),
            (2, "合", "", ["收尾"], []),
        ]
        assert rows[0].lines == [{"line_id": red, "note": "单元里", "closes_line": False}]
        chapters = list(s.scalars(select(Chapter).where(Chapter.card_id == CARD).order_by(Chapter.position)))
        assert [c.unit_id for c in chapters] == [rows[0].id, rows[1].id]  # 先单元后章，每章有单元
        second_chapter = chapters[1].id
        assert chapters[0].lines == [{"line_id": old_line["id"], "note": "推一下", "closes_line": False}]
        assert chapters[1].lines == [{"line_id": red, "note": "高背椅", "closes_line": False}]
    got = _card_row(tmp_path, nid)
    assert got["candidates"] == [red]
    assert got["planned"] == [
        {"person_id": person, "resource": "钥匙", "kind": "获得", "chapter_id": second_chapter, "note": "拿到"}
    ]
    assert got["questions"] == [{"q": "小队几个人？", "a": ""}]  # 答案空＝待回答


def test_replace_plan_keeps_answered_questions_and_does_not_ask_twice(tmp_path, nid, vol, card, person, old_line):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Card, CARD).questions = [{"q": "小队几个人？", "a": "四个"}]
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person, questions=["小队几个人？", "新问题"]), volume=vol)
    assert _card_row(tmp_path, nid)["questions"] == [{"q": "小队几个人？", "a": "四个"}, {"q": "新问题", "a": ""}]


def test_replace_plan_rejects_a_line_name_that_is_neither_in_the_library_nor_a_candidate(
    tmp_path, nid, vol, card, person
):
    bad = _full_plan(person, new_lines=[])
    with pytest.raises(InvalidInput, match="不在线库里"):
        cardplan.replace_plan(tmp_path, nid, CARD, bad, volume=vol)
    assert _read(tmp_path, nid, vol)["chapters"] == [] and "红祭司" not in _line_names(tmp_path, nid)  # 整个事务回滚


def test_replan_removes_candidate_lines_nobody_touched_and_their_references(tmp_path, nid, vol, card, person, old_line):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    assert "红祭司" in _line_names(tmp_path, nid)
    cardplan.replace_plan(
        tmp_path,
        nid,
        CARD,
        _full_plan(
            person,
            new_lines=[],
            units=[],
            planned_resources=[],
            chapters=[{"task": "a", "end_state": "b", "lines": []}, {"task": "c", "end_state": "d"}],
        ),
        volume=vol,
    )
    assert "红祭司" not in _line_names(tmp_path, nid)
    assert _card_row(tmp_path, nid)["candidates"] == []


def test_replan_keeps_a_candidate_that_was_adopted_or_has_records(tmp_path, nid, vol, card, person, old_line):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    red = _line_names(tmp_path, nid)["红祭司"][0]
    lines.accept(tmp_path, nid, red)  # 作者批准了
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(2), volume=vol)
    assert _line_names(tmp_path, nid)["红祭司"] == (red, "")
    assert _card_row(tmp_path, nid)["candidates"] == []  # 不再是这张卡的候选了

    cardplan.replace_plan(
        tmp_path,
        nid,
        CARD,
        _full_plan(
            person,
            new_lines=[{"name": "蓝祭司", "role": "x"}],
            units=[],
            chapters=[
                {"task": "a", "end_state": "b", "lines": [{"name": "蓝祭司", "note": "", "closes_line": False}]},
                {"task": "c", "end_state": "d"},
            ],
        ),
        volume=vol,
    )
    blue = _line_names(tmp_path, nid)["蓝祭司"][0]
    lines.add_record(tmp_path, nid, blue, "原文", state="pending")  # 已经有记录
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(2), volume=vol)
    assert "蓝祭司" in _line_names(tmp_path, nid)


def test_a_same_name_pending_line_from_another_card_is_reused_and_not_deleted_while_shared(
    tmp_path, nid, vol, card, person, old_line
):
    other = fake_id("other")
    plan.add_card(tmp_path, nid, other, "", "# 另一张\n正文", volume=vol)
    cardplan.replace_plan(tmp_path, nid, other, _full_plan(person), volume=vol)
    red = _line_names(tmp_path, nid)["红祭司"][0]
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    assert _line_names(tmp_path, nid)["红祭司"][0] == red and _card_row(tmp_path, nid)["candidates"] == [red]  # 复用
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(2), volume=vol)  # 这张卡换了规划，另一张卡还在用它
    assert _line_names(tmp_path, nid)["红祭司"][0] == red
    with db.session(tmp_path, nid) as s:
        assert [c.lines for c in s.scalars(select(Chapter).where(Chapter.card_id == other).order_by(Chapter.position))][
            1
        ] == [{"line_id": red, "note": "高背椅", "closes_line": False}]


def test_rejecting_a_replan_restores_units_planned_resources_and_candidates_of_the_old_plan(
    tmp_path, nid, vol, card, person, old_line
):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    red = _line_names(tmp_path, nid)["红祭司"][0]
    lines.accept(tmp_path, nid, red)  # 老规划的候选线被批准了，所以重新规划后还在
    with db.session(tmp_path, nid) as s:
        s.get(Card, CARD).candidate_lines = [red]
        s.get(Card, CARD).pending, s.get(Card, CARD).snapshot = "", None
    before = _read(tmp_path, nid, vol)
    before_card = _card_row(tmp_path, nid)

    cardplan.replace_plan(
        tmp_path,
        nid,
        CARD,
        _plan(3, new_lines=[{"name": "蓝祭司", "role": "y"}], planned_resources=[]),
        volume=vol,
    )
    assert "蓝祭司" in _line_names(tmp_path, nid) and _card_row(tmp_path, nid)["planned"] == []

    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert "蓝祭司" not in _line_names(tmp_path, nid)  # 被拒绝的这份规划的候选线被清
    after = _read(tmp_path, nid, vol)
    assert [c["task"] for c in after["chapters"]] == ["入席", "出逃"]
    assert _card_row(tmp_path, nid)["planned"] == before_card["planned"]
    assert _card_row(tmp_path, nid)["candidates"] == []  # 老规划的候选线已被作者批准，不再算候选
    assert after["endpoint"] == before["endpoint"]
    with db.session(tmp_path, nid) as s:
        assert [u.name for u in units.card_units(s, CARD)] == ["起", "合"]
        assert all(c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == CARD)))


def test_rejecting_a_replan_drops_references_to_old_candidates_that_the_replan_removed(
    tmp_path, nid, vol, card, person, old_line
):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    with db.session(tmp_path, nid) as s:  # 把第一次规划当作已采纳的普通卡
        s.get(Card, CARD).pending, s.get(Card, CARD).snapshot = "", None
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(2), volume=vol)  # 老候选线没人动，被清掉
    assert "红祭司" not in _line_names(tmp_path, nid)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)  # 还原老规划，指着已删线的引用不留
    with db.session(tmp_path, nid) as s:
        chapters = list(s.scalars(select(Chapter).where(Chapter.card_id == CARD).order_by(Chapter.position)))
        assert chapters[1].lines == [] and chapters[0].lines[0]["line_id"] == old_line["id"]
        assert units.card_units(s, CARD)[0].lines == []
    assert _card_row(tmp_path, nid)["candidates"] == []


def test_rejecting_a_new_card_removes_its_untouched_candidate_lines(tmp_path, nid, vol, person, old_line):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", pending="new", volume=vol)
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    assert "红祭司" in _line_names(tmp_path, nid)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert "红祭司" not in _line_names(tmp_path, nid) and "旧线" in _line_names(tmp_path, nid)


def test_planning_does_not_overwrite_an_endpoint_the_author_changed(tmp_path, nid, vol, card, person, old_line):
    plan.set_card_endpoint(tmp_path, nid, CARD, "作者的终点", volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, CARD).touched == ["endpoint"]
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person, endpoint="AI 的终点"), volume=vol)
    assert _read(tmp_path, nid, vol)["endpoint"] == "作者的终点"
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _read(tmp_path, nid, vol)["endpoint"] == "作者的终点"


def test_an_endpoint_changed_by_ai_is_not_marked_as_touched_and_planning_replaces_it(
    tmp_path, nid, vol, card, person, old_line
):
    plan.set_card_endpoint(tmp_path, nid, CARD, "AI 按批注改的", volume=vol, by_author=False)
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person, endpoint="新终点"), volume=vol)
    assert _read(tmp_path, nid, vol)["endpoint"] == "新终点"
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, CARD).touched == []


def test_replan_keeps_an_authors_plot_shift_and_reject_relinks_it_to_the_restored_chapter(
    tmp_path, nid, vol, card, person
):
    old = _replan_setup(tmp_path, nid, vol, person)
    [kept] = [s for s in _read(tmp_path, nid, vol)["shifts"] if s["kind"] == "plot"]
    assert kept["content"] == "老转折" and kept["chapter_id"] is None  # 留着，章被换掉后只是失去归属
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    got = _read(tmp_path, nid, vol)
    assert got == old  # 没有重复，接回了原来的章；被清掉的人物状态变化也回来了
    assert [s["kind"] for s in got["shifts"]] == ["plot", "person"] and got["shifts"][0]["chapter_id"] is not None


def test_read_plan_shows_planned_resources_with_names_and_chapter_numbers(tmp_path, nid, vol, card, person, old_line):
    cardplan.replace_plan(tmp_path, nid, CARD, _full_plan(person), volume=vol)
    got = cardplan.read_plan(tmp_path, nid, CARD, volume=vol)
    chapter_two = got["chapters"][1]
    assert got["planned_resources"] == [
        {
            "person": "罗兰",
            "resource": "钥匙",
            "kind": "获得",
            "chapter_id": chapter_two["id"],
            "position": 2,
            "note": "拿到",
        }
    ]
    with db.session(tmp_path, nid) as s:
        s.get(Person, person).name = "改名"
    assert cardplan.read_plan(tmp_path, nid, CARD, volume=vol)["planned_resources"][0]["person"] == "改名"
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Person, person))
    assert cardplan.read_plan(tmp_path, nid, CARD, volume=vol)["planned_resources"] == []  # 人物没了就跳过


def test_replace_plan_saves_chapter_switches_and_read_plan_returns_them(tmp_path, nid, vol, card):
    chapters = [{"task": "甲", "end_state": "乙", "switches": ["打斗戏", "谈判戏"]}, {"task": "丙", "end_state": "丁"}]
    cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)
    assert [c["switches"] for c in _read(tmp_path, nid, vol)["chapters"]] == [["打斗戏", "谈判戏"], []]


def test_replace_plan_rejects_a_switch_name_that_is_not_in_the_list(tmp_path, nid, vol, card):
    chapters = [{"task": "甲", "end_state": "乙", "switches": ["不存在的戏"]}]
    with pytest.raises(InvalidInput):
        cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)


# ---- 新线候选的标记；规划里的伏笔挂线按线名写 ----


def test_replace_plan_stores_candidate_marks_on_the_pending_line_and_accepting_drops_a_second_main(
    tmp_path, nid, vol, card
):
    lines.create_line(tmp_path, nid, "旧主线", "作用", is_main=True)
    cardplan.replace_plan(
        tmp_path,
        nid,
        CARD,
        _plan(
            new_lines=[
                {"name": "候选", "role": "到哪里", "is_main": True, "is_long": True, "people_note": "两人和好"},
                {"name": "没标记的候选", "role": "x"},
            ]
        ),
        volume=vol,
    )
    got = {x["name"]: x for x in lines.list_lines(tmp_path, nid)}
    assert (got["候选"]["state"], got["候选"]["is_main"], got["候选"]["is_long"]) == ("pending", True, True)
    assert got["候选"]["people_note"] == "两人和好"
    assert got["旧主线"]["is_main"] is True  # 候选待确认时不抢主线
    assert (got["没标记的候选"]["is_main"], got["没标记的候选"]["main_impact"]) == (False, "")
    lines.accept(tmp_path, nid, got["候选"]["id"])
    after = {x["name"]: x for x in lines.list_lines(tmp_path, nid)}
    assert (after["候选"]["is_main"], after["候选"]["is_long"], after["旧主线"]["is_main"]) == (False, True, True)


def test_replace_plan_resolves_seed_line_names_for_confirmed_and_candidate_lines(tmp_path, nid, vol, card):
    confirmed = lines.create_line(tmp_path, nid, "旧线", "作用")
    seeds_spec = {
        "plant": [
            {"what": "挂旧线", "plan_close": "", "line": "旧线"},
            {"what": "挂候选", "plan_close": "第三章", "line": "候选线"},
            {"what": "不挂线", "plan_close": "", "line": None},
        ],
        "close": [],
    }
    data = _plan(2, new_lines=[{"name": "候选线", "role": "x"}])
    data["chapters"][0]["seeds"] = seeds_spec
    cardplan.replace_plan(tmp_path, nid, CARD, data, volume=vol)
    candidate = next(x for x in lines.list_lines(tmp_path, nid) if x["name"] == "候选线")
    got = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    assert got["挂旧线"]["line_id"] == confirmed["id"]
    assert got["挂候选"]["line_id"] == candidate["id"] and got["挂候选"]["plan_close"] == "第三章"
    assert got["不挂线"]["line_id"] is None


def test_replace_plan_refuses_a_seed_on_an_unknown_line_and_writes_nothing(tmp_path, nid, vol, card):
    data = _plan(2)
    data["chapters"][0]["seeds"] = {"plant": [{"what": "猎枪", "plan_close": "", "line": "不存在"}], "close": []}
    with pytest.raises(InvalidInput, match="不在线库里"):
        cardplan.replace_plan(tmp_path, nid, CARD, data, volume=vol)
    assert seeds.list_seeds(tmp_path, nid) == []
    assert _read(tmp_path, nid, vol)["chapters"] == []


# ---- 张力分 ----


def test_replace_plan_saves_each_chapters_tension_and_an_unwritten_one_is_zero(tmp_path, nid, vol, card):
    chapters = [{"task": "甲", "end_state": "乙", "tension": 2}, {"task": "丙", "end_state": "丁", "tension": 5}]
    chapters.append({"task": "戊", "end_state": "己"})
    cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)
    assert [c["tension"] for c in _read(tmp_path, nid, vol)["chapters"]] == [2, 5, 0]


@pytest.mark.parametrize("bad", [True, 6, -1, "高"])
def test_replace_plan_rejects_a_bad_tension_and_writes_nothing(tmp_path, nid, vol, card, bad):
    chapters = [{"task": "甲", "end_state": "乙", "tension": bad}]
    with pytest.raises(InvalidInput):
        cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)
    assert _read(tmp_path, nid, vol)["chapters"] == []


def test_reject_a_replan_restores_the_old_chapters_tension(tmp_path, nid, vol, card):
    first = plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol, task="老任务")
    plan.update_chapter(tmp_path, nid, CARD, first["id"], {"tension": 4}, volume=vol)
    old = _read(tmp_path, nid, vol)
    cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "新终点", **_with_tension([1, 2])}, volume=vol)
    assert [c["tension"] for c in _read(tmp_path, nid, vol)["chapters"]] == [1, 2]
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _read(tmp_path, nid, vol) == old and old["chapters"][0]["tension"] == 4


def _with_tension(scores) -> dict:
    return {"chapters": [{"task": f"任务{n}", "end_state": f"章末{n}", "tension": x} for n, x in enumerate(scores, 1)]}


def test_replace_plan_keeps_the_stored_tension_of_a_reused_chapter_and_ignores_the_models(tmp_path, nid, vol, card):
    first = plan.add_planned_chapter(tmp_path, nid, CARD, volume=vol, task="老任务")
    plan.update_chapter(tmp_path, nid, CARD, first["id"], {"tension": 4}, volume=vol)
    chapters = [{"reuse": 1, "tension": 1}, {"task": "新", "end_state": "新章末", "tension": 2}]
    cardplan.replace_plan(tmp_path, nid, CARD, {"endpoint": "终", "chapters": chapters}, volume=vol)
    got = _read(tmp_path, nid, vol)["chapters"]
    assert [(c["id"], c["tension"]) for c in got][0] == (first["id"], 4) and got[1]["tension"] == 2


# ---- 信息账本 ----


@pytest.fixture
def truth(tmp_path, nid):
    """书里有一条参照线：信息账本因此启用。"""
    return lines.create_line(tmp_path, nid, "真相", "调包案的真相", is_reference=True)["id"]


def _knowing(fact, who):
    return {"fact": fact, "who": who}


def _ledger_plan(*per_chapter, **extra) -> dict:
    """每章一个 [(事实, 谁)] 列表（没有这项的章写 None）。"""
    chapters = [
        {"task": f"任务{n}", "end_state": f"章末{n}", **({} if k is None else {"knowings": [_knowing(*x) for x in k]})}
        for n, k in enumerate(per_chapter, 1)
    ]
    return {"endpoint": "终", "chapters": chapters, **extra}


def _facts(tmp_path, nid):
    """{事实: [(谁, 第几章, 是否确认)]}，章位置按章序数。"""
    got = ledger.list_ledger(tmp_path, nid)["facts"]
    return {
        f["text"]: [(k["who"], k["chapter_label"].rsplit("·", 1)[-1], k["done"]) for k in f["knowings"]] for f in got
    }


def _counts(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return len(s.scalars(select(Fact.id)).all()), len(s.scalars(select(Knowing.id)).all())


def test_replace_plan_ledger_registers_each_fact_once_and_the_first_chapter_to_know_it_wins(
    tmp_path, nid, vol, card, truth
):
    per = [[("账本被调包", "读者")], [("账本被调包", "读者"), ("账本被调包", "罗兰")], None]
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan(*per), volume=vol)
    assert _facts(tmp_path, nid) == {"账本被调包": [("读者", "第 1 章", False), ("罗兰", "第 2 章", False)]}
    assert _counts(tmp_path, nid) == (1, 2)


def test_replace_plan_ledger_is_ignored_without_a_reference_line(tmp_path, nid, vol, card):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("账本被调包", "读者")], None), volume=vol)
    assert _counts(tmp_path, nid) == (0, 0)
    assert ledger.list_ledger(tmp_path, nid) == {"facts": []}


def test_replace_plan_ledger_matches_a_fact_by_its_text_and_drops_facts_nobody_knows_any_more(
    tmp_path, nid, vol, card, truth
):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], [("乙", "读者")]), volume=vol)
    with db.session(tmp_path, nid) as s:
        fact_a = s.scalar(select(Fact.id).where(Fact.text == "甲"))
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "罗兰")], None), volume=vol)
    assert _facts(tmp_path, nid) == {"甲": [("罗兰", "第 1 章", False)]}  # 乙没人知道了，被清掉
    with db.session(tmp_path, nid) as s:
        assert s.scalar(select(Fact.id).where(Fact.text == "甲")) == fact_a  # 同一句话还是同一件事实
    assert _counts(tmp_path, nid) == (1, 1)


def test_replace_plan_ledger_keeps_the_entries_of_a_reused_chapter_and_a_confirmed_one_is_not_touched(
    tmp_path, nid, vol, card, truth
):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], [("乙", "读者")]), volume=vol)
    first = _read(tmp_path, nid, vol)["chapters"][0]["id"]
    with db.session(tmp_path, nid) as s:
        ledger.mark_done(s, first, [_knowing("甲", "读者")])
    replan = _ledger_plan(None, [("甲", "读者"), ("丙", "罗兰")])
    replan["chapters"][0] = {"reuse": 1}  # 沿用第 1 章：它名下的条目原样留着
    cardplan.replace_plan(tmp_path, nid, CARD, replan, volume=vol)
    assert _facts(tmp_path, nid) == {"甲": [("读者", "第 1 章", True)], "丙": [("罗兰", "第 2 章", False)]}


def test_deleting_a_planned_chapter_deletes_the_entries_that_know_it_through_the_cascade(
    tmp_path, nid, vol, card, truth
):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], [("乙", "读者")]), volume=vol)
    second = _read(tmp_path, nid, vol)["chapters"][1]["id"]
    plan.delete_chapter(tmp_path, nid, vol, CARD, second)
    assert _facts(tmp_path, nid) == {"甲": [("读者", "第 1 章", False)]}
    assert _counts(tmp_path, nid)[1] == 1


def test_reject_a_replan_ledger_brings_back_the_old_facts_and_entries_and_drops_the_new_ones(
    tmp_path, nid, vol, card, truth
):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], [("乙", "罗兰")]), volume=vol)
    plan.accept_card(tmp_path, nid, CARD, volume=vol)  # 认可后再重新规划才有快照可还原
    before = _facts(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        old_ids = {f.text: f.id for f in s.scalars(select(Fact))}
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("丙", "读者")], None), volume=vol)
    assert set(_facts(tmp_path, nid)) == {"丙"}
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _facts(tmp_path, nid) == before
    with db.session(tmp_path, nid) as s:
        assert {f.text: f.id for f in s.scalars(select(Fact))} == old_ids
    assert _counts(tmp_path, nid) == (2, 2)


def test_reject_a_replan_ledger_leaves_the_entries_of_a_reused_chapter_alone(tmp_path, nid, vol, card, truth):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], [("乙", "读者")]), volume=vol)
    plan.accept_card(tmp_path, nid, CARD, volume=vol)
    before = _facts(tmp_path, nid)
    replan = _ledger_plan(None, [("丙", "罗兰")])
    replan["chapters"][0] = {"reuse": 1}
    cardplan.replace_plan(tmp_path, nid, CARD, replan, volume=vol)
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert _facts(tmp_path, nid) == before


def test_reject_a_replan_from_an_old_snapshot_without_a_ledger_part_still_works(tmp_path, nid, vol, card, truth):
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("甲", "读者")], None), volume=vol)
    plan.accept_card(tmp_path, nid, CARD, volume=vol)
    cardplan.replace_plan(tmp_path, nid, CARD, _ledger_plan([("乙", "读者")], None), volume=vol)
    with db.session(tmp_path, nid) as s:
        del s.get(Card, CARD).snapshot["ledger"]
        s.get(Card, CARD).snapshot = dict(s.get(Card, CARD).snapshot)  # 让 JSON 列知道变了
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    assert plan.read_card(tmp_path, nid, CARD, volume=vol)["pending"] == ""
