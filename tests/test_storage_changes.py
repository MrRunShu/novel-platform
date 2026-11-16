"""storage/refs.py、changes.py、undo.py：引用解析、写入入口、改动记录、作者标记、撤销。"""

import json
import threading

import pytest

from novel_platform.storage import changes, docs, novels, plan, refs, undo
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
    docs.ensure_default_factions(tmp_path, n, CATS)
    return n


@pytest.fixture
def card(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "开头", "# 初遇\n\n两人在山门相见")
    plan.add_card_chapter(tmp_path, nid, "abc", "第一章", "正文一")
    return "abc"


def authors(tmp_path, nid, ref):
    text = refs.read_ref(tmp_path, nid, ref, CATS)
    return [p["author"] for p in changes.paragraph_authors(tmp_path, nid, ref, text)]


def marks_file(tmp_path, nid):
    return json.loads((tmp_path / nid / "作者标记.json").read_text(encoding="utf-8"))


# ---- parse_ref ----


@pytest.mark.parametrize(
    "ref, expected",
    [
        ("doc:总纲", ("doc", ("总纲",))),
        ("outline:01", ("outline", ("01",))),
        ("card:02:abc", ("card", ("02", "abc"))),
        ("chapter:01:abc:3", ("chapter", ("01", "abc", 3))),
        ("chapter:01:abc:0012", ("chapter", ("01", "abc", 12))),
        ("person:势力甲:林风", ("person", ("势力甲", "林风"))),
        ("person:势力甲:甲:乙", ("person", ("势力甲", "甲:乙"))),  # 人名里的冒号保留
    ],
)
def test_parse_ref_valid(ref, expected):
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
        "outline:1",
        "outline:０１",
        "outline:01:02",
        "card:01",
        "card:01:ab",
        "card:01:../x",
        "card:01:abc:extra",
        "chapter:01:abc",
        "chapter:01:abc:0",
        "chapter:01:abc:x",
        "chapter:01:abc:²",
        "chapter:01:abc:10000",
        "chapter:01:abc:-1",
        "person:势力甲",
        "person:势力甲:",
        "person::林风",
        "person:势力甲:有#号",
        "person:势力甲:" + "长" * 31,
        "volume:01",
        None,
        3,
    ],
)
def test_parse_ref_invalid(ref):
    with pytest.raises(InvalidInput):
        refs.parse_ref(ref)


# ---- read_ref / ref_exists ----


def test_read_ref_each_kind(tmp_path, nid, card):
    docs.write_doc(tmp_path, nid, "总纲", "# 总纲\n\n内容", CATS)
    plan.write_outline(tmp_path, nid, "卷纲正文")
    docs.add_person(tmp_path, nid, "势力甲", {"name": "林风", "tags": ["主角", "剑修"], "body": "少年"}, CATS)
    docs.add_person(tmp_path, nid, "势力甲", {"name": "无标签", "tags": [], "body": "只有描述"}, CATS)
    assert refs.read_ref(tmp_path, nid, "doc:总纲", CATS) == "# 总纲\n\n内容"
    assert refs.read_ref(tmp_path, nid, "outline:01", CATS) == "卷纲正文"
    assert refs.read_ref(tmp_path, nid, "card:01:abc", CATS) == "# 初遇\n\n两人在山门相见"
    assert refs.read_ref(tmp_path, nid, "chapter:01:abc:1", CATS) == "# 第一章\n\n正文一"
    assert refs.read_ref(tmp_path, nid, "person:势力甲:林风", CATS) == "标签：主角、剑修\n\n少年"
    assert refs.read_ref(tmp_path, nid, "person:势力甲:无标签", CATS) == "只有描述"


def test_read_ref_missing_is_not_found(tmp_path, nid, card):
    for ref in ("doc:没有这份", "card:01:zzz", "chapter:01:abc:2", "chapter:01:zzz:1", "person:势力甲:路人"):
        with pytest.raises(NotFound):
            refs.read_ref(tmp_path, nid, ref, CATS)


