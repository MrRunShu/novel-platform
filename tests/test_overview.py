"""overview.py：书架和总览的聚合函数，直接对 storage 数据算，不经过 HTTP。"""

from datetime import date

import builders
from conftest import make_service

from novel_platform import overview
from novel_platform.storage import (
    cardstore,
    chapterstore,
    kinds,
    novels,
    setting_edit,
    shelf,
    state,
)
from novel_platform.storage.models import Card


def book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    return svc, builders.book(svc.root, "书")


def card(tmp_path, nid, volume=None, body="# 卡\n正文"):
    cid = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, cid, body, volume_id=volume)
    return cid


def listed(tmp_path, nid, cid) -> dict:
    """侧栏那棵树里的这张卡。"""
    tree = overview.story_list(tmp_path, nid)
    return next(c for x in tree for c in x.get("cards", [x]) if c["id"] == cid)


def test_chapters_are_counted_without_reading_bodies(tmp_path, monkeypatch):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)

    def counts():
        item = listed(tmp_path, nid, cid)
        return item["chapters"], item["partial_chapters"]

    assert counts() == (0, 0)
    builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    builders.write_partial(tmp_path, nid, cid, "二", "半截")

    def no_bodies(*args, **kwargs):
        raise AssertionError("数章不该读正文")

    monkeypatch.setattr(chapterstore, "read_card_chapters", no_bodies)
    monkeypatch.setattr(chapterstore, "_chapter_dict", no_bodies)
    assert counts() == (1, 1)


def set_pending(tmp_path, nid, cid, pending):
    """直接写库里的字段。"""
    with novels.session(tmp_path, nid) as s:
        s.get(Card, cid).pending = pending


def progress_of(tmp_path, nid, cid):
    return listed(tmp_path, nid, cid)["progress"]


def test_card_progress_has_three_states_decided_only_here(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    assert progress_of(tmp_path, nid, cid) == "not_started"
    builders.planned_chapter(tmp_path, nid, cid, story="待写")
    assert progress_of(tmp_path, nid, cid) == "not_started"  # 只有待写章还没开始
    builders.write_partial(tmp_path, nid, cid, "二", "半截")
    assert progress_of(tmp_path, nid, cid) == "working"  # 写到一半也算在写
    builders.add_card_chapter(tmp_path, nid, cid, "三", "正文")
    assert progress_of(tmp_path, nid, cid) == "working"
    for c in chapterstore.read_card_chapters(tmp_path, nid, cid, statuses=(chapterstore.PLANNED, chapterstore.PARTIAL)):
        chapterstore.delete_chapter(tmp_path, nid, cid, c["id"])
    assert progress_of(tmp_path, nid, cid) == "working"  # 有的章都写完了，也不算整张卡写完
    with novels.session(tmp_path, nid) as s:
        s.get(Card, cid).finished = True
    assert progress_of(tmp_path, nid, cid) == "done"  # 他说写完了才算


def test_rejected_cards_are_hidden_and_waiting_ones_say_so(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    kept, hidden = card(tmp_path, nid, volume=vol), card(tmp_path, nid, volume=vol)
    set_pending(tmp_path, nid, kept, "new")
    set_pending(tmp_path, nid, hidden, "rejected")
    assert [c["id"] for c in cardstore.read_cards(tmp_path, nid, vol)] == [kept]
    [volume] = overview.story_list(tmp_path, nid)
    assert [(c["id"], c["pending"]) for c in volume["cards"]] == [(kept, "new")]
    [entry] = novels.list_all(tmp_path)
    assert overview.shelf_item(tmp_path, entry)["progress"] == {"volumes": 1, "cards": 1, "chapters": 0}


def test_world_block_counts_settings_and_people_and_names_the_last_changed(tmp_path):
    _, nid = book(tmp_path)
    block = lambda: overview.world_block(tmp_path, nid)  # noqa: E731
    assert block() == {"count": 0, "pending": 0, "last_changed": ""}
    town = builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇")
    builders.entry(tmp_path, nid, kinds.LAW, "天黑关门", pending=True)
    builders.character(tmp_path, nid, "岑野")
    assert block() == {"count": 3, "pending": 1, "last_changed": "岑野"}
    with novels.session(tmp_path, nid) as s:
        setting_edit.edit(s, town, {"intro": "没有路灯"})
    assert block()["last_changed"] == "灰河镇"


def test_shelf_item_progress(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    shelf.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry)
    assert {k: item[k] for k in entry} == entry
    assert item["progress"] == {"volumes": 1, "cards": 1, "chapters": 1}


def test_shelf_item_has_chapters_per_volume_in_order_and_last_opened(tmp_path):
    svc, nid = book(tmp_path)
    cid = card(tmp_path, nid, builders.volume(tmp_path, nid))
    builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    builders.add_card_chapter(tmp_path, nid, cid, "二", "正文")
    builders.write_partial(tmp_path, nid, cid, "三", "半截")  # 半成品不算章
    shelf.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry)
    assert item["volume_chapters"] == [2, 0] and item["progress"]["volumes"] == 2
    assert item["last_opened"] is None
    state.mark_opened(tmp_path, nid)
    assert overview.shelf_item(tmp_path, entry)["last_opened"] == state.get_last_opened(tmp_path, nid)


def test_shelf_item_counts_even_when_a_chapter_file_cannot_be_decoded(tmp_path):
    svc, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    chapter_id = builders.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    path = tmp_path / nid / "chapters" / f"{chapter_id}.md"
    path.write_bytes("坏".encode("gbk"))  # 不是 UTF-8
    entry = novels.list_all(tmp_path)[0]
    progress = overview.shelf_item(tmp_path, entry)["progress"]
    assert progress["cards"] == 1 and progress["chapters"] == 1  # 数章不读正文
    assert progress["volumes"] == 0


def test_overview_collects_everything(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 4, 6, task="plot")
    builders.add_card_chapter(tmp_path, nid, card(tmp_path, nid), "一", "字" * 1000)
    out = overview.overview(tmp_path, nid, date.today())
    assert out["title"] == "书" and out["created_at"] == novels.get_meta(tmp_path, nid)["created_at"]
    assert out["world"]["count"] == 0
    assert 1000 <= out["words"] <= 1010
    assert out["usage"] == {"today": 10, "total": 10, "by_task": {"plot": 10}}


def test_overview_usage_today_uses_the_given_date(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 1, 1)
    out = overview.overview(tmp_path, nid, date(2000, 1, 1))
    assert out["usage"]["today"] == 0 and out["usage"]["total"] == 2


def test_planned_chapters_are_counted_apart(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)

    def item():
        got = listed(tmp_path, nid, cid)
        return got["chapters"], got["partial_chapters"], got["planned_chapters"]

    for task in ("一", "二", "三"):
        builders.planned_chapter(tmp_path, nid, cid, story=task)
    assert item() == (0, 0, 3)

    first = chapterstore.read_card_chapters(tmp_path, nid, cid, statuses=(chapterstore.PLANNED,))[0]["id"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "标题", "半截", chapter_id=first)
    assert item() == (0, 1, 2)
    chapterstore.finish_chapter(tmp_path, nid, cid, first, "标题", "正文")
    assert item() == (1, 0, 2)
