"""storage/refs.py、changes.py、undo.py：引用解析、写入入口、改动记录、作者标记、撤销。"""

import json
import threading

import pytest

from conftest import all_marks, fake_id
from novel_platform import templates
from novel_platform.storage import changes, docs, novels, plan, refs, undo
from novel_platform.storage.models import Volume
from novel_platform.errors import InvalidInput, NotFound

CATS = {"总纲": "故事基础", "势力甲": "角色设计"}


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


@pytest.fixture
def nid(tmp_path):
    n = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, n)
    return n


@pytest.fixture
def doc(tmp_path, nid):
    """设定"总纲"的 ref"""
    return refs.make_ref("doc", docs.find_by_name(tmp_path, nid, "总纲", CATS)["id"])


@pytest.fixture
def fac(tmp_path, nid):
    """派系"势力甲"的 ref"""
    return refs.make_ref("faction", docs.find_by_name(tmp_path, nid, "势力甲", CATS)["id"])


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def card(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "开头", "# 初遇\n\n两人在山门相见", volume=vol)
    plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "第一章", "正文一", volume=vol)
    return fake_id("abc")


@pytest.fixture
def chap(tmp_path, nid, card, vol):
    """card 里那一章的 ref"""
    return refs.chapter_ref(plan.read_card_chapters(tmp_path, nid, card, volume=vol)[0]["id"])


def authors(tmp_path, nid, ref):
    text = refs.read_ref(tmp_path, nid, ref, CATS)
    return [p["author"] for p in changes.paragraph_authors(tmp_path, nid, ref, text)]


# ---- parse_ref ----


@pytest.mark.parametrize(
    "ref, expected",
    [
        (f"doc:{fake_id('ab12')}", ("doc", (fake_id("ab12"),))),
        (f"faction:{fake_id('ab12')}", ("faction", (fake_id("ab12"),))),
        (f"person:{fake_id('0a9z')}", ("person", (fake_id("0a9z"),))),
        (f"outline:{fake_id('ab12')}", ("outline", (fake_id("ab12"),))),
        (f"card:{fake_id('abc')}", ("card", (fake_id("abc"),))),
        (f"chapter:{fake_id('ab12')}", ("chapter", (fake_id("ab12"),))),
        (f"chapter:{fake_id('0a9z')}", ("chapter", (fake_id("0a9z"),))),
    ],
)
def test_parse_ref_valid(ref, expected, vol):
    r = refs.parse_ref(ref)
    assert (r.kind, r.parts) == expected


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "doc",
        "doc:",
        "doc:a/b",
        "doc:..\\x",
        "doc:a:b",
        "doc:总纲",  # 旧格式（按名字）不再认
        "doc:ab12",  # 4 位（旧格式）
        "doc:AB12",
        "faction:",
        f"faction:{fake_id('a')}0",
        "person:势力甲:林风",  # 旧格式不再认
        "person:",
        "person:ab1",
        "outline:not-an-id",
        "outline:ab1",
        "outline:０１０１",
        "outline:ab12:cd34",
        "card:ab",
        "card:../x",
        "card:abc:extra",
        "card:01:abc",  # 旧格式不再认
        "chapter:",
        "chapter:ab12",  # 4 位（旧格式）
        f"chapter:{fake_id('a')}0",  # 13 位
        f"chapter:{fake_id('a')[:-1]}",  # 11 位
        "chapter:AB12",
        "chapter:ab1²",
        "chapter:01:abc:3",  # 旧格式不再认
        "chapter:ab1.",
        f"volume:{fake_id('ab12')}",
        None,
        3,
    ],
)
def test_parse_ref_invalid(ref):
    with pytest.raises(InvalidInput):
        refs.parse_ref(ref)


# ---- read_ref / ref_exists ----


def test_read_ref_each_kind(tmp_path, nid, card, chap, vol, doc, fac):
    docs.write_doc(tmp_path, nid, doc.removeprefix("doc:"), "# 总纲\n\n内容")
    plan.write_outline(tmp_path, nid, "卷纲正文", volume=vol)
    faction_id = fac.removeprefix("faction:")
    lin = docs.add_person(tmp_path, nid, faction_id, {"name": "林风", "tags": ["主角", "剑修"], "body": "少年"})
    plain = docs.add_person(tmp_path, nid, faction_id, {"name": "无标签", "tags": [], "body": "只有描述"})
    assert refs.read_ref(tmp_path, nid, doc, CATS) == "# 总纲\n\n内容"
    assert refs.read_ref(tmp_path, nid, f"outline:{vol}", CATS) == "卷纲正文"
    assert refs.read_ref(tmp_path, nid, f"card:{fake_id('abc')}", CATS) == "# 初遇\n\n两人在山门相见"
    assert refs.read_ref(tmp_path, nid, chap, CATS) == "# 第一章\n\n正文一"
    assert refs.read_ref(tmp_path, nid, f"person:{lin['id']}", CATS) == "标签：主角、剑修\n\n少年"
    assert refs.read_ref(tmp_path, nid, f"person:{plain['id']}", CATS) == "只有描述"
    expected = "## 林风\n标签：主角、剑修\n\n少年\n\n## 无标签\n\n只有描述\n"
    assert refs.read_ref(tmp_path, nid, fac, CATS) == expected


