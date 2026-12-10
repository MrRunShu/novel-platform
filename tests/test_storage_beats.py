"""storage/beats.py：节拍的增删改、顺序、校验、合成建议卡（相邻、未合成、已确认）、卡写完现算、拒绝的卡释放节拍、级联和置空、聊天里一次改一批（edit_volume）和撤销。"""

import json

import pytest
from conftest import fake_id
from sqlalchemy import delete, select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import beats, cardplan, db, ids, lines, novels, plan, seeds
from novel_platform.storage.models import Beat, Card, Chapter, Seed, Volume


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


def _add(tmp_path, nid, vol, goal, **fields):
    return beats.add_beat(tmp_path, nid, vol, {"goal": goal, **fields})


def _five(tmp_path, nid, vol):
    return [_add(tmp_path, nid, vol, f"目标{n}")["id"] for n in range(1, 6)]


def _goals(tmp_path, nid, vol):
    return [b["goal"] for b in beats.list_beats(tmp_path, nid, vol)]


def _planted_seed(tmp_path, nid, what="猎枪"):
    seed = seeds.add_seed(tmp_path, nid, what)
    with db.session(tmp_path, nid) as s:
        s.get(Seed, seed["id"]).planted = True
    return seed


# ---- 增删改、顺序 ----


def test_add_edit_and_delete_keep_positions_continuous(tmp_path, nid, vol):
    first, second, third = (_add(tmp_path, nid, vol, g) for g in ("甲", "乙", "丙"))
    assert [b["position"] for b in (first, second, third)] == [1, 2, 3]
    assert (first["state"], first["card"], first["line"], first["close_seed"], first["node"]) == (
        "",
        None,
        None,
        None,
        "plan",
    )
    beats.edit_beat(tmp_path, nid, second["id"], {"goal": "乙改", "who": "罗兰"})
    beats.delete_beat(tmp_path, nid, first["id"])
    got = beats.list_beats(tmp_path, nid, vol)
    assert [(b["position"], b["goal"], b["who"]) for b in got] == [(1, "乙改", "罗兰"), (2, "丙", "")]


def test_unknown_or_missing_beats_are_refused(tmp_path, nid, vol):
    with pytest.raises(NotFound):
        beats.edit_beat(tmp_path, nid, fake_id("nope"), {"goal": "x"})
    with pytest.raises(InvalidInput):
        beats.delete_beat(tmp_path, nid, "../x")
    with pytest.raises(NotFound):
        beats.list_beats(tmp_path, nid, fake_id("novol"))
    with pytest.raises(InvalidInput, match="没有这些字段"):
        _add(tmp_path, nid, vol, "x", mood="哀")


def test_move_beat_swaps_with_the_neighbour_and_stops_at_the_edges(tmp_path, nid, vol):
    a, b, c = (_add(tmp_path, nid, vol, g)["id"] for g in "甲乙丙")
    beats.move_beat(tmp_path, nid, c, -1)
    assert _goals(tmp_path, nid, vol) == ["甲", "丙", "乙"]
    beats.move_beat(tmp_path, nid, a, -1)  # 已经在最上面：不动、不报错
    beats.move_beat(tmp_path, nid, b, 1)
    assert _goals(tmp_path, nid, vol) == ["甲", "丙", "乙"]
    with pytest.raises(InvalidInput):
        beats.move_beat(tmp_path, nid, a, 2)


def test_move_beat_only_moves_inside_its_group(tmp_path, nid, vol):
    one, two, three, four, _ = _five(tmp_path, nid, vol)
    beats.compose_card(tmp_path, nid, vol, [one, two])
    beats.move_beat(tmp_path, nid, two, 1)  # 同一张卡里它已经在最后：不会跳到没有卡的节拍那一组
    beats.move_beat(tmp_path, nid, three, -1)  # 没有卡的第一个：不会跳进卡里
    assert _goals(tmp_path, nid, vol) == ["目标1", "目标2", "目标3", "目标4", "目标5"]
    beats.move_beat(tmp_path, nid, four, -1)
    assert _goals(tmp_path, nid, vol) == ["目标1", "目标2", "目标4", "目标3", "目标5"]


# ---- 校验 ----


def test_a_beat_has_no_kind_and_a_line_needs_nothing_else(tmp_path, nid, vol):
    main = lines.create_line(tmp_path, nid, "盗笔记", "作用")
    made = beats.add_beat(tmp_path, nid, vol, {"goal": "进城", "line_id": main["id"]})
    got = beats.list_beats(tmp_path, nid, vol)[0]
    assert "kind" not in made and "kind" not in got
    assert got["line"] == {"id": main["id"], "name": "盗笔记", "serial": main["serial"]}
    with pytest.raises(InvalidInput, match="节拍没有这些字段：kind"):
        beats.add_beat(tmp_path, nid, vol, {"goal": "x", "line_id": main["id"], "kind": "进展"})
    with pytest.raises(NotFound):
        _add(tmp_path, nid, vol, "x", line_id=fake_id("noline"))
    beats.edit_beat(tmp_path, nid, made["id"], {"line_id": None})
    assert beats.list_beats(tmp_path, nid, vol)[0]["line"] is None


