"""overview.py：书架和总览的聚合函数，直接对 storage 数据算，不经过 HTTP。"""

from datetime import date

from conftest import make_service

from novel_platform import overview
from novel_platform.storage import changes, novels, plan, state

STEPS = [{"id": "s1", "title": "故事核"}, {"id": "s2", "title": "角色"}]


def book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    return svc, svc.create_novel("书")


def card(tmp_path, nid, volume="01", body="# 卡\n正文"):
    cid = plan.new_card_id(tmp_path, nid, volume=volume)
    plan.add_card(tmp_path, nid, cid, "开头", body, volume=volume)
    return cid


def test_chapter_counts_split_finished_and_partial(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    assert overview.chapter_counts(tmp_path, nid, "01", cid) == (0, 0)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    assert overview.chapter_counts(tmp_path, nid, "01", cid) == (1, 1)


def test_card_item_has_new_compares_finished_chapters_with_seen(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    item = overview.card_item(tmp_path, nid, "01", plan.read_card(tmp_path, nid, cid))
    assert (item["chapters"], item["partial_chapters"], item["has_new"]) == (1, 1, True)
    assert item["id"] == cid and item["source"] == "self"  # 卡本身的字段都在
    state.set_seen(tmp_path, nid, "01", cid, 1)
    assert overview.card_item(tmp_path, nid, "01", plan.read_card(tmp_path, nid, cid))["has_new"] is False


def test_card_items_follow_card_order_and_volume(tmp_path):
    _, nid = book(tmp_path)
    plan.create_volume(tmp_path, nid)
    a = card(tmp_path, nid)
    card(tmp_path, nid, volume="02")
    assert [c["id"] for c in overview.card_items(tmp_path, nid, "01")] == [a]
    assert len(overview.card_items(tmp_path, nid, "02")) == 1
    assert overview.card_items(tmp_path, nid, "01")[0]["has_new"] is False


def test_volume_list_counts_cards_finished_chapters_and_outline(tmp_path):
    _, nid = book(tmp_path)
    plan.create_volume(tmp_path, nid)
    plan.set_volume_name(tmp_path, nid, "风起", volume="02")
    cid = card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截")
    plan.write_outline(tmp_path, nid, "# 卷纲\n\n内容", volume="02")
    plan.write_outline(tmp_path, nid, "# 只有标题", volume="01")  # 只有标题行不算有卷纲
    assert overview.volume_list(tmp_path, nid) == [
        {"id": "01", "name": "", "has_outline": False, "cards": 1, "chapters": 1},
        {"id": "02", "name": "风起", "has_outline": True, "cards": 0, "chapters": 0},
    ]


def test_world_block_marks_done_steps_and_doc_content(tmp_path):
    svc, nid = book(tmp_path)
    state.mark_world_done(tmp_path, nid, "s2")
    changes.apply_write(tmp_path, nid, "doc:总纲", "有内容", "user", svc.categories)
    block = overview.world_block(tmp_path, nid, STEPS, svc.categories)
    assert block["steps"] == [
        {"id": "s1", "title": "故事核", "done": False},
        {"id": "s2", "title": "角色", "done": True},
    ]
    assert block["docs"] == [
        {"name": "总纲", "category": "故事基础", "has_content": True},
        {"name": "主角卡", "category": "故事基础", "has_content": False},
    ]


def test_shelf_item_progress_counts_only_known_steps(tmp_path):
    _, nid = book(tmp_path)
    state.mark_world_done(tmp_path, nid, "s1")
    state.mark_world_done(tmp_path, nid, "old-step")  # 指导文件里已经没有的站不算
    cid = card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文")
    plan.create_volume(tmp_path, nid)
    entry = novels.list_all(tmp_path)[0]
    item = overview.shelf_item(tmp_path, entry, STEPS)
    assert {k: item[k] for k in entry} == entry
    assert item["progress"] == {"world_done": 1, "world_total": 2, "volumes": 2, "cards": 1, "chapters": 1}
    assert item["last_position"] is None
    state.set_last_position(tmp_path, nid, "#/n/x", "标签")
    assert overview.shelf_item(tmp_path, entry, STEPS)["last_position"]["label"] == "标签"


def test_shelf_item_keeps_going_when_a_card_cannot_be_read(tmp_path):
    _, nid = book(tmp_path)
    cid = card(tmp_path, nid)
    path = tmp_path / nid / "规划" / "卷01" / "故事卡" / f"{cid}.md"
    path.write_bytes("坏".encode("gbk"))  # 不是 UTF-8
    entry = novels.list_all(tmp_path)[0]
    progress = overview.shelf_item(tmp_path, entry, STEPS)["progress"]
    assert progress["cards"] is None and progress["chapters"] is None
    assert progress["volumes"] == 1 and progress["world_total"] == 2


def test_overview_collects_everything_and_limits_changes(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 4, 6)
    for i in range(overview.RECENT_CHANGES + 3):
        changes.apply_write(tmp_path, nid, "doc:总纲", f"第{i}版", "ai", svc.categories)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date.today())
    assert out["title"] == "书"
    assert out["next"]["primary"]["action"] == "goto"
    assert out["world"]["steps"][0] == {"id": "s1", "title": "故事核", "done": False}
    assert out["volumes"][0]["id"] == "01"
    assert len(out["changes"]) == overview.RECENT_CHANGES and out["changes"][0]["who"] == "ai"
    assert out["usage"] == {"today": 10, "total": 10, "by_block": {"卷纲": 10}}
    assert out["last_position"] is None


def test_overview_usage_today_uses_the_given_date(tmp_path):
    svc, nid = book(tmp_path)
    state.append_usage(tmp_path, nid, "卷纲", "m", 1, 1)
    out = overview.overview(tmp_path, nid, STEPS, svc.categories, date(2000, 1, 1))
    assert out["usage"]["today"] == 0 and out["usage"]["total"] == 2
