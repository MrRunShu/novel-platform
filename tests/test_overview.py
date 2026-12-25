"""overview.py：书架和总览的聚合函数，直接对 storage 数据算，不经过 HTTP。"""

from datetime import date

import builders
from conftest import make_service

from novel_platform import overview
from novel_platform.llm.context import first_sentence
from novel_platform.storage import cardstore, changes, chapterstore, docs, novels, refs, shelf, state, volumestore
from novel_platform.storage.models import Card

STEPS = [
    {"id": "s1", "title": "故事核", "intro": "这本书讲什么", "docs": ["总纲"]},
    {"id": "s2", "title": "角色", "intro": "主角和对手是谁", "docs": ["主角卡"]},
]


def book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    return svc, svc.create_novel("书")


def doc_ref(svc, nid, name="总纲"):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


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


def test_world_block_marks_done_steps_and_doc_content(tmp_path):
    svc, nid = book(tmp_path)
    state.mark_world_done(tmp_path, nid, "s2")
    changes.apply_write(tmp_path, nid, doc_ref(svc, nid), "有内容的设定正文", "user", svc.categories)
    block = overview.world_block(tmp_path, nid, STEPS, svc.categories)
    assert block["steps"] == [
        {"id": "s1", "title": "故事核", "intro": "这本书讲什么", "done": True},  # 总纲有内容
        {"id": "s2", "title": "角色", "intro": "主角和对手是谁", "done": True},  # 记过聊完
    ]
    ids = {d["name"]: d["id"] for d in docs.list_docs(tmp_path, nid, svc.categories)}
    assert block["docs"] == [
        {
            "id": ids["总纲"],
            "kind": "doc",
            "name": "总纲",
            "category": "故事基础",
            "has_content": True,
            "summary": "有内容的设定正文",
        },
        {
            "id": ids["主角卡"],
            "kind": "doc",
            "name": "主角卡",
            "category": "故事基础",
            "has_content": False,
            "summary": "",
        },
    ]


def test_world_block_summary_is_the_first_sentence_of_the_first_body_line(tmp_path):
    svc, nid = book(tmp_path)
    ref = doc_ref(svc, nid)
    summary = lambda: overview.world_block(tmp_path, nid, STEPS, svc.categories)["docs"][0]["summary"]  # noqa: E731
    changes.apply_write(tmp_path, nid, ref, "# 总纲\n\n题材：西幻。吐槽喜剧！\n第二行", "user", svc.categories)
    assert summary() == "题材：西幻。"
    changes.apply_write(tmp_path, nid, ref, "没有句号的一行\n第二行。", "user", svc.categories)
    assert summary() == "没有句号的一行"


def test_first_sentence_strips_markdown_and_skips_placeholders_and_headings():
    first = first_sentence
    assert first("- **题材**：西幻冒险。后面") == "题材：西幻冒险。"
    assert first("# 总纲\n- **书名**：（待定）\n- **主线**：少年寻找失落的王冠。") == "主线：少年寻找失落的王冠。"
    assert first("## 标题\n[世界地图](http://x.io/a)，大陆分五块") == "世界地图，大陆分五块"
    assert first("- **书名**：（待定）\n暂无\n短") == ""
    assert first("句" * 70) == "句" * 60 + "…"


def test_world_block_empty_only_for_a_book_with_no_settings_and_no_finished_step(tmp_path):
    svc, nid = book(tmp_path)
    world = lambda: overview.world_block(tmp_path, nid, STEPS, svc.categories)["empty"]  # noqa: E731
    assert world() is True
    state.mark_world_done(tmp_path, nid, "s1")
    assert world() is False  # 做完过一站就不是全新的书

    svc2, nid2 = book(tmp_path)
    changes.apply_write(tmp_path, nid2, doc_ref(svc2, nid2), "有内容", "user", svc2.categories)
    assert overview.world_block(tmp_path, nid2, STEPS, svc2.categories)["empty"] is False  # 有设定

    svc3, nid3 = book(tmp_path)
    faction = docs.create_faction(tmp_path, nid3, "一方", svc3.categories)
    docs.add_person(tmp_path, nid3, faction["id"], {"name": "某人", "tags": [], "body": "一个人"})
    assert overview.world_block(tmp_path, nid3, STEPS, svc3.categories)["empty"] is False  # 有人物


def test_shelf_item_progress_counts_only_known_steps(tmp_path):
    svc, nid = book(tmp_path)
    state.mark_world_done(tmp_path, nid, "s1")
    state.mark_world_done(tmp_path, nid, "old-step")  # 指导文件里已经没有的站不算
    cid = card(tmp_path, nid)
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    shelf.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry, STEPS, svc.categories)
    assert {k: item[k] for k in entry} == entry
    assert item["progress"] == {"world_done": 1, "world_total": 2, "volumes": 1, "cards": 1, "chapters": 1}


