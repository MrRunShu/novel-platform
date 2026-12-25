"""storage/lines.py：线与记录——没完/已收、汇流、并入、开启新线、serial、删线清引用、待确认；plan 里章的 lines 校验；refs 的 line:。"""

import pytest
from conftest import fake_id
from sqlalchemy import select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import db, lines, novels, plan, refs, seeds
from novel_platform.storage.models import (
    Book,
    Card,
    Chapter,
    Faction,
    LineEntry,
    LineRecord,
    Person,
    Seed,
    Unit,
    Volume,
)

CA, CB = fake_id("carda"), fake_id("cardb")


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def world(tmp_path, nid, vol):
    """卡 A（第 1 卷第 1 张，3 章）、卡 B（第 1 卷第 2 张，2 章）；返回 {A: [章 id], B: [章 id]}。"""
    out = {}
    for card, body in ((CA, "# 甲卡\n正文"), (CB, "# 乙卡\n正文")):
        plan.add_card(tmp_path, nid, card, "", body, volume=vol)
        out[card] = [
            plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"] for _ in range(3 if card == CA else 2)
        ]
    return out


def _line(tmp_path, nid, name="线甲", **kw):
    return lines.create_line(tmp_path, nid, name, "作用", **kw)


def _record(tmp_path, nid, line, chapter=None, text="原文", **kw):
    return lines.add_record(tmp_path, nid, line["id"], text, chapter_id=chapter, **kw)


def _open(tmp_path, nid, line):
    return next(r for r in lines.list_lines(tmp_path, nid) if r["id"] == line["id"])["open"]


# ---- 线：建、改、serial ----


def test_create_line_gives_increasing_serials_that_are_never_reused(tmp_path, nid):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    assert (a["serial"], b["serial"]) == (1, 2)
    lines.delete_line(tmp_path, nid, b["id"])
    assert _line(tmp_path, nid, "丙")["serial"] == 3  # 删了最后一条，新线也不拿 2
    assert [r["serial"] for r in lines.list_lines(tmp_path, nid)] == [1, 3]  # 甲的颜色没变
    with db.session(tmp_path, nid) as s:
        assert s.get(Book, nid).line_serial == 3


def test_line_names_are_unique_and_checked(tmp_path, nid):
    a = _line(tmp_path, nid, "甲")
    for bad in ("甲", "", "  ", "长" * 61, 3):
        with pytest.raises((InvalidInput,)):
            _line(tmp_path, nid, bad)
    b = _line(tmp_path, nid, "乙")
    lines.edit_line(tmp_path, nid, a["id"], name="甲")  # 改成自己的名字不算重名
    with pytest.raises(InvalidInput):
        lines.edit_line(tmp_path, nid, b["id"], name="甲")
    lines.edit_line(tmp_path, nid, b["id"], name="乙二", role="新作用")
    assert [(r["name"], r["role"]) for r in lines.list_lines(tmp_path, nid)] == [("甲", "作用"), ("乙二", "新作用")]


def test_unknown_line_and_bad_state(tmp_path, nid):
    with pytest.raises(NotFound):
        lines.read_line(tmp_path, nid, fake_id("nope"))
    with pytest.raises(InvalidInput):
        lines.read_line(tmp_path, nid, "../x")
    with pytest.raises(InvalidInput):
        _line(tmp_path, nid, state="weird")


# ---- 没完 / 已收：只由已确认的记录算，一处 ----