def test_close_seed_must_be_planted_and_text_and_goal_are_checked(tmp_path, nid, vol):
    planned = seeds.add_seed(tmp_path, nid, "还没埋")
    with pytest.raises(InvalidInput, match="还没埋下"):
        _add(tmp_path, nid, vol, "x", close_seed_id=planned["id"])
    planted = _planted_seed(tmp_path, nid)
    made = _add(tmp_path, nid, vol, "x", close_seed_id=planted["id"])
    assert made["close_seed"] == {"id": planted["id"], "what": "猎枪"}
    with pytest.raises(InvalidInput, match="场景目标不能空"):
        _add(tmp_path, nid, vol, "  ")
    with pytest.raises(InvalidInput, match="最长 200"):
        _add(tmp_path, nid, vol, "x", plant="长" * 201)
    _add(tmp_path, nid, vol, "长" * 200)


def test_beat_ids_are_registered_so_ids_stay_unique_across_the_book(tmp_path, nid, vol):
    made = _add(tmp_path, nid, vol, "x")
    with db.session(tmp_path, nid) as s:
        assert ids.is_free(s, made["id"]) is False


# ---- 卡写完：现算 ----


def _card_with_chapters(tmp_path, nid, vol, *, done: int, planned: int = 0) -> str:
    card_id = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card_id, "", "# 卡\n正文", volume=vol)
    for n in range(done):
        plan.add_card_chapter(tmp_path, nid, card_id, f"章{n}", "正文", volume=vol)
    for _ in range(planned):
        plan.add_planned_chapter(tmp_path, nid, card_id, volume=vol)
    return card_id


def _give_card(tmp_path, nid, beat_id, card_id):
    with db.session(tmp_path, nid) as s:
        s.get(Beat, beat_id).card_id = card_id


def _on_line(tmp_path, nid, vol, *goals):
    """几个挂在同一条线上的节拍：(线 id, [节拍 id…])。"""
    line = lines.create_line(tmp_path, nid, "线", "作用")
    return line["id"], [_add(tmp_path, nid, vol, g, line_id=line["id"])["id"] for g in goals]


def _record(tmp_path, nid, line_id, card_id, text="她推门"):
    """这张卡在这条线上写出的一条记录（不挂章，归这张卡在这条线上的第一个节点）。"""
    return lines.add_record(tmp_path, nid, line_id, text, card_id=card_id)["id"]


def test_node_is_written_only_when_every_chapter_is_done(tmp_path, nid, vol):
    line_id, (first, second, third) = _on_line(tmp_path, nid, vol, "甲", "乙", "丙")
    no_chapters = _card_with_chapters(tmp_path, nid, vol, done=0)
    half = _card_with_chapters(tmp_path, nid, vol, done=1, planned=1)
    full = _card_with_chapters(tmp_path, nid, vol, done=2)
    for beat_id, card_id in ((first, no_chapters), (second, half), (third, full)):
        _give_card(tmp_path, nid, beat_id, card_id)
        _record(tmp_path, nid, line_id, card_id)
    got = {b["goal"]: b["node"] for b in beats.list_beats(tmp_path, nid, vol)}
    assert got == {"甲": "plan", "乙": "plan", "丙": "written"}  # 没有章不算写完；有一章没写完不算


def _node(tmp_path, nid, vol, beat_id):
    return next(b["node"] for b in beats.list_beats(tmp_path, nid, vol) if b["id"] == beat_id)


def test_node_state_three_states(tmp_path, nid, vol):
    assert beats.node_state(Beat(state="pending"), Card(pending="", status=plan.MERGED), ["done"], ["r"]) == "plan"
    line_id, (beat,) = _on_line(tmp_path, nid, vol, "甲")
    assert _node(tmp_path, nid, vol, beat) == "plan"  # 没卡
    card_id = _card_with_chapters(tmp_path, nid, vol, done=1, planned=1)
    _give_card(tmp_path, nid, beat, card_id)
    _record(tmp_path, nid, line_id, card_id)
    assert _node(tmp_path, nid, vol, beat) == "plan"  # 章没全写完
    with db.session(tmp_path, nid) as s:
        planned = s.scalar(select(Chapter).where(Chapter.card_id == card_id, Chapter.status == plan.PLANNED))
        planned_id = planned.id
    plan.restore_chapter(tmp_path, nid, card_id, planned_id, "# 二\n正文", partial=False, volume=vol)
    assert _node(tmp_path, nid, vol, beat) == "written"
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    assert _node(tmp_path, nid, vol, beat) == "merged"
    plan.finish_chapter(tmp_path, nid, card_id, planned_id, "二", "手改过的正文", volume=vol)
    assert _node(tmp_path, nid, vol, beat) == "written"  # 正文一变就退回
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    plan.reset_to_planned(tmp_path, nid, card_id, planned_id, volume=vol)
    assert _node(tmp_path, nid, vol, beat) == "plan"


