"""设定、派系、人物是 book.db 里的对象：按 id 读写，派系的整份文本与人物结构互转。"""

import threading

import pytest
from conftest import fake_id

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, chapterstore, db, docs, ids, novels, refs, shelf
from novel_platform.storage.models import Card, Chapter, Doc, Faction, Person, Volume

CATS = {"总纲": "故事基础", "主角派系": "角色设计", "敌对派系": "角色设计", "世界观": "世界设定"}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


def named(tmp_path, nid, name):
    return docs.find_by_name(tmp_path, nid, name, CATS)


def fid(tmp_path, nid, name="主角派系"):
    return named(tmp_path, nid, name)["id"]


def people_of(tmp_path, nid, faction_id):
    return docs.get_faction(tmp_path, nid, faction_id)["people"]


# ---- has_content ----


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", False),
        ("  \n\t\n", False),
        ("# 主角派系", False),
        ("# 标题\n\n## 人名\n  \n", False),
        ("# 标题\n正文", True),
        ("只有一行", True),
        ("#不是标题也算标题行", False),
    ],
)
def test_has_content(text, expected):
    assert docs.has_content(text) is expected


# ---- list_docs ----


def test_list_docs_without_any_object_lists_registered_in_order_with_empty_text(tmp_path, nid):
    listed = docs.list_docs(tmp_path, nid, CATS)
    assert [(d["name"], d["category"], d["text"], d["kind"]) for d in listed] == [
        ("总纲", "故事基础", "", "doc"),
        ("主角派系", "角色设计", "", "faction"),
        ("敌对派系", "角色设计", "", "faction"),
        ("世界观", "世界设定", "", "doc"),
    ]
    assert all(len(d["id"]) == ids.ID_LEN for d in listed)


def test_list_docs_is_stable_across_calls(tmp_path, nid):
    assert docs.list_docs(tmp_path, nid, CATS) == docs.list_docs(tmp_path, nid, CATS)


def test_list_docs_adds_a_newly_registered_doc_later(tmp_path, nid):
    docs.list_docs(tmp_path, nid, CATS)
    listed = docs.list_docs(tmp_path, nid, {**CATS, "新登记": "世界设定"})
    assert [d["name"] for d in listed] == ["总纲", "主角派系", "敌对派系", "世界观", "新登记"]


def test_list_docs_puts_author_added_after_registered_in_same_category_in_creation_order(tmp_path, nid):
    docs.create_doc(tmp_path, nid, "角色设计", "乙派", "b", CATS)
    docs.create_doc(tmp_path, nid, "角色设计", "甲派", "a", CATS)
    docs.create_doc(tmp_path, nid, "故事基础", "补充", "c", CATS)
    names = [d["name"] for d in docs.list_docs(tmp_path, nid, CATS)]
    assert names == ["总纲", "补充", "主角派系", "敌对派系", "乙派", "甲派", "世界观"]


def test_list_docs_author_categories_come_after_registered_in_creation_order(tmp_path, nid):
    for category, name in (("乙类", "乙1"), ("甲类", "甲1"), ("乙类", "乙2")):
        docs.create_doc(tmp_path, nid, category, name, "x", CATS)
    names = [d["name"] for d in docs.list_docs(tmp_path, nid, CATS)]
    assert names == ["总纲", "主角派系", "敌对派系", "世界观", "乙1", "乙2", "甲1"]


def test_list_docs_faction_text_is_intro_plus_person_sections_and_has_people(tmp_path, nid):
    docs.write_faction(tmp_path, nid, fid(tmp_path, nid), CANONICAL)
    entry = named(tmp_path, nid, "主角派系")
    assert entry["text"] == CANONICAL
    assert [(p["name"], p["tags"]) for p in entry["people"]] == [
        ("林风", ["主角", "主角团"]),
        ("陈玄", []),
        ("空人", []),
    ]
    assert all(len(p["id"]) == ids.ID_LEN for p in entry["people"])
    assert "people" not in named(tmp_path, nid, "总纲")


def test_list_docs_missing_novel_and_bad_id(tmp_path):
    with pytest.raises(NotFound):
        docs.list_docs(tmp_path, "0" * 32, CATS)
    with pytest.raises(InvalidInput):
        docs.list_docs(tmp_path, "../x", CATS)


