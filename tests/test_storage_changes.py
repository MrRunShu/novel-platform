"""storage/refs.py、authors.py、changes.apply_write：引用解析、写入入口、作者标记、改全文的撤销。别的撤销见 test_changes.py。"""

import threading

import builders
import pytest
from conftest import all_marks, fake_id

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import authors, cardstore, changes, chapterstore, novels, refs, shelf, volumestore

DONE = {"done": True, "lost": [], "kept": []}


@pytest.fixture
def nid(tmp_path):
    n = novels.create(tmp_path, "甲")
    return n


@pytest.fixture
def doc(tmp_path, nid):
    """一份随便改改的整份文字：一卷「总纲」的卷纲"""
    return refs.outline_ref(builders.volume(tmp_path, nid, "总纲"))


@pytest.fixture
def other_doc(tmp_path, nid):
    return refs.outline_ref(builders.volume(tmp_path, nid, "外传"))


@pytest.fixture
def hero(tmp_path, nid):
    return builders.character(tmp_path, nid, "林风", tags=["剑修"], secret="真正的身世")


@pytest.fixture
def vol(tmp_path, nid):
    return builders.volume(tmp_path, nid)


@pytest.fixture
def card(tmp_path, nid):
    shelf.add_card(tmp_path, nid, fake_id("abc"), "# 初遇\n\n两人在山门相见")
    chapterstore.add_card_chapter(tmp_path, nid, fake_id("abc"), "第一章", "正文一")
    return fake_id("abc")


@pytest.fixture
def chap(tmp_path, nid, card):
    """card 里那一章的 ref"""
    return refs.chapter_ref(chapterstore.read_card_chapters(tmp_path, nid, card)[0]["id"])


def who_wrote(tmp_path, nid, ref):
    text = refs.read_ref(tmp_path, nid, ref)
    return [p["author"] for p in authors.paragraph_authors(tmp_path, nid, ref, text)]


# ---- parse_ref ----


@pytest.mark.parametrize(
    "ref, expected",
    [
        (f"entry:{fake_id('ab12')}", ("entry", (fake_id("ab12"),))),
        (f"system:{fake_id('ab12')}", ("system", (fake_id("ab12"),))),
        (f"person:{fake_id('0a9z')}", ("person", (fake_id("0a9z"),))),
        (f"outline:{fake_id('ab12')}", ("outline", (fake_id("ab12"),))),
        (f"card:{fake_id('abc')}", ("card", (fake_id("abc"),))),
        (f"chapter:{fake_id('ab12')}", ("chapter", (fake_id("ab12"),))),
        (f"chapter:{fake_id('0a9z')}", ("chapter", (fake_id("0a9z"),))),
    ],
)
def test_parse_ref_valid(ref, expected):
    r = refs.parse_ref(ref)
    assert (r.kind, r.parts) == expected


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "entry",
        "entry:",
        "entry:a/b",
        "entry:..\\x",
        "entry:a:b",
        "entry:总纲",  # 旧格式（按名字）不再认
        "entry:ab12",  # 4 位（旧格式）
        "entry:AB12",
        f"doc:{fake_id('ab12')}",  # 旧存法的种类不再认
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


def test_read_ref_each_kind(tmp_path, nid, card, chap, vol, hero):
    volumestore.write_outline(tmp_path, nid, vol, "卷纲正文")
    assert refs.read_ref(tmp_path, nid, f"outline:{vol}") == "卷纲正文"
    assert refs.read_ref(tmp_path, nid, f"card:{fake_id('abc')}") == "# 初遇\n\n两人在山门相见"
    assert refs.read_ref(tmp_path, nid, chap) == "# 第一章\n\n正文一"
    assert refs.read_ref(tmp_path, nid, hero) == "林风\n性格：剑修\n秘密：真正的身世"  # 规划看得到秘密


def test_read_ref_missing_is_not_found(tmp_path, nid, card):
    for ref in (
        f"entry:{fake_id('zzzz')}",
        f"system:{fake_id('zzzz')}",
        f"card:{fake_id('zzz')}",
        f"chapter:{fake_id('zzzz')}",
        f"person:{fake_id('zzzz')}",
    ):
        with pytest.raises(NotFound):
            refs.read_ref(tmp_path, nid, ref)


