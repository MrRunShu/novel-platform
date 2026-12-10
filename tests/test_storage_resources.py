"""storage/resources.py：人物状态（旧值）、资源与变化、状态按位置排序、待确认、人物页、清引用；docs 的人物保护。"""

import pytest
from conftest import fake_id

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, db, docs, lines, novels, plan, resources
from novel_platform.storage.models import Card, Faction, Person, PersonState, Resource, ResourceChange

CA, CB = fake_id("carda"), fake_id("cardb")
PER = fake_id("per")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def grades(tmp_path, nid):
    """真实存一个力量体系：途径 -> 序列（序列 9 带 1～7 级的数字范围）。返回 {体系, 途径, 序列, 序列9} 的 id。"""
    doc = {
        "systems": [
            {
                "name": "非凡者",
                "layers": [{"name": "途径"}, {"name": "序列"}],
                "items": [{"name": "占卜家", "children": [{"name": "序列 9", "range": {"start": 1, "end": 7}}]}],
            }
        ]
    }
    system = abilities.put_abilities(tmp_path, nid, doc)["systems"][0]
    way = system["items"][0]
    return {"system": system["id"], "way": way["id"], "rank": way["children"][0]["id"]}


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def world(tmp_path, nid, vol):
    """两张卡各两章；人物 PER 在派系 fac 里。返回 {卡: [章 id]}。"""
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=PER, faction_id=fake_id("fac"), position=1, name="罗兰"))
    out = {}
    for card in (CA, CB):
        plan.add_card(tmp_path, nid, card, "", f"# {card[:5]}\n正文", volume=vol)
        out[card] = [plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"] for _ in range(2)]
    return out


def _state(tmp_path, nid):
    [row] = resources.read_person_sheet(tmp_path, nid, PER)["resources"]
    return row["status"]


# ---- 状态 ----


def test_state_keeps_older_values_and_labels_the_chapter(tmp_path, nid, world, grades):
    grade = [grades["system"], grades["way"]]
    resources.set_state(tmp_path, nid, PER, "立场", "中立")
    resources.set_state(tmp_path, nid, PER, "等级", "序列 9", ref=grade)
    resources.set_state(tmp_path, nid, PER, "立场", "友方", chapter_id=world[CB][0])  # 全书第 3 章
    sheet = resources.read_person_sheet(tmp_path, nid, PER)
    assert [(s["item"], s["value"]) for s in sheet["states"]] == [("立场", "友方"), ("等级", "序列 9")]
    stance = sheet["states"][0]
    assert stance["label"] == "第 3 章" and stance["chapter_id"] == world[CB][0]
    assert [(h["value"], h["label"]) for h in stance["history"]] == [("中立", "")]
    assert sheet["states"][1]["ref"] == grade and sheet["states"][1]["history"] == []
    with db.session(tmp_path, nid) as s:
        assert sorted(r.seq for r in s.query(PersonState)) == [1, 2, 3]  # 同一人物内递增


def test_state_label_survives_the_chapter_and_inputs_are_checked(tmp_path, nid, vol, world):
    resources.set_state(tmp_path, nid, PER, "身份", "富翁", chapter_id=world[CA][1])
    plan.delete_chapter(tmp_path, nid, vol, CA, world[CA][1])
    [state] = resources.read_person_sheet(tmp_path, nid, PER)["states"]
    assert (state["label"], state["chapter_id"]) == ("第 2 章", None)
    for args in (("", "x"), ("项", ""), ("项", 3)):
        with pytest.raises(InvalidInput):
            resources.set_state(tmp_path, nid, PER, *args)
    with pytest.raises(InvalidInput):
        resources.set_state(tmp_path, nid, PER, "项", "值", ref="路径")
    with pytest.raises(NotFound):
        resources.set_state(tmp_path, nid, PER, "项", "值", chapter_id=fake_id("zz"))
    with pytest.raises(NotFound):
        resources.set_state(tmp_path, nid, fake_id("zz"), "项", "值")


# ---- 资源与变化 ----


def test_edit_resource_changes_only_given_fields_and_clears_grade_ref(tmp_path, nid, world, grades):
    res = resources.add_resource(tmp_path, nid, PER, "股份", "一成")
    other = resources.add_resource(tmp_path, nid, PER, "怀表")
    ref = [grades["system"], grades["way"]]
    assert resources.edit_resource(tmp_path, nid, res["id"], {"grade_ref": ref})["grade_ref"] == ref
    got = resources.edit_resource(tmp_path, nid, res["id"], {"note": "两成"})
    assert (got["name"], got["note"], got["grade_ref"]) == ("股份", "两成", ref)  # 没给的不动
    assert resources.edit_resource(tmp_path, nid, res["id"], {"grade_ref": None})["grade_ref"] is None
    assert resources.edit_resource(tmp_path, nid, res["id"], {"name": "干股"})["name"] == "干股"
    with pytest.raises(InvalidInput):
        resources.edit_resource(tmp_path, nid, res["id"], {"name": other["name"]})
    with pytest.raises(InvalidInput):
        resources.edit_resource(tmp_path, nid, res["id"], {"grade_ref": "路径"})  # 和状态的引用同一套校验
    with pytest.raises(NotFound):
        resources.edit_resource(tmp_path, nid, fake_id("zz"), {"note": "x"})


def test_state_ref_is_checked_against_the_books_abilities(tmp_path, nid, world, grades):
    system, way, rank = grades["system"], grades["way"], grades["rank"]
    ok = [
        [system],
        [system, way],
        [system, way, rank],
        [system, way, rank, 1],
        [system, way, rank, 4.5],
        [system, way, rank, 7],
    ]
    for ref in ok:
        assert resources.set_state(tmp_path, nid, PER, "等级", "x", ref=ref)["ref"] == ref
    bad = {  # 键只是给人看的原因
        "不是列表": {"a": 1},
        "空引用": [],
        "体系不存在": [fake_id("nosys"), way],
        "条目不存在": [system, fake_id("noitm")],
        "路径顺序反了": [system, rank, way],
        "超出上限": [system, way, rank, 120],
        "负数": [system, way, rank, -5],
        "零": [system, way, rank, 0],
        "bool": [system, way, rank, True],
        "NaN": [system, way, rank, float("nan")],
        "无穷": [system, way, rank, float("inf")],
        "数字跟在没有范围的条目后": [system, way, 3],
        "体系后直接放数字": [system, 3],
        "数字后还有别的": [system, way, rank, 3, way],
        "混进别的类型": [system, way, None],
    }
    for ref in bad.values():
        with pytest.raises(InvalidInput):
            resources.set_state(tmp_path, nid, PER, "等级", "x", ref=ref)
    [state] = resources.read_person_sheet(tmp_path, nid, PER)["states"]
    assert len(state["history"]) == len(ok) - 1  # 被拒的一条也没存
    with pytest.raises(InvalidInput, match="等级 120 不在 1～7 级的范围内"):
        resources.set_state(tmp_path, nid, PER, "等级", "x", ref=[system, way, rank, 120])
    with pytest.raises(InvalidInput, match="引用的体系已经不存在"):
        resources.set_state(tmp_path, nid, PER, "等级", "x", ref=[fake_id("nosys")])
    with pytest.raises(InvalidInput):  # 资源的等级引用走同一套校验
        resources.add_resource(tmp_path, nid, PER, "怀表", grade_ref=[system, way, rank, 120])


def test_old_refs_that_no_longer_resolve_can_still_be_read(tmp_path, nid, world, grades):
    saved = resources.set_state(tmp_path, nid, PER, "等级", "x", ref=[grades["system"], grades["way"]])
    abilities.put_abilities(tmp_path, nid, {"systems": []})  # 体系被删，引用成了孤儿
    [state] = resources.read_person_sheet(tmp_path, nid, PER)["states"]
    assert state["ref"] == saved["ref"]


def test_resource_names_are_unique_per_person_and_default_results_follow_the_kind(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "股份")
    with pytest.raises(InvalidInput):
        resources.add_resource(tmp_path, nid, PER, "股份")
    with pytest.raises(InvalidInput):
        resources.add_resource(tmp_path, nid, PER, " ")
    got = {k: resources.add_change(tmp_path, nid, res["id"], k)["result"] for k in resources.KINDS}
    assert got == {"获得": "持有", "使用": "持有", "消耗": "已用完", "变化": "持有"}
    assert resources.add_change(tmp_path, nid, res["id"], "变化", result="待卖")["result"] == "待卖"
    with pytest.raises(InvalidInput):
        resources.add_change(tmp_path, nid, res["id"], "偷")
    with pytest.raises(NotFound):
        resources.add_change(tmp_path, nid, fake_id("zz"), "获得")


def test_resource_state_follows_card_and_chapter_position_not_creation_order(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "股份")
    # 先记后面的（卡 B）再记前面的（卡 A）：状态取位置最靠后的
    resources.add_change(tmp_path, nid, res["id"], "变化", result="待卖", chapter_id=world[CB][0])
    resources.add_change(tmp_path, nid, res["id"], "获得", chapter_id=world[CA][1])
    assert _state(tmp_path, nid) == "待卖"
    resources.add_change(tmp_path, nid, res["id"], "消耗", chapter_id=world[CB][0])  # 同一章：再按创建先后
    assert _state(tmp_path, nid) == "已用完"
    with db.session(tmp_path, nid) as s:
        assert resources.resource_state(s, res["id"]) == "已用完"


def test_resource_without_confirmed_changes_counts_as_held_and_pending_changes_are_ignored(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "项链")
    assert _state(tmp_path, nid) == "持有"
    pending = resources.add_change(tmp_path, nid, res["id"], "消耗", chapter_id=world[CA][0], state=lines.PENDING)
    assert _state(tmp_path, nid) == "持有"  # 待确认的不计入
    resources.accept(tmp_path, nid, pending["id"])
    assert _state(tmp_path, nid) == "已用完"


def test_change_whose_chapter_was_deleted_sorts_as_old_news(tmp_path, nid, vol, world):
    res = resources.add_resource(tmp_path, nid, PER, "项链")
    resources.add_change(tmp_path, nid, res["id"], "消耗", chapter_id=world[CA][0])
    resources.add_change(tmp_path, nid, res["id"], "获得", chapter_id=world[CA][1])
    plan.delete_card(tmp_path, nid, CA, volume=vol)  # 两条都失去位置，只剩创建先后
    assert _state(tmp_path, nid) == "持有"


def test_accept_and_reject_pending_resources_and_changes(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "新东西", state=lines.PENDING)
    change = resources.add_change(tmp_path, nid, res["id"], "获得", state=lines.PENDING)
    sheet = resources.read_person_sheet(tmp_path, nid, PER)
    assert [r["state"] for r in sheet["resources"]] == [lines.PENDING]
    assert [c["state"] for c in sheet["resources"][0]["changes"]] == [lines.PENDING]
    resources.reject(tmp_path, nid, change["id"])
    assert resources.read_person_sheet(tmp_path, nid, PER)["resources"][0]["changes"] == []
    resources.accept(tmp_path, nid, res["id"])
    with pytest.raises(InvalidInput):
        resources.accept(tmp_path, nid, res["id"])
    other = resources.add_resource(tmp_path, nid, PER, "候选", state=lines.PENDING)
    resources.add_change(tmp_path, nid, other["id"], "获得")
    resources.reject(tmp_path, nid, other["id"])  # 资源连变化一起走
    with db.session(tmp_path, nid) as s:
        assert [r.name for r in s.query(Resource)] == ["新东西"] and s.query(ResourceChange).count() == 0
    with pytest.raises(NotFound):
        resources.reject(tmp_path, nid, fake_id("zz"))


def test_accepting_a_proposed_held_resource_brings_its_pending_change_along(tmp_path, nid, world):
    resources.propose_held(tmp_path, nid, PER, "金手指")
    [res] = resources.read_person_sheet(tmp_path, nid, PER)["resources"]
    assert [c["state"] for c in res["changes"]] == [lines.PENDING]
    resources.accept(tmp_path, nid, res["id"])
    [res] = resources.read_person_sheet(tmp_path, nid, PER)["resources"]
    assert res["state"] == "" and [c["state"] for c in res["changes"]] == [""]

    other = resources.add_resource(tmp_path, nid, PER, "别的", state=lines.PENDING)
    resources.add_change(tmp_path, nid, other["id"], "获得", state=lines.PENDING)
    resources.reject(tmp_path, nid, other["id"])  # 拒绝资源，它的变化跟着走
    with db.session(tmp_path, nid) as s:
        assert s.query(ResourceChange).count() == 1


# ---- 人物页、清引用 ----


def test_person_sheet_lists_related_lines_and_cascades_with_the_person(tmp_path, nid, vol, world, grades):
    line = lines.create_line(tmp_path, nid, "线甲", "作用")
    plan.update_chapter(
        tmp_path,
        nid,
        CA,
        world[CA][0],
        {"needs": ["person:" + PER], "lines": [{"line_id": line["id"], "note": "", "closes_line": False}]},
        volume=vol,
    )
    res = resources.add_resource(tmp_path, nid, PER, "股份", grade_ref=[grades["system"], grades["way"]])
    resources.add_change(tmp_path, nid, res["id"], "获得", chapter_id=world[CA][0], note="继承")
    resources.set_state(tmp_path, nid, PER, "身份", "富翁")
    sheet = resources.read_person_sheet(tmp_path, nid, PER)
    assert [(x["id"], x["open"]) for x in sheet["lines"]] == [(line["id"], True)]
    assert sheet["resources"][0]["grade_ref"] == [grades["system"], grades["way"]]
    assert sheet["resources"][0]["changes"][0]["label"] == "第 1 章"
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Person, PER))
    with db.session(tmp_path, nid) as s:
        assert (s.query(PersonState).count(), s.query(Resource).count(), s.query(ResourceChange).count()) == (0, 0, 0)


