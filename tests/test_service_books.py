"""Service 的建书、删书、删卡、删章。"""

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, all_marks, fake_id
from fake_models import FakeModels

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import (
    cardstore,
    changes,
    chapterstore,
    kinds,
    novels,
    refs,
    setting_view,
    shelf,
    state,
    timeline,
)


def make(tmp_path):
    svc = Service(tmp_path, FakeModels(lambda: FakeChat(responses=[])), plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel("书")


def test_a_new_novel_has_the_built_in_kinds_and_nothing_else(tmp_path):
    svc, nid = make(tmp_path)
    assert novels.get_meta(tmp_path, nid)["title"] == "书"
    with novels.session(tmp_path, nid) as s:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        assert len(kinds.list_kinds(s)) == 9
    assert (view.entries, view.people, view.systems) == ([], [], [])


def test_delete_novel_removes_that_book_only(tmp_path):
    svc, nid = make(tmp_path)
    other = svc.create_novel("乙")
    changes.apply_write(tmp_path, nid, f"outline:{builders.volume(tmp_path, nid)}", "内容", "user")
    changes.apply_write(tmp_path, other, f"outline:{builders.volume(tmp_path, other)}", "内容", "user")

    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()
    assert len(changes.read_changes(tmp_path, other)) == 1
    assert (tmp_path / other / "book.db").is_file()


def test_delete_novel_missing_or_invalid_id(tmp_path):
    svc, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.delete_novel("0" * 32)
    with pytest.raises(InvalidInput):
        svc.delete_novel("ABC")


def test_delete_card_removes_chapters_and_marks(tmp_path):
    svc, nid = make(tmp_path)
    vol = builders.volume(tmp_path, nid)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文", volume_id=vol)
    shelf.add_card(tmp_path, nid, fake_id("bbb"), "# 乙\n正文", volume_id=vol)
    first = chapterstore.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第一章", "章正文")["id"]
    second = chapterstore.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第二章", "章正文")["id"]
    other = chapterstore.add_card_chapter(tmp_path, nid, fake_id("bbb"), "乙的章", "章正文")["id"]
    ref_a, ref_b, ref_other = (refs.chapter_ref(i) for i in (first, second, other))
    changes.apply_write(tmp_path, nid, f"card:{fake_id('aaa')}", "# 甲\n改过", "user")
    changes.apply_write(tmp_path, nid, ref_a, "# 第一章\n\n改过", "user")
    changes.apply_write(tmp_path, nid, ref_b, "# 第二章\n\n改过", "ai")
    changes.apply_write(tmp_path, nid, ref_other, "# 乙的章\n\n改过", "user")
    changes.apply_write(tmp_path, nid, f"card:{fake_id('bbb')}", "# 乙\n改过", "user")
    state.set_seen(tmp_path, nid, fake_id("aaa"), [first, second])
    state.set_seen(tmp_path, nid, fake_id("bbb"), [other])
    files = [tmp_path / nid / "chapters" / f"{i}.md" for i in (first, second)]
    assert all(f.is_file() for f in files)

    svc.delete_card(nid, fake_id("aaa"))
    assert [c["id"] for c in cardstore.read_cards(tmp_path, nid, vol)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        chapterstore.read_card_chapters(tmp_path, nid, fake_id("aaa"))
    assert not any(f.exists() for f in files)  # 章文件都没了
    for chapter_id in (first, second):
        with pytest.raises(NotFound):
            chapterstore.find_chapter(tmp_path, nid, chapter_id)
    assert set(all_marks(tmp_path, nid)) == {f"card:{fake_id('bbb')}", ref_other}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {other}  # 别的卡不受影响
    assert chapterstore.find_chapter(tmp_path, nid, other) == (fake_id("bbb"), 1)
    for c in changes.read_changes(tmp_path, nid):  # 删掉的东西不能再撤，说清原因；别的照样能撤
        if c["ref"] in (f"card:{fake_id('bbb')}", ref_other):
            assert changes.undo(tmp_path, nid, c["change_id"])["done"]
        else:
            with pytest.raises(InvalidInput, match="已经删掉了"):
                changes.undo(tmp_path, nid, c["change_id"])


def test_delete_chapter_removes_it_and_its_traces_only(tmp_path):
    svc, nid = make(tmp_path)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文")
    ids = [chapterstore.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "章正文")["id"] for t in ("一", "二", "三")]
    refs_ = [refs.chapter_ref(i) for i in ids]
    for ref in refs_:
        changes.apply_write(tmp_path, nid, ref, "# 改\n\n过", "ai")
    state.set_seen(tmp_path, nid, fake_id("aaa"), ids)

    svc.delete_chapter(nid, fake_id("aaa"), ids[1])
    assert [(c["id"], c["position"]) for c in chapterstore.read_card_chapters(tmp_path, nid, fake_id("aaa"))] == [
        (ids[0], 1),
        (ids[2], 2),
    ]
    assert set(all_marks(tmp_path, nid)) == {refs_[0], refs_[2]}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == {ids[0], ids[2]}
    for call in (
        lambda: svc.delete_chapter(nid, fake_id("aaa"), ids[1]),  # 已经删了
        lambda: svc.delete_chapter(nid, fake_id("zzz"), ids[0]),  # 没有这张卡
    ):
        with pytest.raises(NotFound):
            call()
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, fake_id("aaa"), "不是id")