# ---- get_* / find_object / find_by_name ----


def test_get_doc_faction_person_and_wrong_kind_or_bad_shape(tmp_path, nid):
    doc = named(tmp_path, nid, "总纲")
    faction = docs.get_faction(tmp_path, nid, fid(tmp_path, nid))
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "甲", "tags": ["t"], "body": "x"})
    assert docs.get_doc(tmp_path, nid, doc["id"])["name"] == "总纲"
    assert docs.get_person(tmp_path, nid, person["id"]) == {**person, "faction_id": faction["id"]}
    for getter, wrong in ((docs.get_doc, faction["id"]), (docs.get_faction, doc["id"]), (docs.get_person, doc["id"])):
        with pytest.raises(NotFound):
            getter(tmp_path, nid, wrong)
        with pytest.raises(InvalidInput):
            getter(tmp_path, nid, "../x")


def test_find_object_tells_the_kind_and_rejects_unknown(tmp_path, nid):
    doc, faction = named(tmp_path, nid, "总纲"), named(tmp_path, nid, "主角派系")
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "甲"})
    assert docs.find_object(tmp_path, nid, doc["id"])[0] == "doc"
    assert docs.find_object(tmp_path, nid, faction["id"])[0] == "faction"
    kind, found = docs.find_object(tmp_path, nid, person["id"])
    assert kind == "person" and found["name"] == "甲"
    with pytest.raises(NotFound):
        docs.find_object(tmp_path, nid, fake_id("zzzz"))
    with pytest.raises(InvalidInput):
        docs.find_object(tmp_path, nid, "ZZ")


def test_find_by_name(tmp_path, nid):
    assert named(tmp_path, nid, "世界观")["category"] == "世界设定"
    assert named(tmp_path, nid, "没有这份") is None


# ---- write_doc / write_faction ----


def test_write_doc_roundtrip_overwrites_and_keeps_id(tmp_path, nid):
    doc_id = named(tmp_path, nid, "总纲")["id"]
    docs.write_doc(tmp_path, nid, doc_id, "v1\n第二行")
    docs.write_doc(tmp_path, nid, doc_id, "v2")
    assert docs.get_doc(tmp_path, nid, doc_id)["text"] == "v2"
    assert named(tmp_path, nid, "总纲")["id"] == doc_id


def test_updated_at_moves_only_when_the_content_really_changed(tmp_path, nid, monkeypatch):
    ticks = iter(f"2030-01-01T00:00:{i:02d}.000000+00:00" for i in range(1, 60))
    monkeypatch.setattr(docs, "stamp", lambda: next(ticks))  # 不依赖系统时钟精度：每次取到的时间严格递增
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    doc_id = named(tmp_path, nid, "总纲")["id"]
    docs.write_doc(tmp_path, nid, doc_id, "v1")

    def stamps():
        with db.session(tmp_path, nid) as s:
            return (
                s.get(Doc, doc_id).updated_at,
                s.get(Faction, f).updated_at,
                {p.name: p.updated_at for p in s.get(Faction, f).people},
            )

    before = stamps()
    docs.write_doc(tmp_path, nid, doc_id, "v1")
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    assert stamps() == before  # 原样重写：谁都不算改过
    docs.write_doc(tmp_path, nid, doc_id, "v2")
    assert stamps()[0] > before[0]
    rewritten = CANONICAL.replace("没有标签", "多了一句描述")
    assert rewritten != CANONICAL
    docs.write_faction(tmp_path, nid, f, rewritten)
    after = stamps()
    assert after[2]["陈玄"] > before[2]["陈玄"] and after[2]["林风"] == before[2]["林风"]


def test_write_doc_rejects_unknown_and_a_faction_id(tmp_path, nid):
    with pytest.raises(NotFound):
        docs.write_doc(tmp_path, nid, fake_id("zzzz"), "x")
    with pytest.raises(NotFound):
        docs.write_doc(tmp_path, nid, fid(tmp_path, nid), "x")
    with pytest.raises(InvalidInput):
        docs.write_doc(tmp_path, nid, "../x", "x")