def test_purge_person_refs_clears_cards_people_and_planned_resources(tmp_path, nid, world):
    keep = fake_id("other")
    with db.session(tmp_path, nid) as s:
        card = s.get(Card, CA)
        card.people = [PER, keep]
        card.planned_resources = [{"person_id": PER, "resource": "股份"}, {"person_id": keep, "resource": "笔记"}]
        resources.purge_person_refs(s, PER)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, CA).people == [keep]
        assert s.get(Card, CA).planned_resources == [{"person_id": keep, "resource": "笔记"}]


# ---- docs：人物有状态或资源时不能被派系文本删掉 ----


def test_faction_text_cannot_silently_delete_a_person_with_state_or_resources(tmp_path, nid, world):
    resources.set_state(tmp_path, nid, PER, "立场", "友方")
    with pytest.raises(InvalidInput, match="罗兰"):
        docs.write_faction(tmp_path, nid, fake_id("fac"), "只有介绍，人物都不见了")
    assert docs.get_person(tmp_path, nid, PER)["name"] == "罗兰"  # 整份回滚，人物和状态都在
    assert resources.read_person_sheet(tmp_path, nid, PER)["states"]


def test_faction_text_still_removes_people_without_a_sheet_and_keeps_those_that_stay(tmp_path, nid, world):
    with db.session(tmp_path, nid) as s:
        s.add(Person(id=fake_id("p2"), faction_id=fake_id("fac"), position=2, name="莎伦"))
    resources.add_resource(tmp_path, nid, PER, "股份")
    keep_text = "介绍\n\n## 罗兰\n还在"
    docs.write_faction(tmp_path, nid, fake_id("fac"), keep_text)  # 有资源的罗兰留着，没有数据的莎伦被删
    with db.session(tmp_path, nid) as s:
        assert [p.name for p in s.query(Person)] == ["罗兰"]
        assert s.query(Resource).count() == 1


# ---- 单位和增减量 ----


def test_unit_is_added_edited_and_checked(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "现金", unit=" 镑 ")
    assert res["unit"] == "镑" and "amount" not in res
    assert resources.edit_resource(tmp_path, nid, res["id"], {"unit": ""}).get("unit") is None  # 清空后不再输出
    assert resources.edit_resource(tmp_path, nid, res["id"], {"name": "金币"})["name"] == "金币"  # 没给的不动
    with pytest.raises(InvalidInput):
        resources.edit_resource(tmp_path, nid, res["id"], {"unit": "x" * 11})
    with pytest.raises(InvalidInput):
        resources.add_resource(tmp_path, nid, PER, "别的", unit=3)


def test_a_change_without_delta_leaves_the_state_logic_alone(tmp_path, nid, world):
    res = resources.add_resource(tmp_path, nid, PER, "魔镜")
    change = resources.add_change(tmp_path, nid, res["id"], "消耗")
    assert "delta" not in change
    assert _state(tmp_path, nid) == "已用完"