def test_ref_exists(tmp_path, nid, card, chap, vol, hero):
    def exists(ref):
        return refs.ref_exists(tmp_path, nid, ref)

    assert exists(hero) and not exists(hero.replace("person:", "entry:"))  # 种类和 id 要对得上
    assert not exists(f"outline:{vol}")
    volumestore.write_outline(tmp_path, nid, vol, "卷纲")
    assert exists(f"outline:{vol}")
    assert exists(f"card:{fake_id('abc')}") and not exists(f"card:{fake_id('zzz')}")
    assert exists(chap) and not exists(f"chapter:{fake_id('zzzz')}")


# ---- write_ref（直接写，不记录）----


def test_write_ref_does_not_record(tmp_path, nid, doc):
    refs.write_ref(tmp_path, nid, doc, "新的总纲")
    assert refs.read_ref(tmp_path, nid, doc) == "新的总纲"
    assert changes.read_changes(tmp_path, nid) == []
    assert all_marks(tmp_path, nid) == {}


def test_write_ref_outline_card_chapter(tmp_path, nid, card, chap, vol):
    refs.write_ref(tmp_path, nid, f"outline:{vol}", "卷纲")
    assert volumestore.read_outline(tmp_path, nid, vol) == "卷纲"
    refs.write_ref(tmp_path, nid, f"card:{fake_id('abc')}", "# 新标题\n\n新内容")
    c = cardstore.read_card(tmp_path, nid, fake_id("abc"))
    assert (c["body"], c["title"]) == ("# 新标题\n\n新内容", "新标题")
    refs.write_ref(tmp_path, nid, chap, "# 改名\n\n新正文")
    ch = chapterstore.read_card_chapters(tmp_path, nid, fake_id("abc"))[0]
    assert (ch["title"], ch["body"], ch["partial"]) == ("改名", "新正文", False)


def test_settings_cannot_be_rewritten_as_one_text(tmp_path, nid, hero):
    with pytest.raises(InvalidInput, match="不能整份改写"):
        refs.write_ref(tmp_path, nid, hero, "整份")
    with pytest.raises(InvalidInput, match="不能整份改写"):
        changes.apply_write(tmp_path, nid, hero, "整份", "ai")
    assert changes.read_changes(tmp_path, nid) == []


def test_write_ref_card_and_chapter_must_exist(tmp_path, nid, card):
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"card:{fake_id('zzz')}", "# 新\n\n正文")
    with pytest.raises(NotFound):
        refs.write_ref(tmp_path, nid, f"chapter:{fake_id('zzzz')}", "# 新\n\n正文")


# ---- apply_write ----


def test_apply_write_modify_each_kind(tmp_path, nid, card, chap, vol):
    volumestore.write_outline(tmp_path, nid, vol, "旧卷纲")
    texts = {
        f"outline:{vol}": "新卷纲",
        f"card:{fake_id('abc')}": "# 初遇改\n\n新内容",
        chap: "# 第一章改\n\n新正文",
    }
    for ref, text in texts.items():
        cid = changes.apply_write(tmp_path, nid, ref, text, "user")
        assert len(cid) == 12
        assert refs.read_ref(tmp_path, nid, ref) == text
    assert [c["ref"] for c in changes.read_changes(tmp_path, nid)] == list(reversed(list(texts)))


def test_apply_write_of_an_object_that_does_not_exist_is_not_found_and_records_nothing(tmp_path, nid):
    for ref in (f"outline:{fake_id('zzzz')}", f"card:{fake_id('zzzz')}"):
        with pytest.raises(NotFound):
            changes.apply_write(tmp_path, nid, ref, "x", "ai")
    assert changes.read_changes(tmp_path, nid) == []


def test_apply_write_doc_and_custom_summary(tmp_path, nid, vol, doc):
    changes.apply_write(tmp_path, nid, doc, "内容", "ai")
    changes.apply_write(tmp_path, nid, f"outline:{vol}", "卷纲", "ai", summary="AI 写了卷纲")
    log = changes.read_changes(tmp_path, nid)
    assert log[0]["summary"] == "AI 写了卷纲"
    assert log[1]["summary"] == f"新建了 {doc}"


def test_apply_write_failure_records_nothing(tmp_path, nid, vol):
    with pytest.raises(NotFound):
        changes.apply_write(tmp_path, nid, f"card:{fake_id('zzz')}", "# x\n\ny", "ai")
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", "   ", "ai")
    assert changes.read_changes(tmp_path, nid) == []


# ---- 改动记录 ----


