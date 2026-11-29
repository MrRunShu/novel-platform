"""storage/abilities.py：能力与规则整份校验、读写、生成 id。"""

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
        "realistic": False,
        "supernatural": "",
        "rules": [{"name": "不可违背", "text": "非凡特性守恒"}],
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
    assert got == {"realistic": False, "supernatural": "", "rules": [], "systems": []}


def test_put_fills_ids_and_get_returns_the_same_document(tmp_path, nid):
    saved = abilities.put_abilities(tmp_path, nid, _doc())
    system = saved["systems"][0]
    path = system["items"][0]
    nodes = [saved["rules"][0], system, path, *path["children"], *system["layers"][2]["shared_items"]]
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
        (lambda d: d["systems"][0]["layers"].extend([{"name": "四"}, {"name": "五"}]), "layers"),  # 最多 4 层
        (lambda d: d["systems"][0]["layers"][1].update(shared_items=[_item("多余")]), "不共用"),
        (lambda d: d["systems"][0]["layers"][2].update(shared=False), "不共用"),
        (lambda d: d["systems"][0]["items"][0]["children"][0].update(children=[_item("越界")]), "不能再分"),
        (lambda d: d["systems"][0]["items"][0].update(range={"start": 1, "end": 9}), "不能再分"),
        (lambda d: d["systems"][0]["items"][0]["children"][0].update(range={"start": 9, "end": 1}), "起点"),
        (lambda d: d["systems"][0].update(layers=[]), "还没有层"),
        (lambda d: d["systems"][0].update(extra=1), "extra"),
        (lambda d: d["rules"].append({"name": ""}), "name"),
        (lambda d: d["systems"].append({"name": ""}), "name"),
        (lambda d: d.update(realistic="也许"), "realistic"),
    ],
)
def test_invalid_documents_are_rejected_and_nothing_is_stored(tmp_path, nid, edit, message):
    good = abilities.put_abilities(tmp_path, nid, _doc())
    bad = copy.deepcopy(good)
    edit(bad)
    with pytest.raises(InvalidInput, match=message):
        abilities.put_abilities(tmp_path, nid, bad)
    assert abilities.get_abilities(tmp_path, nid) == good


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
    dup["rules"][0]["id"] = dup["systems"][0]["id"]
    with pytest.raises(InvalidInput, match="重复"):
        abilities.put_abilities(tmp_path, nid, dup)
    badshape = copy.deepcopy(saved)
    badshape["rules"][0]["id"] = "../x"
    with pytest.raises(InvalidInput):
        abilities.put_abilities(tmp_path, nid, badshape)


def test_realistic_mode_keeps_everything_that_was_written(tmp_path, nid):
    doc = _doc()
    doc.update(realistic=True, supernatural="只有一个会预知的人")
    saved = abilities.put_abilities(tmp_path, nid, doc)
    assert saved["realistic"] is True and saved["supernatural"] == "只有一个会预知的人" and saved["systems"]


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