# ---- 合成建议卡 ----


def test_compose_makes_a_suggested_card_and_points_the_beats_at_it(tmp_path, nid, vol):
    one, two, three, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [two, three])
    card = plan.read_card(tmp_path, nid, card_id, volume=vol)
    assert card["pending"] == plan.PENDING_NEW and card["source"] == "ai" and card["title"] == "目标2"
    assert "目标2" in card["body"] and "目标3" in card["body"]
    got = {b["id"]: b["card"] for b in beats.list_beats(tmp_path, nid, vol)}
    assert got[one] is None and got[two]["id"] == got[three]["id"] == card_id
    assert got[two]["pending"] == plan.PENDING_NEW and got[two]["title"] == "目标2"


def test_compose_requires_unassigned_confirmed_beats(tmp_path, nid, vol):
    a, b, c, d, _ = _five(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="至少选一个节拍"):
        beats.compose_card(tmp_path, nid, vol, [])
    with pytest.raises(InvalidInput, match="不在这一卷"):
        beats.compose_card(tmp_path, nid, vol, [a, fake_id("nobeat")])
    beats.compose_card(tmp_path, nid, vol, [a, b])
    with pytest.raises(InvalidInput, match="已经合成过卡"):
        beats.compose_card(tmp_path, nid, vol, [b, c])
    with db.session(tmp_path, nid) as s:
        s.get(Beat, d).state = "pending"
    with pytest.raises(InvalidInput, match="先采纳"):
        beats.compose_card(tmp_path, nid, vol, [c, d])
    other = plan.create_volume(tmp_path, nid)
    stranger = _add(tmp_path, nid, other, "别卷")["id"]
    with pytest.raises(InvalidInput, match="不在这一卷"):
        beats.compose_card(tmp_path, nid, vol, [c, stranger])


def test_compose_rejects_beats_that_are_not_adjacent(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="只能合并相邻的节拍"):
        beats.compose_card(tmp_path, nid, vol, [a, c])
    assert plan.read_cards(tmp_path, nid, volume=vol) == []  # 校验在建卡之前
    beats.compose_card(tmp_path, nid, vol, [c, b])  # 传入的顺序不要紧


def test_compose_fails_cleanly_when_a_beat_is_deleted_midway(tmp_path, nid, vol, monkeypatch):
    a, b, *_ = _five(tmp_path, nid, vol)
    real_add_card = plan.add_card

    def add_card_then_lose_a_beat(*args, **kwargs):
        card = real_add_card(*args, **kwargs)
        beats.delete_beat(tmp_path, nid, b)  # 建卡之后、写 card_id 之前，另一个页面删了节拍
        return card

    monkeypatch.setattr(plan, "add_card", add_card_then_lose_a_beat)
    with pytest.raises(InvalidInput, match="不在这一卷"):  # 认领的原错误原样抛出
        beats.compose_card(tmp_path, nid, vol, [a, b])
    assert beats.list_beats(tmp_path, nid, vol)[0]["card"] is None  # 没有节拍被记上卡
    assert [c for c in plan.read_cards(tmp_path, nid, volume=vol) if c["pending"] == plan.PENDING_NEW] == []


def test_compose_card_one_beat(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [b])
    got = {x["id"]: x["card"] for x in beats.list_beats(tmp_path, nid, vol)}
    assert got[a] is None and got[b]["id"] == card_id
    assert plan.read_card(tmp_path, nid, card_id, volume=vol)["title"] == "目标2"


def test_claim_beats_single_and_release(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a])
    beats.claim_beats(tmp_path, nid, vol, [b], card_id)
    cards = [x["card"]["id"] if x["card"] else None for x in beats.list_beats(tmp_path, nid, vol)]
    assert cards[:3] == [card_id, card_id, None]
    beats.claim_beats(tmp_path, nid, vol, [b], card_id)  # 再挂一次同一张卡不报错
    beats.claim_beats(tmp_path, nid, vol, [b], None)
    cards = [x["card"]["id"] if x["card"] else None for x in beats.list_beats(tmp_path, nid, vol)]
    assert cards[:3] == [card_id, None, None]
    other = beats.compose_card(tmp_path, nid, vol, [c])
    with pytest.raises(InvalidInput, match="已经合成过卡"):
        beats.claim_beats(tmp_path, nid, vol, [c], card_id)
    with pytest.raises(NotFound):
        beats.claim_beats(tmp_path, nid, vol, [b], fake_id("nocard"))
    cardplan.reject_card(tmp_path, nid, other, volume=vol)
    with pytest.raises(NotFound):
        beats.claim_beats(tmp_path, nid, vol, [c], other)  # 被拒绝的卡不能认领


