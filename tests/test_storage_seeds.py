"""storage/seeds.py：伏笔的增删改查、伏笔视图、没收清单、章被删。"""

import builders
import pytest
from conftest import fake_id

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    chapterstore,
    checks,
    db,
    ids,
    lines,
    novels,
    proposals,
    seeds,
    shelf,
)
from novel_platform.storage.models import Seed

CARD = fake_id("seedcard")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    return novel_id


@pytest.fixture
def card(tmp_path, nid):
    shelf.add_card(tmp_path, nid, CARD, "# 卡\n正文")
    return CARD


def _two(tmp_path, nid):
    return [builders.planned_chapter(tmp_path, nid, CARD) for _ in range(2)]


def _chapters(tmp_path, nid):
    return [
        c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, CARD, statuses=chapterstore.CHAPTER_STATUSES)
    ]


def _seeds_of(tmp_path, nid, chapter_id):
    return seeds.seeds_of_chapter(tmp_path, nid, chapter_id)


def _mark_planted(tmp_path, nid, seed_id):
    with db.session(tmp_path, nid) as s:
        s.get(Seed, seed_id).planted = True


def _line(tmp_path, nid, name="线甲"):
    return lines.create_line(tmp_path, nid, name, "作用")


# ---- 增删改 ----


def test_a_seed_can_exist_without_a_line_and_be_moved_between_lines(tmp_path, nid):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    seed = seeds.add_seed(tmp_path, nid, "猎枪", plan_close="第三卷")
    assert (seed["line_id"], seed["status"], seed["plan_close"]) == (None, "planned", "第三卷")
    seeds.edit_seed(tmp_path, nid, seed["id"], line_id=a["id"])
    seeds.edit_seed(tmp_path, nid, seed["id"], line_id=b["id"], plan_close="")
    got = seeds.list_seeds(tmp_path, nid)[0]
    assert (got["line_name"], got["plan_close"]) == ("乙", "")
    seeds.edit_seed(tmp_path, nid, seed["id"], line_id=None)  # 改成不挂线
    assert seeds.list_seeds(tmp_path, nid)[0]["line_id"] is None
    seeds.delete_seed(tmp_path, nid, seed["id"])
    assert seeds.list_seeds(tmp_path, nid) == []


def test_seed_fields_are_checked_at_the_door(tmp_path, nid):
    with pytest.raises(InvalidInput, match="不能为空"):
        seeds.add_seed(tmp_path, nid, "  ")
    with pytest.raises(InvalidInput, match="500"):
        seeds.add_seed(tmp_path, nid, "字" * 501)
    with pytest.raises(NotFound):
        seeds.add_seed(tmp_path, nid, "猎枪", line_id=fake_id("nope"))
    with pytest.raises(NotFound):
        seeds.add_seed(tmp_path, nid, "猎枪", chapter_id=fake_id("nope"))
    seed = seeds.add_seed(tmp_path, nid, "猎枪")
    with pytest.raises(InvalidInput, match="没有这些字段"):
        seeds.edit_seed(tmp_path, nid, seed["id"], planted=True)
    with pytest.raises(InvalidInput):
        seeds.edit_seed(tmp_path, nid, seed["id"], what="")
    with pytest.raises(NotFound):
        seeds.delete_seed(tmp_path, nid, fake_id("nope"))
    with pytest.raises(InvalidInput):
        seeds.list_seeds(tmp_path, nid, status="没收")


def test_seed_ids_share_the_object_id_space(tmp_path, nid):
    seed = seeds.add_seed(tmp_path, nid, "猎枪")
    with db.session(tmp_path, nid) as s:
        assert not ids.is_free(s, seed["id"])  # 伏笔登记在 ids._MODELS 里，别的对象不会撞它的 id


def test_deleting_a_seed_is_refused_while_a_node_closes_it(tmp_path, nid):
    line = _line(tmp_path, nid)
    seed = seeds.add_seed(tmp_path, nid, "猎枪")
    _mark_planted(tmp_path, nid, seed["id"])
    lines.add_record(tmp_path, nid, line["id"], "开枪", closes_seed_id=seed["id"])
    with pytest.raises(InvalidInput, match="已经有节点收了这笔伏笔"):
        seeds.delete_seed(tmp_path, nid, seed["id"])  # 不然那个节点的"收了哪一笔"会被悄悄清空


def test_deleting_a_line_keeps_its_seeds_without_a_line(tmp_path, nid):
    line = _line(tmp_path, nid)
    seeds.add_seed(tmp_path, nid, "猎枪", line_id=line["id"])
    lines.delete_line(tmp_path, nid, line["id"])
    got = seeds.list_seeds(tmp_path, nid)
    assert [(x["what"], x["line_id"]) for x in got] == [("猎枪", None)]