def test_read_ref_missing_is_not_found(tmp_path, nid, card):
    for ref in (
        f"doc:{fake_id('zzzz')}",
        f"faction:{fake_id('zzzz')}",
        f"card:{fake_id('zzz')}",
        f"chapter:{fake_id('zzzz')}",
        f"person:{fake_id('zzzz')}",
    ):
        with pytest.raises(NotFound):
            refs.read_ref(tmp_path, nid, ref, CATS)


def test_ref_exists(tmp_path, nid, card, chap, vol, doc, fac):
    def exists(ref):
        return refs.ref_exists(tmp_path, nid, ref, CATS)

    assert exists(fac) and exists(doc)  # 指导文件登记的设定和派系一开始就是零内容的对象，也算存在
    assert not exists(f"doc:{fake_id('zzzz')}") and not exists(f"faction:{fake_id('zzzz')}")
    assert not exists(fac.replace("faction:", "doc:"))  # 种类和 id 要对得上
    assert not exists(f"outline:{vol}")
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    assert exists(f"outline:{vol}")
    assert exists(f"card:{fake_id('abc')}") and not exists(f"card:{fake_id('zzz')}")
    assert exists(chap) and not exists(f"chapter:{fake_id('zzzz')}")
    assert not exists(f"person:{fake_id('zzzz')}")
    lin = docs.add_person(tmp_path, nid, fac.removeprefix("faction:"), {"name": "林风"})
    assert exists(f"person:{lin['id']}")


# ---- write_ref / delete_ref（直接写，不记录）----


def test_write_ref_does_not_record(tmp_path, nid, doc):
    refs.write_ref(tmp_path, nid, doc, "新的总纲", CATS)
    assert refs.read_ref(tmp_path, nid, doc, CATS) == "新的总纲"
    assert changes.read_changes(tmp_path, nid) == []
    assert all_marks(tmp_path, nid) == {}


def test_write_ref_doc_unknown_id_is_not_found_and_creates_nothing(tmp_path, nid):
    before = docs.list_docs(tmp_path, nid, CATS)
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"doc:{fake_id('zzzz')}", "x", CATS)
    assert docs.list_docs(tmp_path, nid, CATS) == before


def test_write_ref_outline_card_chapter(tmp_path, nid, card, chap, vol):
    refs.write_ref(tmp_path, nid, f"outline:{vol}", "卷纲", CATS)
    assert plan.read_outline(tmp_path, nid, volume=vol) == "卷纲"
    refs.write_ref(tmp_path, nid, f"card:{fake_id('abc')}", "# 新标题\n\n新内容", CATS)
    c = plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert (c["position"], c["body"], c["title"]) == ("开头", "# 新标题\n\n新内容", "新标题")  # 位置保留
    refs.write_ref(tmp_path, nid, chap, "# 改名\n\n新正文", CATS)
    ch = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]
    assert (ch["title"], ch["body"], ch["partial"]) == ("改名", "新正文", False)


def test_write_ref_card_and_chapter_must_exist(tmp_path, nid, card):
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"card:{fake_id('zzz')}", "# 新\n\n正文", CATS)
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"chapter:{fake_id('zzzz')}", "# 新\n\n正文", CATS)


def test_write_ref_person_sets_tags_and_body_and_must_exist(tmp_path, nid, fac):
    lin = docs.add_person(tmp_path, nid, fac.removeprefix("faction:"), {"name": "林风"})
    ref = f"person:{lin['id']}"
    refs.write_ref(tmp_path, nid, ref, "标签：主角、剑修\n\n少年", CATS)
    got = docs.get_person(tmp_path, nid, lin["id"])
    assert (got["name"], got["tags"], got["body"]) == ("林风", ["主角", "剑修"], "少年")
    refs.write_ref(tmp_path, nid, ref, "标签：反派\n\n后来黑化", CATS)
    assert docs.get_person(tmp_path, nid, lin["id"])["tags"] == ["反派"]
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"person:{fake_id('zzzz')}", "x", CATS)


def test_write_ref_faction_is_the_whole_text_and_matches_people_by_name(tmp_path, nid, fac):
    faction_id = fac.removeprefix("faction:")
    refs.write_ref(tmp_path, nid, fac, "介绍\n\n## 林风\n标签：主角\n\n少年\n", CATS)
    first = docs.get_faction(tmp_path, nid, faction_id)["people"][0]
    refs.write_ref(tmp_path, nid, fac, "新介绍\n\n## 林风\n标签：主角\n\n青年\n\n## 陈玄\n", CATS)
    people = docs.get_faction(tmp_path, nid, faction_id)["people"]
    assert [p["name"] for p in people] == ["林风", "陈玄"] and people[0]["id"] == first["id"]
    assert refs.read_ref(tmp_path, nid, fac, CATS) == "新介绍\n\n## 林风\n标签：主角\n\n青年\n\n## 陈玄\n"


