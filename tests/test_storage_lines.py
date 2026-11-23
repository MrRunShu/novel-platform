"""storage/lines.py：线与记录——没完/已收、汇流、并入、开启新线、serial、删线清引用、待确认；plan 里章的 lines 校验；refs 的 line:。"""

import pytest
from conftest import fake_id
from sqlalchemy import select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import db, lines, novels, plan, refs
from novel_platform.storage.models import Book, Card, Chapter, Faction, LineEntry, LineRecord, Person, Unit, Volume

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


def _record(tmp_path, nid, line, kind, chapter=None, **kw):
    return lines.add_record(tmp_path, nid, line["id"], kind, f"{kind}原文", chapter_id=chapter, **kw)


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


def test_a_line_is_open_until_a_confirmed_closure_exists(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    assert _open(tmp_path, nid, line)  # 没有任何记录也算没完
    _record(tmp_path, nid, line, "伏笔", world[CA][0])
    _record(tmp_path, nid, line, "进展", world[CA][1])
    assert _open(tmp_path, nid, line)
    _record(tmp_path, nid, line, "收束", world[CA][2], state="pending")
    assert _open(tmp_path, nid, line)  # 待确认的收束不算
    closing = _record(tmp_path, nid, line, "收束", world[CB][0])
    assert not _open(tmp_path, nid, line)
    lines.delete_record(tmp_path, nid, closing["id"])
    assert _open(tmp_path, nid, line)  # 收束删了又是没完


def test_pending_records_do_not_count_and_pending_lines_are_never_open(tmp_path, nid, world):
    line = _line(tmp_path, nid)
    _record(tmp_path, nid, line, "伏笔", world[CA][0])
    pending = _record(tmp_path, nid, line, "进展", world[CA][2], state="pending")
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
    late = _record(tmp_path, nid, line, "收束", world[CB][1])  # 先建后面的：顺序看位置，不看创建先后
    early = _record(tmp_path, nid, line, "伏笔", world[CA][0])
    mid = _record(tmp_path, nid, line, "进展", world[CA][2], state="pending")
    got = lines.read_line(tmp_path, nid, line["id"])
    assert [r["id"] for r in got["records"]] == [early["id"], mid["id"], late["id"]]
    # 全书 5 章：A1 A2 A3 B1 B2；A1→B2 之间隔了 A2 A3 B1 三章；待确认的不参与
    assert [r["gap"] for r in got["records"]] == [None, None, 3]
    assert [r["kind"] for r in got["records"]] == ["伏笔", "进展", "收束"]
    assert got["records"][0]["card_name"] == "甲卡" and got["records"][2]["card_no"] == 2


def test_record_keeps_its_place_after_chapter_and_card_are_deleted(tmp_path, nid, vol, world):
    line = _line(tmp_path, nid)
    first = _record(tmp_path, nid, line, "伏笔", world[CA][1], start=3, end=9)
    second = _record(tmp_path, nid, line, "进展", world[CB][0])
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
        {"kind": "怪"},
        {"text": ""},
        {"start": 1},
        {"start": 5, "end": 5},
        {"start": -1, "end": 3},
        {"start": "1", "end": 3},
        {"state": "x"},
    ):
        args = {"kind": "伏笔", "text": "原文", **kwargs}
        with pytest.raises(InvalidInput):
            lines.add_record(tmp_path, nid, line["id"], args.pop("kind"), args.pop("text"), **args)
    with pytest.raises(NotFound):
        lines.add_record(tmp_path, nid, line["id"], "伏笔", "原文", chapter_id=fake_id("zz"))
    with pytest.raises(InvalidInput):
        lines.add_record(tmp_path, nid, line["id"], "伏笔", "原文", chapter_id=ch, card_id=CB)  # 章不属于这张卡
    with pytest.raises(NotFound):
        lines.add_record(tmp_path, nid, fake_id("zz"), "伏笔", "原文")
    free = lines.add_record(tmp_path, nid, line["id"], "伏笔", "手写的", card_id=CA)  # 只给卡也行
    assert (free["card_id"], free["chap_no"], free["card_name"]) == (CA, 0, "甲卡")


# ---- 汇流、移动、删除 ----