# ---- 伏笔视图、没收清单 ----


def test_unclosed_seeds_lists_only_planted_seeds_that_are_not_closed(tmp_path, nid):
    line = _line(tmp_path, nid)
    waiting = seeds.add_seed(tmp_path, nid, "还没埋")
    first = seeds.add_seed(tmp_path, nid, "猎枪", line_id=line["id"])
    second = seeds.add_seed(tmp_path, nid, "怀表")
    for seed in (first, second):
        _mark_planted(tmp_path, nid, seed["id"])
    got = seeds.unclosed_seeds(tmp_path, nid)
    assert [(x["code"], x["what"]) for x in got] == [("S1", "猎枪"), ("S2", "怀表")]
    assert waiting["id"] not in [x["id"] for x in got]
    lines.add_record(tmp_path, nid, line["id"], "开枪", closes_seed_id=first["id"])
    assert [(x["code"], x["what"]) for x in seeds.unclosed_seeds(tmp_path, nid)] == [("S1", "怀表")]


def test_a_seed_made_for_a_long_seed_record_cuts_the_text_instead_of_failing(tmp_path, nid):
    line = _line(tmp_path, nid)
    long_text = "很" * 600  # 线上记录原文可以到 2000 字，伏笔的 what 最长 500
    record = lines.add_record(tmp_path, nid, line["id"], long_text)
    made = seeds.add_seed(tmp_path, nid, long_text, line_id=line["id"], record_id=record["id"])
    assert len(made["what"]) == checks.TEXT_MAX and made["what"].endswith("…")
    assert made["status"] == "planted"
    with pytest.raises(InvalidInput):  # 没带 record_id 的手动记，超长仍然报错
        seeds.add_seed(tmp_path, nid, long_text)


def test_unclosed_seeds_leave_out_seeds_on_a_reference_line_like_the_seed_view(tmp_path, nid):
    plain, reference = _line(tmp_path, nid, "普通"), _line(tmp_path, nid, "参照")
    lines.edit_line(tmp_path, nid, reference["id"], is_reference=True)
    for name, line in (("普通线上的", plain), ("参照线上的", reference)):
        _mark_planted(tmp_path, nid, seeds.add_seed(tmp_path, nid, name, line_id=line["id"])["id"])
    assert [x["what"] for x in seeds.unclosed_seeds(tmp_path, nid)] == ["普通线上的"]
    assert [x["what"] for x in seeds.list_seeds(tmp_path, nid)] == ["普通线上的"]


def test_a_record_on_two_lines_is_one_seed_only_through_its_plant(tmp_path, nid):
    first, second = _line(tmp_path, nid, "甲线"), _line(tmp_path, nid, "乙线")
    record = lines.add_record(tmp_path, nid, first["id"], "一把钥匙")
    lines.set_entries(tmp_path, nid, record["id"], [(first["id"],), (second["id"],)])
    assert seeds.list_seeds(tmp_path, nid) == []  # 记录本身不是伏笔
    lines.set_marks(tmp_path, nid, record["id"], first["id"], plants=[{"what": "钥匙"}], closes=None)
    got = seeds.list_seeds(tmp_path, nid)
    assert [(x["what"], x["line_name"], x["record_id"]) for x in got] == [("钥匙", "甲线", record["id"])]


def test_seeds_of_card_chapters_gives_the_same_as_asking_chapter_by_chapter(tmp_path, nid, card):
    _two(tmp_path, nid)
    ch1, ch2 = _chapters(tmp_path, nid)
    seeds.add_seed(tmp_path, nid, "甲", chapter_id=ch1, close_chapter_id=ch2)
    got = seeds.seeds_of_card_chapters(tmp_path, nid, [ch1, ch2])
    assert got == {ch1: _seeds_of(tmp_path, nid, ch1), ch2: _seeds_of(tmp_path, nid, ch2)}
    assert [x["what"] for x in got[ch1]["plant"]] == ["甲"] and [x["what"] for x in got[ch2]["close"]] == ["甲"]