def test_write_faction_matches_people_by_name_keeping_ids(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    before = {p["name"]: p["id"] for p in people_of(tmp_path, nid, f)}
    rewritten = "# 新介绍\n\n## 陈玄\n标签：师父\n\n改过了\n\n## 林风\n\n也改了\n\n## 新人\n标签：配角\n\n刚来\n"
    docs.write_faction(tmp_path, nid, f, rewritten)
    after = people_of(tmp_path, nid, f)
    assert [p["name"] for p in after] == ["陈玄", "林风", "新人"]  # 顺序跟新文本
    assert after[0] == {"id": before["陈玄"], "name": "陈玄", "tags": ["师父"], "body": "改过了"}
    assert after[1]["id"] == before["林风"] and after[1]["tags"] == [] and after[1]["body"] == "也改了"
    assert after[2]["id"] not in before.values()  # 新名字新 id
    assert docs.get_faction(tmp_path, nid, f)["text"] == docs.join_doc("# 新介绍", after)
    with db.session(tmp_path, nid) as s:  # 文本里没有的"空人"从库里删掉了
        assert s.get(Person, before["空人"]) is None
        assert s.query(Person).count() == 3


def test_write_faction_with_empty_text_clears_intro_and_people(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    docs.write_faction(tmp_path, nid, f, "")
    assert docs.get_faction(tmp_path, nid, f)["text"] == "" and people_of(tmp_path, nid, f) == []


def test_write_faction_rejects_duplicate_or_nameless_people_and_changes_nothing(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    for bad in ("## 甲\nx\n\n## 甲\ny\n", "## \nx\n"):
        with pytest.raises(InvalidInput):
            docs.write_faction(tmp_path, nid, f, bad)
    assert docs.get_faction(tmp_path, nid, f)["text"] == CANONICAL


# ---- create_doc / create_faction ----


def test_create_doc_returns_entry_with_id_and_is_listed(tmp_path, nid):
    made = docs.create_doc(tmp_path, nid, "魔法", "火系", "# 火系\n内容", CATS)
    assert made["kind"] == "doc" and made["category"] == "魔法" and len(made["id"]) == ids.ID_LEN
    assert docs.get_doc(tmp_path, nid, made["id"])["text"] == "# 火系\n内容"
    assert made in docs.list_docs(tmp_path, nid, CATS)


def test_create_doc_in_faction_category_makes_a_faction_from_whole_text(tmp_path, nid):
    made = docs.create_doc(tmp_path, nid, "角色设计", "第三派", "介绍\n\n## 甲\n标签：x\n\n人", CATS)
    assert made["kind"] == "faction" and made["people"][0]["name"] == "甲"
    assert made["text"] == docs.get_faction(tmp_path, nid, made["id"])["text"]


def test_create_doc_duplicate_name_any_kind_or_category_is_invalid_and_keeps_original(tmp_path, nid):
    docs.create_doc(tmp_path, nid, "魔法", "火系", "原", CATS)
    for category in ("魔法", "别类", "角色设计"):
        with pytest.raises(InvalidInput):
            docs.create_doc(tmp_path, nid, category, "火系", "新", CATS)
    assert named(tmp_path, nid, "火系")["text"] == "原"


def test_create_doc_name_of_a_registered_doc_or_faction_is_taken(tmp_path, nid):
    for name in ("总纲", "主角派系"):
        with pytest.raises(InvalidInput):
            docs.create_doc(tmp_path, nid, "别类", name, "x", CATS)


@pytest.mark.parametrize(("category", "name"), [("../x", "a"), ("魔法", "a/b"), ("a?b", "x"), ("魔法", ""), ("", "x")])
def test_create_doc_rejects_bad_category_or_name(tmp_path, nid, category, name):
    before = docs.list_docs(tmp_path, nid, CATS)
    with pytest.raises(InvalidInput):
        docs.create_doc(tmp_path, nid, category, name, "x", CATS)
    assert docs.list_docs(tmp_path, nid, CATS) == before


def test_create_doc_missing_novel(tmp_path):
    with pytest.raises(NotFound):
        docs.create_doc(tmp_path, "0" * 32, "魔法", "火系", "x", CATS)


def test_create_faction_is_empty_in_the_faction_category(tmp_path, nid):
    made = docs.create_faction(tmp_path, nid, "第三派", CATS)
    assert made["kind"] == "faction" and made["category"] == "角色设计" and made["text"] == "" and made["people"] == []
    assert not docs.has_content(docs.get_faction(tmp_path, nid, made["id"])["text"])


def test_create_faction_duplicates_and_bad_names(tmp_path, nid):
    docs.create_faction(tmp_path, nid, "第三派", CATS)
    for dup in ("第三派", "主角派系", "总纲"):  # 重名、与指导文件重名、与别类重名
        with pytest.raises(InvalidInput):
            docs.create_faction(tmp_path, nid, dup, CATS)
    for bad in ("a/b", "", "x" * 31, "a:b"):
        with pytest.raises(InvalidInput):
            docs.create_faction(tmp_path, nid, bad, CATS)


def test_names_are_unique_across_docs_and_factions_but_person_names_only_within_a_faction(tmp_path, nid):
    docs.create_doc(tmp_path, nid, "魔法", "火系", "x", CATS)
    with pytest.raises(InvalidInput):
        docs.create_faction(tmp_path, nid, "火系", CATS)
    docs.add_person(tmp_path, nid, fid(tmp_path, nid), {"name": "火系"})


# ---- split_doc / join_doc ----


def test_split_doc_empty_and_no_sections_is_all_intro():
    assert docs.split_doc("") == ("", [])
    assert docs.split_doc("\n\n只有前言\n第二行\n\n") == ("只有前言\n第二行", [])


def test_split_doc_intro_people_tags_and_bodies():
    text = "# 主角派系\n\n介绍一\n\n## 林风\n标签：主角、主角团, 剑修，\n\n少年。\n\n他很倔。\n\n## 陈玄\n没有标签行\n"
    intro, people = docs.split_doc(text)
    assert intro == "# 主角派系\n\n介绍一"
    assert people == [
        {"name": "林风", "tags": ["主角", "主角团", "剑修"], "body": "少年。\n\n他很倔。"},
        {"name": "陈玄", "tags": [], "body": "没有标签行"},
    ]


def test_split_doc_h3_does_not_split_and_name_only_section():
    intro, people = docs.split_doc("## 甲\n正文\n### 小节\n更多\n## 乙")
    assert intro == ""
    assert people == [
        {"name": "甲", "tags": [], "body": "正文\n### 小节\n更多"},
        {"name": "乙", "tags": [], "body": ""},
    ]


def test_split_doc_accepts_ascii_colon_and_tags_line_after_blank_line():
    _, people = docs.split_doc("## 甲\n\n标签:a、b\n正文")
    assert people[0]["tags"] == ["a", "b"] and people[0]["body"] == "正文"


def test_split_doc_handles_crlf():
    intro, people = docs.split_doc("前言\r\n## 甲\r\n标签：x\r\n正文\r\n")
    assert intro == "前言" and people == [{"name": "甲", "tags": ["x"], "body": "正文"}]


CANONICAL = "# 派系\n\n介绍\n\n## 林风\n标签：主角、主角团\n\n少年。\n\n他很倔。\n\n## 陈玄\n\n没有标签\n\n## 空人\n"


def test_join_doc_is_inverse_and_idempotent_on_canonical_text():
    assert docs.join_doc(*docs.split_doc(CANONICAL)) == CANONICAL
    messy = "介绍\n\n\n## 甲\n标签： a ，b\n\n\n正文\n\n\n"
    once = docs.join_doc(*docs.split_doc(messy))
    assert docs.join_doc(*docs.split_doc(once)) == once
    assert docs.split_doc(once) == docs.split_doc(messy)


def test_join_doc_empty_and_intro_only_and_people_only():
    assert docs.join_doc("", []) == ""
    assert docs.join_doc("\n介绍\n", []) == "介绍\n"
    assert docs.join_doc("", [{"name": "甲", "tags": [], "body": "x"}]) == "## 甲\n\nx\n"


# ---- add_person / set_person / delete_object ----


def test_add_person_appends_to_end_and_returns_id(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    made = docs.add_person(tmp_path, nid, f, {"name": "新人", "tags": ["配角"], "body": "刚来"})
    people = people_of(tmp_path, nid, f)
    assert [p["name"] for p in people] == ["林风", "陈玄", "空人", "新人"]
    assert people[-1] == made == {"id": made["id"], "name": "新人", "tags": ["配角"], "body": "刚来"}
    assert docs.get_faction(tmp_path, nid, f)["text"].startswith("# 派系\n\n介绍")


def test_add_person_to_empty_faction_and_defaults(tmp_path, nid):
    made = docs.create_faction(tmp_path, nid, "新派", CATS)
    docs.add_person(tmp_path, nid, made["id"], {"name": "甲"})
    assert docs.get_faction(tmp_path, nid, made["id"])["text"] == "## 甲\n"


def test_add_person_duplicate_in_same_faction_rejected_but_other_faction_allowed(tmp_path, nid):
    f, g = fid(tmp_path, nid), fid(tmp_path, nid, "敌对派系")
    docs.add_person(tmp_path, nid, f, {"name": "甲", "tags": [], "body": "a"})
    with pytest.raises(InvalidInput):
        docs.add_person(tmp_path, nid, f, {"name": "甲", "tags": [], "body": "b"})
    assert people_of(tmp_path, nid, f)[0]["body"] == "a"
    docs.add_person(tmp_path, nid, g, {"name": "甲", "tags": [], "body": "c"})


@pytest.mark.parametrize(
    "person",
    [
        {"name": ""},
        {"name": "  "},
        {"name": "两\n行"},
        {"name": "带#号"},
        {"name": "长" * 31},
        {"name": "甲", "tags": ["a、b"]},
        {"name": "甲", "tags": [""]},
        {"name": "甲", "tags": ["a\nb"]},
        {"name": "甲", "body": "前\n## 乙\n后"},
        {"tags": ["a"]},
    ],
)
def test_add_person_rejects_bad_person_and_writes_nothing(tmp_path, nid, person):
    f = fid(tmp_path, nid)
    with pytest.raises(InvalidInput):
        docs.add_person(tmp_path, nid, f, person)
    assert people_of(tmp_path, nid, f) == []


def test_add_person_to_unknown_or_non_faction_is_not_found(tmp_path, nid):
    with pytest.raises(NotFound):
        docs.add_person(tmp_path, nid, fake_id("zzzz"), {"name": "甲"})
    with pytest.raises(NotFound):
        docs.add_person(tmp_path, nid, named(tmp_path, nid, "总纲")["id"], {"name": "甲"})


def test_add_person_to_author_created_faction(tmp_path, nid):
    made = docs.create_doc(tmp_path, nid, "角色设计", "自建派", "", CATS)
    docs.add_person(tmp_path, nid, made["id"], {"name": "甲", "tags": ["t"]})
    assert people_of(tmp_path, nid, made["id"])[0]["tags"] == ["t"]


def test_set_person_replaces_in_place_and_can_rename_keeping_id(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    before = people_of(tmp_path, nid, f)
    docs.set_person(tmp_path, nid, before[1]["id"], {"name": "陈玄子", "tags": ["师父"], "body": "新"})
    people = people_of(tmp_path, nid, f)
    assert [p["name"] for p in people] == ["林风", "陈玄子", "空人"]
    assert people[1] == {"id": before[1]["id"], "name": "陈玄子", "tags": ["师父"], "body": "新"}
    assert people[0] == before[0]
    assert docs.get_person(tmp_path, nid, before[1]["id"])["name"] == "陈玄子"  # 改名后按 id 仍找得到


def test_set_person_missing_is_not_found_and_rename_collision_rejected(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    by_name = {p["name"]: p["id"] for p in people_of(tmp_path, nid, f)}
    with pytest.raises(NotFound):
        docs.set_person(tmp_path, nid, fake_id("zzzz"), {"name": "x"})
    with pytest.raises(InvalidInput):
        docs.set_person(tmp_path, nid, by_name["陈玄"], {"name": "林风"})
    docs.set_person(tmp_path, nid, by_name["陈玄"], {"name": "陈玄", "body": "同名自改"})  # 保持原名可以
    with pytest.raises(InvalidInput):
        docs.set_person(tmp_path, nid, by_name["陈玄"], {"name": "坏#名"})
    assert [p["name"] for p in people_of(tmp_path, nid, f)] == ["林风", "陈玄", "空人"]


def test_delete_person_closes_the_gap_in_order(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    first = people_of(tmp_path, nid, f)[0]["id"]
    docs.delete_object(tmp_path, nid, "person", first)
    docs.add_person(tmp_path, nid, f, {"name": "尾巴"})
    assert [p["name"] for p in people_of(tmp_path, nid, f)] == ["陈玄", "空人", "尾巴"]
    with db.session(tmp_path, nid) as s:
        assert [p.position for p in s.get(Faction, f).people] == [1, 2, 3]
    with pytest.raises(NotFound):
        docs.delete_object(tmp_path, nid, "person", first)


def test_delete_faction_deletes_its_people_by_foreign_key_cascade(tmp_path, nid):
    f = fid(tmp_path, nid)
    docs.write_faction(tmp_path, nid, f, CANONICAL)
    docs.delete_object(tmp_path, nid, "faction", f)
    with db.session(tmp_path, nid) as s:
        assert s.query(Person).count() == 0 and s.get(Faction, f) is None


def test_delete_doc_and_wrong_kind(tmp_path, nid):
    made = docs.create_doc(tmp_path, nid, "魔法", "火系", "x", CATS)
    with pytest.raises(NotFound):
        docs.delete_object(tmp_path, nid, "faction", made["id"])
    docs.delete_object(tmp_path, nid, "doc", made["id"])
    assert named(tmp_path, nid, "火系") is None


# ---- 对象 id：全书唯一 ----


def test_every_object_id_is_distinct_across_all_kinds(tmp_path, nid):
    volume = shelf.create_volume(tmp_path, nid)
    for i in range(30):
        docs.create_doc(tmp_path, nid, "魔法", f"设定{i}", "x", CATS)
        docs.add_person(tmp_path, nid, fid(tmp_path, nid), {"name": f"人{i}"})
        card_id = cardstore.new_card_id(tmp_path, nid)
        shelf.add_card(tmp_path, nid, card_id, "# 卡\n内容", volume_id=volume)
        chapterstore.add_card_chapter(tmp_path, nid, card_id, "题", "文")
    with db.session(tmp_path, nid) as s:
        all_ids = [row.id for model in (Volume, Card, Chapter, Doc, Faction, Person) for row in s.query(model)]
    assert len(all_ids) == len(set(all_ids)) > 120


def test_new_id_skips_ids_already_used_by_any_kind(tmp_path, nid, monkeypatch):
    taken = named(tmp_path, nid, "总纲")["id"]  # 设定的 id，拿来挡一个"卡"的新 id
    letters = iter([*taken, *fake_id("zzzz")])
    monkeypatch.setattr(ids.secrets, "choice", lambda chars: next(letters))
    with db.session(tmp_path, nid) as s:
        assert ids.new_id(s) == fake_id("zzzz")


# ---- 并发：同一派系的多个编辑在库事务里串行 ----


def test_concurrent_add_person_keeps_every_person(tmp_path, nid):
    f = fid(tmp_path, nid)
    errors = []

    def work(i):
        try:
            docs.add_person(tmp_path, nid, f, {"name": f"人{i}", "tags": [], "body": f"介绍{i}"})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    people = people_of(tmp_path, nid, f)
    assert sorted(p["name"] for p in people) == sorted(f"人{i}" for i in range(12))
    assert len({p["id"] for p in people}) == 12


# ---- 引用（ref）按 id ----


def test_person_ref_survives_rename_and_write_does_not_rename(tmp_path, nid):
    person = docs.add_person(tmp_path, nid, fid(tmp_path, nid), {"name": "旧名", "tags": ["a"], "body": "描述"})
    ref = f"person:{person['id']}"
    assert refs.read_ref(tmp_path, nid, ref, CATS) == "标签：a\n\n描述"
    docs.set_person(tmp_path, nid, person["id"], {"name": "新名", "tags": ["a"], "body": "描述"})
    assert refs.ref_exists(tmp_path, nid, ref, CATS)
    refs.write_ref(tmp_path, nid, ref, "标签：b\n\n改了", CATS)
    assert docs.get_person(tmp_path, nid, person["id"])["name"] == "新名"
    assert refs.read_ref(tmp_path, nid, ref, CATS) == "标签：b\n\n改了"


def test_faction_ref_text_equals_list_docs_text_and_writing_it_keeps_person_ids(tmp_path, nid):
    f = fid(tmp_path, nid)
    ref = f"faction:{f}"
    refs.write_ref(tmp_path, nid, ref, CANONICAL, CATS)
    assert refs.read_ref(tmp_path, nid, ref, CATS) == named(tmp_path, nid, "主角派系")["text"] == CANONICAL
    before = {p["name"]: p["id"] for p in people_of(tmp_path, nid, f)}
    refs.write_ref(tmp_path, nid, ref, CANONICAL.replace("少年。", "青年。"), CATS)
    assert {p["name"]: p["id"] for p in people_of(tmp_path, nid, f)} == before


def test_ref_of_the_wrong_kind_or_missing_object_is_not_found(tmp_path, nid):
    doc_id = named(tmp_path, nid, "总纲")["id"]
    for ref in (f"faction:{doc_id}", f"person:{doc_id}", f"doc:{fake_id('zzzz')}", f"person:{fake_id('zzzz')}"):
        with pytest.raises(NotFound):
            refs.write_ref(tmp_path, nid, ref, "x", CATS)
        assert not refs.ref_exists(tmp_path, nid, ref, CATS)


@pytest.mark.parametrize("bad", ["doc:总纲", "person:甲派:林风", "faction:", "doc:ABCD", "doc:../x", "thing:abcd"])
def test_parse_ref_rejects_name_based_and_malformed_refs(bad):
    with pytest.raises(InvalidInput):
        refs.parse_ref(bad)


def test_delete_ref_of_each_object_kind(tmp_path, nid):
    f = fid(tmp_path, nid)
    person = docs.add_person(tmp_path, nid, f, {"name": "甲"})
    doc = docs.create_doc(tmp_path, nid, "魔法", "火系", "x", CATS)
    for ref in (f"person:{person['id']}", f"doc:{doc['id']}", f"faction:{f}"):
        refs.delete_ref(tmp_path, nid, ref, CATS)
        assert not refs.ref_exists(tmp_path, nid, ref, CATS)
        with pytest.raises(NotFound):
            refs.delete_ref(tmp_path, nid, ref, CATS)


# ---- check_name：设定名、派系名和类别名共用 ----


@pytest.mark.parametrize("bad", [".", "..", ".hidden", "a/b", "a\b", "", "  ", "总纲 ", "x" * 31, "CON", "a?b"])
def test_check_name_rejects_unsafe_names(bad):
    with pytest.raises(InvalidInput):
        docs.check_name(bad)


@pytest.mark.parametrize("good", ["总纲", "a.b", "x" * 30, "主角 派系"])
def test_check_name_returns_good_names_unchanged(good):
    assert docs.check_name(good) == good


def test_dot_names_cannot_be_created_as_docs_or_categories(tmp_path, nid):
    for category, name in (("..", "总纲2"), ("设定", ".."), (".git", "x"), ("设定", ".x")):
        with pytest.raises(InvalidInput):
            docs.create_doc(tmp_path, nid, category, name, "x", CATS)


# ---- id 的位数与形状：所有类型共用 ids.ID_LEN ----


def test_every_kind_of_object_gets_an_id_of_id_len(tmp_path, nid):
    vol = shelf.create_volume(tmp_path, nid)
    second_vol = shelf.create_volume(tmp_path, nid)
    card_id = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card_id, "# 卡\n正文", volume_id=vol)
    chapter = chapterstore.add_card_chapter(tmp_path, nid, card_id, "章", "文")
    doc = docs.create_doc(tmp_path, nid, "世界设定", "魔法", "内容", CATS)
    faction = docs.create_faction(tmp_path, nid, "新派", CATS)
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "甲"})
    for made in (vol, second_vol, card_id, chapter["id"], doc["id"], faction["id"], person["id"]):
        assert len(made) == ids.ID_LEN
        assert ids.check_id(made, "对象") == made
    assert chapterstore.new_chapter_id(tmp_path, nid) and len(chapterstore.new_chapter_id(tmp_path, nid)) == ids.ID_LEN


def test_check_id_rejects_old_lengths_uppercase_and_symbols():
    ids.check_id("a1" * (ids.ID_LEN // 2), "对象")
    for bad in (
        "ab12",
        "abc",
        "a" * (ids.ID_LEN - 1),
        "a" * (ids.ID_LEN + 1),
        "A" * ids.ID_LEN,
        "a" * (ids.ID_LEN - 1) + "-",
        "../" + "a" * 9,
        "",
        None,
        12,
    ):
        with pytest.raises(InvalidInput):
            ids.check_id(bad, "对象")
    with pytest.raises(InvalidInput) as exc:  # 文案是给作者看的：不含 id，也没有只给模型的重试提示
        ids.check_id("ab12", "对象")
    assert str(exc.value) == "格式不对的对象"


def test_parse_ref_accepts_id_len_and_rejects_four_chars(tmp_path, nid):
    for kind in ("doc", "faction", "person", "outline", "card", "chapter"):
        assert refs.parse_ref(f"{kind}:{fake_id('ab12')}").parts == (fake_id("ab12"),)
        with pytest.raises(InvalidInput):
            refs.parse_ref(f"{kind}:ab12")


# ---- 固定的"未分配"派系 ----

UN_CATS = {"总纲": "故事基础", docs.UNASSIGNED: "角色设计", "世界观": "世界设定"}


def test_unassigned_is_registered_last_among_factions_and_has_no_intro(tmp_path, nid):
    made = docs.create_faction(tmp_path, nid, "北境", UN_CATS)
    docs.create_faction(tmp_path, nid, "南国", UN_CATS)
    names = [d["name"] for d in docs.list_docs(tmp_path, nid, UN_CATS) if d["kind"] == docs.FACTION]
    assert names == ["北境", "南国", docs.UNASSIGNED]  # 作者新建的在前，未分配固定最后
    un = docs.find_by_name(tmp_path, nid, docs.UNASSIGNED, UN_CATS)
    docs.write_faction(tmp_path, nid, un["id"], "## 罗兰\n标签：主角\n\n商人")  # 只有人物小节：允许
    docs.write_faction(tmp_path, nid, made["id"], "介绍一段")  # 别的派系照常能写介绍


def test_unassigned_cannot_get_an_intro_be_deleted_or_duplicated(tmp_path, nid):
    un = docs.find_by_name(tmp_path, nid, docs.UNASSIGNED, UN_CATS) or docs.create_faction(
        tmp_path, nid, docs.UNASSIGNED, UN_CATS
    )
    with pytest.raises(InvalidInput):
        docs.write_faction(tmp_path, nid, un["id"], "介绍\n\n## 罗兰\n标签：主角\n\n商人")
    with pytest.raises(InvalidInput):  # 只改介绍的路径也走同一处校验
        docs.write_faction(tmp_path, nid, un["id"], docs.faction_text_with_intro(tmp_path, nid, un["id"], "x"))
    with pytest.raises(InvalidInput):
        docs.delete_object(tmp_path, nid, docs.FACTION, un["id"])
    with pytest.raises(InvalidInput):
        docs.create_faction(tmp_path, nid, docs.UNASSIGNED, UN_CATS)  # 其他派系不得叫这个名字


def test_old_book_keeps_its_factions_and_gains_an_empty_unassigned(tmp_path, nid):
    old = {"总纲": "故事基础", "主角派系": "角色设计", "敌对派系": "角色设计"}
    first = docs.find_by_name(tmp_path, nid, "主角派系", old)  # 老书：指导文件登记的旧派系已经在库里
    docs.write_faction(tmp_path, nid, first["id"], "主角这边\n\n## 罗兰\n标签：主角\n\n商人")
    got = {
        d["name"]: d
        for d in docs.list_docs(tmp_path, nid, {**old, docs.UNASSIGNED: "角色设计"})
        if d["kind"] == docs.FACTION
    }
    assert list(got) == ["主角派系", "敌对派系", docs.UNASSIGNED]
    assert [p["name"] for p in got["主角派系"]["people"]] == ["罗兰"] and got["主角派系"]["text"].startswith("主角这边")
    assert got[docs.UNASSIGNED]["people"] == [] and got[docs.UNASSIGNED]["text"] == ""
