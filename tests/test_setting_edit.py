"""设定的写入：种类、条目、小规则、人物和他的各项、变化，以及待确认的收下和拒绝。"""

import builders
import pytest

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    abilities,
    chapterstore,
    characters,
    entries,
    ids,
    kinds,
    novels,
    setting_changes,
    setting_edit,
    setting_history,
    setting_view,
    timeline,
    turns,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import SettingChange
from novel_platform.storage.setting_changes import OPENING, UNSET
from novel_platform.storage.setting_view import AUTHOR, WRITE
from novel_platform.storage.timeline import LATEST


@pytest.fixture
def nid(tmp_path):
    return builders.book(tmp_path)


@pytest.fixture
def do(tmp_path, nid):
    """在一个事务里跑一个收 Session 的函数。"""

    def run(function, *args, **kwargs):
        with novels.session(tmp_path, nid) as s:
            return function(s, *args, **kwargs)

    return run


def _one(do, ref, who=AUTHOR, moment=LATEST) -> dict | None:
    return next(iter(do(setting_view.read, who, moment).full([ref])), None)


def _chapters(root, nid, count) -> list[str]:
    card = builders.card(root, nid)
    return [builders.chapter(root, nid, card) for _ in range(count)]


# ---- 种类 ----


def test_a_new_book_has_the_nine_built_in_kinds_that_cannot_be_changed(do):
    listed = do(kinds.list_kinds)
    assert [k["name"] for k in listed] == [b.name for b in kinds.BUILTIN.values()]
    assert len(listed) == 9 and all(k["builtin"] for k in listed)
    for act in (lambda s: kinds.edit(s, kinds.PLACE, "地方", ""), lambda s: kinds.delete(s, kinds.PLACE)):
        with pytest.raises(InvalidInput):
            do(act)


def test_the_author_adds_renames_and_deletes_a_kind(tmp_path, nid, do):
    made = do(kinds.create, "菜谱", "吃的", "slip")
    do(kinds.edit, made, "食谱", "吃的喝的")
    last = do(kinds.list_kinds)[-1]
    assert (last["name"], last["purpose"], last["card_style"], last["initial"], last["builtin"]) == (
        "食谱", "吃的喝的", "slip", "食", False,
    )  # fmt: skip
    dish = builders.entry(tmp_path, nid, made, "鱼汤")
    with pytest.raises(InvalidInput, match="1 条"):
        do(kinds.delete, made)
    do(kinds.delete, made, with_entries=True)
    assert _one(do, dish) is None and len(do(kinds.list_kinds)) == 9


@pytest.mark.parametrize("args", [("地点",), ("",), ("新的", "", "fac"), ("新的", "", "不存在")])
def test_a_kind_needs_its_own_name_and_a_known_card_style(do, args):
    with pytest.raises(InvalidInput):
        do(kinds.create, *args)


# ---- 条目、小规则 ----


@pytest.mark.parametrize(
    "cells",
    [{"name": ""}, {"name": "字" * 61}, {"tags": "不是列表"}, {"links": ["entry:" + "0" * 12]}, {"nope": "没有这一栏"}],
)
def test_bad_cells_are_refused_and_nothing_is_stored(do, cells):
    with pytest.raises((InvalidInput, NotFound)):
        do(entries.create, kinds.PLACE, **{"name": "镇", **cells})
    assert do(setting_view.read, AUTHOR, LATEST).entries == []


def test_rules_are_added_changed_and_confirmed_one_by_one(tmp_path, nid, do):
    town = builders.entry(tmp_path, nid, kinds.PLACE, rules=["一"])
    first, second = (do(entries.add_rule, town[6:], t, pending=True) for t in ("二", "三"))
    do(setting_edit.accept, first)
    do(setting_edit.reject, second)
    assert [(r["text"], "pending" in r) for r in _one(do, town)["rules"]] == [("一", False), ("二", False)]
    do(entries.edit_rule, first, "二改")
    do(entries.delete_rule, _one(do, town)["rules"][0]["id"])
    assert [r["text"] for r in _one(do, town)["rules"]] == ["二改"]