def test_delete_ref(tmp_path, nid, card, chap, vol, doc, fac):
    person = refs.make_ref(
        "person", docs.add_person(tmp_path, nid, fac.removeprefix("faction:"), {"name": "林风"})["id"]
    )
    refs.delete_ref(tmp_path, nid, person, CATS)
    assert not refs.ref_exists(tmp_path, nid, person, CATS)
    with pytest.raises(NotFound):
        refs.delete_ref(tmp_path, nid, person, CATS)

    refs.delete_ref(tmp_path, nid, chap, CATS)
    assert plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol) == []
    with pytest.raises(NotFound):
        refs.delete_ref(tmp_path, nid, chap, CATS)
    refs.delete_ref(tmp_path, nid, f"card:{fake_id('abc')}", CATS)
    assert plan.read_cards(tmp_path, nid, volume=vol) == []

    refs.delete_ref(tmp_path, nid, doc, CATS)
    assert not refs.ref_exists(tmp_path, nid, doc, CATS)
    refs.delete_ref(tmp_path, nid, fac, CATS)  # 派系连它的人物
    assert not refs.ref_exists(tmp_path, nid, fac, CATS)

    refs.write_ref(tmp_path, nid, f"outline:{vol}", "卷纲", CATS)
    refs.delete_ref(tmp_path, nid, f"outline:{vol}", CATS)
    assert not refs.ref_exists(tmp_path, nid, f"outline:{vol}", CATS)
    refs.delete_ref(tmp_path, nid, f"outline:{vol}", CATS)  # 没有卷纲也不报错


def test_delete_ref_of_the_last_doc_in_an_author_category_removes_the_category(tmp_path, nid):
    made = docs.create_doc(tmp_path, nid, "地理", "地名", "x", CATS)
    refs.delete_ref(tmp_path, nid, f"doc:{made['id']}", CATS)
    assert "地理" not in {d["category"] for d in docs.list_docs(tmp_path, nid, CATS)}


# ---- apply_write ----


def test_apply_write_modify_each_kind(tmp_path, nid, card, chap, vol, fac):
    plan.write_outline(tmp_path, nid, "旧卷纲", volume=vol)
    texts = {
        fac: "派系介绍\n",  # 派系文本规整后以换行结尾
        f"outline:{vol}": "新卷纲",
        f"card:{fake_id('abc')}": "# 初遇改\n\n新内容",
        chap: "# 第一章改\n\n新正文",
    }
    for ref, text in texts.items():
        cid = changes.apply_write(tmp_path, nid, ref, text, "user", CATS)
        assert len(cid) == 12
        assert refs.read_ref(tmp_path, nid, ref, CATS) == text
    assert [c["ref"] for c in changes.read_changes(tmp_path, nid)] == list(reversed(list(texts)))


def test_apply_write_person_modify_twice(tmp_path, nid, fac):
    ref = refs.make_ref("person", docs.add_person(tmp_path, nid, fac.removeprefix("faction:"), {"name": "林风"})["id"])
    changes.apply_write(tmp_path, nid, ref, "标签：主角\n\n少年", "ai", CATS)
    changes.apply_write(tmp_path, nid, ref, "标签：主角\n\n青年", "user", CATS)
    log = changes.read_changes(tmp_path, nid)
    assert [c["summary"] for c in log] == [f"修改了 {ref}", f"修改了 {ref}"]
    assert [c["who"] for c in log] == ["user", "ai"]


def test_apply_write_of_an_object_that_does_not_exist_is_not_found_and_records_nothing(tmp_path, nid):
    for ref in (f"doc:{fake_id('zzzz')}", f"person:{fake_id('zzzz')}", f"faction:{fake_id('zzzz')}"):
        with pytest.raises(NotFound):
            changes.apply_write(tmp_path, nid, ref, "x", "ai", CATS)
    assert changes.read_changes(tmp_path, nid) == []


def test_apply_write_doc_and_custom_summary(tmp_path, nid, vol, doc):
    changes.apply_write(tmp_path, nid, doc, "内容", "ai", CATS)
    changes.apply_write(tmp_path, nid, f"outline:{vol}", "卷纲", "ai", CATS, summary="AI 写了卷纲")
    log = changes.read_changes(tmp_path, nid)
    assert log[0]["summary"] == "AI 写了卷纲"
    assert log[1]["summary"] == f"修改了 {doc}"