def test_delete_chapter_is_refused_while_the_card_is_being_written(tmp_path):
    svc, nid = make(tmp_path)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文")
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, fake_id("aaa"), "一", "正文")["id"]
    handle = builders.busy_card(svc, nid, fake_id("aaa"))
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, fake_id("aaa"), chapter_id)
    assert [c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, fake_id("aaa"))] == [chapter_id]
    handle.close()
    svc.delete_chapter(nid, fake_id("aaa"), chapter_id)
    assert chapterstore.read_card_chapters(tmp_path, nid, fake_id("aaa")) == []


def test_ensure_card_free_guards_one_card_only(tmp_path):
    svc, nid = make(tmp_path)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文")
    svc.ensure_card_free(nid, fake_id("aaa"))  # 没在写：放行
    handle = builders.busy_card(svc, nid, fake_id("aaa"))
    with pytest.raises(InvalidInput, match="正在写第 1 章"):
        svc.ensure_card_free(nid, fake_id("aaa"))
    svc.ensure_card_free(nid, fake_id("bbb"))  # 另一张卡不受影响
    handle.close()
    svc.ensure_card_free(nid, fake_id("aaa"))


def test_delete_card_in_a_volume_and_errors(tmp_path):
    svc, nid = make(tmp_path)
    second = shelf.create_volume(tmp_path, nid)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文", volume_id=second)
    shelf.add_card(tmp_path, nid, fake_id("bbb"), "# 另一张\n正文")
    svc.delete_card(nid, fake_id("aaa"))
    assert cardstore.read_cards(tmp_path, nid, second) == []
    assert [c["id"] for c in cardstore.read_cards(tmp_path, nid, None)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        svc.delete_card(nid, fake_id("zzz"))
    with pytest.raises(InvalidInput):
        svc.delete_card(nid, "AB")


def test_delete_card_forgets_its_seen_chapters(tmp_path):
    svc, nid = make(tmp_path)
    shelf.add_card(tmp_path, nid, fake_id("aaa"), "# 甲\n正文")
    shelf.add_card(tmp_path, nid, fake_id("bbb"), "# 乙\n正文")
    mine = [chapterstore.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "正文")["id"] for t in "一二"]
    theirs = chapterstore.add_card_chapter(tmp_path, nid, fake_id("bbb"), "三", "正文")["id"]
    state.set_seen(tmp_path, nid, fake_id("aaa"), mine)
    state.set_seen(tmp_path, nid, fake_id("bbb"), [theirs])
    svc.delete_card(nid, fake_id("aaa"))
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {theirs}
