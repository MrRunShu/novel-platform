"""节点模板表的加载校验，以及按模板创建节点（设定、派系、人物、新大类）。"""

import copy

import pytest

from conftest import fake_id
from novel_platform import templates
from novel_platform.errors import InvalidInput
from novel_platform.errors import NotFound
from novel_platform.storage import changes, docs, novels, refs

CATS = {"总纲": "故事基础", "主角派系": "角色设计", "敌对派系": "角色设计", "世界观": "世界设定"}


@pytest.fixture
def nid(tmp_path):
    n = novels.create(tmp_path, "书")
    return n


def create(tmp_path, nid, template, parent, name, content="", who="ai", first_doc=None):
    return templates.create_node(tmp_path, nid, template, parent, name, content, CATS, who, first_doc)


def faction(tmp_path, nid, name):
    """派系 name 的 ref，建人物时当 parent。"""
    return refs.make_ref("faction", docs.find_by_name(tmp_path, nid, name, CATS)["id"])


def listed(tmp_path, nid):
    return {d["name"]: d for d in docs.list_docs(tmp_path, nid, CATS)}


# ---- 模板表 ----


def raw():
    return copy.deepcopy(
        {
            "templates": [
                {
                    "id": "category",
                    "title": "分类",
                    "spec": "x",
                    "parent": [],
                    "modules": [{"id": "m", "title": "设定", "child_template": "doc"}],
                    "required": [],
                },
                {"id": "doc", "title": "设定", "spec": "x", "parent": ["category"], "modules": [], "required": []},
                {"id": "faction", "title": "派系", "spec": "x", "parent": ["category"], "modules": [], "required": []},
            ],
            "category_children": {"角色设计": "faction"},
        }
    )


def test_shipped_templates_load():
    table = templates.load_templates()
    assert {t.id for t in table.templates} == {
        "world",
        "category",
        "faction",
        "doc",
        "person",
        "volume",
        "card",
        "chapter",
    }
    assert table.category_children == {"角色设计": "faction"}
    assert all(t.spec and len(t.modules) <= 1 for t in table.templates)


def test_minimal_valid_table():
    assert templates.parse_templates(raw()).faction_category() == "角色设计"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["templates"][0].pop("spec"),
        lambda d: d["templates"][1].update(parent=["nope"]),
        lambda d: d["templates"][0]["modules"][0].update(child_template="nope"),
        lambda d: d["category_children"].update({"角色设计": "nope"}),
        lambda d: d["templates"].append(dict(d["templates"][1])),
        lambda d: d["templates"].pop(0),
        lambda d: d.pop("category_children"),
    ],
)
def test_invalid_table_raises_invalid_input(mutate):
    data = raw()
    mutate(data)
    with pytest.raises(InvalidInput):
        templates.parse_templates(data)


def test_list_templates_shape():
    out = templates.list_templates()
    assert set(out) == {"templates", "category_children"}
    person = next(t for t in out["templates"] if t["id"] == "person")
    assert person["parent"] == ["faction"] and person["required"] == ["name", "body"]
    assert set(person) == {"id", "title", "spec", "parent", "modules", "required", "accent"}
    assert next(t for t in out["templates"] if t["id"] == "category")["modules"][0]["child_template"] == "doc"


@pytest.mark.parametrize("accent", templates.ACCENTS)
def test_accent_accepts_each_known_value(accent):
    data = raw()
    data["templates"][1]["accent"] = accent
    assert templates.parse_templates(data).templates[1].accent == accent


@pytest.mark.parametrize("bad", ["moss", "", "石墨绿"])
def test_invalid_accent_names_the_allowed_values(bad):
    data = raw()
    data["templates"][1]["accent"] = bad
    with pytest.raises(InvalidInput, match="forest / camel / graphite"):
        templates.parse_templates(data)