def test_claim_beats_must_be_contiguous(tmp_path, nid, vol):
    a, b, c, d, _ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a])
    with pytest.raises(InvalidInput, match="要挨在一起"):
        beats.claim_beats(tmp_path, nid, vol, [c], card_id)
    beats.claim_beats(tmp_path, nid, vol, [b, c], card_id)
    with pytest.raises(InvalidInput, match="要挨在一起"):
        beats.claim_beats(tmp_path, nid, vol, [b], None)  # 放弃中间那个会把卡拆开
    assert [x["card"] is not None for x in beats.list_beats(tmp_path, nid, vol)] == [True, True, True, False, False]


def _merged_card_with_node(tmp_path, nid, vol):
    """一张已并入正文的卡认领了第一个节拍、在线上有记录：(卡 id, 线 id, [三个挂线的节拍])。"""
    line_id, ids_ = _on_line(tmp_path, nid, vol, "甲", "乙", "丙")
    card_id = _card_with_chapters(tmp_path, nid, vol, done=1)
    beats.claim_beats(tmp_path, nid, vol, [ids_[0]], card_id)
    _record(tmp_path, nid, line_id, card_id)
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    return card_id, line_id, ids_


def test_claim_to_merged_card_reopens_it(tmp_path, nid, vol):
    card_id, _, (a, b, _c) = _merged_card_with_node(tmp_path, nid, vol)
    assert _node(tmp_path, nid, vol, a) == "merged"
    beats.claim_beats(tmp_path, nid, vol, [b], card_id)
    assert plan.read_card(tmp_path, nid, card_id, volume=vol)["status"] == plan.WORKING
    assert _node(tmp_path, nid, vol, a) == "written"
    assert _node(tmp_path, nid, vol, b) == "plan"  # 这个节点在线上还没有记录：仍是计划


def test_claiming_a_merged_card_again_keeps_it_merged(tmp_path, nid, vol):
    card_id, _, (a, *_) = _merged_card_with_node(tmp_path, nid, vol)
    beats.claim_beats(tmp_path, nid, vol, [a], card_id)  # 重复认领：没有新挂上的节拍
    assert plan.read_card(tmp_path, nid, card_id, volume=vol)["status"] == plan.MERGED


def test_releasing_a_node_of_a_merged_card_keeps_it_merged(tmp_path, nid, vol):
    card_id, _, (a, b, _c) = _merged_card_with_node(tmp_path, nid, vol)
    beats.claim_beats(tmp_path, nid, vol, [b], card_id)
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    beats.claim_beats(tmp_path, nid, vol, [b], None)
    assert plan.read_card(tmp_path, nid, card_id, volume=vol)["status"] == plan.MERGED
    assert _node(tmp_path, nid, vol, a) == "merged" and _node(tmp_path, nid, vol, b) == "plan"


def test_node_without_records_on_its_line_stays_plan(tmp_path, nid, vol):
    line_id, (a,) = _on_line(tmp_path, nid, vol, "甲")
    card_id = _card_with_chapters(tmp_path, nid, vol, done=2)
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    beats.claim_beats(tmp_path, nid, vol, [a], card_id)  # 认领一张早就写完的卡
    plan.merge_card(tmp_path, nid, card_id, volume=vol)
    [node] = beats.nodes_on_line(tmp_path, nid, line_id)
    assert (node["node"], node["record_ids"]) == ("plan", [])
    other = lines.create_line(tmp_path, nid, "别线", "作用")
    _record(tmp_path, nid, other["id"], card_id)  # 别的线上的记录不算
    assert beats.nodes_on_line(tmp_path, nid, line_id)[0]["node"] == "plan"
    rec = _record(tmp_path, nid, line_id, card_id)
    [node] = beats.nodes_on_line(tmp_path, nid, line_id)
    assert (node["node"], node["record_ids"]) == ("merged", [rec])


def test_nodes_on_line_keeps_written_and_counts_records(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "线", "作用")
    elsewhere = lines.create_line(tmp_path, nid, "别线", "作用")
    a, b = (_add(tmp_path, nid, vol, g, line_id=line["id"])["id"] for g in "甲乙")
    card_id = _card_with_chapters(tmp_path, nid, vol, done=2)
    other_card = _card_with_chapters(tmp_path, nid, vol, done=1)
    beats.claim_beats(tmp_path, nid, vol, [a], card_id)
    with db.session(tmp_path, nid) as s:
        first_chapter = s.scalar(select(Chapter.id).where(Chapter.card_id == card_id, Chapter.position == 1))
    mine = lines.add_record(tmp_path, nid, line["id"], "她推门", chapter_id=first_chapter)["id"]
    waiting = lines.add_record(tmp_path, nid, line["id"], "他回头", card_id=card_id, state="pending")["id"]
    lines.add_record(tmp_path, nid, line["id"], "别的卡写的", card_id=other_card)
    lines.add_record(tmp_path, nid, elsewhere["id"], "别线上的", card_id=card_id)
    got = beats.nodes_on_line(tmp_path, nid, line["id"])
    assert [(x["id"], x["node"]) for x in got] == [(a, "written"), (b, "plan")]
    assert sorted(got[0]["record_ids"]) == sorted([mine, waiting]) and got[1]["record_ids"] == []
    assert got[0]["volume"]["id"] == vol
    lines.set_entries(tmp_path, nid, mine, [(elsewhere["id"],)])
    assert beats.nodes_on_line(tmp_path, nid, line["id"])[0]["record_ids"] == [waiting]