# ---- AI 改、作者点头 ----


def _town(root, nid) -> str:
    return builders.entry(root, nid, kinds.PLACE, "旧名", intro="旧样子", rules=["留着的", "要删的"], tags=["旧"])


def test_refusing_an_ai_edit_puts_back_the_entry_as_it_was_even_after_two_edits(tmp_path, nid, do):
    town = _town(tmp_path, nid)
    before = _one(do, town)
    do(setting_edit.propose, town, {"name": "新名", "tags": []}, rules=["留着的", "新加的"])
    kept = _one(do, town)["rules"][0]["id"]
    assert kept == before["rules"][0]["id"]
    do(setting_edit.propose, town, {"intro": "又改"})
    shown = _one(do, town)
    assert (shown["name"], shown["intro"], shown["pending"]) == ("新名", "又改", True)
    assert [r["text"] for r in shown["rules"]] == ["留着的", "新加的"]
    do(setting_edit.reject, town[6:])
    assert _one(do, town) == before


def test_accepting_an_ai_edit_keeps_it(tmp_path, nid, do):
    town = _town(tmp_path, nid)
    do(setting_edit.propose, town, {"intro": "新样子"})
    do(setting_edit.accept, town[6:])
    shown = _one(do, town)
    assert (shown["intro"], shown["prev"], "pending" in shown) == ("新样子", None, False)
    with pytest.raises(InvalidInput):
        do(setting_edit.accept, town[6:])


def test_the_author_only_takes_the_cells_he_touched_of_an_ai_edit(tmp_path, nid, do):
    town = _town(tmp_path, nid)
    do(setting_edit.propose, town, {"intro": "AI 的", "tags": ["冷"]}, rules=["AI 的规则"])
    do(setting_edit.edit, town, {"name": "作者的", "intro": "作者的介绍"})
    do(entries.add_rule, town[6:], "作者的规则")
    seen = _one(do, town, WRITE, timeline.OPENING)  # 标签还等着，写章看不到；他改的看得到
    assert (seen["name"], seen["intro"], seen["tags"]) == ("作者的", "作者的介绍", ["旧"])
    assert [r["text"] for r in seen["rules"]] == ["AI 的规则", "作者的规则"]  # 整组小规则算一格
    do(setting_edit.reject, town[6:])
    left = _one(do, town)
    assert (left["name"], left["intro"], left["tags"]) == ("作者的", "作者的介绍", ["旧"])
    assert [r["text"] for r in left["rules"]] == ["AI 的规则", "作者的规则"]


def test_touching_every_cell_ai_changed_settles_the_entry_and_a_brand_new_one_settles_at_once(tmp_path, nid, do):
    town = _town(tmp_path, nid)
    do(setting_edit.propose, town, {"intro": "AI 的"})
    do(setting_edit.edit, town, {"intro": "AI 的"})
    assert "pending" not in _one(do, town)
    new = builders.entry(tmp_path, nid, kinds.PLACE, "新镇", intro="AI 的", pending=True)
    do(setting_edit.edit, new, {"name": "改名"})
    assert "pending" not in _one(do, new)


def test_things_already_pointed_at_may_be_gone_but_new_ones_must_exist(tmp_path, nid, do):
    town, gone = _town(tmp_path, nid), builders.entry(tmp_path, nid, kinds.THING, "怀表")
    do(setting_edit.edit, town, {"links": [gone]})
    hero = builders.character(tmp_path, nid)[7:]
    watch = do(characters.add_item, hero, "资源", "怀表", OPENING, link=gone)
    do(setting_edit.delete, gone)
    do(setting_edit.edit, town, {"links": [gone], "intro": "照样能改"})
    wanted = {"id": watch, "column": "资源", "name": "旧怀表", "link": gone, "unit": "", "status": "持有"}
    do(characters.save_items, hero, [wanted])
    assert _one(do, f"person:{hero}")["items"][0]["name"] == "旧怀表"
    with pytest.raises(NotFound):
        do(setting_edit.edit, town, {"links": ["entry:aaaaaaaaaaaa"]})