def test_a_line_is_open_until_a_confirmed_node_closes_the_line(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    assert _open(tmp_path, nid, line)  # 没有任何记录也算没完
    _record(tmp_path, nid, line, world[CA][0])
    _record(tmp_path, nid, line, world[CA][1])
    assert _open(tmp_path, nid, line)
    _record(tmp_path, nid, line, world[CA][2], state="pending", closes_line=True)
    assert _open(tmp_path, nid, line)  # 待确认的不算
    closing = _record(tmp_path, nid, line, world[CB][0], closes_line=True)
    assert not _open(tmp_path, nid, line)
    lines.delete_record(tmp_path, nid, closing["id"])
    assert _open(tmp_path, nid, line)  # 收线的节点删了又是没完


def test_pending_records_do_not_count_and_pending_lines_are_never_open(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    _record(tmp_path, nid, line, world[CA][0])
    pending = _record(tmp_path, nid, line, world[CA][2], state="pending")
    row = lines.list_lines(tmp_path, nid)[0]
    assert (row["record_count"], row["last_place"]) == (1, {"vol_no": 1, "card_no": 1, "chap_no": 1})
    lines.accept(tmp_path, nid, pending["id"])
    row = lines.list_lines(tmp_path, nid)[0]
    assert (row["record_count"], row["last_place"]["chap_no"]) == (2, 3)
    candidate = _line(tmp_path, nid, "候选", state=lines.PENDING)
    assert next(r for r in lines.list_lines(tmp_path, nid) if r["id"] == candidate["id"])["open"] is False


# ---- 读一条线：顺序、隔了几章、位置快照 ----


def test_read_line_orders_by_position_and_reports_gaps_between_confirmed_records(tmp_path, nid, vol, world):
    line = _line(tmp_path, nid)
    late = _record(tmp_path, nid, line, world[CB][1], closes_line=True)  # 先建后面的：顺序看位置，不看创建先后
    early = _record(tmp_path, nid, line, world[CA][0])
    mid = _record(tmp_path, nid, line, world[CA][2], state="pending")
    got = lines.read_line(tmp_path, nid, line["id"])
    assert [r["id"] for r in got["records"]] == [early["id"], mid["id"], late["id"]]
    # 全书 5 章：A1 A2 A3 B1 B2；A1→B2 之间隔了 A2 A3 B1 三章；待确认的不参与
    assert [r["gap"] for r in got["records"]] == [None, None, 3]
    assert [r["closes_line"] for r in got["records"]] == [False, False, True]
    assert all("kind" not in r for r in got["records"])
    assert got["records"][0]["card_name"] == "甲卡" and got["records"][2]["card_no"] == 2


def test_record_keeps_its_place_after_chapter_and_card_are_deleted(tmp_path, nid, vol, world):
    line = _line(tmp_path, nid)
    first = _record(tmp_path, nid, line, world[CA][1], start=3, end=9)
    second = _record(tmp_path, nid, line, world[CB][0])
    plan.delete_chapter(tmp_path, nid, vol, CA, world[CA][1])
    got = {r["id"]: r for r in lines.read_line(tmp_path, nid, line["id"])["records"]}
    assert got[first["id"]]["chapter_gone"] is True and got[first["id"]]["chapter_id"] is None
    assert (got[first["id"]]["start"], got[first["id"]]["end"]) == (3, 9)  # 记录和位置都还在
    assert got[first["id"]]["chap_no"] == 2  # 取创建时的快照
    plan.delete_card(tmp_path, nid, CA, volume=vol)
    got = {r["id"]: r for r in lines.read_line(tmp_path, nid, line["id"])["records"]}
    assert set(got) == {first["id"], second["id"]}  # 记录都在
    assert (got[first["id"]]["vol_no"], got[first["id"]]["card_no"], got[first["id"]]["card_name"]) == (1, 1, "甲卡")


def test_add_record_checks_its_inputs(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    ch = world[CA][0]
    for kwargs in (
        {"closes_line": "是"},
        {"text": ""},
        {"start": 1},
        {"start": 5, "end": 5},
        {"start": -1, "end": 3},
        {"start": "1", "end": 3},
        {"state": "x"},
    ):
        args = {"text": "原文", **kwargs}
        with pytest.raises(InvalidInput):
            lines.add_record(tmp_path, nid, line["id"], args.pop("text"), **args)
    with pytest.raises(NotFound):
        lines.add_record(tmp_path, nid, line["id"], "原文", chapter_id=fake_id("zz"))
    with pytest.raises(InvalidInput):
        lines.add_record(tmp_path, nid, line["id"], "原文", chapter_id=ch, card_id=CB)  # 章不属于这张卡
    with pytest.raises(NotFound):
        lines.add_record(tmp_path, nid, fake_id("zz"), "原文")
    free = lines.add_record(tmp_path, nid, line["id"], "手写的", card_id=CA)  # 只给卡也行
    assert (free["card_id"], free["chap_no"], free["card_name"]) == (CA, 0, "甲卡")


# ---- 汇流、移动、删除 ----


def test_confluence_puts_one_record_on_several_lines(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    rec = _record(tmp_path, nid, a, world[CA][0])
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"],)])
    on_a = lines.read_line(tmp_path, nid, a["id"])["records"][0]
    assert [e["line_name"] for e in on_a["also_in"]] == ["乙"]
    assert [r["record_count"] for r in lines.list_lines(tmp_path, nid)] == [1, 1]
    # 移到别的线也是 set_entries，顺手收了这条线
    lines.set_entries(tmp_path, nid, rec["id"], [(b["id"], lines.KEEP, None, True)])
    assert lines.read_line(tmp_path, nid, a["id"])["records"] == []
    assert lines.read_line(tmp_path, nid, b["id"])["records"][0]["closes_line"] is True


def test_set_entries_validates(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    rec = _record(tmp_path, nid, a)
    seed = _seed(tmp_path, nid)
    for bad in ([], [(a["id"],), (a["id"],)], [(a["id"], "怪")], [(a["id"], "", seed["id"], True)]):
        with pytest.raises(InvalidInput):
            lines.set_entries(tmp_path, nid, rec["id"], bad)
    with pytest.raises(NotFound):
        lines.set_entries(tmp_path, nid, rec["id"], [(fake_id("zz"),)])
    with pytest.raises(NotFound):
        lines.set_entries(tmp_path, nid, fake_id("zz"), [(a["id"],)])
    got = lines.read_line(tmp_path, nid, a["id"])["records"][0]
    assert (got["closes_seed"], got["closes_line"]) == (None, False)  # 失败不改


def test_delete_record_from_one_line_or_everywhere(tmp_path, nid):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    rec = _record(tmp_path, nid, a)
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"],)])
    lines.delete_record(tmp_path, nid, rec["id"], line_id=a["id"])  # 还在乙上：只拿掉甲上的
    assert lines.read_line(tmp_path, nid, a["id"])["records"] == []
    assert len(lines.read_line(tmp_path, nid, b["id"])["records"]) == 1
    lines.delete_record(tmp_path, nid, rec["id"], line_id=b["id"])  # 只剩这一条线：整条删
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, rec["id"]) is None
    with pytest.raises(NotFound):
        lines.delete_record(tmp_path, nid, rec["id"])


# ---- 开启新线 ----


def test_only_a_node_that_closes_the_line_can_open_a_new_line_and_the_origin_is_remembered(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    hint = _record(tmp_path, nid, a, world[CA][0])
    with pytest.raises(InvalidInput):
        _line(tmp_path, nid, "新", opened_by_record=hint["id"])
    end = _record(tmp_path, nid, a, world[CA][1], closes_line=True)
    b = _line(tmp_path, nid, "新", opened_by_record=end["id"])
    lines.set_entries(tmp_path, nid, end["id"], [(a["id"],), (b["id"],)])  # 余波也是新线上的一个节点
    got = lines.read_line(tmp_path, nid, b["id"])
    assert [(e["line_name"], e["closes_line"]) for e in got["opened_by"]] == [("甲", True)]
    assert got["records"][0]["closes_line"] is False and got["open"] is True
    lines.delete_record(tmp_path, nid, end["id"])  # 来历的记录没了：新线留着，只是不再知道来历
    after = lines.read_line(tmp_path, nid, b["id"])
    assert after["opened_by_record"] is None and after["opened_by"] is None


# ---- 并入 ----


def test_merge_moves_records_keeps_the_targets_marks_on_duplicates_and_drops_the_source(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    only_a = _record(tmp_path, nid, a, world[CA][0], closes_line=True)
    both = _record(tmp_path, nid, a, world[CA][1])
    lines.set_entries(tmp_path, nid, both["id"], [(a["id"],), (b["id"], "", None, True)])
    only_b = _record(tmp_path, nid, b, world[CA][2])
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    got = {r["id"]: r["closes_line"] for r in lines.read_line(tmp_path, nid, b["id"])["records"]}
    assert got == {only_a["id"]: True, both["id"]: True, only_b["id"]: False}
    assert [r["name"] for r in lines.list_lines(tmp_path, nid)] == ["乙"]
    with pytest.raises(InvalidInput):
        lines.merge_lines(tmp_path, nid, b["id"], b["id"])
    with pytest.raises(NotFound):
        lines.merge_lines(tmp_path, nid, a["id"], b["id"])


def test_merge_repoints_references_to_the_target_line_without_duplicates(tmp_path, nid, vol, world):
    a, b, c = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙"), _line(tmp_path, nid, "丙")

    def ref(line, note=""):
        return {"line_id": line["id"], "note": note, "closes_line": False}

    plan.update_chapter(tmp_path, nid, CA, world[CA][0], {"lines": [ref(a)]}, volume=vol)  # 只指着被并入的线
    plan.update_chapter(tmp_path, nid, CA, world[CA][1], {"lines": [ref(a), ref(b, "说明"), ref(c)]}, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.add(Unit(id=fake_id("u1"), card_id=CA, position=1, lines=[ref(a)]))
        card = s.get(Card, CA)
        card.attached_lines, card.candidate_lines = [a["id"]], [a["id"], b["id"]]
        s.get(Volume, vol).line_ids = [a["id"]]
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(Chapter, world[CA][0]).lines == [ref(b)]  # 改指并入的线，说明留着
        assert s.get(Chapter, world[CA][1]).lines == [ref(b, "说明"), ref(c)]  # 已经指着它的就只留它自己那项
        assert s.get(Unit, fake_id("u1")).lines == [ref(b)]
        card = s.get(Card, CA)
        assert card.attached_lines == [b["id"]] and card.candidate_lines == [b["id"]]
        assert s.get(Volume, vol).line_ids == [b["id"]]


# ---- 删线：只属于它的记录一起走，汇流的留下，引用都清掉 ----


def test_delete_line_removes_exclusive_records_keeps_shared_ones_and_purges_refs(tmp_path, nid, vol, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    mine = _record(tmp_path, nid, a, world[CA][0])
    shared = _record(tmp_path, nid, a, world[CA][1])
    lines.set_entries(tmp_path, nid, shared["id"], [(a["id"],), (b["id"],)])
    ref_a = {"line_id": a["id"], "note": "", "closes_line": False}
    ref_b = {"line_id": b["id"], "note": "", "closes_line": False}
    plan.update_chapter(tmp_path, nid, CA, world[CA][0], {"lines": [ref_a, ref_b]}, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.add(Unit(id=fake_id("u1"), card_id=CA, position=1, lines=[ref_a, ref_b]))
        card = s.get(Card, CA)
        card.attached_lines, card.candidate_lines = [a["id"], b["id"]], [a["id"], b["id"]]
        s.get(Volume, vol).line_ids = [a["id"], b["id"]]
    lines.delete_line(tmp_path, nid, a["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, mine["id"]) is None and s.get(LineRecord, shared["id"]) is not None
        assert s.scalars(select(LineEntry.line_id)).all() == [b["id"]]
        assert s.get(Chapter, world[CA][0]).lines == [ref_b]
        assert s.get(Unit, fake_id("u1")).lines == [ref_b]
        card = s.get(Card, CA)
        assert (card.attached_lines, card.candidate_lines) == ([b["id"]], [b["id"]])
        assert s.get(Volume, vol).line_ids == [b["id"]]


# ---- 待确认 ----


def test_accept_and_reject_pending_records_and_lines(tmp_path, nid, vol, world):
    cand = _line(tmp_path, nid, "候选", state=lines.PENDING)
    rec = _record(tmp_path, nid, cand, world[CA][0], state=lines.PENDING)
    with db.session(tmp_path, nid) as s:
        s.get(Card, CA).candidate_lines = [cand["id"]]
    lines.accept(tmp_path, nid, rec["id"])
    with pytest.raises(InvalidInput):
        lines.accept(tmp_path, nid, rec["id"])  # 已经是正式的
    with pytest.raises(NotFound):
        lines.accept(tmp_path, nid, fake_id("zz"))
    lines.accept(tmp_path, nid, cand["id"])
    assert lines.list_lines(tmp_path, nid)[0]["state"] == ""

    other = _line(tmp_path, nid, "另一条", state=lines.PENDING)
    kept = _record(tmp_path, nid, other, state=lines.PENDING)
    with db.session(tmp_path, nid) as s:
        s.get(Card, CA).candidate_lines = [cand["id"], other["id"]]
    lines.reject(tmp_path, nid, other["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, kept["id"]) is None  # 候选线连它名下待确认的记录一起走
        assert s.get(Card, CA).candidate_lines == [cand["id"]]  # 引用也清了
    extra = _record(tmp_path, nid, cand, state=lines.PENDING)
    lines.reject(tmp_path, nid, extra["id"])
    assert [r["id"] for r in lines.read_line(tmp_path, nid, cand["id"])["records"]] == [rec["id"]]


# ---- 相关人物 ----


def test_related_people_come_from_chapters_that_need_them_and_carry_the_line(tmp_path, nid, vol, world):
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=fake_id("p1"), faction_id=fake_id("fac"), position=1, name="罗兰"))
        s.add(Person(id=fake_id("p2"), faction_id=fake_id("fac"), position=2, name="莎伦"))
    a = _line(tmp_path, nid, "甲")
    _line(tmp_path, nid, "乙")  # 没有章涉及它
    ref = {"line_id": a["id"], "note": "", "closes_line": False}
    plan.update_chapter(
        tmp_path, nid, CA, world[CA][0], {"needs": ["person:" + fake_id("p1")], "lines": [ref]}, volume=vol
    )
    plan.update_chapter(tmp_path, nid, CA, world[CA][1], {"needs": ["person:" + fake_id("p2")]}, volume=vol)  # 没涉及线
    got = {r["name"]: r["people"] for r in lines.list_lines(tmp_path, nid)}
    assert got == {"甲": [{"id": fake_id("p1"), "name": "罗兰"}], "乙": []}
    with db.session(tmp_path, nid) as s:
        assert [x["id"] for x in lines.lines_of_person(s, fake_id("p1"))] == [a["id"]]
        assert lines.lines_of_person(s, fake_id("p2")) == []


# ---- 章里的 lines 字段校验（plan 的入口） ----


def test_chapter_lines_field_is_validated_and_reads_back(tmp_path, nid, vol, world):
    a = _line(tmp_path, nid, "甲")
    chapter = world[CA][0]
    good = {"line_id": a["id"], "note": "说明", "closes_line": False}
    plan.update_chapter(tmp_path, nid, CA, chapter, {"lines": [good]}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["lines"] == [good]
    for bad, error in (
        ("x", InvalidInput),
        ([{"note": "x"}], InvalidInput),
        ([{"line_id": a["id"], "note": "", "closes_line": "是"}], InvalidInput),
        ([{"line_id": fake_id("zz"), "note": ""}], NotFound),
        ([good, good], InvalidInput),
    ):
        with pytest.raises(error):
            plan.update_chapter(tmp_path, nid, CA, chapter, {"lines": bad}, volume=vol)
    with pytest.raises(NotFound):
        plan.update_chapter(tmp_path, nid, CA, chapter, {"unit_id": fake_id("zz")}, volume=vol)


# ---- refs 的只读 line: ----


def test_line_ref_is_readable_but_never_writable(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    _record(tmp_path, nid, a, world[CA][0])
    _record(tmp_path, nid, a, state=lines.PENDING)
    ref = refs.make_ref("line", a["id"])
    assert refs.parse_ref(ref).kind == "line"
    text = refs.read_ref(tmp_path, nid, ref, {})
    assert text == "甲\n\n作用：作用\n\n原文"  # 待确认的记录不进引用
    assert refs.ref_exists(tmp_path, nid, ref, {}) and not refs.ref_exists(tmp_path, nid, "line:" + fake_id("zz"), {})
    with pytest.raises(InvalidInput):
        refs.write_ref(tmp_path, nid, ref, "改", {})
    with pytest.raises(InvalidInput):
        refs.delete_ref(tmp_path, nid, ref, {})
    with pytest.raises(InvalidInput):
        refs.parse_ref("line:../x")


# ---- 收线 / 收伏笔、主线、离场、参照线、相撞与汇流 ----


def _seed(tmp_path, nid, what="猎枪", **kw):
    """一笔已经埋下的伏笔（只有已埋的才能被收）。"""
    seed = seeds.add_seed(tmp_path, nid, what, **kw)
    with db.session(tmp_path, nid) as s:
        s.get(Seed, seed["id"]).planted = True
    return seed


def _finish(tmp_path, nid, chapter_ids):
    with db.session(tmp_path, nid) as s:
        for chapter_id in chapter_ids:
            s.get(Chapter, chapter_id).status = plan.DONE


def _row(tmp_path, nid, line):
    return next(r for r in lines.list_lines(tmp_path, nid) if r["id"] == line["id"])


def test_closing_a_seed_does_not_close_the_line(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    seed = _seed(tmp_path, nid)
    closing = _record(tmp_path, nid, line, world[CA][0], closes_seed_id=seed["id"])
    assert _open(tmp_path, nid, line)  # 收的是猎枪，不是这条线
    assert closing["entries"][0]["closes_seed"] == {"id": seed["id"], "what": "猎枪"}
    assert [x["status"] for x in seeds.list_seeds(tmp_path, nid)] == ["closed"]
    with pytest.raises(InvalidInput, match="只能收一样"):
        _record(tmp_path, nid, line, world[CA][1], closes_seed_id=seed["id"], closes_line=True)
    with pytest.raises(NotFound):
        _record(tmp_path, nid, line, world[CA][1], closes_seed_id=fake_id("zz"))
    waiting = seeds.add_seed(tmp_path, nid, "还没埋的")
    with pytest.raises(InvalidInput, match="还没埋下"):
        _record(tmp_path, nid, line, world[CA][1], closes_seed_id=waiting["id"])


def test_closing_the_line_closes_it(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    seed = _seed(tmp_path, nid)
    _record(tmp_path, nid, line, world[CA][0], closes_seed_id=seed["id"])
    assert _open(tmp_path, nid, line)
    _record(tmp_path, nid, line, world[CA][1], closes_line=True)
    assert not _open(tmp_path, nid, line)


def test_spawn_line_rejects_a_seed_closure(tmp_path, nid, world):
    line, other = _line(tmp_path, nid), _line(tmp_path, nid, "线乙")
    seed = _seed(tmp_path, nid)
    by_seed = _record(tmp_path, nid, line, world[CA][0], closes_seed_id=seed["id"])
    with pytest.raises(InvalidInput, match="只有收了这条线的节点才能开启新线"):
        lines.spawn_line(tmp_path, nid, by_seed["id"], name="新线")
    with pytest.raises(InvalidInput, match="只有收了这条线的节点才能开启新线"):
        lines.spawn_line(tmp_path, nid, by_seed["id"], line_id=other["id"])
    by_line = _record(tmp_path, nid, line, world[CA][1], closes_line=True)
    assert lines.spawn_line(tmp_path, nid, by_line["id"], name="新线")["name"] == "新线"


def test_only_one_main_line(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    lines.edit_line(tmp_path, nid, a["id"], is_main=True)
    assert (_row(tmp_path, nid, a)["is_main"], _row(tmp_path, nid, b)["is_main"]) == (True, False)
    lines.edit_line(tmp_path, nid, b["id"], is_main=True)
    assert (_row(tmp_path, nid, a)["is_main"], _row(tmp_path, nid, b)["is_main"]) == (False, True)
    c = _line(tmp_path, nid, "丙", is_main=True)  # 新建时设主线也一样
    assert [r["is_main"] for r in lines.list_lines(tmp_path, nid)] == [False, False, True]
    candidate = _line(tmp_path, nid, "候选", state=lines.PENDING, is_main=True)
    assert _row(tmp_path, nid, c)["is_main"]  # 待确认的候选线不抢主线
    lines.accept(tmp_path, nid, candidate["id"])
    assert (_row(tmp_path, nid, candidate)["is_main"], _row(tmp_path, nid, c)["is_main"]) == (False, True)
    with pytest.raises(InvalidInput):
        lines.edit_line(tmp_path, nid, a["id"], is_long="是")
    with pytest.raises(InvalidInput):
        lines.edit_line(tmp_path, nid, a["id"], main_impact="字" * 501)
    lines.edit_line(tmp_path, nid, a["id"], main_impact="拖住主角", planned_clash="第三卷撞乙", people_note="甲乙反目")
    got = _row(tmp_path, nid, a)
    assert (got["main_impact"], got["planned_clash"], got["people_note"]) == ("拖住主角", "第三卷撞乙", "甲乙反目")


def test_merge_lines_moves_seeds_and_inherits_main(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    lines.edit_line(tmp_path, nid, a["id"], is_main=True, is_long=True, main_impact="甲的影响")
    lines.edit_line(tmp_path, nid, b["id"], main_impact="乙的影响", people_note="乙的人物")
    seed = seeds.add_seed(tmp_path, nid, "猎枪", line_id=a["id"])
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    got = _row(tmp_path, nid, b)
    assert (got["is_main"], got["is_long"], got["is_reference"]) == (True, True, False)
    assert (got["main_impact"], got["people_note"]) == ("乙的影响", "乙的人物")  # 目标线有的留着
    assert [x["line_id"] for x in seeds.list_seeds(tmp_path, nid)] == [b["id"]]
    assert seeds.list_seeds(tmp_path, nid)[0]["id"] == seed["id"]  # 伏笔没丢，只是改挂了
    c, d = _line(tmp_path, nid, "丙"), _line(tmp_path, nid, "丁")
    lines.edit_line(tmp_path, nid, d["id"], planned_clash="撞乙")
    lines.merge_lines(tmp_path, nid, d["id"], c["id"])
    assert _row(tmp_path, nid, c)["planned_clash"] == "撞乙"  # 目标线空着的取被并线的


def test_merge_lines_keeps_the_seed_a_closure_points_at(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    seed = _seed(tmp_path, nid)
    _record(tmp_path, nid, a, world[CA][0], closes_seed_id=seed["id"])
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    assert _open(tmp_path, nid, b)
    assert seeds.list_seeds(tmp_path, nid)[0]["status"] == "closed"


def test_absent_chapters_counts_only_written_chapters(tmp_path, nid, world):
    extra = plan.add_planned_chapter(tmp_path, nid, CB, volume=plan.first_volume(tmp_path, nid))["id"]
    all_chapters = [*world[CA], *world[CB], extra]  # 全书 6 章
    _finish(tmp_path, nid, all_chapters)
    plan.add_planned_chapter(tmp_path, nid, CB, volume=plan.first_volume(tmp_path, nid))  # 第 7 章只是计划，不算
    x = _line(tmp_path, nid, "离场的")
    _record(tmp_path, nid, x, world[CA][1])  # 第 2 章
    long_line, reference, closed, empty = (_line(tmp_path, nid, n) for n in ("长线", "参照线", "已收", "没记录"))
    for line in (long_line, reference, closed):
        _record(tmp_path, nid, line, world[CA][1])
    lines.edit_line(tmp_path, nid, long_line["id"], is_long=True)
    lines.edit_line(tmp_path, nid, reference["id"], is_reference=True)
    _record(tmp_path, nid, closed, world[CA][1], closes_line=True)
    got = {r["name"]: r for r in lines.list_lines(tmp_path, nid)}
    assert got["离场的"]["absent_chapters"] == 4 and got["离场的"]["absent_notice"] == lines.ABSENT_NOTICE == 5
    assert [got[n]["absent_chapters"] for n in ("长线", "参照线", "已收", "没记录")] == [None] * 4
    assert lines.read_line(tmp_path, nid, x["id"])["absent_chapters"] == 4
    _finish(
        tmp_path,
        nid,
        [
            plan.read_card_chapters(tmp_path, nid, CB, statuses=("planned",), volume=plan.first_volume(tmp_path, nid))[
                0
            ]["id"]
        ],
    )
    assert _row(tmp_path, nid, x)["absent_chapters"] == 5  # 又写完一章，多一章没出现


def test_reference_line_hides_records_and_spoiler_fields_from_the_chapter(tmp_path, nid, world):
    plain, reference = _line(tmp_path, nid, "普通"), _line(tmp_path, nid, "参照")
    lines.edit_line(
        tmp_path, nid, reference["id"], is_reference=True, main_impact="影响", planned_clash="相撞", people_note="人物"
    )
    _record(tmp_path, nid, plain, world[CA][0])
    _record(tmp_path, nid, reference, world[CA][0])
    uses = [{"line_id": x["id"], "note": "写给这条线的话", "closes_line": False} for x in (plain, reference)]
    got = lines.lines_before_chapter(tmp_path, nid, world[CA][1], uses)
    assert [len(x["records"]) for x in got] == [1, 0]
    assert got[1] == {"name": "参照", "note": "写给这条线的话", "closes_line": False, "records": []}
    for item in got:
        assert not {"role", "main_impact", "planned_clash", "people_note"} & set(item)


def test_clash_and_confluence_are_relations_on_the_entry(tmp_path, nid, world):
    a, b, c = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙"), _line(tmp_path, nid, "丙")
    rec = _record(tmp_path, nid, a, world[CA][0])
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"], "clash")])
    entries = {e["line_name"]: e for e in lines.read_line(tmp_path, nid, a["id"])["records"][0]["entries"]}
    assert (entries["甲"]["relation"], entries["乙"]["relation"]) == ("", "clash")
    assert _open(tmp_path, nid, a) and _open(tmp_path, nid, b)  # 相撞：碰完各走各的，都还活着
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"],)])  # 没给关系就沿用
    assert lines.read_line(tmp_path, nid, b["id"])["records"][0]["entries"][1]["relation"] == "clash"
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"], "merge"), (c["id"],)])
    assert [e["relation"] for e in lines.read_line(tmp_path, nid, c["id"])["records"][0]["entries"]] == [
        "",
        "merge",
        "",
    ]
    with pytest.raises(InvalidInput, match="关系"):
        lines.set_entries(tmp_path, nid, rec["id"], [(a["id"], "撞")])
    lines.set_entries(tmp_path, nid, rec["id"], [(b["id"],)])  # 只剩一条线，没有相撞的对象了
    assert lines.read_line(tmp_path, nid, b["id"])["records"][0]["entries"][0]["relation"] == ""


def test_merging_a_clashing_line_into_its_partner_drops_the_self_clash(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    rec = _record(tmp_path, nid, a, world[CA][0])
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"], "clash")])
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])  # 乙不能和自己相撞
    only = lines.read_line(tmp_path, nid, b["id"])["records"][0]["entries"]
    assert [(e["line_name"], e["relation"]) for e in only] == [("乙", "")]


def test_resolve_uses_carries_the_tags_shown_next_to_the_line_name(tmp_path, nid):
    main = _line(tmp_path, nid, "主", is_main=True)
    plain = _line(tmp_path, nid, "普通")
    got = lines.resolve_uses(
        tmp_path, nid, [{"line_id": x["id"], "note": "", "closes_line": False} for x in (main, plain)]
    )
    assert [(u["name"], u["is_main"], u["is_long"], u["is_reference"]) for u in got] == [
        ("主", True, False, False),
        ("普通", False, False, False),
    ]


# ---- 节点的两个属性：埋下了什么、收了什么 ----


def test_a_line_is_closed_only_by_a_node_that_closes_the_line(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    seed = _seed(tmp_path, nid)
    _record(tmp_path, nid, line, world[CA][0])
    assert _row(tmp_path, nid, line)["open"]
    _record(tmp_path, nid, line, world[CA][1], closes_seed_id=seed["id"])
    assert _row(tmp_path, nid, line)["open"]
    _record(tmp_path, nid, line, world[CA][2], closes_line=True)
    row = _row(tmp_path, nid, line)
    assert row["open"] is False and row["recent_nodes"] == [False, False, True]


def test_closing_both_is_refused_and_only_a_line_closing_node_spawns(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    seed = _seed(tmp_path, nid)
    with pytest.raises(InvalidInput):
        _record(tmp_path, nid, line, world[CA][0], closes_seed_id=seed["id"], closes_line=True)
    plain = _record(tmp_path, nid, line, world[CA][0])
    with pytest.raises(InvalidInput, match="只有收了这条线的节点才能开启新线"):
        lines.spawn_line(tmp_path, nid, plain["id"], name="新线")
    closing = _record(tmp_path, nid, line, world[CA][1], closes_line=True)
    new = lines.spawn_line(tmp_path, nid, closing["id"], name="新线")
    [on_new] = lines.read_line(tmp_path, nid, new["id"])["records"]
    assert on_new["id"] == closing["id"] and "kind" not in on_new and on_new["closes_line"] is False


def _seed_whats(tmp_path, nid) -> set[str]:
    with db.session(tmp_path, nid) as s:
        return set(s.scalars(select(Seed.what)))


def test_deleting_a_record_takes_its_unclosed_plants_and_refuses_closed_ones(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    x = _record(tmp_path, nid, line, world[CA][0], plants=["甲"])
    lines.delete_record(tmp_path, nid, x["id"])
    assert "甲" not in _seed_whats(tmp_path, nid)
    y = _record(tmp_path, nid, line, world[CA][0], plants=["乙"])
    _record(tmp_path, nid, line, world[CA][1], closes_seed_id=y["plants"][0]["id"])
    with pytest.raises(InvalidInput, match="已经被收了"):
        lines.delete_record(tmp_path, nid, y["id"])
    assert lines.read_line(tmp_path, nid, line["id"])["records"][0]["id"] == y["id"] and "乙" in _seed_whats(
        tmp_path, nid
    )
    with pytest.raises(InvalidInput):  # 待确认的记录不能带埋下：作者认可之前不进伏笔视图
        _record(tmp_path, nid, line, world[CA][2], state=lines.PENDING, plants=["丙"])
    assert "丙" not in _seed_whats(tmp_path, nid)
    w = _line(tmp_path, nid, "要删的线")
    _record(tmp_path, nid, w, world[CA][0], plants=["丁"])
    kept = _record(tmp_path, nid, w, world[CA][1], plants=["戊"])
    _record(tmp_path, nid, line, world[CA][2], closes_seed_id=kept["plants"][0]["id"])
    lines.delete_line(tmp_path, nid, w["id"])
    whats = _seed_whats(tmp_path, nid)
    assert "丁" not in whats and "戊" in whats  # 删线不挡：被收了的留下，成了不挂线的伏笔
    with db.session(tmp_path, nid) as s:
        survivor = s.scalar(select(Seed).where(Seed.what == "戊"))
        assert (survivor.line_id, survivor.record_id, survivor.planted) == (None, None, True)


def test_editing_a_plant_uses_the_seed_check_for_its_words(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    rec = _record(tmp_path, nid, line, world[CA][0], plants=["甲"])
    plant = rec["plants"][0]
    for bad in ("   ", "长" * 501):
        with pytest.raises(InvalidInput):
            lines.set_marks(
                tmp_path, nid, rec["id"], line["id"], plants=[{"id": plant["id"], "what": bad}], closes=None
            )
    lines.set_marks(tmp_path, nid, rec["id"], line["id"], plants=[{"id": plant["id"], "what": "  甲改  "}], closes=None)
    assert lines.read_line(tmp_path, nid, line["id"])["records"][0]["plants"] == [{"id": plant["id"], "what": "甲改"}]


def test_chapters_of_a_suggested_card_have_no_label(tmp_path, nid):
    vol = plan.first_volume(tmp_path, nid)
    suggested, kept = plan.new_card_id(tmp_path, nid), plan.new_card_id(tmp_path, nid)
    before = len(_chapter_order(tmp_path, nid))
    plan.add_card(tmp_path, nid, suggested, "", "# 建议", pending=plan.PENDING_NEW, source="ai", volume=vol)
    first = plan.add_planned_chapter(tmp_path, nid, suggested, volume=vol)["id"]
    plan.add_card(tmp_path, nid, kept, "", "# 甲", volume=vol)
    second = plan.add_planned_chapter(tmp_path, nid, kept, volume=vol)["id"]
    with db.session(tmp_path, nid) as s:
        assert (lines.chapter_label(s, first), lines.chapter_label(s, second)) == ("", f"第 {before + 1} 章")


def _chapter_order(root, nid):
    with db.session(root, nid) as s:
        return lines.chapter_order(s)