def test_nodes_split_records_by_chapter_order(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "线", "作用")
    a, b = (_add(tmp_path, nid, vol, g, line_id=line["id"])["id"] for g in "甲乙")
    card_id = _card_with_chapters(tmp_path, nid, vol, done=4)
    beats.claim_beats(tmp_path, nid, vol, [a, b], card_id)
    with db.session(tmp_path, nid) as s:
        chapters = list(s.scalars(select(Chapter.id).where(Chapter.card_id == card_id).order_by(Chapter.position)))
    rec = [
        lines.add_record(tmp_path, nid, line["id"], f"第{n}章的事", chapter_id=c)["id"]
        for n, c in enumerate(chapters, 1)
    ]
    got = beats.nodes_on_line(tmp_path, nid, line["id"])
    assert got[0]["record_ids"] == rec[:2] and got[1]["record_ids"] == rec[2:]
    plan.delete_chapter(tmp_path, nid, vol, card_id, chapters[3])  # 记录失去章，归第一个节点
    got = beats.nodes_on_line(tmp_path, nid, line["id"])
    assert rec[3] in got[0]["record_ids"] and rec[3] not in got[1]["record_ids"]


def _released(tmp_path, nid, card_id):
    with db.session(tmp_path, nid) as s:
        return list(s.get(Card, card_id).released_beats)


def test_rejected_card_releases_its_beats(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, card_id, volume=vol)
    assert [x["card"] for x in beats.list_beats(tmp_path, nid, vol)[:2]] == [None, None]
    with db.session(tmp_path, nid) as s:
        assert [s.get(Beat, x).card_id for x in (a, b)] == [None, None]  # 真的放回了，不是靠卡的状态猜
    assert _released(tmp_path, nid, card_id) == [a, b]
    assert beats.compose_card(tmp_path, nid, vol, [b, c])  # 释放了的节拍可以重新合成


def test_restoring_a_rejected_card_takes_its_beats_back(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, card_id, volume=vol)
    cardplan.restore_rejected(tmp_path, nid, card_id, volume=vol)
    assert [x["card"]["id"] for x in beats.list_beats(tmp_path, nid, vol)[:2]] == [card_id, card_id]
    assert _released(tmp_path, nid, card_id) == []


def test_restoring_a_rejected_card_skips_beats_deleted_meanwhile(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, card_id, volume=vol)
    beats.delete_beat(tmp_path, nid, b)
    cardplan.restore_rejected(tmp_path, nid, card_id, volume=vol)  # 不会因为节拍被删而撤销不了
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, card_id).pending == plan.PENDING_NEW
        assert s.get(Beat, a).card_id == card_id
    assert _released(tmp_path, nid, card_id) == []


def test_restore_is_refused_when_its_beats_are_no_longer_together(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, card_id, volume=vol)
    beats.move_beat(tmp_path, nid, b, 1)  # 拒绝之后节拍被挪开：a 和 b 中间夹了一个
    with pytest.raises(InvalidInput, match="要挨在一起"):
        cardplan.restore_rejected(tmp_path, nid, card_id, volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, card_id).pending == plan.PENDING_REJECTED
        assert [s.get(Beat, x).card_id for x in (a, b)] == [None, None]


def test_restore_is_refused_when_a_released_beat_was_taken_by_another_card(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    first = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, first, volume=vol)
    second = beats.compose_card(tmp_path, nid, vol, [b, c])
    with pytest.raises(InvalidInput, match="目标2.*已经合进卡"):
        cardplan.restore_rejected(tmp_path, nid, first, volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, first).pending == plan.PENDING_REJECTED  # 没有恢复
        assert [s.get(Beat, x).card_id for x in (a, b, c)] == [None, second, second]


# ---- 删除的级联和置空 ----


def test_deleting_a_volume_deletes_its_beats(tmp_path, nid, vol):
    _five(tmp_path, nid, vol)
    keep = plan.create_volume(tmp_path, nid)
    _add(tmp_path, nid, keep, "别卷的")
    with db.session(tmp_path, nid) as s:
        s.execute(delete(Volume).where(Volume.id == vol))
    with db.session(tmp_path, nid) as s:
        assert [b.goal for b in s.scalars(select(Beat))] == ["别卷的"]


def test_deleting_a_line_or_a_card_only_clears_the_beats_reference(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "线", "作用")
    seed = _planted_seed(tmp_path, nid)
    a, b = (_add(tmp_path, nid, vol, g, line_id=line["id"], close_seed_id=seed["id"])["id"] for g in "甲乙")
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    lines.delete_line(tmp_path, nid, line["id"])
    seeds.delete_seed(tmp_path, nid, seed["id"])
    plan.delete_card(tmp_path, nid, card_id, volume=vol)
    got = beats.list_beats(tmp_path, nid, vol)
    assert [(x["line"], x["close_seed"], x["card"]) for x in got] == [(None, None, None)] * 2
    beats.edit_beat(tmp_path, nid, a, {"goal": "删线后还能改"})