def test_read_changes_order_and_limit(tmp_path, nid, doc):
    for i in range(5):
        changes.apply_write(tmp_path, nid, doc, f"版本{i}", "ai", summary=f"第{i}次")
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid)] == [f"第{i}次" for i in (4, 3, 2, 1, 0)]
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid, limit=2)] == ["第4次", "第3次"]
    first = changes.read_changes(tmp_path, nid)[0]
    assert set(first) == {"time", "who", "kind", "ref", "summary", "change_id", "undone"}
    assert "T" in first["time"]


def test_read_changes_empty(tmp_path, nid):
    assert changes.read_changes(tmp_path, nid) == []


# ---- 作者标记 ----


def test_ai_write_marks_every_paragraph_ai(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "# 总纲\n\n甲段\n\n乙段", "ai")
    assert who_wrote(tmp_path, nid, doc) == ["ai", "ai", "ai"]
    marks = all_marks(tmp_path, nid)[doc]
    assert [m["a"] for m in marks] == ["ai", "ai", "ai"]
    assert all(len(m["h"]) == 12 for m in marks)


def test_user_edit_of_one_paragraph_changes_only_that_one(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段\n\n丙段", "ai")
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙改了\n\n丙段", "user")
    assert who_wrote(tmp_path, nid, doc) == ["ai", "user", "ai"]


def test_inserted_and_deleted_paragraphs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段\n\n丙段", "ai")
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n新插入\n\n乙段\n\n丙段", "user")
    assert who_wrote(tmp_path, nid, doc) == ["ai", "user", "ai", "ai"]
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n丙段", "user")
    assert who_wrote(tmp_path, nid, doc) == ["ai", "ai"]
    assert len(all_marks(tmp_path, nid)[doc]) == 2  # 删掉的段不留旧哈希


def test_repeated_short_paragraphs_do_not_mix_up_authors(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "好\n\n是\n\n好\n\n是\n\n好", "ai")
    changes.apply_write(tmp_path, nid, doc, "好\n\n是\n\n好\n\n否\n\n好", "user")
    assert who_wrote(tmp_path, nid, doc) == ["ai", "ai", "ai", "user", "ai"]


def test_punctuation_only_and_blank_blocks_are_not_paragraphs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n……\n\n\n\n---\n\n   \n\n乙段\n\n#", "ai")
    got = authors.paragraph_authors(tmp_path, nid, doc, "甲段\n\n……\n\n\n\n乙段")
    assert [p["text"] for p in got] == ["甲段", "乙段"]
    assert len(all_marks(tmp_path, nid)[doc]) == 2


def test_heading_line_counts_as_paragraph_and_text_is_stripped(tmp_path, nid, doc):
    got = authors.paragraph_authors(tmp_path, nid, doc, "# 标题\n\n  正文  \n")
    assert got == [{"text": "# 标题", "author": "user"}, {"text": "正文", "author": "user"}]


def test_paragraphs_without_marks_default_to_user(tmp_path, nid, doc):
    got = authors.paragraph_authors(tmp_path, nid, doc, "手写的")
    assert got == [{"text": "手写的", "author": "user"}]


def test_existing_unmarked_text_stays_user_when_ai_edits_one_paragraph(tmp_path, nid, doc):
    refs.write_ref(tmp_path, nid, doc, "我写的甲\n\n我写的乙")  # 没经过 apply_write，没有标记
    changes.apply_write(tmp_path, nid, doc, "我写的甲\n\nAI 改的乙", "ai")
    assert who_wrote(tmp_path, nid, doc) == ["user", "ai"]


def test_marks_are_per_ref(tmp_path, nid, doc, other_doc):
    changes.apply_write(tmp_path, nid, doc, "甲", "ai")
    changes.apply_write(tmp_path, nid, other_doc, "乙", "user")
    assert who_wrote(tmp_path, nid, doc) == ["ai"]
    assert who_wrote(tmp_path, nid, other_doc) == ["user"]
    assert set(all_marks(tmp_path, nid)) == {doc, other_doc}


def test_marks_on_a_missing_novel_are_not_found(tmp_path):
    with pytest.raises(NotFound):
        authors.mark(tmp_path, "0" * 32, f"outline:{fake_id('abcd')}", "x", "ai")
    with pytest.raises(NotFound):
        authors.paragraph_authors(tmp_path, "0" * 32, f"outline:{fake_id('abcd')}", "x")


# ---- 撤销 ----


def test_undo_restores_text_and_authors_and_logs(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲段\n\n乙段", "user")
    cid = changes.apply_write(tmp_path, nid, doc, "甲段\n\nAI 的乙", "ai")
    assert who_wrote(tmp_path, nid, doc) == ["user", "ai"]
    assert changes.undo(tmp_path, nid, cid) == DONE
    assert refs.read_ref(tmp_path, nid, doc) == "甲段\n\n乙段"
    assert who_wrote(tmp_path, nid, doc) == ["user", "user"]
    last = changes.read_changes(tmp_path, nid)[0]
    assert (last["who"], last["ref"]) == ("user", doc)
    assert last["summary"] == f"撤销：修改了 {doc}"
    with pytest.raises(InvalidInput, match="已经撤销过了"):
        changes.undo(tmp_path, nid, cid)


def test_undo_of_the_first_write_to_an_empty_registered_doc_restores_empty_text(tmp_path, nid, doc):
    cid = changes.apply_write(tmp_path, nid, doc, "内容", "ai")
    changes.undo(tmp_path, nid, cid)
    assert refs.read_ref(tmp_path, nid, doc) == ""
    assert doc not in all_marks(tmp_path, nid)


def test_undo_asks_first_after_a_hand_edit(tmp_path, nid, doc):
    refs.write_ref(tmp_path, nid, doc, "旧")
    cid = changes.apply_write(tmp_path, nid, doc, "AI 写的", "ai")
    refs.write_ref(tmp_path, nid, doc, "用户又改了")
    asked = changes.undo(tmp_path, nid, cid)
    assert (asked["done"], [(k["name"], k["column"], k["reason"]) for k in asked["lost"]]) == (
        False,
        [("总纲", "outline", "后来又改过")],
    )
    assert refs.read_ref(tmp_path, nid, doc) == "用户又改了"
    assert len(changes.read_changes(tmp_path, nid)) == 1


def test_undo_unknown_change_is_not_found(tmp_path, nid):
    with pytest.raises(NotFound):
        changes.undo(tmp_path, nid, "nope")


def test_undo_creation_deletes_object_each_kind(tmp_path, nid, card, chap):
    with changes.recording(tmp_path, nid, who="ai") as change:
        change.target = builders.character(tmp_path, nid, "陈玄")
    assert refs.ref_exists(tmp_path, nid, change.target)
    changes.undo(tmp_path, nid, change.id)
    assert not refs.ref_exists(tmp_path, nid, change.target)

    with changes.recording(tmp_path, nid, who="ai", target=f"card:{fake_id('new')}") as change:
        shelf.add_card(tmp_path, nid, fake_id("new"), "# 新卡\n\n内容")
    changes.undo(tmp_path, nid, change.id)
    assert [c["id"] for c in cardstore.read_cards(tmp_path, nid, None)] == [fake_id("abc")]

    with changes.recording(tmp_path, nid, who="ai") as change:
        made = chapterstore.add_card_chapter(tmp_path, nid, fake_id("abc"), "第二章", "正文二")
        change.target = refs.chapter_ref(made["id"])
    changes.undo(tmp_path, nid, change.id)
    assert [refs.chapter_ref(c["id"]) for c in chapterstore.read_card_chapters(tmp_path, nid, fake_id("abc"))] == [chap]


def test_undo_first_creation_of_outline_deletes_it(tmp_path, nid, vol):
    cid = changes.apply_write(tmp_path, nid, f"outline:{vol}", "卷纲", "ai")
    changes.undo(tmp_path, nid, cid)
    assert not refs.ref_exists(tmp_path, nid, f"outline:{vol}")
    assert volumestore.read_outline(tmp_path, nid, vol) == ""
    assert f"outline:{vol}" not in all_marks(tmp_path, nid)


def test_undo_chapter_modification(tmp_path, nid, card, chap):
    cid = changes.apply_write(tmp_path, nid, chap, "# 改\n\n新", "ai")
    changes.undo(tmp_path, nid, cid)
    ch = chapterstore.read_card_chapters(tmp_path, nid, fake_id("abc"))[0]
    assert (ch["title"], ch["body"]) == ("第一章", "正文一")


# ---- 并发 ----


def test_concurrent_apply_write_on_different_refs(tmp_path, nid):
    volumes = [builders.volume(tmp_path, nid, f"卷{i}") for i in range(10)]

    def work(i):
        changes.apply_write(tmp_path, nid, f"outline:{volumes[i]}", f"卷纲{i}", "ai")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [volumestore.read_outline(tmp_path, nid, v) for v in volumes] == [f"卷纲{i}" for i in range(10)]
    assert len(changes.read_changes(tmp_path, nid, limit=100)) == 10


# ---- 校验在写盘之前 ----


def test_apply_write_with_bad_who_or_ref_writes_nothing_and_records_nothing(tmp_path, nid, doc):
    before = refs.read_ref(tmp_path, nid, doc)
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, doc, "不该写进去", "robot")
    with pytest.raises(InvalidInput):
        changes.apply_write(tmp_path, nid, "bad-ref", "x", "ai")
    assert refs.read_ref(tmp_path, nid, doc) == before
    assert changes.read_changes(tmp_path, nid) == []
    assert all_marks(tmp_path, nid) == {}


def test_parse_ref_rejects_dot_names():
    for ref in ("entry:..", "entry:.x", "person:..", "system:.x"):
        with pytest.raises(InvalidInput):
            refs.parse_ref(ref)


# ---- 章 ref：按章 id ----


def test_write_ref_chapter_keeps_the_text_free_of_status_and_makes_the_chapter_done(tmp_path, nid, card):
    chapter_id = chapterstore.write_chapter_partial(tmp_path, nid, fake_id("abc"), "半", "半截")
    ref = refs.chapter_ref(chapter_id)
    assert refs.read_ref(tmp_path, nid, ref) == "# 半\n\n半截"  # 文本里没有状态
    refs.write_ref(tmp_path, nid, ref, "# 全\n\n完整")  # 落笔 = 写完
    assert chapterstore.read_chapter(tmp_path, nid, chapter_id)["partial"] is False


def test_chapter_ref_survives_deleting_an_earlier_chapter(tmp_path, nid, card, chap):
    later = refs.chapter_ref(chapterstore.add_card_chapter(tmp_path, nid, fake_id("abc"), "第二章", "正文二")["id"])
    assert chapterstore.find_chapter(tmp_path, nid, later.removeprefix("chapter:"))[1] == 2
    chapterstore.delete_chapter(tmp_path, nid, fake_id("abc"), chap.removeprefix("chapter:"))
    assert refs.read_ref(tmp_path, nid, later) == "# 第二章\n\n正文二"  # 引用不随位置变
    assert chapterstore.find_chapter(tmp_path, nid, later.removeprefix("chapter:"))[1] == 1
    assert not refs.ref_exists(tmp_path, nid, chap)


# ---- 待写章：对内容引用不存在；撤销 AI 写章不能带走作者的计划 ----


@pytest.fixture
def planned(tmp_path, nid, card):
    """卡里一个有本章任务的待写章的 ref"""
    made = chapterstore.add_planned_chapter(tmp_path, nid, fake_id("abc"), task="入席")
    return refs.chapter_ref(made["id"])


def test_a_planned_chapter_does_not_exist_as_content(tmp_path, nid, planned):
    assert not refs.ref_exists(tmp_path, nid, planned)
    with pytest.raises(InvalidInput, match="还没写"):
        refs.read_ref(tmp_path, nid, planned)
    with pytest.raises(InvalidInput, match="还没写"):
        refs.write_ref(tmp_path, nid, planned, "# 标题\n\n正文")
    with pytest.raises(InvalidInput, match="还没写"):
        changes.apply_write(tmp_path, nid, planned, "# 标题\n\n正文", "user")
    assert changes.read_changes(tmp_path, nid) == []  # 失败的写入不留记录
    assert chapterstore.read_chapter(tmp_path, nid, planned.removeprefix("chapter:"))["status"] == "planned"


def test_undoing_an_ai_written_chapter_returns_it_to_planned_instead_of_deleting_the_plan(tmp_path, nid, planned):
    chapter_id = planned.removeprefix("chapter:")
    with changes.recording(tmp_path, nid, who="ai", target=planned) as change:
        chapterstore.write_chapter_partial(tmp_path, nid, fake_id("abc"), "标题", "半截", chapter_id=chapter_id)
        chapterstore.finish_chapter(tmp_path, nid, fake_id("abc"), chapter_id, "标题", "正文")
        authors.mark(tmp_path, nid, planned, "正文", "ai")

    changes.undo(tmp_path, nid, change.id)

    got = chapterstore.read_chapter(tmp_path, nid, chapter_id)
    assert (got["status"], got["task"], got["body"]) == ("planned", "入席", "")
    assert not refs.ref_exists(tmp_path, nid, planned)
    assert planned not in all_marks(tmp_path, nid)