def test_ref_exists(tmp_path, nid, card):
    def exists(ref):
        return refs.ref_exists(tmp_path, nid, ref, CATS)

    assert exists("doc:势力甲")  # 默认派系是零字节文件，也算存在
    assert not exists("doc:总纲")  # 登记了但文件还没写
    assert not exists("doc:没有这份")
    assert not exists("outline:01")
    plan.write_outline(tmp_path, nid, "卷纲")
    assert exists("outline:01")
    assert exists("card:01:abc") and not exists("card:01:zzz") and not exists("card:02:abc")
    assert exists("chapter:01:abc:1") and not exists("chapter:01:abc:2")
    assert not exists("person:势力甲:林风") and not exists("person:没有派系:林风")
    docs.add_person(tmp_path, nid, "势力甲", {"name": "林风"}, CATS)
    assert exists("person:势力甲:林风")


# ---- write_ref / delete_ref（直接写，不记录）----


def test_write_ref_does_not_record(tmp_path, nid):
    refs.write_ref(tmp_path, nid, "doc:总纲", "新的总纲", CATS)
    assert refs.read_ref(tmp_path, nid, "doc:总纲", CATS) == "新的总纲"
    assert changes.read_changes(tmp_path, nid) == []
    assert not (tmp_path / nid / "作者标记.json").exists()


def test_write_ref_doc_unknown_name_not_found_but_registered_in_categories_ok(tmp_path, nid):
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, "doc:新设定", "x", CATS)
    refs.write_ref(tmp_path, nid, "doc:新设定", "x", {**CATS, "新设定": "地理"})  # 调用方登记了类别
    assert (tmp_path / nid / "设定" / "地理" / "新设定.md").read_text(encoding="utf-8") == "x"


def test_write_ref_outline_card_chapter(tmp_path, nid, card):
    refs.write_ref(tmp_path, nid, "outline:01", "卷纲", CATS)
    assert plan.read_outline(tmp_path, nid) == "卷纲"
    refs.write_ref(tmp_path, nid, "card:01:abc", "# 新标题\n\n新内容", CATS)
    c = plan.read_card(tmp_path, nid, "abc")
    assert (c["position"], c["body"], c["title"]) == ("开头", "# 新标题\n\n新内容", "新标题")  # 位置保留
    refs.write_ref(tmp_path, nid, "chapter:01:abc:1", "# 改名\n\n新正文", CATS)
    ch = plan.read_card_chapters(tmp_path, nid, "abc")[0]
    assert (ch["title"], ch["body"], ch["partial"]) == ("改名", "新正文", False)


def test_write_ref_card_and_chapter_must_exist(tmp_path, nid, card):
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, "card:01:zzz", "# 新\n\n正文", CATS)
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, "chapter:01:abc:2", "# 新\n\n正文", CATS)


def test_write_ref_person_add_and_set(tmp_path, nid):
    refs.write_ref(tmp_path, nid, "person:势力甲:林风", "标签：主角、剑修\n\n少年", CATS)
    _, people = docs.split_doc(docs.read_doc(tmp_path, nid, "势力甲", CATS))
    assert people == [{"name": "林风", "tags": ["主角", "剑修"], "body": "少年"}]
    refs.write_ref(tmp_path, nid, "person:势力甲:林风", "标签：反派\n\n后来黑化", CATS)
    _, people = docs.split_doc(docs.read_doc(tmp_path, nid, "势力甲", CATS))
    assert people == [{"name": "林风", "tags": ["反派"], "body": "后来黑化"}]
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, "person:没有派系:甲", "x", CATS)


def test_delete_ref(tmp_path, nid, card):
    refs.write_ref(tmp_path, nid, "person:势力甲:林风", "描述", CATS)
    refs.delete_ref(tmp_path, nid, "person:势力甲:林风", CATS)
    assert not refs.ref_exists(tmp_path, nid, "person:势力甲:林风", CATS)
    with pytest.raises(NotFound):
        refs.delete_ref(tmp_path, nid, "person:势力甲:林风", CATS)

    refs.delete_ref(tmp_path, nid, "chapter:01:abc:1", CATS)
    assert plan.read_card_chapters(tmp_path, nid, "abc") == []
    refs.delete_ref(tmp_path, nid, "card:01:abc", CATS)
    assert plan.read_cards(tmp_path, nid) == []

    refs.write_ref(tmp_path, nid, "doc:总纲", "x", CATS)
    refs.delete_ref(tmp_path, nid, "doc:总纲", CATS)
    assert not refs.ref_exists(tmp_path, nid, "doc:总纲", CATS)

    refs.write_ref(tmp_path, nid, "outline:01", "卷纲", CATS)
    refs.delete_ref(tmp_path, nid, "outline:01", CATS)
    assert not refs.ref_exists(tmp_path, nid, "outline:01", CATS)
    refs.delete_ref(tmp_path, nid, "outline:01", CATS)  # 没有卷纲也不报错