def test_apply_write_failure_records_nothing(tmp_path, nid, vol):
    with pytest.raises(NotFound):
        changes.apply_write(tmp_path, nid, f"card:{fake_id('zzz')}", "# x\n\ny", "ai", CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", "   ", "ai", CATS)
    assert changes.read_changes(tmp_path, nid) == []
    assert undo._store == {}


def test_apply_write_stores_text_as_written_to_disk(tmp_path, nid, card):
    # write_card 会去掉正文首尾空白；撤销比较的是落盘后的内容
    cid = changes.apply_write(tmp_path, nid, f"card:{fake_id('abc')}", "\n\n# 新\n\n内容\n\n", "ai", CATS)
    assert undo._store[nid][cid].new_text == "# 新\n\n内容"
    assert changes.undo_change(tmp_path, nid, cid, CATS) == f"card:{fake_id('abc')}"


# ---- 改动记录 ----


def test_read_changes_order_limit_and_bad_lines(tmp_path, nid, doc):
    for i in range(5):
        changes.apply_write(tmp_path, nid, doc, f"版本{i}", "ai", CATS, summary=f"第{i}次")
    with open(tmp_path / nid / "改动记录.jsonl", "a", encoding="utf-8") as f:
        f.write('这不是 json\n[1,2]\n\n{"没有id": 1}\n')
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid)] == [f"第{i}次" for i in (4, 3, 2, 1, 0)]
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid, limit=2)] == ["第4次", "第3次"]
    first = changes.read_changes(tmp_path, nid)[0]
    assert set(first) == {"time", "who", "ref", "summary", "change_id"}
    assert "T" in first["time"]


def test_read_changes_empty(tmp_path, nid):
    assert changes.read_changes(tmp_path, nid) == []


def test_record_change_validates_who_and_ref(tmp_path, nid, doc):
    with pytest.raises(InvalidInput):
        changes.record_change(tmp_path, nid, doc, "robot", "s", None, "x")
    with pytest.raises(InvalidInput):
        changes.record_change(tmp_path, nid, "bad", "ai", "s", None, "x")
    assert changes.read_changes(tmp_path, nid) == []


# ---- 作者标记 ----


def test_ai_write_marks_every_paragraph_ai(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "# 总纲\n\n甲段\n\n乙段", "ai", CATS)
    assert authors(tmp_path, nid, doc) == ["ai", "ai", "ai"]
    marks = all_marks(tmp_path, nid)[doc]
    assert [m["a"] for m in marks] == ["ai", "ai", "ai"]
    assert all(len(m["h"]) == 12 for m in marks)


def test_user_edit_of_one_paragraph_changes_only_that_one(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段\n\n丙段", "ai", CATS)
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙改了\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, doc) == ["ai", "user", "ai"]


def test_inserted_and_deleted_paragraphs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段\n\n丙段", "ai", CATS)
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n新插入\n\n乙段\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, doc) == ["ai", "user", "ai", "ai"]
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, doc) == ["ai", "ai"]
    assert len(all_marks(tmp_path, nid)[doc]) == 2  # 删掉的段不留旧哈希


def test_repeated_short_paragraphs_do_not_mix_up_authors(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "好\n\n是\n\n好\n\n是\n\n好", "ai", CATS)
    changes.apply_write(tmp_path, nid, doc, "好\n\n是\n\n好\n\n否\n\n好", "user", CATS)
    assert authors(tmp_path, nid, doc) == ["ai", "ai", "ai", "user", "ai"]


def test_punctuation_only_and_blank_blocks_are_not_paragraphs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n……\n\n\n\n---\n\n   \n\n乙段\n\n#", "ai", CATS)
    got = changes.paragraph_authors(tmp_path, nid, doc, "甲段\n\n……\n\n\n\n乙段")
    assert [p["text"] for p in got] == ["甲段", "乙段"]
    assert len(all_marks(tmp_path, nid)[doc]) == 2


def test_heading_line_counts_as_paragraph_and_text_is_stripped(tmp_path, nid, doc):
    got = changes.paragraph_authors(tmp_path, nid, doc, "# 标题\n\n  正文  \n")
    assert got == [{"text": "# 标题", "author": "user"}, {"text": "正文", "author": "user"}]


def test_paragraphs_without_marks_default_to_user(tmp_path, nid, doc):
    got = changes.paragraph_authors(tmp_path, nid, doc, "手写的")
    assert got == [{"text": "手写的", "author": "user"}]


def test_existing_unmarked_text_stays_user_when_ai_edits_one_paragraph(tmp_path, nid, doc):
    docs.write_doc(tmp_path, nid, doc.removeprefix("doc:"), "我写的甲\n\n我写的乙")  # 没经过 apply_write，没有标记
    changes.apply_write(tmp_path, nid, doc, "我写的甲\n\nAI 改的乙", "ai", CATS)
    assert authors(tmp_path, nid, doc) == ["user", "ai"]