def test_accent_defaults_to_graphite_and_is_listed():
    assert all(t["accent"] == "graphite" for t in templates.list_templates()["templates"])
    data = raw()
    data["templates"][1]["accent"] = "camel"
    table = templates.parse_templates(data)
    assert table.get(table.templates[1].id).accent == "camel"
    assert table.templates[0].accent == "graphite"


# ---- 正常路径 ----


def test_create_doc(tmp_path, nid):
    out = create(tmp_path, nid, "doc", "世界设定", "魔法体系", "魔力来自月亮")
    made = listed(tmp_path, nid)["魔法体系"]
    assert out["ref"] == f"doc:{made['id']}" and out["id"] == made["id"] and out["kind"] == "doc"
    assert "category" not in out and made["category"] == "世界设定" and made["text"] == "魔力来自月亮"
    log = changes.read_changes(tmp_path, nid)
    assert [r["ref"] for r in log] == [out["ref"]] and log[0]["change_id"] == out["change_id"]
    changes.undo_change(tmp_path, nid, out["change_id"], CATS)
    assert "魔法体系" not in listed(tmp_path, nid)


def test_create_faction_empty_and_with_intro(tmp_path, nid):
    out = create(tmp_path, nid, "faction", "角色设计", "中立派系")
    entry = listed(tmp_path, nid)["中立派系"]
    assert out["ref"] == f"faction:{entry['id']}" and entry["kind"] == "faction" and entry["text"] == ""
    create(tmp_path, nid, "faction", "角色设计", "商会", "靠买卖周旋")
    assert listed(tmp_path, nid)["商会"]["text"] == "靠买卖周旋\n"
    changes.undo_change(tmp_path, nid, out["change_id"], CATS)
    assert "中立派系" not in listed(tmp_path, nid)


def test_create_person_with_tags_returns_person_ref(tmp_path, nid):
    out = create(tmp_path, nid, "person", faction(tmp_path, nid, "主角派系"), "阿明", "标签：主角、少年\n\n爱吃面")
    [person] = listed(tmp_path, nid)["主角派系"]["people"]
    assert out["ref"] == f"person:{person['id']}" and out["id"] == person["id"] and out["kind"] == "person"
    assert person == {"id": person["id"], "name": "阿明", "tags": ["主角", "少年"], "body": "爱吃面"}
    assert [r["ref"] for r in changes.read_changes(tmp_path, nid)] == [out["ref"]]
    changes.undo_change(tmp_path, nid, out["change_id"], CATS)
    assert listed(tmp_path, nid)["主角派系"]["people"] == []


def test_create_person_in_custom_faction(tmp_path, nid):
    create(tmp_path, nid, "faction", "角色设计", "商会")
    create(tmp_path, nid, "person", faction(tmp_path, nid, "商会"), "老板", "很有钱")
    assert listed(tmp_path, nid)["商会"]["people"][0]["name"] == "老板"


def test_create_category_with_first_doc(tmp_path, nid):
    out = create(tmp_path, nid, "category", None, "地理", first_doc={"name": "大陆", "text": "三块大陆"})
    made = listed(tmp_path, nid)["大陆"]
    assert out == {
        "ref": f"doc:{made['id']}",
        "id": made["id"],
        "name": "大陆",
        "change_id": out["change_id"],
        "kind": "category",
        "category": "地理",
    }
    assert made["category"] == "地理"
    assert changes.read_changes(tmp_path, nid)[0]["ref"] == out["ref"]
    changes.undo_change(tmp_path, nid, out["change_id"], CATS)
    assert "地理" not in {d["category"] for d in docs.list_docs(tmp_path, nid, CATS)}  # 撤销后不留空大类
    # 新大类建成后，里面能继续建设定
    create(tmp_path, nid, "category", None, "地理", first_doc={"name": "大陆", "text": "x"})
    create(tmp_path, nid, "doc", "地理", "海洋", "很深")


# ---- 失败 ----