def test_seed_view_lists_seed_rows_with_status_place_and_filters(tmp_path, nid, card):
    _two(tmp_path, nid)
    ch1, ch2 = _chapters(tmp_path, nid)
    plain, reference = _line(tmp_path, nid, "普通"), _line(tmp_path, nid, "参照")
    lines.edit_line(tmp_path, nid, reference["id"], is_reference=True)
    row_only = seeds.add_seed(tmp_path, nid, "计划埋的", line_id=plain["id"], chapter_id=ch1, plan_close="第三卷")
    lines.add_record(tmp_path, nid, plain["id"], "没有 seeds 行的记录", chapter_id=ch2)
    backed = lines.add_record(tmp_path, nid, plain["id"], "有 seeds 行的伏笔", chapter_id=ch2)
    backed_seed = seeds.add_seed(tmp_path, nid, "有 seeds 行的伏笔", line_id=plain["id"], record_id=backed["id"])
    lines.add_record(tmp_path, nid, plain["id"], "待确认的", chapter_id=ch2, state=lines.PENDING)
    lines.add_record(tmp_path, nid, plain["id"], "不是伏笔", chapter_id=ch2)
    lines.add_record(tmp_path, nid, reference["id"], "参照线上的", chapter_id=ch2)
    seeds.add_seed(tmp_path, nid, "挂在参照线上", line_id=reference["id"])

    got = seeds.list_seeds(tmp_path, nid)
    assert [(x["what"], x["status"]) for x in got] == [("计划埋的", "planned"), ("有 seeds 行的伏笔", "planted")]
    assert all("kind" not in x for x in got)  # 伏笔只有 seeds 一处来源：没有 seeds 行的记录不列
    by_what = {x["what"]: x for x in got}
    assert by_what["计划埋的"]["plan_close"] == "第三卷" and by_what["计划埋的"]["chapter_label"].endswith("第 1 章")
    assert by_what["有 seeds 行的伏笔"]["id"] == backed_seed["id"]
    assert [x["what"] for x in seeds.list_seeds(tmp_path, nid, status="planned")] == ["计划埋的"]
    assert len(seeds.list_seeds(tmp_path, nid, status="planted")) == 1
    assert {(x["volume_id"], x["volume_name"]) for x in got} == {(None, "")}  # 卡不属于任何卷
    lines.add_record(tmp_path, nid, plain["id"], "收", closes_seed_id=backed_seed["id"])
    assert [x["what"] for x in seeds.list_seeds(tmp_path, nid, status="closed")] == ["有 seeds 行的伏笔"]


def test_deleting_a_waiting_chapter_deletes_its_unplanted_seeds(tmp_path, nid, card):
    kept = seeds.add_seed(tmp_path, nid, "旧伏笔")
    _mark_planted(tmp_path, nid, kept["id"])
    first, second = _two(tmp_path, nid)
    seeds.add_seed(tmp_path, nid, "红布", chapter_id=first)
    seeds.edit_seed(tmp_path, nid, kept["id"], close_chapter_id=first)
    planted_here = seeds.add_seed(tmp_path, nid, "已经埋下的", chapter_id=first)
    _mark_planted(tmp_path, nid, planted_here["id"])
    chapterstore.delete_chapter(tmp_path, nid, CARD, first)
    got = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    assert "红布" not in got  # 计划埋的跟着章一起删
    assert got["已经埋下的"]["chapter_id"] is None  # 已埋的留着，只是没有章了
    assert got["旧伏笔"]["close_chapter_id"] is None  # 计划在这一章收的，改成没定
    assert (
        chapterstore.read_card_chapters(tmp_path, nid, CARD, statuses=chapterstore.CHAPTER_STATUSES)[0]["id"] == second
    )


def test_deleting_a_card_deletes_the_unplanted_seeds_of_its_chapters(tmp_path, nid, card):
    seeds.add_seed(tmp_path, nid, "红布", chapter_id=_two(tmp_path, nid)[0])
    shelf.delete_card(tmp_path, nid, CARD)
    assert seeds.list_seeds(tmp_path, nid) == []


def test_proposals_drop_for_chapters_ignores_an_empty_list(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        proposals.drop_for_chapters(s, [])


def test_seed_view_lists_only_seed_rows(tmp_path, nid):
    line = _line(tmp_path, nid)
    record = lines.add_record(tmp_path, nid, line["id"], "抽屉上了锁")
    seeds.add_seed(tmp_path, nid, "名册", record_id=record["id"], line_id=line["id"])
    [only] = seeds.list_seeds(tmp_path, nid)
    assert (only["what"], only["status"]) == ("名册", "planted") and "kind" not in only
    [unclosed] = seeds.unclosed_seeds(tmp_path, nid)
    assert (unclosed["code"], unclosed["what"]) == ("S1", "名册")  # 两处口径一致
    [rec] = lines.read_line(tmp_path, nid, line["id"])["records"]
    assert rec["plants"] == [{"id": only["id"], "what": "名册"}]