def test_marks_are_per_ref(tmp_path, nid, doc, fac):
    changes.apply_write(tmp_path, nid, doc, "甲", "ai", CATS)
    changes.apply_write(tmp_path, nid, fac, "乙", "user", CATS)
    assert authors(tmp_path, nid, doc) == ["ai"]
    assert authors(tmp_path, nid, fac) == ["user"]
    assert set(all_marks(tmp_path, nid)) == {doc, fac}


def test_marks_snapshot_and_restore_roundtrip(tmp_path, nid, doc):
    assert changes.marks_snapshot(tmp_path, nid, doc) is None  # 没有记录
    changes.apply_write(tmp_path, nid, doc, "甲\n\n乙", "ai", CATS)
    snapshot = changes.marks_snapshot(tmp_path, nid, doc)
    assert [m["a"] for m in snapshot] == ["ai", "ai"]
    changes.mark_authors(tmp_path, nid, doc, "甲\n\n乙\n\n丙", "user")
    text = "甲\n\n乙\n\n丙"
    got = changes.paragraph_authors(tmp_path, nid, doc, text)
    assert [p["author"] for p in got] == ["ai", "ai", "user"]
    changes.restore_marks(tmp_path, nid, doc, snapshot)
    assert changes.marks_snapshot(tmp_path, nid, doc) == snapshot
    changes.restore_marks(tmp_path, nid, doc, None)  # None：回到没有记录
    assert changes.marks_snapshot(tmp_path, nid, doc) is None
    changes.restore_marks(tmp_path, nid, doc, None)  # 本来就没有也不算错


def test_marks_snapshot_distinguishes_no_record_from_empty_record(tmp_path, nid, doc):
    changes.mark_authors(tmp_path, nid, doc, "", "ai")
    assert changes.marks_snapshot(tmp_path, nid, doc) == []


def test_marks_on_a_missing_novel_are_not_found(tmp_path):
    with pytest.raises(NotFound):
        changes.marks_snapshot(tmp_path, "0" * 32, f"doc:{fake_id('abcd')}")
    with pytest.raises(NotFound):
        changes.paragraph_authors(tmp_path, "0" * 32, f"doc:{fake_id('abcd')}", "x")


# ---- 撤销 ----


def test_undo_restores_text_and_authors_and_logs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段", "user", CATS)
    cid = changes.apply_write(tmp_path, nid, doc, "甲段\n\nAI 的乙", "ai", CATS)
    assert authors(tmp_path, nid, doc) == ["user", "ai"]
    assert changes.undo_change(tmp_path, nid, cid, CATS) == doc
    assert refs.read_ref(tmp_path, nid, doc, CATS) == "甲段\n\n乙段"
    assert authors(tmp_path, nid, doc) == ["user", "user"]
    last = changes.read_changes(tmp_path, nid)[0]
    assert (last["who"], last["ref"]) == ("user", doc)
    assert last["summary"].startswith("撤销了")
    assert cid not in undo._store[nid]
    with pytest.raises(NotFound):  # 撤销过的不能再撤
        changes.undo_change(tmp_path, nid, cid, CATS)


def test_undo_of_the_first_write_to_an_empty_registered_doc_restores_empty_text(tmp_path, nid, doc):
    cid = changes.apply_write(tmp_path, nid, doc, "内容", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert refs.read_ref(tmp_path, nid, doc, CATS) == ""
    assert doc not in all_marks(tmp_path, nid)


def test_undo_faction_text_write_restores_text_and_keeps_surviving_person_ids(tmp_path, nid, fac):
    faction_id = fac.removeprefix("faction:")
    changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n标签：主角\n\n少年\n", "user", CATS)
    ids_before = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]}
    cid = changes.apply_write(tmp_path, nid, fac, "新介绍\n\n## 林风\n标签：主角\n\n青年\n\n## 陈玄\n", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert refs.read_ref(tmp_path, nid, fac, CATS) == "介绍\n\n## 林风\n标签：主角\n\n少年\n"
    assert {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]} == ids_before


def _person_marks_ref(person_id):
    return refs.make_ref("person", person_id)


def test_whole_text_write_that_drops_a_person_also_drops_their_author_marks(tmp_path, nid, fac):
    faction_id = fac.removeprefix("faction:")
    changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n\n## 陈玄\n\n师父\n", "user", CATS)
    people = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]}
    for name in people:
        changes.apply_write(tmp_path, nid, _person_marks_ref(people[name]), f"{name}的描述", "ai", CATS)
    changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n", "user", CATS)  # 陈玄被整份写入删掉
    marks = all_marks(tmp_path, nid)
    assert _person_marks_ref(people["林风"]) in marks and _person_marks_ref(people["陈玄"]) not in marks