@pytest.mark.parametrize(
    ("args", "kwargs", "fragment"),
    [
        (("doc", "世界设定", "总纲", "x"), {}, "同名"),
        (("doc", "世界设定", "a/b", "x"), {}, "名字"),
        (("doc", "世界设定", "..", "x"), {}, "名字"),
        (("doc", "世界设定", "新设定", "  "), {}, "内容"),
        (("doc", "不存在的类", "新设定", "x"), {}, "类别不存在"),
        (("doc", None, "新设定", "x"), {}, "类别不存在"),
        (("doc", "角色设计", "新设定", "x"), {}, "只能建派系"),
        (("faction", "世界设定", "新派系"), {}, "只能建设定"),
        (("faction", "角色设计", "主角派系"), {}, "同名"),
        (("person", "不存在的派系", "路人", "x"), {}, "faction:<派系id>"),
        (("person", f"doc:{fake_id('abcd')}", "路人", "x"), {}, "faction:<派系id>"),
        (("person", None, "路人", "x"), {}, "faction:<派系id>"),
        (("person", "FACTION", "", "x"), {}, "名字"),
        (("person", "FACTION", "路人", ""), {}, "人物描述"),
        (("person", "FACTION", "a\nb", "x"), {}, "人物名字"),
        (("person", "FACTION", "路人", "标签：a\n\n## 另一个"), {}, "##"),
        (("category", None, "地理"), {}, "第一份设定"),
        (("category", None, "地理"), {"first_doc": {"name": "", "text": "x"}}, "第一份设定"),
        (("category", None, "地理"), {"first_doc": {"name": "大陆", "text": ""}}, "内容"),
        (("category", None, "地理"), {"first_doc": {"name": "总纲", "text": "x"}}, "同名"),
        (("category", None, "世界设定"), {"first_doc": {"name": "大陆", "text": "x"}}, "同名类别"),
        (("category", None, "a/b"), {"first_doc": {"name": "大陆", "text": "x"}}, "名字"),
        (("category", "角色设计", "地理"), {"first_doc": {"name": "大陆", "text": "x"}}, "parent"),
        (("world", None, "x", "x"), {}, "不能这样创建"),
        (("volume", None, "x", "x"), {}, "不能这样创建"),
        (("card", "01", "x", "x"), {}, "不能这样创建"),
        (("chapter", "01", "x", "x"), {}, "不能这样创建"),
        (("nope", None, "x", "x"), {}, "不认识"),
    ],
)
def test_create_failures(tmp_path, nid, args, kwargs, fragment):
    if args[0] == "person" and args[1] == "FACTION":  # 占位：换成真派系的 ref
        args = (args[0], faction(tmp_path, nid, "主角派系"), *args[2:])
    with pytest.raises(InvalidInput, match=fragment):
        create(tmp_path, nid, *args, **kwargs)
    assert changes.read_changes(tmp_path, nid) == []
    assert listed(tmp_path, nid)["主角派系"]["people"] == []


def test_create_person_in_a_missing_or_wrong_kind_of_faction_is_not_found(tmp_path, nid):
    doc_id = listed(tmp_path, nid)["总纲"]["id"]
    for parent in (f"faction:{fake_id('zzzz')}", f"faction:{doc_id}"):
        with pytest.raises(NotFound):
            create(tmp_path, nid, "person", parent, "路人", "x")
    assert changes.read_changes(tmp_path, nid) == []


def test_duplicate_person_in_same_faction_rejected_but_other_faction_ok(tmp_path, nid):
    create(tmp_path, nid, "person", faction(tmp_path, nid, "主角派系"), "阿明", "x")
    with pytest.raises(InvalidInput, match="已有人物"):
        create(tmp_path, nid, "person", faction(tmp_path, nid, "主角派系"), "阿明", "y")
    create(tmp_path, nid, "person", faction(tmp_path, nid, "敌对派系"), "阿明", "y")


def test_bad_who_writes_nothing(tmp_path, nid):
    with pytest.raises(InvalidInput, match="who"):
        create(tmp_path, nid, "doc", "世界设定", "新设定", "x", who="robot")
    assert "新设定" not in listed(tmp_path, nid)
