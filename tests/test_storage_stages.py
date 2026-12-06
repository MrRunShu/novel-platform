"""storage/stages.py：线库的阶段表——前面的卷合成一列、当前卷每 5 张卡一段、不含参照线和待确认记录。"""

import pytest
from conftest import fake_id

from novel_platform.storage import lines, novels, plan, stages
from novel_platform.storage import db as storage_db
from novel_platform.storage.models import Chapter


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


def _cards(tmp_path, nid, volume, count, prefix):
    """volume 里加 count 张卡，每张一个待写章；返回 [(卡 id, 章 id)]。"""
    out = []
    for n in range(1, count + 1):
        card = fake_id(f"{prefix}{n}")
        plan.add_card(tmp_path, nid, card, "", f"# {prefix}{n}\n正文", volume=volume)
        out.append((card, plan.add_planned_chapter(tmp_path, nid, card, volume=volume)["id"]))
    return out


def _finish(tmp_path, nid, chapter_ids):
    with storage_db.session(tmp_path, nid) as s:
        for chapter_id in chapter_ids:
            s.get(Chapter, chapter_id).status = plan.DONE


@pytest.fixture
def book(tmp_path, nid):
    """第 1 卷 2 张卡（已写完）、第 2 卷 7 张卡（有待写章，是当前卷）。"""
    first = plan.first_volume(tmp_path, nid)
    second = plan.create_volume(tmp_path, nid)
    old = _cards(tmp_path, nid, first, 2, "a")
    now = _cards(tmp_path, nid, second, 7, "b")
    _finish(tmp_path, nid, [c for _, c in old])
    return {"old": old, "now": now}


def test_earlier_volumes_become_one_column_and_the_current_volume_splits_every_five_cards(tmp_path, nid, book):
    table = stages.stage_table(tmp_path, nid)
    kinds = [(c["kind"], c["label"]) for c in table["columns"]]
    assert kinds == [("earlier", "前面的卷"), ("stage", "第 2 卷 · 第 1–5 张卡"), ("stage", "第 2 卷 · 第 6–7 张卡")]
    earlier = table["columns"][0]
    assert [c["label"] for c in earlier["children"]] == ["第 1 卷"]  # 点开按卷展开
    assert earlier["card_ids"] == [c for c, _ in book["old"]]
    assert [len(c["card_ids"]) for c in table["columns"][1:]] == [5, 2]
    assert table["rows"] == []


def test_cells_hold_the_records_of_each_stage_and_leave_the_rest_empty(tmp_path, nid, book):
    line = lines.create_line(tmp_path, nid, "线甲", "作用")
    lines.add_record(tmp_path, nid, line["id"], "伏笔", "第一卷的事", chapter_id=book["old"][0][1])
    lines.add_record(tmp_path, nid, line["id"], "进展", "字" * 40, chapter_id=book["now"][5][1])
    lines.add_record(tmp_path, nid, line["id"], "进展", "待确认", chapter_id=book["now"][0][1], state=lines.PENDING)
    row = stages.stage_table(tmp_path, nid)["rows"][0]
    assert [len(cell) for cell in row["cells"]] == [1, 0, 1]  # 待确认的不进格
    assert row["cells"][2][0]["text"] == "字" * 34 + "…"  # 超过 34 字截断
    assert [len(cell) for cell in row["child_cells"]] == [1]
    assert (row["name"], row["open"]) == ("线甲", True)


def test_reference_lines_and_pending_lines_are_not_in_the_table(tmp_path, nid, book):
    plain = lines.create_line(tmp_path, nid, "普通", "作用")
    lines.create_line(tmp_path, nid, "参照", "作用", is_reference=True)
    lines.create_line(tmp_path, nid, "候选", "作用", state=lines.PENDING)
    assert [r["line_id"] for r in stages.stage_table(tmp_path, nid)["rows"]] == [plain["id"]]


def test_clash_and_merge_show_up_in_the_cell_with_the_other_line(tmp_path, nid, book):
    a, b = lines.create_line(tmp_path, nid, "甲", ""), lines.create_line(tmp_path, nid, "乙", "")
    rec = lines.add_record(tmp_path, nid, a["id"], "进展", "撞上了", chapter_id=book["now"][0][1])
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"], "进展"), (b["id"], "进展", "clash")])
    rows = {r["name"]: r for r in stages.stage_table(tmp_path, nid)["rows"]}
    assert rows["甲"]["cells"][1][0]["related"] == [
        {"line_id": b["id"], "line_name": "乙", "relation": "clash", "direction": "out"}
    ]
    assert rows["乙"]["cells"][1][0]["related"][0]["direction"] == "in"


def test_the_current_volume_is_the_last_one_with_unwritten_chapters_else_the_last_volume(tmp_path, nid, book):
    _finish(tmp_path, nid, [c for _, c in book["now"]])  # 全写完：取最后一卷
    table = stages.stage_table(tmp_path, nid)
    assert [c["kind"] for c in table["columns"]] == ["earlier", "stage", "stage"]


def test_a_book_without_volumes_has_an_empty_table(tmp_path):
    assert stages.stage_table(tmp_path, novels.create(tmp_path, "空书")) == {"columns": [], "rows": []}