def test_undo_of_a_write_that_dropped_a_person_brings_back_the_same_id_and_marks(tmp_path, nid, fac):
    faction_id = fac.removeprefix("faction:")
    changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n\n## 陈玄\n\n师父\n", "user", CATS)
    before = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]}
    changes.apply_write(tmp_path, nid, _person_marks_ref(before["陈玄"]), "师父的描述", "ai", CATS)
    marks_before = all_marks(tmp_path, nid)[_person_marks_ref(before["陈玄"])]
    cid = changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n", "ai", CATS)
    assert [p["name"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]] == ["林风"]
    changes.undo_change(tmp_path, nid, cid, CATS)
    after = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]}
    assert after == before  # 被删的人物用回原 id，其余同名保留
    assert all_marks(tmp_path, nid)[_person_marks_ref(before["陈玄"])] == marks_before


def test_undo_falls_back_to_a_new_id_when_the_old_one_is_taken(tmp_path, nid, fac):
    faction_id = fac.removeprefix("faction:")
    changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n\n## 陈玄\n\n师父\n", "user", CATS)
    old_id = next(p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"] if p["name"] == "陈玄")
    cid = changes.apply_write(tmp_path, nid, fac, "介绍\n\n## 林风\n\n少年\n", "ai", CATS)
    with novels.session(tmp_path, nid) as s:  # 旧 id 被别的对象占了
        s.add(Volume(id=old_id, position=9, created="2026-01-01"))
    assert changes.undo_change(tmp_path, nid, cid, CATS) == fac
    names = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, faction_id)["people"]}
    assert set(names) == {"林风", "陈玄"} and names["陈玄"] != old_id


def test_undo_does_not_create_new_undo_entry(tmp_path, nid, doc):
    docs.write_doc(tmp_path, nid, doc.removeprefix("doc:"), "旧")
    cid = changes.apply_write(tmp_path, nid, doc, "新", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert undo._store[nid] == {}


def test_undo_refused_after_hand_edit(tmp_path, nid, doc):
    docs.write_doc(tmp_path, nid, doc.removeprefix("doc:"), "旧")
    cid = changes.apply_write(tmp_path, nid, doc, "AI 写的", "ai", CATS)
    docs.write_doc(tmp_path, nid, doc.removeprefix("doc:"), "用户又改了")
    with pytest.raises(InvalidInput, match="又被改过"):
        changes.undo_change(tmp_path, nid, cid, CATS)
    assert refs.read_ref(tmp_path, nid, doc, CATS) == "用户又改了"
    assert cid in undo._store[nid]  # 被拒绝不丢条目
    assert len(changes.read_changes(tmp_path, nid)) == 1


def test_undo_unknown_change_is_not_found(tmp_path, nid):
    with pytest.raises(NotFound):
        changes.undo_change(tmp_path, nid, "nope", CATS)


def test_undo_creation_deletes_object_each_kind(tmp_path, nid, card, chap, vol, doc):
    made = templates.create_node(
        tmp_path,
        nid,
        "person",
        "faction:" + docs.find_by_name(tmp_path, nid, "势力甲", CATS)["id"],
        "林风",
        "描述",
        CATS,
        "ai",
    )
    changes.undo_change(tmp_path, nid, made["change_id"], CATS)
    assert not refs.ref_exists(tmp_path, nid, made["ref"], CATS)

    made = templates.create_node(tmp_path, nid, "doc", "故事基础", "火系", "内容", CATS, "ai")
    changes.undo_change(tmp_path, nid, made["change_id"], CATS)
    assert not refs.ref_exists(tmp_path, nid, made["ref"], CATS)
    assert made["ref"] not in all_marks(tmp_path, nid)

    made = templates.create_node(tmp_path, nid, "faction", "角色设计", "新派", "介绍\n\n## 甲\n\n人", CATS, "ai")
    changes.undo_change(tmp_path, nid, made["change_id"], CATS)
    assert not refs.ref_exists(tmp_path, nid, made["ref"], CATS)
    assert docs.find_by_name(tmp_path, nid, "新派", CATS) is None

    # 新卡、新章由调用方先建，再 record_change(old_text=None)
    plan.add_card(tmp_path, nid, fake_id("new"), "卷中部", "# 新卡\n\n内容", volume=vol)
    cid = changes.record_change(tmp_path, nid, f"card:{fake_id('new')}", "ai", "新建卡", None, "# 新卡\n\n内容")
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("abc")]

    second = refs.chapter_ref(
        plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "第二章", "正文二", volume=vol)["id"]
    )
    text = refs.read_ref(tmp_path, nid, second, CATS)
    cid = changes.record_change(tmp_path, nid, second, "ai", "新章", None, text)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert [refs.chapter_ref(c["id"]) for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)] == [
        chap
    ]


