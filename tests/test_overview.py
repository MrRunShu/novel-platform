"""overview.py：书架和总览的聚合函数，直接对 storage 数据算，不经过 HTTP。"""

from datetime import date

import builders
from conftest import make_service

from novel_platform import overview
from novel_platform.storage import (
    cardstore,
    changes,
    chapterstore,
    kinds,
    novels,
    setting_edit,
    shelf,
    state,
    volumestore,
)
from novel_platform.storage.models import Card


def book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    return svc, svc.create_novel("书")


def card(tmp_path, nid, volume=None, body="# 卡\n正文"):
    cid = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, cid, body, volume_id=volume)
    return cid


def test_card_item_counts_finished_and_partial_chapters_without_reading_bodies(tmp_path, monkeypatch):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    stored = cardstore.read_card(tmp_path, nid, cid)

    def counts():
        item = overview.card_item(tmp_path, nid, stored)
        return item["chapters"], item["partial_chapters"]

    assert counts() == (0, 0)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "二", "半截")

    def no_bodies(*args, **kwargs):
        raise AssertionError("数章不该读正文")

    monkeypatch.setattr(chapterstore, "read_card_chapters", no_bodies)
    monkeypatch.setattr(chapterstore, "_chapter_dict", no_bodies)
    assert counts() == (1, 1)


def set_pending(tmp_path, nid, cid, pending):
    """没有对外的拒绝函数（后面的步骤才做）：测试直接写库里的字段。"""
    with novels.session(tmp_path, nid) as s:
        s.get(Card, cid).pending = pending


def progress_of(tmp_path, nid, cid):
    return overview.card_item(tmp_path, nid, cardstore.read_card(tmp_path, nid, cid))["progress"]


