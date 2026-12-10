"""storage/seeds.py：伏笔的增删改查、伏笔视图、没收清单、规划落库与重新规划、拒绝还原、章被删。"""

import pytest
from conftest import fake_id
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, db, ids, lines, novels, plan, proposals, seeds
from novel_platform.storage.models import Chapter, Seed

CARD = fake_id("seedcard")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def card(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, CARD, "", "# 卡\n正文", volume=vol)
    return CARD


def _plan(*specs):
    """每章一项伏笔规格（None 是没有）；规划落笔的最小输入。"""
    return {"endpoint": "终点", "chapters": [{"task": f"任务{n}", "seeds": spec} for n, spec in enumerate(specs, 1)]}


def _chapters(tmp_path, nid, vol):
    return [c["id"] for c in plan.read_card_chapters(tmp_path, nid, CARD, statuses=plan.CHAPTER_STATUSES, volume=vol)]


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
    assert len(made["what"]) == plan.TEXT_MAX and made["what"].endswith("…")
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


def test_seeds_of_card_chapters_gives_the_same_as_asking_chapter_by_chapter(tmp_path, nid, vol, card):
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(None, None), volume=vol)
    ch1, ch2 = _chapters(tmp_path, nid, vol)
    seeds.add_seed(tmp_path, nid, "甲", chapter_id=ch1, close_chapter_id=ch2)
    got = seeds.seeds_of_card_chapters(tmp_path, nid, [ch1, ch2])
    assert got == {ch1: _seeds_of(tmp_path, nid, ch1), ch2: _seeds_of(tmp_path, nid, ch2)}
    assert [x["what"] for x in got[ch1]["plant"]] == ["甲"] and [x["what"] for x in got[ch2]["close"]] == ["甲"]


def test_seed_view_lists_seed_rows_with_status_place_and_filters(tmp_path, nid, vol, card):
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(None, None), volume=vol)
    ch1, ch2 = _chapters(tmp_path, nid, vol)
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
    assert len(seeds.list_seeds(tmp_path, nid, volume=1)) == 2
    assert seeds.list_seeds(tmp_path, nid, volume=2) == []
    lines.add_record(tmp_path, nid, plain["id"], "收", closes_seed_id=backed_seed["id"])
    assert [x["what"] for x in seeds.list_seeds(tmp_path, nid, status="closed")] == ["有 seeds 行的伏笔"]


# ---- 规划落库 ----


def test_replace_plan_creates_planned_seeds_and_close_links(tmp_path, nid, vol, card):
    old = seeds.add_seed(tmp_path, nid, "旧伏笔")
    _mark_planted(tmp_path, nid, old["id"])
    spec_1 = {"plant": [{"what": "红布", "plan_close": "第四章", "line_id": None}], "close": [{"seed_id": old["id"]}]}
    spec_3 = {"plant": [], "close": [{"plant": [1, 1]}]}  # 收同一次规划里更早一章埋的
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(spec_1, None, spec_3), volume=vol)
    ch1, _, ch3 = _chapters(tmp_path, nid, vol)
    plant = _seeds_of(tmp_path, nid, ch1)
    assert [(x["what"], x["plan_close"], x["status"]) for x in plant["plant"]] == [("红布", "第四章", "planned")]
    assert [x["what"] for x in plant["close"]] == ["旧伏笔"]
    assert [x["what"] for x in _seeds_of(tmp_path, nid, ch3)["close"]] == ["红布"]


@pytest.mark.parametrize(
    "spec, message",
    [
        ({"close": [{"seed_id": "WAITING"}]}, "还没埋下"),
        ({"close": [{"plant": [2, 1]}]}, "更早的章"),  # 收自己这一章或之后章埋的
        ({"close": [{"plant": [1, 5]}]}, "更早的章"),
        ({"close": [{"seed_id": fake_id("nope")}]}, "找不到"),
    ],
)
def test_plan_seed_closes_are_checked(tmp_path, nid, vol, card, spec, message):
    waiting = seeds.add_seed(tmp_path, nid, "还没埋")
    if spec["close"][0].get("seed_id") == "WAITING":
        spec = {"close": [{"seed_id": waiting["id"]}]}
    first = {"plant": [{"what": "红布", "plan_close": "", "line_id": None}]}
    with pytest.raises(InvalidInput if "找不到" not in message else NotFound, match=message):
        cardplan.replace_plan(tmp_path, nid, CARD, _plan(first, spec), volume=vol)
    assert _chapters(tmp_path, nid, vol) == []  # 整体回滚，什么都没落


def test_deleting_a_waiting_chapter_deletes_its_unplanted_seeds(tmp_path, nid, vol, card):
    kept = seeds.add_seed(tmp_path, nid, "旧伏笔")
    _mark_planted(tmp_path, nid, kept["id"])
    spec = {"plant": [{"what": "红布", "plan_close": "", "line_id": None}], "close": [{"seed_id": kept["id"]}]}
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(spec, None), volume=vol)
    first, second = _chapters(tmp_path, nid, vol)
    planted_here = seeds.add_seed(tmp_path, nid, "已经埋下的", chapter_id=first)
    _mark_planted(tmp_path, nid, planted_here["id"])
    plan.delete_chapter(tmp_path, nid, vol, CARD, first)
    got = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    assert "红布" not in got  # 计划埋的跟着章一起删
    assert got["已经埋下的"]["chapter_id"] is None  # 已埋的留着，只是没有章了
    assert got["旧伏笔"]["close_chapter_id"] is None  # 计划在这一章收的，改成没定
    assert plan.read_card_chapters(tmp_path, nid, CARD, statuses=plan.CHAPTER_STATUSES, volume=vol)[0]["id"] == second