def test_undo_first_creation_of_outline_deletes_it(tmp_path, nid, vol):
    cid = changes.apply_write(tmp_path, nid, f"outline:{vol}", "卷纲", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert not refs.ref_exists(tmp_path, nid, f"outline:{vol}", CATS)
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""
    assert f"outline:{vol}" not in all_marks(tmp_path, nid)


def test_delete_outline_is_idempotent(tmp_path, nid, vol):
    plan.write_outline(tmp_path, nid, "卷纲", volume=vol)
    plan.delete_outline(tmp_path, nid, volume=vol)
    plan.delete_outline(tmp_path, nid, volume=vol)  # 已经没有了也不报错
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""
    other = plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "二卷纲", volume=other)
    plan.delete_outline(tmp_path, nid, volume=vol)
    assert plan.read_outline(tmp_path, nid, volume=other) == "二卷纲"


def test_undo_chapter_modification(tmp_path, nid, card, chap, vol):
    cid = changes.apply_write(tmp_path, nid, chap, "# 改\n\n新", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    ch = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]
    assert (ch["title"], ch["body"]) == ("第一章", "正文一")


def test_undo_store_keeps_latest_200_per_book(tmp_path, nid, doc):
    other = novels.create(tmp_path, "乙")
    for i in range(205):
        undo.add(nid, f"c{i}", doc, f"旧{i}", f"新{i}", None)
    undo.add(other, "o1", doc, None, "x", None)
    assert list(undo._store[nid]) == [f"c{i}" for i in range(5, 205)]
    assert list(undo._store[other]) == ["o1"]
    with pytest.raises(NotFound):
        changes.undo_change(tmp_path, nid, "c0", CATS)


def test_forget_all_and_by_prefix(nid, doc):
    for i, ref in enumerate([f"card:{fake_id('abc')}", f"card:{fake_id('abcd')}", f"chapter:{fake_id('ab12')}", doc]):
        undo.add(nid, f"c{i}", ref, None, "x", None)
    undo.forget(nid, f"card:{fake_id('abc')}")  # 不连带 card:01:abcd
    assert set(undo._store[nid]) == {"c1", "c2", "c3"}
    undo.forget(nid, f"chapter:{fake_id('ab12')}")
    assert set(undo._store[nid]) == {"c1", "c3"}
    undo.forget(nid)
    assert nid not in undo._store
    undo.forget(nid, "doc:")  # 没有条目也不报错


# ---- 并发 ----


def test_concurrent_record_change_keeps_files_consistent(tmp_path, nid, doc):
    def work(i):
        changes.record_change(tmp_path, nid, doc, "ai", f"第{i}次", None, f"段落{i}\n\n共同段落")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lines = (tmp_path / nid / "改动记录.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert len(records) == 20
    assert len({r["change_id"] for r in records}) == 20
    assert len(undo._store[nid]) == 20
    assert len(all_marks(tmp_path, nid)[doc]) == 2
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 20


def test_concurrent_apply_write_on_different_refs(tmp_path, nid, fac):
    people = [docs.add_person(tmp_path, nid, fac.removeprefix("faction:"), {"name": f"人{i}"}) for i in range(10)]

    def work(i):
        changes.apply_write(tmp_path, nid, f"person:{people[i]['id']}", f"描述{i}", "ai", CATS)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    got = docs.get_faction(tmp_path, nid, fac.removeprefix("faction:"))["people"]
    assert [p["body"] for p in got] == [f"描述{i}" for i in range(10)]
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 10


def test_concurrent_mark_authors_and_record_change_lose_no_marks(tmp_path, nid):
    refs_ = [f"doc:{fake_id(f'a{i:03d}')}" for i in range(24)]
    errors = []

    def work(i):
        try:
            if i % 2:
                changes.mark_authors(tmp_path, nid, refs_[i], f"段{i}", "ai")
            else:
                changes.record_change(tmp_path, nid, refs_[i], "user", "s", None, f"段{i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(len(refs_))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert set(all_marks(tmp_path, nid)) == set(refs_)
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 12


def test_concurrent_record_change_on_one_ref_keeps_every_paragraph_mark(tmp_path, nid, doc):
    text = "\n\n".join(f"段{i}" for i in range(10))
    threads = [threading.Thread(target=changes.record_change, args=(tmp_path, nid, doc, "ai", "s", None, text))]
    threads += [threading.Thread(target=changes.mark_authors, args=(tmp_path, nid, doc, text, "ai")) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [m["a"] for m in changes.marks_snapshot(tmp_path, nid, doc)] == ["ai"] * 10


# ---- 校验在写盘之前 ----


def test_apply_write_with_bad_who_or_ref_writes_nothing_and_records_nothing(tmp_path, nid, doc):
    before = refs.read_ref(tmp_path, nid, doc, CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, doc, "不该写进去", "robot", CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, "bad-ref", "x", "ai", CATS)
    assert refs.read_ref(tmp_path, nid, doc, CATS) == before
    assert changes.read_changes(tmp_path, nid) == []
    assert all_marks(tmp_path, nid) == {}
    assert undo._store == {}


# ---- 撤销新建的卡：卡与章强绑定 ----


def test_undo_of_a_created_card_deletes_the_chapters_under_it_too(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("new"), "卷中部", "# 新卡\n\n内容", volume=vol)
    cid = changes.record_change(tmp_path, nid, f"card:{fake_id('new')}", "ai", "新建卡", None, "# 新卡\n\n内容")
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("new"), "第一章", "正文", volume=vol)["id"]
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert plan.read_cards(tmp_path, nid, volume=vol) == []
    assert not (tmp_path / nid / "chapters" / f"{chapter_id}.md").exists()


def test_undo_depends_one_way_changes_to_undo():
    # undo 只是仓库：不 import changes 和 refs，所以 changes 能直接在顶层依赖它
    import novel_platform.storage.undo as undo_module

    assert not hasattr(undo_module, "changes") and not hasattr(undo_module, "refs")


def test_parse_ref_rejects_dot_names():
    for ref in ("doc:..", "doc:.x", "person:..", "faction:.x"):
        with pytest.raises(InvalidInput):
            refs.parse_ref(ref)


# ---- 章 ref：按章 id ----


def test_write_ref_chapter_keeps_the_text_free_of_status_and_makes_the_chapter_done(tmp_path, nid, card, vol):
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "半", "半截", volume=vol)
    ref = refs.chapter_ref(chapter_id)
    assert refs.read_ref(tmp_path, nid, ref, CATS) == "# 半\n\n半截"  # 文本里没有状态
    refs.write_ref(tmp_path, nid, ref, "# 全\n\n完整", CATS)  # 落笔 = 写完
    assert plan.read_chapter(tmp_path, nid, chapter_id)["partial"] is False


def test_chapter_ref_survives_deleting_an_earlier_chapter(tmp_path, nid, card, chap, vol):
    later = refs.chapter_ref(plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "第二章", "正文二", volume=vol)["id"])
    assert plan.find_chapter(tmp_path, nid, later.removeprefix("chapter:"))[2] == 2
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), chap.removeprefix("chapter:"))
    assert refs.read_ref(tmp_path, nid, later, CATS) == "# 第二章\n\n正文二"  # 引用不随位置变
    assert plan.find_chapter(tmp_path, nid, later.removeprefix("chapter:"))[2] == 1
    assert not refs.ref_exists(tmp_path, nid, chap, CATS)