def test_card_progress_has_three_states_decided_only_here(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    assert progress_of(tmp_path, nid, cid) == "not_started"
    chapterstore.add_planned_chapter(tmp_path, nid, cid, task="待写")
    assert progress_of(tmp_path, nid, cid) == "not_started"  # 只有待写章还没开始
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    assert progress_of(tmp_path, nid, cid) == "working"  # 写到一半也算在写
    chapterstore.add_card_chapter(tmp_path, nid, cid, "三", "正文")
    assert progress_of(tmp_path, nid, cid) == "working"
    for c in chapterstore.read_card_chapters(tmp_path, nid, cid, statuses=(chapterstore.PLANNED, chapterstore.PARTIAL)):
        chapterstore.delete_chapter(tmp_path, nid, cid, c["id"])
    assert progress_of(tmp_path, nid, cid) == "done"  # 剩下的章全写完了
    chapterstore.add_planned_chapter(tmp_path, nid, cid, task="再加")
    assert progress_of(tmp_path, nid, cid) == "working"


def test_card_item_carries_pending_and_entered_for_the_list(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    cid = card(tmp_path, nid, volume=vol)
    set_pending(tmp_path, nid, cid, "new")
    item = overview.card_items(tmp_path, nid, vol)[0]
    assert (item["pending"], item["entered"], item["progress"]) == ("new", False, "not_started")


def test_rejected_cards_are_hidden_from_lists_latest_card_and_counts(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    kept, hidden = card(tmp_path, nid, volume=vol), card(tmp_path, nid, volume=vol)
    set_pending(tmp_path, nid, hidden, "rejected")
    assert [c["id"] for c in cardstore.read_cards(tmp_path, nid, vol)] == [kept]
    assert [c["id"] for c in overview.card_items(tmp_path, nid, vol)] == [kept]
    assert cardstore.latest_card(tmp_path, nid, vol)["id"] == kept
    summary = overview.volume_list(tmp_path, nid)[0]
    assert (summary["cards"], summary["cards_writing"]) == (1, 1)
    set_pending(tmp_path, nid, kept, "rejected")
    assert cardstore.latest_card(tmp_path, nid, vol) is None
    assert overview.volume_list(tmp_path, nid)[0]["cards"] == 0


def test_card_item_has_new_compares_finished_chapters_with_seen(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    first = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    item = overview.card_item(tmp_path, nid, cardstore.read_card(tmp_path, nid, cid))
    assert (item["chapters"], item["partial_chapters"], item["has_new"]) == (1, 1, True)
    assert item["id"] == cid and item["source"] == "self"  # 卡本身的字段都在
    state.set_seen(tmp_path, nid, cid, [first])
    assert (
        overview.card_item(tmp_path, nid, cardstore.read_card(tmp_path, nid, cid))["has_new"] is False
    )  # 未写完的不算新章


def test_has_new_means_a_finished_chapter_not_in_the_seen_set(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)

    def has_new():
        return overview.card_item(tmp_path, nid, cardstore.read_card(tmp_path, nid, cid))["has_new"]

    assert has_new() is False  # 没有章
    a = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    b = chapterstore.add_card_chapter(tmp_path, nid, cid, "二", "正文")["id"]
    state.set_seen(tmp_path, nid, cid, [a, b])
    assert has_new() is False
    c = chapterstore.add_card_chapter(tmp_path, nid, cid, "三", "正文")["id"]
    assert has_new() is True  # 多了一章
    chapterstore.delete_chapter(tmp_path, nid, cid, a)  # 删掉看过的章：看过的集合里有多余的 id 也无妨
    assert has_new() is True
    state.set_seen(tmp_path, nid, cid, [a, b, c])
    assert has_new() is False
    chapterstore.delete_chapter(tmp_path, nid, cid, c)
    assert has_new() is False


def test_card_items_follow_card_order_and_volume(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    vol2 = shelf.create_volume(tmp_path, nid)
    a = card(tmp_path, nid, volume=vol)
    card(tmp_path, nid, volume=vol2)
    assert [c["id"] for c in overview.card_items(tmp_path, nid, vol)] == [a]
    assert len(overview.card_items(tmp_path, nid, vol2)) == 1
    assert overview.card_items(tmp_path, nid, vol)[0]["has_new"] is False


def test_volume_list_counts_cards_finished_chapters_and_outline(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    vol2 = shelf.create_volume(tmp_path, nid)
    volumestore.set_volume_name(tmp_path, nid, vol2, "风起")
    cid = card(tmp_path, nid, volume=vol)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    volumestore.write_outline(tmp_path, nid, vol2, "# 卷纲\n\n内容")
    volumestore.write_outline(tmp_path, nid, vol, "# 只有标题")  # 只有标题行不算有卷纲
    assert overview.volume_list(tmp_path, nid) == [
        {
            "id": vol,
            "name": "",
            "has_outline": False,
            "cards": 1,
            "cards_done": 0,
            "cards_writing": 1,
            "chapters": 1,
            "status": "writing",
        },
        {
            "id": vol2,
            "name": "风起",
            "has_outline": True,
            "cards": 0,
            "cards_done": 0,
            "cards_writing": 0,
            "chapters": 0,
            "status": "writing",
        },
    ]


def test_volume_status_is_done_writing_or_empty_and_counts_finished_cards(tmp_path):
    _, nid = book(tmp_path)
    v_done = builders.volume(tmp_path, nid)
    v_writing = shelf.create_volume(tmp_path, nid)
    v_empty = shelf.create_volume(tmp_path, nid)
    a = card(tmp_path, nid, v_done)
    chapterstore.add_card_chapter(tmp_path, nid, a, "一", "正文")
    card(tmp_path, nid, v_writing)
    b = card(tmp_path, nid, v_writing)
    chapterstore.add_card_chapter(tmp_path, nid, b, "一", "正文")
    got = {v["id"]: v for v in overview.volume_list(tmp_path, nid)}
    assert (got[v_done]["status"], got[v_done]["cards"], got[v_done]["cards_done"], got[v_done]["cards_writing"]) == (
        "done",
        1,
        1,
        0,
    )
    assert (
        got[v_writing]["status"],
        got[v_writing]["cards"],
        got[v_writing]["cards_done"],
        got[v_writing]["cards_writing"],
    ) == ("writing", 2, 1, 1)
    assert (got[v_empty]["status"], got[v_empty]["cards"], got[v_empty]["has_outline"]) == ("empty", 0, False)


def test_volume_with_outline_but_no_cards_is_writing_not_empty(tmp_path):
    _, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    assert overview.volume_list(tmp_path, nid)[0]["status"] == "empty"
    volumestore.write_outline(tmp_path, nid, vol, "# 卷纲\n\n内容")
    assert overview.volume_list(tmp_path, nid)[0]["status"] == "writing"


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
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    shelf.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry)
    assert {k: item[k] for k in entry} == entry
    assert item["progress"] == {"volumes": 1, "cards": 1, "chapters": 1}


def test_shelf_item_has_chapters_per_volume_in_order_and_last_opened(tmp_path):
    svc, nid = book(tmp_path)
    cid = card(tmp_path, nid, builders.volume(tmp_path, nid))
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    chapterstore.add_card_chapter(tmp_path, nid, cid, "二", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "三", "半截")  # 半成品不算章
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
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    path = tmp_path / nid / "chapters" / f"{chapter_id}.md"
    path.write_bytes("坏".encode("gbk"))  # 不是 UTF-8
    entry = novels.list_all(tmp_path)[0]
    progress = overview.shelf_item(tmp_path, entry)["progress"]
    assert progress["cards"] == 1 and progress["chapters"] == 1  # 数章不读正文
    assert progress["volumes"] == 0


def test_overview_collects_everything_and_limits_changes(tmp_path):
    svc, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    state.append_usage(tmp_path, nid, "卷纲", "m", 4, 6)
    for i in range(overview.RECENT_CHANGES + 3):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", f"第{i}版", "ai")
    out = overview.overview(tmp_path, nid, date.today())
    assert out["title"] == "书" and out["created_at"] == novels.get_meta(tmp_path, nid)["created_at"]
    assert out["next"]["primary"]["action"] == "goto"
    assert out["world"]["count"] == 0
    assert out["volumes"][0]["id"] == vol
    assert len(out["changes"]) == overview.RECENT_CHANGES and out["changes"][0]["who"] == "ai"
    assert out["usage"] == {"today": 10, "total": 10, "by_block": {"卷纲": 10}}


def test_overview_usage_today_uses_the_given_date(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 1, 1)
    out = overview.overview(tmp_path, nid, date(2000, 1, 1))
    assert out["usage"]["today"] == 0 and out["usage"]["total"] == 2


def test_card_item_counts_planned_chapters_apart_and_they_are_never_new(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)

    def item():
        return overview.card_item(tmp_path, nid, cardstore.read_card(tmp_path, nid, cid))

    for task in ("一", "二", "三"):
        chapterstore.add_planned_chapter(tmp_path, nid, cid, task=task)
    got = item()
    assert (got["chapters"], got["partial_chapters"], got["planned_chapters"], got["has_new"]) == (0, 0, 3, False)

    first = chapterstore.read_card_chapters(tmp_path, nid, cid, statuses=(chapterstore.PLANNED,))[0]["id"]
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "标题", "半截", chapter_id=first)
    assert (item()["partial_chapters"], item()["planned_chapters"], item()["has_new"]) == (1, 2, False)
    chapterstore.finish_chapter(tmp_path, nid, cid, first, "标题", "正文")
    got = item()
    assert (got["chapters"], got["partial_chapters"], got["planned_chapters"], got["has_new"]) == (1, 0, 2, True)