def test_confluence_puts_one_record_on_several_lines_with_their_own_kinds(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    rec = _record(tmp_path, nid, a, "进展", world[CA][0])
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"], "进展"), (b["id"], "伏笔")])
    on_a = lines.read_line(tmp_path, nid, a["id"])["records"][0]
    on_b = lines.read_line(tmp_path, nid, b["id"])["records"][0]
    assert (on_a["kind"], on_b["kind"]) == ("进展", "伏笔")
    assert [(e["line_name"], e["kind"]) for e in on_a["also_in"]] == [("乙", "伏笔")]
    assert [r["record_count"] for r in lines.list_lines(tmp_path, nid)] == [1, 1]
    # 移到别的线、改种类也是 set_entries
    lines.set_entries(tmp_path, nid, rec["id"], [(b["id"], "收束")])
    assert lines.read_line(tmp_path, nid, a["id"])["records"] == []
    assert lines.read_line(tmp_path, nid, b["id"])["records"][0]["kind"] == "收束"


def test_set_entries_validates(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    rec = _record(tmp_path, nid, a, "伏笔")
    for bad in ([], [(a["id"], "伏笔"), (a["id"], "进展")], [(a["id"], "怪")]):
        with pytest.raises(InvalidInput):
            lines.set_entries(tmp_path, nid, rec["id"], bad)
    with pytest.raises(NotFound):
        lines.set_entries(tmp_path, nid, rec["id"], [(fake_id("zz"), "伏笔")])
    with pytest.raises(NotFound):
        lines.set_entries(tmp_path, nid, fake_id("zz"), [(a["id"], "伏笔")])
    assert lines.read_line(tmp_path, nid, a["id"])["records"][0]["kind"] == "伏笔"  # 失败不改


def test_delete_record_from_one_line_or_everywhere(tmp_path, nid):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    rec = _record(tmp_path, nid, a, "进展")
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"], "进展"), (b["id"], "进展")])
    lines.delete_record(tmp_path, nid, rec["id"], line_id=a["id"])  # 还在乙上：只拿掉甲上的
    assert lines.read_line(tmp_path, nid, a["id"])["records"] == []
    assert len(lines.read_line(tmp_path, nid, b["id"])["records"]) == 1
    lines.delete_record(tmp_path, nid, rec["id"], line_id=b["id"])  # 只剩这一条线：整条删
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, rec["id"]) is None
    with pytest.raises(NotFound):
        lines.delete_record(tmp_path, nid, rec["id"])


# ---- 开启新线 ----


def test_only_a_closure_can_open_a_new_line_and_the_origin_is_remembered(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    hint = _record(tmp_path, nid, a, "伏笔", world[CA][0])
    with pytest.raises(InvalidInput):
        _line(tmp_path, nid, "新", opened_by_record=hint["id"])
    end = _record(tmp_path, nid, a, "收束", world[CA][1])
    b = _line(tmp_path, nid, "新", opened_by_record=end["id"])
    lines.set_entries(tmp_path, nid, end["id"], [(a["id"], "收束"), (b["id"], "伏笔")])  # 余波也是新线上的伏笔
    got = lines.read_line(tmp_path, nid, b["id"])
    assert [(e["line_name"], e["kind"]) for e in got["opened_by"]] == [("甲", "收束")]
    assert got["records"][0]["kind"] == "伏笔" and got["open"] is True
    lines.delete_record(tmp_path, nid, end["id"])  # 来历的记录没了：新线留着，只是不再知道来历
    after = lines.read_line(tmp_path, nid, b["id"])
    assert after["opened_by_record"] is None and after["opened_by"] is None


# ---- 并入 ----


def test_merge_moves_records_keeps_the_targets_kind_on_duplicates_and_drops_the_source(tmp_path, nid, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    only_a = _record(tmp_path, nid, a, "伏笔", world[CA][0])
    both = _record(tmp_path, nid, a, "进展", world[CA][1])
    lines.set_entries(tmp_path, nid, both["id"], [(a["id"], "进展"), (b["id"], "收束")])
    only_b = _record(tmp_path, nid, b, "进展", world[CA][2])
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    got = {r["id"]: r["kind"] for r in lines.read_line(tmp_path, nid, b["id"])["records"]}
    assert got == {only_a["id"]: "伏笔", both["id"]: "收束", only_b["id"]: "进展"}
    assert [r["name"] for r in lines.list_lines(tmp_path, nid)] == ["乙"]
    with pytest.raises(InvalidInput):
        lines.merge_lines(tmp_path, nid, b["id"], b["id"])
    with pytest.raises(NotFound):
        lines.merge_lines(tmp_path, nid, a["id"], b["id"])


def test_merge_repoints_references_to_the_target_line_without_duplicates(tmp_path, nid, vol, world):
    a, b, c = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙"), _line(tmp_path, nid, "丙")

    def ref(line, kind="伏笔"):
        return {"line_id": line["id"], "kind": kind, "note": ""}

    plan.update_chapter(tmp_path, nid, CA, world[CA][0], {"lines": [ref(a)]}, volume=vol)  # 只指着被并入的线
    plan.update_chapter(tmp_path, nid, CA, world[CA][1], {"lines": [ref(a), ref(b, "进展"), ref(c)]}, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.add(Unit(id=fake_id("u1"), card_id=CA, position=1, lines=[ref(a)]))
        card = s.get(Card, CA)
        card.attached_lines, card.candidate_lines = [ref(a)], [a["id"], b["id"]]
        s.get(Volume, vol).line_ids = [a["id"]]
    lines.merge_lines(tmp_path, nid, a["id"], b["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(Chapter, world[CA][0]).lines == [ref(b)]  # 改指并入的线，种类和说明留着
        assert s.get(Chapter, world[CA][1]).lines == [ref(b, "进展"), ref(c)]  # 已经指着它的就只留它自己那项
        assert s.get(Unit, fake_id("u1")).lines == [ref(b)]
        card = s.get(Card, CA)
        assert card.attached_lines == [ref(b)] and card.candidate_lines == [b["id"]]
        assert s.get(Volume, vol).line_ids == [b["id"]]


# ---- 删线：只属于它的记录一起走，汇流的留下，引用都清掉 ----


def test_delete_line_removes_exclusive_records_keeps_shared_ones_and_purges_refs(tmp_path, nid, vol, world):
    a, b = _line(tmp_path, nid, "甲"), _line(tmp_path, nid, "乙")
    mine = _record(tmp_path, nid, a, "伏笔", world[CA][0])
    shared = _record(tmp_path, nid, a, "进展", world[CA][1])
    lines.set_entries(tmp_path, nid, shared["id"], [(a["id"], "进展"), (b["id"], "进展")])
    ref_a = {"line_id": a["id"], "kind": "伏笔", "note": ""}
    ref_b = {"line_id": b["id"], "kind": "进展", "note": ""}
    plan.update_chapter(tmp_path, nid, CA, world[CA][0], {"lines": [ref_a, ref_b]}, volume=vol)
    with db.session(tmp_path, nid) as s:
        s.add(Unit(id=fake_id("u1"), card_id=CA, position=1, lines=[ref_a, ref_b]))
        card = s.get(Card, CA)
        card.attached_lines, card.candidate_lines = [ref_a, ref_b], [a["id"], b["id"]]
        s.get(Volume, vol).line_ids = [a["id"], b["id"]]
    lines.delete_line(tmp_path, nid, a["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, mine["id"]) is None and s.get(LineRecord, shared["id"]) is not None
        assert s.scalars(select(LineEntry.line_id)).all() == [b["id"]]
        assert s.get(Chapter, world[CA][0]).lines == [ref_b]
        assert s.get(Unit, fake_id("u1")).lines == [ref_b]
        card = s.get(Card, CA)
        assert (card.attached_lines, card.candidate_lines) == ([ref_b], [b["id"]])
        assert s.get(Volume, vol).line_ids == [b["id"]]


# ---- 待确认 ----


def test_accept_and_reject_pending_records_and_lines(tmp_path, nid, vol, world):
    cand = _line(tmp_path, nid, "候选", state=lines.PENDING)
    rec = _record(tmp_path, nid, cand, "伏笔", world[CA][0], state=lines.PENDING)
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
    kept = _record(tmp_path, nid, other, "伏笔", state=lines.PENDING)
    with db.session(tmp_path, nid) as s:
        s.get(Card, CA).candidate_lines = [cand["id"], other["id"]]
    lines.reject(tmp_path, nid, other["id"])
    with db.session(tmp_path, nid) as s:
        assert s.get(LineRecord, kept["id"]) is None  # 候选线连它名下待确认的记录一起走
        assert s.get(Card, CA).candidate_lines == [cand["id"]]  # 引用也清了
    extra = _record(tmp_path, nid, cand, "进展", state=lines.PENDING)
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
    ref = {"line_id": a["id"], "kind": "伏笔", "note": ""}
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
    good = {"line_id": a["id"], "kind": "进展", "note": "说明"}
    plan.update_chapter(tmp_path, nid, CA, chapter, {"lines": [good]}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["lines"] == [good]
    for bad, error in (
        ("x", InvalidInput),
        ([{"kind": "进展"}], InvalidInput),
        ([{"line_id": a["id"], "kind": "怪"}], InvalidInput),
        ([{"line_id": fake_id("zz"), "kind": "进展"}], NotFound),
        ([good, good], InvalidInput),
    ):
        with pytest.raises(error):
            plan.update_chapter(tmp_path, nid, CA, chapter, {"lines": bad}, volume=vol)
    with pytest.raises(NotFound):
        plan.update_chapter(tmp_path, nid, CA, chapter, {"unit_id": fake_id("zz")}, volume=vol)


# ---- refs 的只读 line: ----


def test_line_ref_is_readable_but_never_writable(tmp_path, nid, world):
    a = _line(tmp_path, nid, "甲")
    _record(tmp_path, nid, a, "伏笔", world[CA][0])
    _record(tmp_path, nid, a, "进展", state=lines.PENDING)
    ref = refs.make_ref("line", a["id"])
    assert refs.parse_ref(ref).kind == "line"
    text = refs.read_ref(tmp_path, nid, ref, {})
    assert text == "甲\n\n作用：作用\n\n伏笔：伏笔原文"  # 待确认的记录不进引用
    assert refs.ref_exists(tmp_path, nid, ref, {}) and not refs.ref_exists(tmp_path, nid, "line:" + fake_id("zz"), {})
    with pytest.raises(InvalidInput):
        refs.write_ref(tmp_path, nid, ref, "改", {})
    with pytest.raises(InvalidInput):
        refs.delete_ref(tmp_path, nid, ref, {})
    with pytest.raises(InvalidInput):
        refs.parse_ref("line:../x")