# ---- 待写章：对内容引用不存在；撤销 AI 写章不能带走作者的计划 ----


@pytest.fixture
def planned(tmp_path, nid, card, vol):
    """卡里一个有本章任务的待写章的 ref"""
    made = plan.add_planned_chapter(tmp_path, nid, fake_id("abc"), volume=vol, task="入席")
    return refs.chapter_ref(made["id"])


def test_a_planned_chapter_does_not_exist_as_content(tmp_path, nid, planned, vol):
    assert not refs.ref_exists(tmp_path, nid, planned, CATS)
    with pytest.raises(InvalidInput, match="还没写"):
        refs.read_ref(tmp_path, nid, planned, CATS)
    with pytest.raises(InvalidInput, match="还没写"):
        refs.write_ref(tmp_path, nid, planned, "# 标题\n\n正文", CATS)
    with pytest.raises(InvalidInput, match="还没写"):
        changes.apply_write(tmp_path, nid, planned, "# 标题\n\n正文", "user", CATS)
    assert changes.read_changes(tmp_path, nid) == []  # 失败的写入不留记录
    assert plan.read_chapter(tmp_path, nid, planned.removeprefix("chapter:"))["status"] == "planned"


def test_delete_ref_of_a_chapter_with_a_task_only_resets_it(tmp_path, nid, planned, vol):
    chapter_id = planned.removeprefix("chapter:")
    plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "标题", "正文", chapter_id=chapter_id, volume=vol)
    refs.delete_ref(tmp_path, nid, planned, CATS)
    got = plan.read_chapter(tmp_path, nid, chapter_id)
    assert (got["status"], got["task"]) == ("planned", "入席")


def test_undoing_an_ai_written_chapter_returns_it_to_planned_instead_of_deleting_the_plan(tmp_path, nid, planned, vol):
    chapter_id = planned.removeprefix("chapter:")
    plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "标题", "半截", chapter_id=chapter_id, volume=vol)
    plan.finish_chapter(tmp_path, nid, fake_id("abc"), chapter_id, "标题", "正文", volume=vol)
    text = refs.read_ref(tmp_path, nid, planned, CATS)
    cid = changes.record_change(tmp_path, nid, planned, "ai", "AI 写了第 1 章", None, text)

    changes.undo_change(tmp_path, nid, cid, CATS)

    got = plan.read_chapter(tmp_path, nid, chapter_id)
    assert (got["status"], got["task"], got["body"]) == ("planned", "入席", "")
    assert not refs.ref_exists(tmp_path, nid, planned, CATS)
    assert planned not in all_marks(tmp_path, nid)
