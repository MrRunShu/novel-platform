"""storage/abilities.py：力量体系整份校验、读写、生成 id，AI 的提议按体系各存一份。"""

import copy

import pytest

from novel_platform.errors import InvalidInput
from novel_platform.storage import abilities, novels


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "甲")


def _item(name, **kw):
    return {"name": name, **kw}


def _doc():
    """两层体系：途径 -> 序列（每条途径各写各的），第 3 层"消化程度"共用。"""
    return {
        "systems": [
            {
                "name": "非凡者",
                "applies_to": "人",
                "layers": [
                    {"name": "途径"},
                    {"name": "序列"},
                    {"name": "消化程度", "shared": True, "shared_items": [_item("刚消化"), _item("消化一半")]},
                ],
                "items": [
                    _item(
                        "占卜家途径",
                        children=[_item("序列 9 占卜家"), _item("序列 8 小丑")],
                    )
                ],
            }
        ],
    }


def test_empty_book_has_an_empty_document(tmp_path, nid):
    got = abilities.get_abilities(tmp_path, nid)
    assert got == {"systems": []}


def test_put_fills_ids_and_get_returns_the_same_document(tmp_path, nid):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    system = saved["systems"][0]
    path = system["items"][0]
    nodes = [system, path, *path["children"], *system["layers"][2]["shared_items"]]
    new_ids = [n["id"] for n in nodes]
    assert all(len(i) == 12 for i in new_ids) and len(set(new_ids)) == len(new_ids)
    assert abilities.get_abilities(tmp_path, nid) == saved


def test_existing_ids_are_kept_so_references_survive_edits(tmp_path, nid):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    edited = copy.deepcopy(saved)
    edited["systems"][0]["items"][0]["name"] = "占卜家（改名）"
    edited["systems"][0]["items"][0]["children"].append(_item("序列 7 魔术师"))
    again = abilities.put_abilities(tmp_path, nid, edited)
    assert again["systems"][0]["items"][0]["id"] == saved["systems"][0]["items"][0]["id"]
    assert again["systems"][0]["items"][0]["children"][0]["id"] == saved["systems"][0]["items"][0]["children"][0]["id"]
    assert again["systems"][0]["items"][0]["children"][2]["id"]  # 新条目拿到新 id


def test_predecessor_must_be_a_sibling_by_id(tmp_path, nid):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    kids = saved["systems"][0]["items"][0]["children"]
    kids[1]["predecessor"] = {"item_id": kids[0]["id"], "note": "晋升而来"}
    assert abilities.put_abilities(tmp_path, nid, saved)["systems"][0]["items"][0]["children"][1]["predecessor"]
    for bad in (kids[1]["id"], "不在这一层000"[:12], saved["systems"][0]["items"][0]["id"]):
        wrong = copy.deepcopy(saved)
        wrong["systems"][0]["items"][0]["children"][1]["predecessor"] = {"item_id": bad}
        with pytest.raises(InvalidInput, match="前身"):
            abilities.put_abilities(tmp_path, nid, wrong)


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda d: d["systems"][0]["layers"].extend([{"name": "四"}, {"name": "五"}]), "层：太长"),  # 最多 4 层
        (lambda d: d["systems"][0]["layers"][1].update(shared_items=[_item("多余")]), "不共用"),
        (lambda d: d["systems"][0]["layers"][2].update(shared=False), "不共用"),
        (lambda d: d["systems"][0]["items"][0]["children"][0].update(children=[_item("越界")]), "不能再分"),
        (lambda d: d["systems"][0]["items"][0].update(range={"start": 1, "end": 9}), "不能再分"),
        (lambda d: d["systems"][0]["items"][0]["children"][0].update(range={"start": 9, "end": 1}), "起点"),
        (lambda d: d["systems"][0].update(layers=[]), "还没有层"),
        (lambda d: d["systems"][0].update(extra=1), "extra"),
        (lambda d: d["systems"].append({"name": ""}), "名字：太短或是空的"),
        (lambda d: d.update(rules=[]), "rules"),  # 规则是条目，不在这里
    ],
)
def test_invalid_documents_are_rejected_and_nothing_is_stored(tmp_path, nid, edit, message):
    good = abilities.put_abilities(tmp_path, nid, _doc())
    bad = copy.deepcopy(good)
    edit(bad)
    with pytest.raises(InvalidInput, match=message) as caught:
        abilities.put_abilities(tmp_path, nid, bad)
    assert "error" not in str(caught.value) and abilities.get_abilities(tmp_path, nid) == good