def test_saving_the_page_keeps_ended_items_and_ones_it_had_not_seen(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    hero = builders.character(tmp_path, nid)[7:]
    healed, seen, later = (do(characters.add_item, hero, "状态", x, OPENING) for x in ("伤", "饿", "困"))
    do(setting_changes.add, f"item:{healed}", "now", chapter, ended=True)
    do(characters.save_items, hero, [], [healed, seen])
    assert [i["id"] for i in _one(do, f"person:{hero}")["items"]] == [healed, later]


def test_a_refused_new_entry_or_person_is_kept_only_to_tell_the_model(tmp_path, nid, do):
    town = builders.entry(tmp_path, nid, kinds.PLACE, "没用的镇", intro="一句", pending=True, from_step="step00000001")
    who = builders.character(tmp_path, nid, "没用的人", pending=True)
    for ref in (town, who):
        do(setting_edit.reject, ref.partition(":")[2])
        assert _one(do, ref) is None
    assert do(setting_edit.rejected) == [
        {"name": "没用的镇", "intro": "一句"},
        {"name": "没用的人", "intro": ""},
    ]
    with pytest.raises(InvalidInput):
        do(setting_edit.propose, town, {"intro": "再提"})


def test_ai_cannot_silently_rewrite_the_opening_of_a_cell_that_changed_later(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    town = _town(tmp_path, nid)
    do(setting_changes.add, town, "intro", chapter, value="烧掉了")
    with pytest.raises(InvalidInput):
        do(setting_edit.propose, town, {"intro": "改"})
    do(setting_edit.propose, town, {"name": "改名"})


# ---- 人物的各项 ----


def test_editing_replaces_what_is_shown_now_without_adding_a_change(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    hero = builders.character(tmp_path, nid, tier="次要人物", intro="旧")
    do(setting_changes.add, hero, "tier", chapter, value="主要人物")
    do(setting_edit.edit, hero, {"tier": "主角", "intro": "新"})
    assert [_one(do, hero)[k] for k in ("tier", "intro")] == ["主角", "新"]
    opening = _one(do, hero, AUTHOR, timeline.OPENING)
    assert [opening[k] for k in ("tier", "intro")] == ["次要人物", "新"]
    assert [h["place"] for h in do(setting_history.history, hero)] == ["chapter", "opening"]


def test_a_person_cannot_have_two_items_or_two_relations_of_the_same_name(tmp_path, nid, do):
    hero, friend = (builders.character(tmp_path, nid, n)[7:] for n in ("甲", "乙"))
    oil = do(characters.add_item, hero, "资源", "油", OPENING)
    do(characters.add_item, hero, "资源", "水", OPENING)
    do(characters.add_relation, hero, friend, "朋友", OPENING)
    do(characters.add_relation, friend, hero, "对头", OPENING)  # 两边各记各的
    for act in (
        lambda s: characters.add_item(s, hero, "资源", "油", OPENING),
        lambda s: characters.edit_item(s, oil, {"name": "水"}),
        lambda s: characters.add_relation(s, hero, friend, "又是朋友", OPENING),
        lambda s: characters.add_relation(s, hero, hero, "自己", OPENING),
    ):
        with pytest.raises(InvalidInput):
            do(act)


@pytest.mark.parametrize(
    ("column", "first"),
    [("状态", {"delta": 3}), ("能力", {"good": True}), ("资源", {"power": ["x"]}), ("资源", {"status": "丢了"}),
     ("资源", {"delta": 0}), ("资源", {"delta": float("nan")}), ("关系", {}), ("状态", {"nope": 1})],
)  # fmt: skip
def test_each_column_only_takes_its_own_cells(tmp_path, nid, do, column, first):
    hero = builders.character(tmp_path, nid)[7:]
    with pytest.raises(InvalidInput):
        do(characters.add_item, hero, column, "一样", OPENING, **first)
    assert _one(do, f"person:{hero}")["items"] == []


def test_deleting_the_only_change_of_an_item_removes_the_item(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    hero = builders.character(tmp_path, nid)
    item = do(characters.add_item, hero[7:], "状态", "断手", OPENING, value="没了")
    second = do(setting_changes.add, f"item:{item}", "now", chapter, value="接上了")
    do(setting_changes.delete, second)
    assert _one(do, hero)["items"][0]["value"] == "没了"
    do(setting_changes.delete, do(setting_history.history, f"item:{item}")[0]["id"])
    with pytest.raises(NotFound):
        do(setting_history.history, f"item:{item}")


def test_amounts_may_not_go_below_zero_at_any_point_of_the_story(tmp_path, nid, do):
    one, two, three = _chapters(tmp_path, nid, 3)
    hero = builders.character(tmp_path, nid)[7:]
    oil = "item:" + do(characters.add_item, hero, "资源", "油", OPENING, delta=10)
    do(setting_changes.add, oil, "now", three, delta=50)
    with pytest.raises(InvalidInput, match="小于 0"):
        do(setting_changes.add, oil, "now", two, delta=-20)  # 最后够，第 2 章那时不够
    waiting = do(setting_changes.add, oil, "now", two, delta=-20, pending=True)  # AI 提的先记下
    with pytest.raises(InvalidInput):
        do(setting_edit.accept, waiting)
    do(setting_changes.add, oil, "now", one, delta=15)
    do(setting_edit.accept, waiting)
    with pytest.raises(InvalidInput):
        do(setting_changes.edit, waiting, {"delta": -26})
    do(setting_changes.edit, waiting, {"delta": -30, "place": three})
    assert _one(do, f"person:{hero}")["items"][0]["amount"] == 45


def test_accepting_a_new_item_takes_its_changes_whatever_order_they_were_recorded(tmp_path, nid, do):
    one, two = _chapters(tmp_path, nid, 2)
    hero = builders.character(tmp_path, nid)[7:]
    oil = do(characters.add_item, hero, "资源", "油", two, delta=-5, pending=True)
    do(setting_changes.add, f"item:{oil}", "now", one, delta=8, pending=True)
    do(setting_edit.accept, oil)
    assert _one(do, f"person:{hero}")["items"][0]["amount"] == 3


def test_accepting_or_refusing_a_change_takes_its_new_item_along(tmp_path, nid, do):
    hero = builders.character(tmp_path, nid)
    for name in ("要", "不要"):
        do(characters.add_item, hero[7:], "资源", name, OPENING, pending=True)
    yes, no = (i["proposals"][0]["id"] for i in _one(do, hero)["items"])
    do(setting_edit.accept, yes)
    do(setting_edit.reject, no)
    assert [(i["name"], "pending" in i) for i in _one(do, hero)["items"]] == [("要", False)]


def test_an_ability_must_point_at_something_in_the_power_system(tmp_path, nid, do):
    hero = builders.character(tmp_path, nid)[7:]
    system = {
        "systems": [
            {"name": "序列", "layers": [{"name": "级"}], "items": [{"name": "风", "range": {"start": 1, "end": 9}}]}
        ]
    }
    saved = abilities.put_abilities(tmp_path, nid, system)["systems"][0]
    path = [saved["id"], saved["items"][0]["id"]]
    do(characters.add_item, hero, "能力", "风暴", OPENING, power=[*path, 7])
    assert _one(do, f"person:{hero}")["items"][0]["grade"] == "序列 › 风 · 7 级"
    with pytest.raises(InvalidInput, match="范围"):
        do(characters.add_item, hero, "能力", "另一样", OPENING, power=[*path, 10])


# ---- 变化 ----


def test_a_change_needs_a_finished_chapter_and_the_opening_is_edited_not_changed(tmp_path, nid, do):
    card = builders.card(tmp_path, nid)
    todo = builders.planned_chapter(tmp_path, nid, card)
    town = builders.entry(tmp_path, nid, kinds.PLACE)
    for place in (todo, OPENING, "不是章"):
        with pytest.raises(InvalidInput):
            do(setting_changes.add, town, "intro", place, value="变了")
    with pytest.raises(InvalidInput):
        do(setting_changes.add, town, "name", UNSET, value="变了")
    builders.entry(tmp_path, nid, kinds.PLACE, "新镇", born=todo)  # 从哪一章起才有，可以是还没写的章


def test_filling_in_a_missing_place_makes_the_change_count(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    town = builders.entry(tmp_path, nid, kinds.PLACE, intro="原来")
    change = do(setting_changes.add, town, "intro", UNSET, value="变了", why="起火", quote="火光冲天", span=(3, 7))
    assert _one(do, town)["intro"] == "原来" and _one(do, town)["unplaced"] == 1
    do(setting_changes.edit, change, {"place": chapter, "why": "雷击"})
    assert _one(do, town)["intro"] == "变了" and _one(do, town)["unplaced"] == 0
    shown, opening = do(setting_history.history, town)
    assert (opening["id"], opening["now"], shown["was"], shown["now"]) == (
        None, {"value": "原来"}, {"value": "原来"}, {"value": "变了"},
    )  # fmt: skip
    assert (shown["why"], shown["quote"], shown["span"], shown["chapter_no"]) == ("雷击", "火光冲天", [3, 7], 1)


# ---- 退回、id ----


def test_everything_ai_wrote_in_one_message_is_rewound(tmp_path, nid, do):
    """新表都有触发器记着：那一句里新建的、改的都能退；作者自己写的留着。"""
    (chapter,) = _chapters(tmp_path, nid, 1)
    town = _town(tmp_path, nid)
    hero = builders.character(tmp_path, nid)
    before = do(setting_view.read, AUTHOR, LATEST)
    with turns.during("s", "t"):
        kind = do(kinds.create, "菜谱")
        dish = builders.entry(tmp_path, nid, kind, "鱼汤", rules=["要热"], pending=True)
        do(setting_edit.propose, town, {"name": "新名"}, rules=["新规矩"])
        oil = do(characters.add_item, hero[7:], "资源", "油", OPENING, delta=4)
        do(setting_changes.add, f"item:{oil}", "now", chapter, delta=1)
        do(setting_changes.add, town, "tags", chapter, value=["变了"])
        do(setting_edit.edit, hero, {"main": None, "intro": "改过"})
    assert _one(do, dish) is not None
    kept = turns.rewind(tmp_path, nid, ["t"])
    after = do(setting_view.read, AUTHOR, LATEST)
    assert kept == [] and (after.entries, after.people) == (before.entries, before.people)
    assert len(do(kinds.list_kinds)) == 9


def test_things_the_author_built_on_are_kept_and_named_when_rewinding(tmp_path, nid, do):
    with turns.during("s", "t"):
        north = builders.entry(tmp_path, nid, kinds.FACTION, "北线车队")
        hero = builders.character(tmp_path, nid, "岑野")
        oil = do(characters.add_item, hero[7:], "资源", "油", OPENING)
    builders.character(tmp_path, nid, "作者的人", main=north)
    do(characters.edit_item, oil, {"note": "作者写的"})
    kept = turns.rewind(tmp_path, nid, ["t"])
    assert {k["name"] for k in kept} == {"北线车队", "岑野", "岑野 · 油"}
    assert _one(do, north) is not None and _one(do, hero)["items"][0]["note"] == "作者写的"


def test_ids_of_the_new_objects_are_taken(tmp_path, nid, do):
    hero = builders.character(tmp_path, nid)[7:]
    town = builders.entry(tmp_path, nid, kinds.PLACE, rules=["一"])
    item = do(characters.add_item, hero, "状态", "断手", OPENING)
    rule = _one(do, town)["rules"][0]["id"]
    change = do(lambda s: s.query(SettingChange).one().id)
    for used in (hero, town[6:], item, rule, change, kinds.PLACE):
        assert do(ids.is_free, used) is False
    assert fields.parse(town) == ("entry", town[6:])


def test_a_change_stays_with_the_chapter_text_the_author_edited(tmp_path, nid, do):
    """AI 写完一章顺带提的变化：作者改过正文，退回时正文留着，这次变化也留着。"""
    hero = builders.character(tmp_path, nid)
    arm = "item:" + do(characters.add_item, hero[7:], "状态", "手", OPENING, value="好的")
    card = builders.card(tmp_path, nid)
    with turns.during("s", "t"):
        chapter = builders.chapter(tmp_path, nid, card, "他断了手。")
        do(setting_changes.add, arm, "now", chapter, value="断了", pending=True)
    chapterstore.finish_chapter(tmp_path, nid, card, chapter, "章", "他真的断了手。")
    turns.rewind(tmp_path, nid, ["t"])
    assert [c["value"] for c in do(setting_history.history, arm)] == ["断了", "好的"]


def test_the_authors_edit_of_a_pending_change_and_a_formal_change_on_a_pending_item_accept_them(tmp_path, nid, do):
    chapter = _chapters(tmp_path, nid, 1)[0]
    hero = builders.character(tmp_path, nid)
    hurt = "item:" + do(characters.add_item, hero[7:], "状态", "伤", OPENING, value="轻")
    waiting = do(setting_changes.add, hurt, "now", chapter, value="重", pending=True)
    do(setting_changes.edit, waiting, {"value": "很重"})
    with pytest.raises(InvalidInput):
        do(setting_edit.reject, waiting)
    gun = "item:" + do(characters.add_item, hero[7:], "资源", "枪", OPENING, pending=True)
    do(setting_changes.add, gun, "now", chapter, status="待卖")
    shown = _one(do, hero, WRITE, timeline.after_chapter(chapter))["items"]
    assert [(i.get("name"), i["value"] or i["status"]) for i in shown] == [("伤", "很重"), ("枪", "待卖")]


def test_accepting_one_rule_does_not_accept_what_ai_did_to_the_rest_of_the_entry(tmp_path, nid, do):
    town = _town(tmp_path, nid)
    do(setting_edit.propose, town, {"name": "新名"})
    do(setting_edit.accept, do(entries.add_rule, town[6:], "补的", pending=True))
    assert _one(do, town, WRITE, timeline.OPENING)["name"] == "旧名"


def test_a_persons_history_includes_his_items_and_says_what_each_change_came_from(tmp_path, nid, do):
    one, two = _chapters(tmp_path, nid, 2)
    hero = builders.character(tmp_path, nid, tier="次要人物")
    oil = "item:" + do(characters.add_item, hero[7:], "资源", "油", OPENING, delta=40)
    do(setting_changes.add, oil, "now", two, delta=-6)
    do(setting_changes.add, hero, "tier", one, value="主角")
    rows = do(setting_history.history, hero)
    assert [(r["name"], r["place"], r["chapter_no"]) for r in rows] == [
        ("油", "chapter", 2), ("", "chapter", 1), ("油", "opening", 0), ("", "opening", 0),
    ]  # fmt: skip
    assert (rows[0]["was"]["amount"], rows[0]["now"]["amount"]) == (40, 34)
    assert (rows[1]["was"], rows[1]["now"]) == ({"value": "次要人物"}, {"value": "主角"})
    assert rows[2]["was"] is None and rows[2]["id"] and rows[3]["id"] is None


def test_an_entrys_history_includes_its_rules(tmp_path, nid, do):
    (chapter,) = _chapters(tmp_path, nid, 1)
    town = builders.entry(tmp_path, nid, kinds.PLACE, rules=["交税"])
    rule = _one(do, town)["rules"][0]["ref"]
    do(setting_changes.add, rule, "now", chapter, ended=True)
    last, opening = do(setting_history.history, town)
    assert (last["name"], last["was"]["value"], last["now"]["ended"]) == ("交税", "交税", True)
    assert opening["now"]["value"] == "交税"


def test_stepping_skips_the_spare_ones(tmp_path, nid, do):
    a, _, c = (builders.entry(tmp_path, nid, kinds.HISTORY, x, spare=x == "乙") for x in "甲乙丙")
    do(entries.step, c[6:], -1)
    assert [x["name"] for x in do(setting_view.read, AUTHOR, LATEST).entries if not x["spare"]] == ["丙", "甲"]
    do(entries.step, a[6:], 1)
    assert [x["name"] for x in do(setting_view.read, AUTHOR, LATEST).entries if not x["spare"]] == ["丙", "甲"]


def test_entries_move_up_and_down_within_their_kind(tmp_path, nid, do):
    a, b, c = (builders.entry(tmp_path, nid, kinds.HISTORY, x) for x in "甲乙丙")
    do(entries.move, c[6:], a[6:])
    do(entries.move, a[6:])
    assert [x["name"] for x in do(setting_view.read, AUTHOR, LATEST).entries] == ["丙", "乙", "甲"]
    with pytest.raises(InvalidInput):
        do(entries.move, b[6:], builders.entry(tmp_path, nid, kinds.PLACE)[6:])


@pytest.mark.parametrize(
    ("act", "said"),
    [
        (lambda s, item: entries.create(s, kinds.PLACE, ""), "名字：太短或是空的"),
        (lambda s, item: entries.create(s, kinds.PLACE, "镇", nope=1), "nope：没有这一格"),
        (lambda s, item: characters.create(s, "甲", tier="大佬"), "档位：格式不对"),
        (lambda s, item: setting_changes.add(s, item, "now", OPENING, value=3), "变成什么：格式不对"),
        (lambda s, item: setting_changes.add(s, item, "now", OPENING, delta=3), "「状态」不能填：增减的数量"),
    ],
)
def test_refusals_are_in_plain_chinese(tmp_path, nid, do, act, said):
    hero = builders.character(tmp_path, nid)
    item = "item:" + do(characters.add_item, hero[7:], "状态", "伤", OPENING)
    with pytest.raises(InvalidInput) as caught:
        do(act, item)
    assert str(caught.value) == said


def test_what_a_change_came_from_skips_changes_not_yet_accepted_or_without_a_place(tmp_path, nid, do):
    one, two = _chapters(tmp_path, nid, 2)
    town = builders.entry(tmp_path, nid, kinds.PLACE, intro="开场")
    do(setting_changes.add, town, "intro", one, value="没点头", pending=True)
    do(setting_changes.add, town, "intro", UNSET, value="没填位置")
    do(setting_changes.add, town, "intro", two, value="第2章")
    rows = {r["value"]: r["was"] for r in do(setting_history.history, town)}
    assert rows == {k: {"value": "开场"} for k in ("没点头", "第2章")} | {"没填位置": {"value": "第2章"}, "开场": None}


def test_taking_some_cells_of_an_ai_edit_is_remembered_as_his_even_after_the_rest_is_refused(do):
    """两条规矩一起：作者动哪几格就只收下哪几格；他动过这一条也要记下，退回 AI 别的格子以后仍然记得。"""
    entry = do(entries.create, kinds.PLACE, "灰河镇", intro="小镇", source="ai")
    ref = f"entry:{entry}"

    def mine(s):
        return fields.target(s, ref).mine

    do(setting_edit.propose, ref, {"intro": "AI 的话", "happened": "AI 的时间"})
    assert do(mine) == ""
    do(setting_edit.edit, ref, {"intro": "我的话"})
    assert _one(do, ref)["pending"] and do(mine), "另一格还等着，可是已经记下他动过"
    do(setting_edit.reject, entry)
    now = _one(do, ref)
    assert (now["intro"], now["happened"]) == ("我的话", "") and do(mine)


def test_accepting_for_him_is_not_remembered_as_his(do):
    entry = do(entries.create, kinds.PLACE, "灰河镇", source="ai", pending=True)
    do(setting_edit.accept, entry, by_author=False)
    assert do(lambda s: (fields.target(s, f"entry:{entry}").state, fields.target(s, f"entry:{entry}").mine)) == ("", "")