def test_delete_ref_doc_removes_emptied_custom_category_folder(tmp_path, nid):
    refs.write_ref(tmp_path, nid, "doc:地名", "x", {**CATS, "地名": "地理"})
    refs.delete_ref(tmp_path, nid, "doc:地名", CATS)
    assert not (tmp_path / nid / "设定" / "地理").exists()


# ---- apply_write ----


def test_apply_write_modify_each_kind(tmp_path, nid, card):
    plan.write_outline(tmp_path, nid, "旧卷纲")
    texts = {
        "doc:势力甲": "派系介绍",
        "outline:01": "新卷纲",
        "card:01:abc": "# 初遇改\n\n新内容",
        "chapter:01:abc:1": "# 第一章改\n\n新正文",
    }
    for ref, text in texts.items():
        cid = changes.apply_write(tmp_path, nid, ref, text, "user", CATS)
        assert len(cid) == 12
        assert refs.read_ref(tmp_path, nid, ref, CATS) == text
    assert [c["ref"] for c in changes.read_changes(tmp_path, nid)] == list(reversed(list(texts)))


def test_apply_write_person_create_then_modify(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "person:势力甲:林风", "标签：主角\n\n少年", "ai", CATS)
    changes.apply_write(tmp_path, nid, "person:势力甲:林风", "标签：主角\n\n青年", "user", CATS)
    log = changes.read_changes(tmp_path, nid)
    assert [c["summary"] for c in log] == ["修改了 person:势力甲:林风", "新建了 person:势力甲:林风"]
    assert [c["who"] for c in log] == ["user", "ai"]


def test_apply_write_create_doc_and_custom_summary(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "内容", "ai", CATS)
    changes.apply_write(tmp_path, nid, "outline:01", "卷纲", "ai", CATS, summary="AI 写了卷纲")
    log = changes.read_changes(tmp_path, nid)
    assert log[0]["summary"] == "AI 写了卷纲"
    assert log[1]["summary"] == "新建了 doc:总纲"


def test_apply_write_failure_records_nothing(tmp_path, nid):
    with pytest.raises(NotFound):
        changes.apply_write(tmp_path, nid, "card:01:zzz", "# x\n\ny", "ai", CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, "outline:01", "   ", "ai", CATS)
    assert changes.read_changes(tmp_path, nid) == []
    assert undo._store == {}


def test_apply_write_stores_text_as_written_to_disk(tmp_path, nid, card):
    # write_card 会去掉正文首尾空白；撤销比较的是落盘后的内容
    cid = changes.apply_write(tmp_path, nid, "card:01:abc", "\n\n# 新\n\n内容\n\n", "ai", CATS)
    assert undo._store[nid][cid].new_text == "# 新\n\n内容"
    assert changes.undo_change(tmp_path, nid, cid, CATS) == "card:01:abc"


# ---- 改动记录 ----


def test_read_changes_order_limit_and_bad_lines(tmp_path, nid):
    for i in range(5):
        changes.apply_write(tmp_path, nid, "doc:总纲", f"版本{i}", "ai", CATS, summary=f"第{i}次")
    with open(tmp_path / nid / "改动记录.jsonl", "a", encoding="utf-8") as f:
        f.write('这不是 json\n[1,2]\n\n{"没有id": 1}\n')
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid)] == [f"第{i}次" for i in (4, 3, 2, 1, 0)]
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid, limit=2)] == ["第4次", "第3次"]
    first = changes.read_changes(tmp_path, nid)[0]
    assert set(first) == {"time", "who", "ref", "summary", "change_id"}
    assert "T" in first["time"]


def test_read_changes_empty(tmp_path, nid):
    assert changes.read_changes(tmp_path, nid) == []


def test_record_change_validates_who_and_ref(tmp_path, nid):
    with pytest.raises(InvalidInput):
        changes.record_change(tmp_path, nid, "doc:总纲", "robot", "s", None, "x")
    with pytest.raises(InvalidInput):
        changes.record_change(tmp_path, nid, "bad", "ai", "s", None, "x")
    assert changes.read_changes(tmp_path, nid) == []