def test_a_layer_below_a_shared_layer_must_be_shared_too(tmp_path, nid):
    doc = _doc()
    layers = doc["systems"][0]["layers"]
    layers[1].update(shared=True, shared_items=[_item("序列 9")])
    layers[2].update(shared=False, shared_items=[])
    doc["systems"][0]["items"][0]["children"] = []
    with pytest.raises(InvalidInput, match="只能也是共用"):
        abilities.put_abilities(tmp_path, nid, doc)


def test_duplicate_ids_are_rejected(tmp_path, nid):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    dup = copy.deepcopy(saved)
    dup["systems"][0]["items"][0]["id"] = dup["systems"][0]["id"]
    with pytest.raises(InvalidInput, match="重复"):
        abilities.put_abilities(tmp_path, nid, dup)
    badshape = copy.deepcopy(saved)
    badshape["systems"][0]["items"][0]["id"] = "../x"
    with pytest.raises(InvalidInput):
        abilities.put_abilities(tmp_path, nid, badshape)


def test_blank_range_unit_falls_back_to_the_default_unit(tmp_path, nid):
    for unit in ("", "   ", "	"):
        doc = {
            "systems": [
                {
                    "name": "体系",
                    "layers": [{"name": "层"}],
                    "items": [_item("级", range={"start": 1, "end": 7, "unit": unit})],
                }
            ]
        }
        saved = abilities.put_abilities(tmp_path, nid, doc)
        assert saved["systems"][0]["items"][0]["range"]["unit"] == abilities.DEFAULT_UNIT
    doc["systems"][0]["items"][0]["range"]["unit"] = "镑"
    assert abilities.put_abilities(tmp_path, nid, doc)["systems"][0]["items"][0]["range"]["unit"] == "镑"


def _rename(system, name):
    return [{"op": "set", "id": system["id"], "fields": {"name": name}}]


def test_proposals_are_kept_per_system_and_accepted_one_by_one(tmp_path, nid):
    one, two = abilities.put_abilities(tmp_path, nid, {"systems": [{"name": "甲"}, {"name": "乙"}]})["systems"]
    with novels.session(tmp_path, nid) as s:
        abilities.propose(s, "改甲", _rename(one, "甲一"))
        abilities.propose(s, "改乙", _rename(two, "乙一"))
        abilities.propose(s, "再改甲", _rename(one, "甲二"))  # 同一套只留最新的
        waiting = {p["system"]["name"]: p["id"] for p in abilities.proposals(s)}
        assert set(waiting) == {"乙一", "甲二"}
        abilities.accept(s, waiting["乙一"])
        assert [x["name"] for x in abilities.read(s)["systems"]] == ["甲", "乙一"]
        abilities.reject(s, waiting["甲二"])
        assert abilities.proposals(s) == [] and abilities.read(s)["systems"][0]["name"] == "甲"


def test_a_proposal_dies_when_the_author_saves_that_system_and_is_refused_when_it_changed_otherwise(tmp_path, nid):
    [one] = abilities.put_abilities(tmp_path, nid, {"systems": [{"name": "甲"}]})["systems"]
    with novels.session(tmp_path, nid) as s:
        abilities.propose(s, "改甲", _rename(one, "甲一"))
        abilities.put_system(s, {**one, "text": "作者写的"})
        assert abilities.proposals(s) == []
        abilities.propose(s, "改甲", _rename(one, "甲一"))
        abilities.apply(s, [{"op": "set", "id": one["id"], "fields": {"text": "又改了"}}])
        with pytest.raises(InvalidInput):
            abilities.accept(s, abilities.proposals(s)[0]["id"])


