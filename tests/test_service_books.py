"""Service 的建书、删书、删卡、删章。"""

import pytest
from conftest import CAST_GUIDE, GUIDE, PLAN_GUIDE, FakeChat, all_marks, fake_id

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import changes, docs, novels, plan, refs, state, undo


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


def make(tmp_path, guide=GUIDE):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), guide, plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel("书")


def ref(svc, nid, name):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def test_new_novel_lists_every_registered_doc_and_faction_as_an_empty_object_with_an_id(tmp_path):
    svc, nid = make(tmp_path, guide=CAST_GUIDE)
    assert novels.get_meta(tmp_path, nid)["title"] == "书"
    listed = docs.list_docs(tmp_path, nid, svc.categories)
    assert [(d["name"], d["kind"], d["text"]) for d in listed] == [
        ("总纲", "doc", ""),
        ("主角派系", "faction", ""),
        ("敌对派系", "faction", ""),
    ]
    assert len({d["id"] for d in listed}) == 3


def test_categories_follow_guide_order(tmp_path):
    svc, _ = make(tmp_path, guide=CAST_GUIDE)
    assert list(svc.categories.items()) == [("总纲", "故事基础"), ("主角派系", "角色设计"), ("敌对派系", "角色设计")]


def test_delete_novel_removes_the_book_and_its_undo_entries_only(tmp_path):
    svc, nid = make(tmp_path)
    other = svc.create_novel("乙")
    changes.apply_write(tmp_path, nid, ref(svc, nid, "总纲"), "内容", "user", svc.categories)
    changes.apply_write(tmp_path, other, ref(svc, other, "总纲"), "内容", "user", svc.categories)

    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()
    assert nid not in undo._store and other in undo._store
    assert (tmp_path / other / "book.db").is_file()


def test_delete_novel_missing_or_invalid_id(tmp_path):
    svc, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.delete_novel("0" * 32)
    with pytest.raises(InvalidInput):
        svc.delete_novel("ABC")


def test_delete_card_removes_chapters_undo_entries_and_marks(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 乙\n正文", volume=vol)
    first = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第一章", "章正文", volume=vol)["id"]
    second = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第二章", "章正文", volume=vol)["id"]
    other = plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "乙的章", "章正文", volume=vol)["id"]
    ref_a, ref_b, ref_other = (refs.chapter_ref(i) for i in (first, second, other))
    changes.apply_write(tmp_path, nid, f"card:{fake_id('aaa')}", "# 甲\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, ref_a, "# 第一章\n\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, ref_b, "# 第二章\n\n改过", "ai", svc.categories)
    changes.apply_write(tmp_path, nid, ref_other, "# 乙的章\n\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, f"card:{fake_id('bbb')}", "# 乙\n改过", "user", svc.categories)
    state.set_seen(tmp_path, nid, fake_id("aaa"), [first, second])
    state.set_seen(tmp_path, nid, fake_id("bbb"), [other])
    files = [tmp_path / nid / "chapters" / f"{i}.md" for i in (first, second)]
    assert all(f.is_file() for f in files)

    svc.delete_card(nid, fake_id("aaa"), volume=vol)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)
    assert not any(f.exists() for f in files)  # 章文件都没了
    for chapter_id in (first, second):
        with pytest.raises(NotFound):
            plan.find_chapter(tmp_path, nid, chapter_id)
    assert {e.ref for e in undo._store[nid].values()} == {f"card:{fake_id('bbb')}", ref_other}
    assert set(all_marks(tmp_path, nid)) == {f"card:{fake_id('bbb')}", ref_other}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {other}  # 别的卡不受影响
    assert plan.find_chapter(tmp_path, nid, other) == (vol, fake_id("bbb"), 1)


def test_delete_chapter_removes_it_and_its_traces_only(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    ids = [
        plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "章正文", volume=vol)["id"] for t in ("一", "二", "三")
    ]
    refs_ = [refs.chapter_ref(i) for i in ids]
    for ref in refs_:
        changes.apply_write(tmp_path, nid, ref, "# 改\n\n过", "ai", svc.categories)
    state.set_seen(tmp_path, nid, fake_id("aaa"), ids)

    svc.delete_chapter(nid, vol, fake_id("aaa"), ids[1])
    assert [(c["id"], c["position"]) for c in plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)] == [
        (ids[0], 1),
        (ids[2], 2),
    ]
    assert {e.ref for e in undo._store[nid].values()} == {refs_[0], refs_[2]}  # 不做撤销
    assert set(all_marks(tmp_path, nid)) == {refs_[0], refs_[2]}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == {ids[0], ids[2]}
    for call in (
        lambda: svc.delete_chapter(nid, vol, fake_id("aaa"), ids[1]),  # 已经删了
        lambda: svc.delete_chapter(nid, vol, fake_id("zzz"), ids[0]),  # 没有这张卡
    ):
        with pytest.raises(NotFound):
            call()
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, vol, fake_id("aaa"), "不是id")


def test_delete_chapter_is_refused_while_the_card_is_being_written(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "一", "正文", volume=vol)["id"]
    handle = svc.writers.start((nid, vol, fake_id("aaa")))
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, vol, fake_id("aaa"), chapter_id)
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)] == [chapter_id]
    svc.writers.release(handle)
    svc.delete_chapter(nid, vol, fake_id("aaa"), chapter_id)
    assert plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol) == []


def test_ensure_not_writing_guards_one_card_only(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    svc.ensure_not_writing(nid, vol, fake_id("aaa"))  # 没在写：放行
    handle = svc.writers.start((nid, vol, fake_id("aaa")))
    with pytest.raises(InvalidInput, match="正在写章"):
        svc.ensure_not_writing(nid, vol, fake_id("aaa"))
    svc.ensure_not_writing(nid, vol, fake_id("bbb"))  # 另一张卡不受影响
    svc.writers.release(handle)
    svc.ensure_not_writing(nid, vol, fake_id("aaa"))


def test_delete_card_in_other_volume_and_errors(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    second = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=second)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 另一张\n正文", volume=vol)
    svc.delete_card(nid, fake_id("aaa"), volume=second)
    assert plan.read_cards(tmp_path, nid, volume=second) == []
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        svc.delete_card(nid, fake_id("zzz"), volume=vol)
    with pytest.raises(NotFound):
        svc.delete_card(nid, fake_id("bbb"), volume=second)  # 卡不在这一卷
    with pytest.raises(InvalidInput):
        svc.delete_card(nid, "AB", volume=vol)


def test_delete_card_forgets_its_seen_chapters(tmp_path):
    svc, nid = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 乙\n正文", volume=vol)
    mine = [plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "正文", volume=vol)["id"] for t in "一二"]
    theirs = plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "三", "正文", volume=vol)["id"]
    state.set_seen(tmp_path, nid, fake_id("aaa"), mine)
    state.set_seen(tmp_path, nid, fake_id("bbb"), [theirs])
    svc.delete_card(nid, fake_id("aaa"), volume=vol)
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {theirs}


def test_create_novel_leaves_no_half_book_when_the_first_volume_fails(tmp_path, monkeypatch):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)

    def boom(root, novel_id):
        raise OSError("磁盘满了")

    monkeypatch.setattr(plan, "create_volume", boom)
    with pytest.raises(OSError):
        svc.create_novel("书")
    assert novels.list_all(tmp_path) == []
    assert [d for d in tmp_path.iterdir() if not d.name.startswith(".deleting-")] == []