# ---- 聊天里一次改一批（edit_volume）和撤销（undo_edit）----


def _card_of(tmp_path, nid, vol, beat_ids, *statuses) -> str:
    """建一张卡，给这几个节拍挂上它；statuses 是卡里每一章的状态（planned / partial / done）。"""
    card_id = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card_id, "", "# 卡\n正文", volume=vol)
    for status in statuses:
        chapter = plan.add_planned_chapter(tmp_path, nid, card_id, volume=vol)
        with db.session(tmp_path, nid) as s:
            s.get(Chapter, chapter["id"]).status = status
    for beat_id in beat_ids:
        _give_card(tmp_path, nid, beat_id, card_id)
    return card_id


def _edit(tmp_path, nid, vol, *ops, summary="改了"):
    return beats.edit_volume(tmp_path, nid, vol, list(ops), summary)


def _log(tmp_path, nid):
    lines_ = (novels.novel_dir(tmp_path, nid) / "改动记录.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines_]


def test_edit_volume_does_a_whole_batch_in_order(tmp_path, nid, vol):
    a, b, c, d, _e = _five(tmp_path, nid, vol)
    _card_of(tmp_path, nid, vol, [a], "done")  # 第 1 个已开写：挪动和新加都要排在它后面
    got = _edit(
        tmp_path,
        nid,
        vol,
        {"op": "delete", "beat": b},
        {"op": "edit", "beat": c, "fields": {"conflict": "撞车"}},
        {"op": "move", "beat": d, "after": a},
        {"op": "add", "after": "end", "fields": {"goal": "新的"}},
    )
    assert [x["goal"] for x in got["beats"]] == ["目标1", "目标4", "目标3", "目标5", "新的"]
    assert [x["conflict"] for x in got["beats"]] == ["", "", "撞车", "", ""]
    assert [x["position"] for x in got["beats"]] == [1, 2, 3, 4, 5]
    assert [(x["op"], bool(x["before"]), bool(x["after"])) for x in got["done"]] == [
        ("delete", True, False),
        ("edit", True, True),
        ("move", True, True),
        ("add", False, True),
    ]
    assert got["done"][1]["before"]["conflict"] == "" and got["done"][1]["after"]["conflict"] == "撞车"
    assert _goals(tmp_path, nid, vol) == ["目标1", "目标4", "目标3", "目标5", "新的"]
    assert _log(tmp_path, nid)[-1]["summary"] == "节拍表：改了"


def test_edit_volume_writes_nothing_when_one_op_is_bad(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    before = beats.list_beats(tmp_path, nid, vol)
    with pytest.raises(InvalidInput):
        _edit(tmp_path, nid, vol, {"op": "delete", "beat": a}, {"op": "edit", "beat": b, "fields": {"goal": ""}})
    assert beats.list_beats(tmp_path, nid, vol) == before
    for bad in ([], [{"op": "rename", "beat": a}], [{"op": "edit", "fields": {"goal": "x"}}]):
        with pytest.raises(InvalidInput):
            beats.edit_volume(tmp_path, nid, vol, bad, "改了")
    with pytest.raises(InvalidInput, match="已经删了"):
        _edit(tmp_path, nid, vol, {"op": "delete", "beat": a}, {"op": "delete", "beat": a})
    assert beats.list_beats(tmp_path, nid, vol) == before


@pytest.mark.parametrize("written", ["partial", "done"])
def test_edit_volume_refuses_beats_of_a_card_with_a_written_chapter(tmp_path, nid, vol, written):
    _a, b, c, *_ = _five(tmp_path, nid, vol)
    _card_of(tmp_path, nid, vol, [b, c], written, "planned")
    before = beats.list_beats(tmp_path, nid, vol)
    assert [x["card_started"] for x in before] == [False, True, True, False, False]
    for op in (
        {"op": "edit", "beat": b, "fields": {"goal": "改"}},
        {"op": "delete", "beat": b},
        {"op": "move", "beat": c, "after": "start"},
    ):
        with pytest.raises(InvalidInput, match="已经开始写了"):
            _edit(tmp_path, nid, vol, op)
    assert beats.list_beats(tmp_path, nid, vol) == before


def test_edit_volume_can_change_beats_of_a_card_with_only_planned_chapters(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    _card_of(tmp_path, nid, vol, [a, b], "planned", "planned")
    assert beats.is_card_started(["planned", "planned"]) is False and beats.is_card_started([]) is False
    _edit(tmp_path, nid, vol, {"op": "edit", "beat": a, "fields": {"goal": "改好了"}})
    assert _goals(tmp_path, nid, vol)[0] == "改好了"


def test_edit_volume_keeps_new_beats_after_written_ones_and_cards_together(tmp_path, nid, vol):
    a, b, c, d, e = _five(tmp_path, nid, vol)
    _card_of(tmp_path, nid, vol, [b], "partial")
    _card_of(tmp_path, nid, vol, [c, d])
    before = beats.list_beats(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="前面"):
        _edit(tmp_path, nid, vol, {"op": "move", "beat": e, "after": "start"})
    with pytest.raises(InvalidInput, match="前面"):
        _edit(tmp_path, nid, vol, {"op": "add", "after": a, "fields": {"goal": "插队"}})
    with pytest.raises(InvalidInput, match="挨在一起"):
        _edit(tmp_path, nid, vol, {"op": "add", "after": c, "fields": {"goal": "夹进卡里"}})
    with pytest.raises(InvalidInput, match="挨在一起"):
        _edit(tmp_path, nid, vol, {"op": "move", "beat": c, "after": e})
    assert beats.list_beats(tmp_path, nid, vol) == before
    _edit(tmp_path, nid, vol, {"op": "move", "beat": e, "after": b})  # 卡 c、d 之前、开写的卡之后：可以
    assert _goals(tmp_path, nid, vol) == ["目标1", "目标2", "目标5", "目标3", "目标4"]


def test_edit_volume_refuses_pending_and_other_volume_beats(tmp_path, nid, vol):
    _five(tmp_path, nid, vol)
    waiting = beats.add_beat(tmp_path, nid, vol, {"goal": "提议"}, state="pending")["id"]
    other = _add(tmp_path, nid, plan.create_volume(tmp_path, nid), "别卷")["id"]
    before = beats.list_beats(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="等作者采纳"):
        _edit(tmp_path, nid, vol, {"op": "delete", "beat": waiting})
    with pytest.raises(NotFound):
        _edit(tmp_path, nid, vol, {"op": "delete", "beat": other})
    with pytest.raises(NotFound):
        _edit(tmp_path, nid, vol, {"op": "add", "after": other, "fields": {"goal": "x"}})
    assert beats.list_beats(tmp_path, nid, vol) == before


def test_edit_volume_error_numbers_are_the_positions_shown_on_the_page(tmp_path, nid, vol):
    first = _add(tmp_path, nid, vol, "甲")["id"]
    beats.add_beat(tmp_path, nid, vol, {"goal": "提议"}, state="pending")
    third = _add(tmp_path, nid, vol, "丙")["id"]
    _card_of(tmp_path, nid, vol, [third], "done")
    with pytest.raises(InvalidInput, match="第 3 个"):
        _edit(
            tmp_path, nid, vol, {"op": "edit", "beat": first, "fields": {"goal": "x"}}, {"op": "delete", "beat": third}
        )


def test_undo_edit_restores_the_confirmed_beats(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    before = beats.list_beats(tmp_path, nid, vol)
    got = _edit(
        tmp_path,
        nid,
        vol,
        {"op": "delete", "beat": a},
        {"op": "edit", "beat": b, "fields": {"who": "罗兰"}},
        {"op": "move", "beat": c, "after": "start"},
        {"op": "add", "after": "end", "fields": {"goal": "新的"}},
    )
    assert beats.can_undo_edit(tmp_path, nid, got["change_id"]) is True
    assert beats.undo_edit(tmp_path, nid, got["change_id"]) == vol
    assert beats.list_beats(tmp_path, nid, vol) == before  # 含 id、created、顺序
    log = _log(tmp_path, nid)
    assert log[-1]["summary"] == "撤销了对这一卷节拍表的改动" and log[-2]["summary"].startswith("节拍表：")
    assert beats.can_undo_edit(tmp_path, nid, got["change_id"]) is False


def test_undo_edit_is_refused_after_a_later_change(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    got = _edit(tmp_path, nid, vol, {"op": "delete", "beat": a})
    beats.edit_beat(tmp_path, nid, b, {"note": "作者手改"})
    assert beats.can_undo_edit(tmp_path, nid, got["change_id"]) is False
    with pytest.raises(InvalidInput, match="又被改过"):
        beats.undo_edit(tmp_path, nid, got["change_id"])


def test_undo_edit_is_refused_when_the_deleted_beats_line_is_gone(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "暗线", "作用")
    hung = _add(tmp_path, nid, vol, "挂线的", line_id=line["id"])["id"]
    _add(tmp_path, nid, vol, "别的")
    got = _edit(tmp_path, nid, vol, {"op": "delete", "beat": hung})
    lines.delete_line(tmp_path, nid, line["id"])
    before = beats.list_beats(tmp_path, nid, vol)
    assert beats.can_undo_edit(tmp_path, nid, got["change_id"]) is False
    with pytest.raises(InvalidInput, match="已经被删了"):
        beats.undo_edit(tmp_path, nid, got["change_id"])
    assert beats.list_beats(tmp_path, nid, vol) == before


def test_undo_edit_is_refused_when_the_deleted_beats_card_was_started(tmp_path, nid, vol):
    a, b, *_ = _five(tmp_path, nid, vol)
    card_id = _card_of(tmp_path, nid, vol, [a, b])
    got = _edit(tmp_path, nid, vol, {"op": "delete", "beat": a})
    chapter = plan.add_planned_chapter(tmp_path, nid, card_id, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Chapter, chapter["id"]).status = "partial"
    before = beats.list_beats(tmp_path, nid, vol)
    with pytest.raises(InvalidInput, match="已经开始写了"):
        beats.undo_edit(tmp_path, nid, got["change_id"])
    assert beats.list_beats(tmp_path, nid, vol) == before


def test_undo_edit_ignores_pending_beats_handled_meanwhile(tmp_path, nid, vol):
    _a, b, *_ = _five(tmp_path, nid, vol)
    waiting = beats.add_beat(tmp_path, nid, vol, {"goal": "提议"}, state="pending")["id"]
    before = [x for x in beats.list_beats(tmp_path, nid, vol) if not x["state"]]
    got = _edit(tmp_path, nid, vol, {"op": "move", "beat": b, "after": "start"})
    beats.accept(tmp_path, nid, waiting)
    beats.undo_edit(tmp_path, nid, got["change_id"])
    after = beats.list_beats(tmp_path, nid, vol)
    assert [x["id"] for x in after] == [x["id"] for x in before] + [waiting]


def test_undo_edit_without_a_record(tmp_path, nid, vol):
    assert beats.can_undo_edit(tmp_path, nid, "0123456789ab") is False
    with pytest.raises(NotFound):
        beats.undo_edit(tmp_path, nid, "0123456789ab")


def test_edit_volume_can_move_then_delete_the_same_beat_and_move_to_the_end(tmp_path, nid, vol):
    a, b, c, *_ = _five(tmp_path, nid, vol)
    _edit(tmp_path, nid, vol, {"op": "move", "beat": a, "after": c}, {"op": "delete", "beat": a})
    assert _goals(tmp_path, nid, vol) == ["目标2", "目标3", "目标4", "目标5"]
    _edit(tmp_path, nid, vol, {"op": "move", "beat": b, "after": "end"})
    assert _goals(tmp_path, nid, vol) == ["目标3", "目标4", "目标5", "目标2"]


def test_undo_edit_still_works_after_writing_elsewhere_or_renaming_the_line(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "暗线", "作用")
    a, b = (_add(tmp_path, nid, vol, g, line_id=line["id"])["id"] for g in "甲乙")
    _add(tmp_path, nid, vol, "丙")
    other = _card_of(tmp_path, nid, vol, [], "planned")
    mine = _card_of(tmp_path, nid, vol, [b])
    before = beats.list_beats(tmp_path, nid, vol)
    got = _edit(tmp_path, nid, vol, {"op": "delete", "beat": a})
    chapter = plan.add_planned_chapter(tmp_path, nid, other, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Chapter, chapter["id"]).status = "done"  # 别的卡写了一章
    plan.add_planned_chapter(tmp_path, nid, mine, volume=vol)  # 节拍所在的卡多了计划章（卡的状态变了，没开写）
    lines.edit_line(tmp_path, nid, line["id"], name="改了名的线")
    assert beats.can_undo_edit(tmp_path, nid, got["change_id"]) is True
    beats.undo_edit(tmp_path, nid, got["change_id"])
    after = beats.list_beats(tmp_path, nid, vol)
    assert [x["id"] for x in after] == [x["id"] for x in before]
    assert after[0]["line"]["name"] == "改了名的线" and after[0]["created"] == before[0]["created"]


def test_undo_edit_puts_a_pending_beat_in_the_middle_back_where_it_was(tmp_path, nid, vol):
    a = _add(tmp_path, nid, vol, "甲")["id"]
    beats.add_beat(tmp_path, nid, vol, {"goal": "提议"}, state="pending")
    _add(tmp_path, nid, vol, "丙")
    before = beats.list_beats(tmp_path, nid, vol)
    got = _edit(
        tmp_path, nid, vol, {"op": "delete", "beat": a}, {"op": "add", "after": "end", "fields": {"goal": "新"}}
    )
    beats.undo_edit(tmp_path, nid, got["change_id"])
    assert beats.list_beats(tmp_path, nid, vol) == before


def test_undo_refusals_name_the_position_before_the_edit(tmp_path, nid, vol):
    _add(tmp_path, nid, vol, "甲")
    beats.add_beat(tmp_path, nid, vol, {"goal": "提议"}, state="pending")
    line = lines.create_line(tmp_path, nid, "暗线", "作用")
    third = _add(tmp_path, nid, vol, "丙", line_id=line["id"])["id"]
    got = _edit(tmp_path, nid, vol, {"op": "delete", "beat": third})
    lines.delete_line(tmp_path, nid, line["id"])
    with pytest.raises(InvalidInput, match="第 3 个节拍挂的线已经被删了"):
        beats.undo_edit(tmp_path, nid, got["change_id"])