def test_beside_moves_to_the_sibling_with_that_name_or_number(tmp_path, nid):
    [system] = abilities.put_abilities(tmp_path, nid, _doc())["systems"]
    path = system["items"][0]
    nine, eight = path["children"]
    fresh, half = system["layers"][2]["shared_items"]
    at = [system["id"], path["id"], nine["id"], half["id"]]
    with novels.session(tmp_path, nid) as s:
        assert abilities.beside(s, at, "刚消化") == [*at[:3], fresh["id"]]
        assert abilities.beside(s, at, "序列 8 小丑") == [*at[:2], eight["id"]]  # 升了上一层，下面从头来
        assert abilities.beside(s, at, "没有的") is None


def test_beside_follows_a_number(tmp_path, nid):
    span = {"start": 1, "end": 69}
    doc = {"systems": [{"name": "职业", "layers": [{"name": "职业"}], "items": [_item("法师", range=span)]}]}
    [system] = abilities.put_abilities(tmp_path, nid, doc)["systems"]
    at = [system["id"], system["items"][0]["id"]]
    with novels.session(tmp_path, nid) as s:
        assert abilities.beside(s, [*at, 3], "5") == [*at, 5]


def _ops(system):
    path = system["items"][0]
    layer = system["layers"][1]
    return {
        "已经有同名的": {"op": "add", "parent": path["id"], "kind": "item", "data": _item("序列 9 占卜家")},
        "不能碰": {"op": "set", "id": path["id"], "fields": {"children": []}},
        "不要带 id": {"op": "add", "parent": path["id"], "kind": "item", "data": _item("新", id=path["id"])},
        "只能由作者": {"op": "remove", "id": system["id"]},
        "挂在上一层的某一项下面": {"op": "add", "parent": layer["id"], "kind": "item", "data": _item("新")},
        "不能加在这个 parent": {"op": "add", "parent": path["id"], "kind": "layer", "data": _item("新")},
        "parent 是 root": {"op": "add", "parent": "root", "kind": "item", "data": _item("新")},
        "找不到要改的对象": {"op": "remove", "id": "aaaaaaaaaaaa"},
        "层：格式不对": {"op": "add", "parent": "root", "kind": "system", "data": {"name": "新", "layers": "三层"}},
    }


@pytest.mark.parametrize("message", _ops({"id": "s", "items": [{"id": "i"}], "layers": [{"id": "a"}, {"id": "b"}]}))
def test_ops_that_would_break_the_system_are_refused_in_plain_words(tmp_path, nid, message):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    with novels.session(tmp_path, nid) as s:
        with pytest.raises(InvalidInput, match=message):
            abilities.apply(s, [_ops(saved["systems"][0])[message]])
        assert abilities.read(s) == saved


def test_the_same_new_system_proposed_twice_waits_only_once(tmp_path, nid):
    with novels.session(tmp_path, nid) as s:
        for text in ("一", "二"):
            data = {"name": "非凡", "text": text}
            abilities.propose(s, "加一套", [{"op": "add", "parent": "root", "kind": "system", "data": data}])
        assert [p["system"]["text"] for p in abilities.proposals(s)] == ["二"]


def test_only_the_systems_he_touched_are_his_and_a_gone_system_takes_its_proposal_with_it(tmp_path, nid):
    two = {"systems": [{"name": "甲", "layers": []}, {"name": "乙", "layers": []}]}
    one, other = abilities.put_abilities(tmp_path, nid, two, by_author=False)["systems"]
    with novels.session(tmp_path, nid) as s:
        abilities.put_system(s, {**one, "text": "我写的"})
        assert [x["mine"] for x in abilities.read(s)["systems"]] == [True, False]
        abilities.propose(s, "改乙", [{"op": "set", "id": other["id"], "fields": {"text": "AI 改的"}}])
        assert len(abilities.proposals(s)) == 1
        abilities.put(s, {"systems": abilities.read(s)["systems"][:1]}, by_author=False)
        assert abilities.proposals(s) == [] and abilities.read(s)["systems"][0]["mine"]