def test_deleting_a_card_deletes_the_unplanted_seeds_of_its_chapters(tmp_path, nid, vol, card):
    spec = {"plant": [{"what": "红布", "plan_close": "", "line_id": None}]}
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(spec, None), volume=vol)
    plan.delete_card(tmp_path, nid, CARD, volume=vol)
    assert seeds.list_seeds(tmp_path, nid) == []


def test_replan_keeps_planted_seeds_and_kept_chapters_seeds(tmp_path, nid, vol, card):
    spec_1 = {"plant": [{"what": "第一章的", "plan_close": "", "line_id": None}]}
    spec_2 = {"plant": [{"what": "第二章的", "plan_close": "", "line_id": None}]}
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(spec_1, spec_2), volume=vol)
    first, second = _chapters(tmp_path, nid, vol)
    planted = seeds.add_seed(tmp_path, nid, "已经埋下的", chapter_id=second)
    _mark_planted(tmp_path, nid, planted["id"])
    new_spec = {"plant": [{"what": "新规划的", "plan_close": "", "line_id": None}]}
    chapters = [{"reuse": 1}, {"task": "换掉第二章", "seeds": new_spec}]
    cardplan.replace_plan(
        tmp_path,
        nid,
        CARD,
        {"endpoint": "终点", "chapters": chapters},
        volume=vol,
        expected_chapters={1: first, 2: second},
    )
    got = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    assert set(got) == {"第一章的", "已经埋下的", "新规划的"}  # 被换掉的第二章名下计划中的没了
    assert got["第一章的"]["chapter_id"] == first  # 沿用的章，伏笔原样
    assert got["已经埋下的"]["chapter_id"] is None
    assert got["新规划的"]["status"] == "planned"


def test_rejecting_a_replan_restores_unplanted_seeds(tmp_path, nid, vol, card):
    old = seeds.add_seed(tmp_path, nid, "更早的伏笔")
    _mark_planted(tmp_path, nid, old["id"])
    spec_1 = {"plant": [{"what": "第一章的", "plan_close": "第四章", "line_id": None}]}
    spec_2 = {"plant": [], "close": [{"seed_id": old["id"]}]}
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(spec_1, spec_2), volume=vol)
    plan.accept_card(tmp_path, nid, CARD, volume=vol)  # 认可之后再规划，才会存快照、等作者采纳或拒绝
    before = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    new_spec = {"plant": [{"what": "新规划的", "plan_close": "", "line_id": None}]}
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(new_spec, None, None), volume=vol)  # 重新规划，pending 变 replan
    now = {x["what"] for x in seeds.list_seeds(tmp_path, nid)}
    assert now == {"更早的伏笔", "新规划的"}
    cardplan.reject_card(tmp_path, nid, CARD, volume=vol)
    after = {x["what"]: x for x in seeds.list_seeds(tmp_path, nid)}
    assert set(after) == {"更早的伏笔", "第一章的"}  # 现在这份规划的伏笔没了，规划前的回来
    assert after["第一章的"]["id"] == before["第一章的"]["id"]  # 原 id
    assert after["第一章的"]["plan_close"] == "第四章"
    first, second = _chapters(tmp_path, nid, vol)
    assert after["第一章的"]["chapter_id"] == first
    assert after["更早的伏笔"]["close_chapter_id"] == second  # 被换掉的章置空过，还原后接回去


# ---- 改一章的伏笔计划 ----


def test_update_chapter_plan_replaces_planned_seeds_and_closes_in_one_transaction(tmp_path, nid, vol, card):
    cardplan.replace_plan(tmp_path, nid, CARD, _plan(None, None), volume=vol)
    first, second = _chapters(tmp_path, nid, vol)
    old = seeds.add_seed(tmp_path, nid, "旧伏笔")
    _mark_planted(tmp_path, nid, old["id"])
    seeds.update_chapter_plan(
        tmp_path,
        nid,
        CARD,
        first,
        {"task": "新任务", "plant": [{"what": "红布", "plan_close": "后面"}], "close": [{"seed_id": old["id"]}]},
        volume=vol,
    )
    got = _seeds_of(tmp_path, nid, first)
    assert [x["what"] for x in got["plant"]] == ["红布"] and [x["what"] for x in got["close"]] == ["旧伏笔"]
    red = got["plant"][0]["id"]
    seeds.update_chapter_plan(
        tmp_path,
        nid,
        CARD,
        first,
        {"plant": [{"id": red, "what": "红布改"}, {"what": "另一笔"}], "close": []},
        volume=vol,
    )
    got = _seeds_of(tmp_path, nid, first)
    assert sorted(x["what"] for x in got["plant"]) == ["另一笔", "红布改"] and got["close"] == []
    with pytest.raises(InvalidInput):  # 整体失败：章字段也不改
        seeds.update_chapter_plan(tmp_path, nid, CARD, first, {"task": "不该落下", "plant": [{"what": ""}]}, volume=vol)
    assert (
        plan.read_card_chapters(tmp_path, nid, CARD, statuses=plan.CHAPTER_STATUSES, volume=vol)[0]["task"] == "新任务"
    )
    with pytest.raises(InvalidInput, match="只能改这一章"):
        seeds.update_chapter_plan(tmp_path, nid, CARD, second, {"plant": [{"id": red, "what": "x"}]}, volume=vol)
    waiting = seeds.add_seed(tmp_path, nid, "还没埋")
    with pytest.raises(InvalidInput, match="还没埋下"):
        seeds.update_chapter_plan(tmp_path, nid, CARD, second, {"close": [{"seed_id": waiting["id"]}]}, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Chapter, second).status = plan.DONE
    with pytest.raises(InvalidInput, match="写完"):
        seeds.update_chapter_plan(tmp_path, nid, CARD, second, {"plant": []}, volume=vol)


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