def test_shelf_and_world_block_count_hand_written_settings_as_done(tmp_path):
    svc, nid = book(tmp_path)
    entry = novels.list_all(tmp_path)[0]
    assert overview.shelf_item(tmp_path, entry, STEPS, svc.categories)["progress"]["world_done"] == 0
    changes.apply_write(tmp_path, nid, doc_ref(svc, nid), "题材：西幻", "user", svc.categories)  # 总纲，没记过聊完
    assert overview.shelf_item(tmp_path, entry, STEPS, svc.categories)["progress"]["world_done"] == 1
    steps = overview.world_block(tmp_path, nid, STEPS, svc.categories)["steps"]
    assert [s["done"] for s in steps] == [True, False]
    assert all(set(s) == {"id", "title", "intro", "done"} for s in steps)  # 接口字段不变，不带 docs


def test_shelf_item_has_chapters_per_volume_in_order_and_last_opened(tmp_path):
    svc, nid = book(tmp_path)
    cid = card(tmp_path, nid, builders.volume(tmp_path, nid))
    chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    chapterstore.add_card_chapter(tmp_path, nid, cid, "二", "正文")
    chapterstore.write_chapter_partial(tmp_path, nid, cid, "三", "半截")  # 半成品不算章
    shelf.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry, STEPS, svc.categories)
    assert item["volume_chapters"] == [2, 0] and item["progress"]["volumes"] == 2
    assert item["last_opened"] is None
    state.mark_opened(tmp_path, nid)
    assert overview.shelf_item(tmp_path, entry, STEPS, svc.categories)["last_opened"] == state.get_last_opened(
        tmp_path, nid
    )


def test_shelf_item_counts_even_when_a_chapter_file_cannot_be_decoded(tmp_path):
    svc, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    chapter_id = chapterstore.add_card_chapter(tmp_path, nid, cid, "一", "正文")["id"]
    path = tmp_path / nid / "chapters" / f"{chapter_id}.md"
    path.write_bytes("坏".encode("gbk"))  # 不是 UTF-8
    entry = novels.list_all(tmp_path)[0]
    progress = overview.shelf_item(tmp_path, entry, STEPS, svc.categories)["progress"]
    assert progress["cards"] == 1 and progress["chapters"] == 1  # 数章不读正文
    assert progress["volumes"] == 0 and progress["world_total"] == 2


def test_overview_collects_everything_and_limits_changes(tmp_path):
    svc, nid = book(tmp_path)
    vol = builders.volume(tmp_path, nid)
    state.append_usage(tmp_path, nid, "卷纲", "m", 4, 6)
    for i in range(overview.RECENT_CHANGES + 3):
        changes.apply_write(tmp_path, nid, doc_ref(svc, nid), f"第{i}版", "ai", svc.categories)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date.today())
    assert out["title"] == "书" and out["created_at"] == novels.get_meta(tmp_path, nid)["created_at"]
    assert out["next"]["primary"]["action"] == "goto"
    assert out["world"]["steps"][0] == {"id": "s1", "title": "故事核", "intro": "这本书讲什么", "done": True}
    assert out["volumes"][0]["id"] == vol
    assert len(out["changes"]) == overview.RECENT_CHANGES and out["changes"][0]["who"] == "ai"
    assert out["usage"] == {"today": 10, "total": 10, "by_block": {"卷纲": 10}}


def test_overview_usage_today_uses_the_given_date(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 1, 1)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date(2000, 1, 1))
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


def test_world_block_opening_question_is_the_first_fixed_question_of_the_first_undone_step(tmp_path):
    svc, nid = book(tmp_path)
    steps = [
        {**STEPS[0], "questions": [{"question": "故事讲什么？"}, {"question": "第二问"}]},
        {**STEPS[1], "questions": [{"question": "主角是谁？"}]},
    ]
    block = overview.world_block(tmp_path, nid, steps, svc.categories)
    assert block["opening_question"] == {
        "step_id": "s1",
        "title": "故事核",
        "index": 0,
        "total": 2,
        "question": "故事讲什么？",
    }
    state.mark_world_done(tmp_path, nid, "s1")
    assert overview.world_block(tmp_path, nid, steps, svc.categories)["opening_question"]["question"] == "主角是谁？"
    running = {
        "pending": True,
        "task": "s2",
        "title": "角色",
        "index": 0,
        "tasks": [{}],
        "kind": "question",
        "question": "主角是谁？",
        "skipped": [],
        "asked": 1,
        "followups": 0,
    }
    assert overview.world_block(tmp_path, nid, steps, svc.categories, running)["opening_question"] is None
    state.mark_world_done(tmp_path, nid, "s2")
    assert overview.world_block(tmp_path, nid, steps, svc.categories)["opening_question"] is None


def test_world_block_opening_question_index_counts_within_the_flow_queue(tmp_path):
    svc, nid = book(tmp_path)
    steps = [
        {"id": f"s{i}", "title": f"站{i}", "intro": "", "docs": [], "questions": [{"question": f"问{i}"}]}
        for i in range(5)
    ]
    state.mark_world_done(tmp_path, nid, "s0")
    state.mark_world_done(tmp_path, nid, "s1")
    asked = overview.world_block(tmp_path, nid, steps, svc.categories)["opening_question"]
    assert (asked["step_id"], asked["index"], asked["total"]) == ("s2", 0, 3)  # 不是 2 和 5
