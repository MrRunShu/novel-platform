"""overview.py：书架和总览的聚合函数，直接对 storage 数据算，不经过 HTTP。"""

from datetime import date

from conftest import make_service

from novel_platform import overview
from novel_platform.storage import changes, docs, novels, plan, refs, state

STEPS = [{"id": "s1", "title": "故事核"}, {"id": "s2", "title": "角色"}]


def book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    return svc, svc.create_novel("书")


def doc_ref(svc, nid, name="总纲"):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def card(tmp_path, nid, volume=None, body="# 卡\n正文"):
    volume = volume or plan.first_volume(tmp_path, nid)
    cid = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, cid, "开头", body, volume=volume)
    return cid


def test_card_item_counts_finished_and_partial_chapters_without_reading_bodies(tmp_path, monkeypatch):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    cid = card(tmp_path, nid)
    stored = plan.read_card(tmp_path, nid, cid, volume=vol)

    def counts():
        item = overview.card_item(tmp_path, nid, vol, stored)
        return item["chapters"], item["partial_chapters"]

    assert counts() == (0, 0)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)

    def no_bodies(*args, **kwargs):
        raise AssertionError("数章不该读正文")

    monkeypatch.setattr(plan, "read_card_chapters", no_bodies)
    monkeypatch.setattr(plan, "_chapter_dict", no_bodies)
    assert counts() == (1, 1)


def test_card_item_has_new_compares_finished_chapters_with_seen(tmp_path):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    cid = card(tmp_path, nid)
    first = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)
    item = overview.card_item(tmp_path, nid, vol, plan.read_card(tmp_path, nid, cid, volume=vol))
    assert (item["chapters"], item["partial_chapters"], item["has_new"]) == (1, 1, True)
    assert item["id"] == cid and item["source"] == "self"  # 卡本身的字段都在
    state.set_seen(tmp_path, nid, cid, [first])
    assert (
        overview.card_item(tmp_path, nid, vol, plan.read_card(tmp_path, nid, cid, volume=vol))["has_new"] is False
    )  # 未写完的不算新章


def test_has_new_means_a_finished_chapter_not_in_the_seen_set(tmp_path):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    cid = card(tmp_path, nid)

    def has_new():
        return overview.card_item(tmp_path, nid, vol, plan.read_card(tmp_path, nid, cid, volume=vol))["has_new"]

    assert has_new() is False  # 没有章
    a = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    b = plan.add_card_chapter(tmp_path, nid, cid, "二", "正文", volume=vol)["id"]
    state.set_seen(tmp_path, nid, cid, [a, b])
    assert has_new() is False
    c = plan.add_card_chapter(tmp_path, nid, cid, "三", "正文", volume=vol)["id"]
    assert has_new() is True  # 多了一章
    plan.delete_chapter(tmp_path, nid, vol, cid, a)  # 删掉看过的章：看过的集合里有多余的 id 也无妨
    assert has_new() is True
    state.set_seen(tmp_path, nid, cid, [a, b, c])
    assert has_new() is False
    plan.delete_chapter(tmp_path, nid, vol, cid, c)
    assert has_new() is False


def test_card_items_follow_card_order_and_volume(tmp_path):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    vol2 = plan.create_volume(tmp_path, nid)
    a = card(tmp_path, nid)
    card(tmp_path, nid, volume=vol2)
    assert [c["id"] for c in overview.card_items(tmp_path, nid, vol)] == [a]
    assert len(overview.card_items(tmp_path, nid, vol2)) == 1
    assert overview.card_items(tmp_path, nid, vol)[0]["has_new"] is False


def test_volume_list_counts_cards_finished_chapters_and_outline(tmp_path):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    vol2 = plan.create_volume(tmp_path, nid)
    plan.set_volume_name(tmp_path, nid, "风起", volume=vol2)
    cid = card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)
    plan.write_outline(tmp_path, nid, "# 卷纲\n\n内容", volume=vol2)
    plan.write_outline(tmp_path, nid, "# 只有标题", volume=vol)  # 只有标题行不算有卷纲
    assert overview.volume_list(tmp_path, nid) == [
        {"id": vol, "name": "", "position": 1, "has_outline": False, "cards": 1, "chapters": 1},
        {"id": vol2, "name": "风起", "position": 2, "has_outline": True, "cards": 0, "chapters": 0},
    ]


def test_world_block_marks_done_steps_and_doc_content(tmp_path):
    svc, nid = book(tmp_path)
    state.mark_world_done(tmp_path, nid, "s2")
    changes.apply_write(tmp_path, nid, doc_ref(svc, nid), "有内容", "user", svc.categories)
    block = overview.world_block(tmp_path, nid, STEPS, svc.categories)
    assert block["steps"] == [
        {"id": "s1", "title": "故事核", "done": False},
        {"id": "s2", "title": "角色", "done": True},
    ]
    ids = {d["name"]: d["id"] for d in docs.list_docs(tmp_path, nid, svc.categories)}
    assert block["docs"] == [
        {"id": ids["总纲"], "kind": "doc", "name": "总纲", "category": "故事基础", "has_content": True},
        {"id": ids["主角卡"], "kind": "doc", "name": "主角卡", "category": "故事基础", "has_content": False},
    ]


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
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    state.mark_world_done(tmp_path, nid, "s1")
    state.mark_world_done(tmp_path, nid, "old-step")  # 指导文件里已经没有的站不算
    cid = card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)
    plan.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry, STEPS)
    assert {k: item[k] for k in entry} == entry
    assert item["progress"] == {"world_done": 1, "world_total": 2, "volumes": 2, "cards": 1, "chapters": 1}
    assert item["last_position"] is None
    state.set_last_position(tmp_path, nid, "#/n/x", "标签")
    assert overview.shelf_item(tmp_path, entry, STEPS)["last_position"]["label"] == "标签"


def test_shelf_item_counts_even_when_a_chapter_file_cannot_be_decoded(tmp_path):
    _, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    cid = card(tmp_path, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)["id"]
    path = tmp_path / nid / "chapters" / f"{chapter_id}.md"
    path.write_bytes("坏".encode("gbk"))  # 不是 UTF-8
    entry = novels.list_all(tmp_path)[0]
    progress = overview.shelf_item(tmp_path, entry, STEPS)["progress"]
    assert progress["cards"] == 1 and progress["chapters"] == 1  # 数章不读正文
    assert progress["volumes"] == 1 and progress["world_total"] == 2


def test_overview_collects_everything_and_limits_changes(tmp_path):
    svc, nid = book(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    state.append_usage(tmp_path, nid, "卷纲", "m", 4, 6)
    for i in range(overview.RECENT_CHANGES + 3):
        changes.apply_write(tmp_path, nid, doc_ref(svc, nid), f"第{i}版", "ai", svc.categories)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date.today())
    assert out["title"] == "书"
    assert out["next"]["primary"]["action"] == "goto"
    assert out["world"]["steps"][0] == {"id": "s1", "title": "故事核", "done": False}
    assert out["volumes"][0]["id"] == vol
    assert len(out["changes"]) == overview.RECENT_CHANGES and out["changes"][0]["who"] == "ai"
    assert out["usage"] == {"today": 10, "total": 10, "by_block": {"卷纲": 10}}
    assert out["last_position"] is None


def test_overview_usage_today_uses_the_given_date(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 1, 1)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date(2000, 1, 1))
    assert out["usage"]["today"] == 0 and out["usage"]["total"] == 2