# ---- 作者标记 ----


def test_ai_write_marks_every_paragraph_ai(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "# 总纲\n\n甲段\n\n乙段", "ai", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai", "ai", "ai"]
    marks = marks_file(tmp_path, nid)["doc:总纲"]
    assert [m["a"] for m in marks] == ["ai", "ai", "ai"]
    assert all(len(m["h"]) == 12 for m in marks)


def test_user_edit_of_one_paragraph_changes_only_that_one(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n乙段\n\n丙段", "ai", CATS)
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n乙改了\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai", "user", "ai"]


def test_inserted_and_deleted_paragraphs(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n乙段\n\n丙段", "ai", CATS)
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n新插入\n\n乙段\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai", "user", "ai", "ai"]
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n丙段", "user", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai", "ai"]
    assert len(marks_file(tmp_path, nid)["doc:总纲"]) == 2  # 删掉的段不留旧哈希


def test_repeated_short_paragraphs_do_not_mix_up_authors(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "好\n\n是\n\n好\n\n是\n\n好", "ai", CATS)
    changes.apply_write(tmp_path, nid, "doc:总纲", "好\n\n是\n\n好\n\n否\n\n好", "user", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai", "ai", "ai", "user", "ai"]


def test_punctuation_only_and_blank_blocks_are_not_paragraphs(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n……\n\n\n\n---\n\n   \n\n乙段\n\n#", "ai", CATS)
    got = changes.paragraph_authors(tmp_path, nid, "doc:总纲", "甲段\n\n……\n\n\n\n乙段")
    assert [p["text"] for p in got] == ["甲段", "乙段"]
    assert len(marks_file(tmp_path, nid)["doc:总纲"]) == 2


def test_heading_line_counts_as_paragraph_and_text_is_stripped(tmp_path, nid):
    got = changes.paragraph_authors(tmp_path, nid, "doc:总纲", "# 标题\n\n  正文  \n")
    assert got == [{"text": "# 标题", "author": "user"}, {"text": "正文", "author": "user"}]


def test_paragraphs_without_marks_default_to_user(tmp_path, nid):
    got = changes.paragraph_authors(tmp_path, nid, "doc:总纲", "手写的")
    assert got == [{"text": "手写的", "author": "user"}]


def test_existing_unmarked_text_stays_user_when_ai_edits_one_paragraph(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "总纲", "我写的甲\n\n我写的乙", CATS)  # 没经过 apply_write，没有标记
    changes.apply_write(tmp_path, nid, "doc:总纲", "我写的甲\n\nAI 改的乙", "ai", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["user", "ai"]


def test_marks_are_per_ref_and_bad_marks_file_is_tolerated(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲", "ai", CATS)
    changes.apply_write(tmp_path, nid, "doc:势力甲", "乙", "user", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["ai"]
    assert authors(tmp_path, nid, "doc:势力甲") == ["user"]
    (tmp_path / nid / "作者标记.json").write_text("{坏的", encoding="utf-8")
    assert authors(tmp_path, nid, "doc:总纲") == ["user"]
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲\n\n丙", "ai", CATS)  # 坏文件被覆盖成合法的
    marks_file(tmp_path, nid)


def test_forget_marks_by_prefix_and_all(tmp_path, nid, card):
    for ref in ("card:01:abc", "card:01:abcd", "chapter:01:abc:1", "doc:总纲"):
        changes.record_change(tmp_path, nid, ref, "ai", "s", None, f"{ref} 的内容")
    changes.forget_marks(tmp_path, nid, "card:01:abc")  # 不连带 card:01:abcd
    assert set(marks_file(tmp_path, nid)) == {"card:01:abcd", "chapter:01:abc:1", "doc:总纲"}
    changes.forget_marks(tmp_path, nid, "chapter:01:abc:")  # 带不带结尾冒号都行
    assert set(marks_file(tmp_path, nid)) == {"card:01:abcd", "doc:总纲"}
    changes.forget_marks(tmp_path, nid, "doc:没有")  # 没有匹配也不报错
    assert set(marks_file(tmp_path, nid)) == {"card:01:abcd", "doc:总纲"}
    changes.forget_marks(tmp_path, nid)
    assert marks_file(tmp_path, nid) == {}
    assert changes.forget_marks is changes.forget_marks


# ---- 撤销 ----


def test_undo_restores_text_and_authors_and_logs(tmp_path, nid):
    changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\n乙段", "user", CATS)
    cid = changes.apply_write(tmp_path, nid, "doc:总纲", "甲段\n\nAI 的乙", "ai", CATS)
    assert authors(tmp_path, nid, "doc:总纲") == ["user", "ai"]
    assert changes.undo_change(tmp_path, nid, cid, CATS) == "doc:总纲"
    assert refs.read_ref(tmp_path, nid, "doc:总纲", CATS) == "甲段\n\n乙段"
    assert authors(tmp_path, nid, "doc:总纲") == ["user", "user"]
    last = changes.read_changes(tmp_path, nid)[0]
    assert (last["who"], last["ref"]) == ("user", "doc:总纲")
    assert last["summary"].startswith("撤销了")
    assert cid not in undo._store[nid]
    with pytest.raises(NotFound):  # 撤销过的不能再撤
        changes.undo_change(tmp_path, nid, cid, CATS)


def test_undo_does_not_create_new_undo_entry(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "总纲", "旧", CATS)
    cid = changes.apply_write(tmp_path, nid, "doc:总纲", "新", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert undo._store[nid] == {}


def test_undo_refused_after_hand_edit(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "总纲", "旧", CATS)
    cid = changes.apply_write(tmp_path, nid, "doc:总纲", "AI 写的", "ai", CATS)
    docs.write_doc(tmp_path, nid, "总纲", "用户又改了", CATS)
    with pytest.raises(InvalidInput, match="又被改过"):
        changes.undo_change(tmp_path, nid, cid, CATS)
    assert docs.read_doc(tmp_path, nid, "总纲", CATS) == "用户又改了"
    assert cid in undo._store[nid]  # 被拒绝不丢条目
    assert len(changes.read_changes(tmp_path, nid)) == 1


def test_undo_unknown_change_is_not_found(tmp_path, nid):
    with pytest.raises(NotFound):
        changes.undo_change(tmp_path, nid, "nope", CATS)


def test_undo_creation_deletes_object_each_kind(tmp_path, nid, card):
    cid = changes.apply_write(tmp_path, nid, "person:势力甲:林风", "描述", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert not refs.ref_exists(tmp_path, nid, "person:势力甲:林风", CATS)

    cid = changes.apply_write(tmp_path, nid, "doc:总纲", "内容", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert not refs.ref_exists(tmp_path, nid, "doc:总纲", CATS)
    assert changes.paragraph_authors(tmp_path, nid, "doc:总纲", "") == []
    assert "doc:总纲" not in marks_file(tmp_path, nid)

    # 新卡、新章由调用方先建，再 record_change(old_text=None)
    plan.add_card(tmp_path, nid, "new", "卷中部", "# 新卡\n\n内容")
    cid = changes.record_change(tmp_path, nid, "card:01:new", "ai", "新建卡", None, "# 新卡\n\n内容")
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid)] == ["abc"]

    plan.add_card_chapter(tmp_path, nid, "abc", "第二章", "正文二")
    text = refs.read_ref(tmp_path, nid, "chapter:01:abc:2", CATS)
    cid = changes.record_change(tmp_path, nid, "chapter:01:abc:2", "ai", "新章", None, text)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert [c["no"] for c in plan.read_card_chapters(tmp_path, nid, "abc")] == [1]


def test_undo_first_creation_of_outline_deletes_it(tmp_path, nid):
    cid = changes.apply_write(tmp_path, nid, "outline:01", "卷纲", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert not refs.ref_exists(tmp_path, nid, "outline:01", CATS)
    assert plan.read_outline(tmp_path, nid) == ""
    assert "outline:01" not in marks_file(tmp_path, nid)


def test_delete_outline_is_idempotent(tmp_path, nid):
    plan.write_outline(tmp_path, nid, "卷纲")
    plan.delete_outline(tmp_path, nid)
    plan.delete_outline(tmp_path, nid)  # 已经没有了也不报错
    assert plan.read_outline(tmp_path, nid) == ""
    plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "二卷纲", volume="02")
    plan.delete_outline(tmp_path, nid, volume="01")
    assert plan.read_outline(tmp_path, nid, volume="02") == "二卷纲"


def test_undo_chapter_modification(tmp_path, nid, card):
    cid = changes.apply_write(tmp_path, nid, "chapter:01:abc:1", "# 改\n\n新", "ai", CATS)
    changes.undo_change(tmp_path, nid, cid, CATS)
    ch = plan.read_card_chapters(tmp_path, nid, "abc")[0]
    assert (ch["title"], ch["body"]) == ("第一章", "正文一")


def test_undo_store_keeps_latest_200_per_book(tmp_path, nid):
    other = novels.create(tmp_path, "乙")
    for i in range(205):
        undo.add(nid, f"c{i}", "doc:总纲", f"旧{i}", f"新{i}", None)
    undo.add(other, "o1", "doc:总纲", None, "x", None)
    assert list(undo._store[nid]) == [f"c{i}" for i in range(5, 205)]
    assert list(undo._store[other]) == ["o1"]
    with pytest.raises(NotFound):
        changes.undo_change(tmp_path, nid, "c0", CATS)


def test_forget_all_and_by_prefix(nid):
    for i, ref in enumerate(["card:01:abc", "card:01:abcd", "chapter:01:abc:1", "doc:总纲"]):
        undo.add(nid, f"c{i}", ref, None, "x", None)
    undo.forget(nid, "card:01:abc")  # 不连带 card:01:abcd
    assert set(undo._store[nid]) == {"c1", "c2", "c3"}
    undo.forget(nid, "chapter:01:abc:")
    assert set(undo._store[nid]) == {"c1", "c3"}
    undo.forget(nid)
    assert nid not in undo._store
    undo.forget(nid, "doc:")  # 没有条目也不报错


# ---- 并发 ----


def test_concurrent_record_change_keeps_files_consistent(tmp_path, nid):
    def work(i):
        changes.record_change(tmp_path, nid, "doc:总纲", "ai", f"第{i}次", None, f"段落{i}\n\n共同段落")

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
    assert len(marks_file(tmp_path, nid)["doc:总纲"]) == 2
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 20


def test_concurrent_apply_write_on_different_refs(tmp_path, nid):
    def work(i):
        changes.apply_write(tmp_path, nid, f"person:势力甲:人{i}", f"描述{i}", "ai", CATS)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _, people = docs.split_doc(docs.read_doc(tmp_path, nid, "势力甲", CATS))
    assert len(people) == 10  # 读—改—写在锁里，没有丢人
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 10


# ---- 校验在写盘之前 ----


def test_apply_write_with_bad_who_or_ref_writes_nothing_and_records_nothing(tmp_path, nid):
    before = refs.read_ref(tmp_path, nid, "doc:总纲", CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, "doc:总纲", "不该写进去", "robot", CATS)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, "bad-ref", "x", "ai", CATS)
    assert refs.read_ref(tmp_path, nid, "doc:总纲", CATS) == before
    assert changes.read_changes(tmp_path, nid) == []
    assert not (tmp_path / nid / "作者标记.json").exists()
    assert undo._store == {}


# ---- 撤销新建的卡：卡与章强绑定 ----


def test_undo_of_a_created_card_deletes_the_chapters_under_it_too(tmp_path, nid):
    plan.add_card(tmp_path, nid, "new", "卷中部", "# 新卡\n\n内容")
    cid = changes.record_change(tmp_path, nid, "card:01:new", "ai", "新建卡", None, "# 新卡\n\n内容")
    plan.add_card_chapter(tmp_path, nid, "new", "第一章", "正文")
    changes.undo_change(tmp_path, nid, cid, CATS)
    assert plan.read_cards(tmp_path, nid) == []
    assert not (tmp_path / nid / "规划" / "卷01" / "故事卡" / "new").exists()


def test_undo_depends_one_way_changes_to_undo():
    # undo 只是仓库：不 import changes 和 refs，所以 changes 能直接在顶层依赖它
    import novel_platform.storage.undo as undo_module

    assert not hasattr(undo_module, "changes") and not hasattr(undo_module, "refs")


def test_parse_ref_rejects_dot_names():
    for ref in ("doc:..", "doc:.x", "person:..:甲", "person:.x:甲"):
        with pytest.raises(InvalidInput):
            refs.parse_ref(ref)
