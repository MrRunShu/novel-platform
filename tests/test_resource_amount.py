"""资源的数量：不单存，是已确认变化的增减量（delta）之和；任何时候累计都不能小于 0。"""

import pytest
from conftest import fake_id

from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.planning import plan_card
from novel_platform.storage import db, lines, novels, plan, resources
from novel_platform.storage.models import Faction, Person

PER = fake_id("per")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    with db.session(tmp_path, novel_id) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=PER, faction_id=fake_id("fac"), position=1, name="罗兰"))
    return novel_id


def _cash(tmp_path, nid):
    res = resources.add_resource(tmp_path, nid, PER, "现金", unit="镑")
    resources.add_change(tmp_path, nid, res["id"], "获得", delta=2962)
    return res["id"]


def _sheet_resource(tmp_path, nid, name="现金"):
    return next(r for r in resources.read_person_sheet(tmp_path, nid, PER)["resources"] if r["name"] == name)


def _two_chapters(tmp_path, nid):
    vol = plan.first_volume(tmp_path, nid)
    card = fake_id("card")
    plan.add_card(tmp_path, nid, card, "", "# 卡\n正文", volume=vol)
    return [plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"] for _ in range(2)]


def test_amount_is_the_sum_of_confirmed_deltas(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    resources.add_change(tmp_path, nid, rid, "使用", delta=-53)
    row = _sheet_resource(tmp_path, nid)
    assert (row["amount"], row["unit"], row["status"]) == (2909, "镑", "持有")
    assert [c.get("delta") for c in row["changes"]] == [2962, -53]


def test_pending_deltas_do_not_count_until_accepted(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    pending = resources.add_change(tmp_path, nid, rid, "使用", delta=-100, state=lines.PENDING)
    assert _sheet_resource(tmp_path, nid)["amount"] == 2962
    resources.accept(tmp_path, nid, pending["id"])
    assert _sheet_resource(tmp_path, nid)["amount"] == 2862


def test_a_resource_without_delta_has_no_amount_and_no_unit_key(tmp_path, nid):
    res = resources.add_resource(tmp_path, nid, PER, "魔镜")
    resources.add_change(tmp_path, nid, res["id"], "获得")
    row = _sheet_resource(tmp_path, nid, "魔镜")
    assert "amount" not in row and "unit" not in row and "delta" not in row["changes"][0]


def test_spending_more_than_held_is_rejected_and_nothing_changes(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    resources.add_change(tmp_path, nid, rid, "使用", delta=-53)
    with pytest.raises(InvalidInput, match="不能小于 0"):
        resources.add_change(tmp_path, nid, rid, "使用", delta=-3000)
    row = _sheet_resource(tmp_path, nid)
    assert row["amount"] == 2909 and len(row["changes"]) == 2


def test_editing_a_delta_that_would_go_negative_is_rejected(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    spend = resources.add_change(tmp_path, nid, rid, "使用", delta=-53)
    first = _sheet_resource(tmp_path, nid)["changes"][0]
    with pytest.raises(InvalidInput):
        resources.edit_change(tmp_path, nid, first["id"], {"delta": 10})
    resources.edit_change(tmp_path, nid, spend["id"], {"delta": None})
    assert _sheet_resource(tmp_path, nid)["amount"] == 2962
    for bad in ("5", True, float("nan")):
        with pytest.raises(InvalidInput):
            resources.edit_change(tmp_path, nid, spend["id"], {"delta": bad})


def test_accepting_a_pending_change_that_would_go_negative_is_rejected(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    pending = resources.add_change(tmp_path, nid, rid, "使用", delta=-3000, state=lines.PENDING)
    with pytest.raises(InvalidInput):
        resources.accept(tmp_path, nid, pending["id"])
    row = _sheet_resource(tmp_path, nid)
    assert row["amount"] == 2962
    assert [c["state"] for c in row["changes"]] == ["", lines.PENDING]  # 仍待确认


def test_deleting_a_change_that_a_later_one_depends_on_is_rejected(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    resources.add_change(tmp_path, nid, rid, "使用", delta=-53)
    first, last = _sheet_resource(tmp_path, nid)["changes"]
    with pytest.raises(InvalidInput):
        resources.delete_change(tmp_path, nid, first["id"])
    assert _sheet_resource(tmp_path, nid)["amount"] == 2909
    resources.delete_change(tmp_path, nid, last["id"])
    assert _sheet_resource(tmp_path, nid)["amount"] == 2962


def test_inserting_a_spend_into_an_earlier_chapter_is_rejected(tmp_path, nid):
    ch1, ch2 = _two_chapters(tmp_path, nid)
    res = resources.add_resource(tmp_path, nid, PER, "现金", unit="镑")
    resources.add_change(tmp_path, nid, res["id"], "获得", delta=100, chapter_id=ch2)
    with pytest.raises(InvalidInput):  # 第 1 章那时还没有这笔钱
        resources.add_change(tmp_path, nid, res["id"], "使用", delta=-50, chapter_id=ch1)
    resources.add_change(tmp_path, nid, res["id"], "使用", delta=-50, chapter_id=ch2)
    assert _sheet_resource(tmp_path, nid)["amount"] == 50


def test_amount_for_a_chapter_only_counts_earlier_changes(tmp_path, nid):
    ch1, ch2 = _two_chapters(tmp_path, nid)
    res = resources.add_resource(tmp_path, nid, PER, "现金", unit="镑")
    resources.add_change(tmp_path, nid, res["id"], "获得", delta=100, chapter_id=ch1)
    resources.add_change(tmp_path, nid, res["id"], "使用", delta=-40, chapter_id=ch2)
    planned = [{"person_id": PER, "resource": "现金", "kind": "使用", "chapter_id": ch2}]
    [item] = resources.chapter_resources(tmp_path, nid, planned)
    assert (item["amount"], item["unit"]) == (100, "镑")


def test_people_lines_show_the_amount_and_stay_unchanged_without_one(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    resources.add_change(tmp_path, nid, rid, "使用", delta=-53)
    resources.add_resource(tmp_path, nid, PER, "魔镜")
    details = plan_card._people_details(tmp_path, nid, PER)
    text = context._people_lines([{"label": "罗兰", "text": "商人。", **details}])
    assert "现金［现在：持有，2909镑］" in text
    assert "魔镜［现在：持有］" in text


def test_resources_text_shows_the_amount(tmp_path, nid):
    row = {
        "person": "罗兰",
        "resource": "现金",
        "status": "持有",
        "amount": 2909,
        "unit": "镑",
        "kind": "使用",
        "note": "",
    }
    assert context._resources_text([row]) == "- 罗兰：现金（现在：持有，2909镑）；本章计划：使用"
    del row["amount"], row["unit"]
    assert context._resources_text([row]) == "- 罗兰：现金（现在：持有）；本章计划：使用"


def test_deleting_a_chapter_does_not_lock_the_resource(tmp_path, nid):
    ch1, ch2 = _two_chapters(tmp_path, nid)
    res = resources.add_resource(tmp_path, nid, PER, "现金", unit="镑")
    resources.add_change(tmp_path, nid, res["id"], "获得", delta=100, chapter_id=ch1)
    resources.add_change(tmp_path, nid, res["id"], "使用", delta=-80, chapter_id=ch2)
    vol = plan.first_volume(tmp_path, nid)
    [card] = [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)]
    plan.delete_chapter(tmp_path, nid, vol, card, ch2)  # 那条"使用"的章没了，变成没有位置
    assert _sheet_resource(tmp_path, nid)["amount"] == 20
    resources.add_change(tmp_path, nid, res["id"], "使用", delta=-10)  # 仍能正常记
    assert _sheet_resource(tmp_path, nid)["amount"] == 10
    with pytest.raises(InvalidInput):  # 总数仍不能小于 0
        resources.add_change(tmp_path, nid, res["id"], "使用", delta=-50)
    with pytest.raises(InvalidInput):  # 有位置的那条之后的累计也仍受保护
        resources.add_change(tmp_path, nid, res["id"], "使用", delta=-15, chapter_id=ch1)


def test_delta_must_be_a_finite_number(tmp_path, nid):
    for bad in (10**400, True, float("inf"), float("-inf"), float("nan"), "5", 0, 0.0):
        with pytest.raises(InvalidInput):
            resources._check_delta(bad)
    assert resources._check_delta(2962) == 2962.0
    assert resources._check_delta(-53.5) == -53.5
    assert resources._check_delta(None) is None


def test_chat_person_page_shows_amount_and_deltas_only_when_recorded(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    resources.add_change(tmp_path, nid, rid, "使用", delta=-53.5, note="买药")
    mirror = resources.add_resource(tmp_path, nid, PER, "魔镜")
    resources.add_change(tmp_path, nid, mirror["id"], "获得", note="拾得")
    text = context.person_sheet_text("罗兰", resources.read_person_sheet(tmp_path, nid, PER))
    assert "- 现金（持有，2908.5镑）" in text
    assert "获得（" in text and "+2962镑" in text and "-53.5镑：买药" in text
    assert "- 魔镜（持有）；获得（章已删）：拾得" in text


def test_spending_part_of_a_counted_resource_keeps_it_held(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    assert resources.add_change(tmp_path, nid, rid, "消耗", delta=-962)["result"] == "持有"
    assert resources.add_change(tmp_path, nid, rid, "使用", delta=-1000)["result"] == "持有"
    assert _sheet_resource(tmp_path, nid)["status"] == "持有"
    assert resources.add_change(tmp_path, nid, rid, "消耗", delta=-1000)["result"] == "已用完"  # 归零才算用完
    assert _sheet_resource(tmp_path, nid)["status"] == "已用完"


def test_a_spend_without_delta_on_a_counted_resource_follows_the_remaining_amount(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    assert resources.add_change(tmp_path, nid, rid, "消耗")["result"] == "持有"  # 之前已有数量，还剩 2962


def test_a_resource_without_amount_keeps_the_old_default_for_spending(tmp_path, nid):
    res = resources.add_resource(tmp_path, nid, PER, "魔镜")
    assert resources.add_change(tmp_path, nid, res["id"], "消耗")["result"] == "已用完"


def test_editing_a_change_back_to_the_default_result_uses_the_remaining_amount(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    change = resources.add_change(tmp_path, nid, rid, "消耗", delta=-100, result="花掉了")
    assert resources.edit_change(tmp_path, nid, change["id"], {"result": ""})["result"] == "持有"


def test_going_negative_says_where_and_how_far(tmp_path, nid):
    ch1, ch2 = _two_chapters(tmp_path, nid)
    rid = resources.add_resource(tmp_path, nid, PER, "现金")["id"]
    resources.add_change(tmp_path, nid, rid, "获得", delta=3500, chapter_id=ch2)
    with pytest.raises(InvalidInput, match=r"记到「第 1 章」时累计数量会变成 -3000"):
        resources.add_change(tmp_path, nid, rid, "使用", delta=-3000, chapter_id=ch1)


def test_going_negative_without_a_place_says_the_final_total(tmp_path, nid):
    rid = _cash(tmp_path, nid)
    with pytest.raises(InvalidInput, match=r"最后累计数量会变成 -38"):
        resources.add_change(tmp_path, nid, rid, "使用", delta=-3000)
