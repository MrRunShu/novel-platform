"""章页里线的标记：resolve_span 三种状态、chapter_marks、set_span，以及两个 HTTP 路由。"""

import pytest
from conftest import CAST_GUIDE, PLAN_GUIDE, fake_id
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import lines, novels, plan

CA = fake_id("carda")
BODY = "第一段，伦纳德来了。\n\n\n第二段，唐泰斯走了。\n \n第三段，没有人说话。"
SENT = "唐泰斯走了。"
THIRD = "第三段，没有人说话。"


def span_of(text, body=BODY):
    start = body.index(text)
    return start, start + len(text)


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


@pytest.fixture
def chap(tmp_path, nid, vol):
    """卡 CA 里一个写完的章，正文是 BODY（含 \\n\\n\\n 和 \\n \\n）。"""
    plan.add_card(tmp_path, nid, CA, "", "# 甲卡\n正文", volume=vol)
    return plan.add_card_chapter(tmp_path, nid, CA, "标题", BODY, volume=vol)["id"]


def _mark(tmp_path, nid, chap, name="线甲", text=SENT, span=True, **kw):
    line = next((x for x in lines.list_lines(tmp_path, nid) if x["name"] == name), None) or lines.create_line(
        tmp_path, nid, name
    )
    start, end = span_of(text) if span else (None, None)
    return lines.add_record(tmp_path, nid, line["id"], text, chapter_id=chap, start=start, end=end, **kw)


def marks(tmp_path, nid, chap, body=BODY):
    return lines.chapter_marks(tmp_path, nid, chap, body)


# ---- resolve_span ----


def test_resolve_span_ok_when_the_text_is_still_there():
    start, end = span_of(SENT)
    assert lines.resolve_span(BODY, SENT, start, end) == (start, end, "ok")
    assert BODY[start:end] == SENT


def test_resolve_span_trims_whitespace_around_the_range_before_comparing():
    start, end = span_of(THIRD)
    assert lines.resolve_span(BODY, THIRD, start - 3, end) == (start, end, "ok")  # 前面是换行、空格、换行


def test_resolve_span_relocates_when_the_body_moved_and_the_text_is_unique():
    edited = "新加的一段。\n\n" + BODY
    start, end = span_of(SENT)
    got = lines.resolve_span(edited, SENT, start, end)
    assert got[2] == "relocated" and edited[got[0] : got[1]] == SENT


def test_resolve_span_without_a_stored_position_searches_the_whole_body():
    got = lines.resolve_span(BODY, SENT, None, None)
    assert got == (*span_of(SENT), "relocated")


def test_resolve_span_is_stale_when_the_text_is_gone_or_appears_twice():
    assert lines.resolve_span(BODY, "不存在的话", 0, 5) == (None, None, "stale")
    twice = BODY + "\n\n" + SENT
    start, end = span_of(SENT)
    assert lines.resolve_span(twice, SENT, 0, 3) == (None, None, "stale")  # 位置对不上、又有两处：不猜
    assert lines.resolve_span(twice, SENT, start, end)[2] == "ok"  # 位置还对就用它
    assert lines.resolve_span(BODY, "  ", 0, 3)[2] == "stale"


def test_resolve_span_ignores_out_of_range_positions():
    assert lines.resolve_span(BODY, SENT, 0, 10**6)[2] == "relocated"
    assert lines.resolve_span(BODY, SENT, 5, 5)[2] == "relocated"


# ---- chapter_marks ----


def test_chapter_marks_lists_every_entry_with_the_line_info(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap)
    got = marks(tmp_path, nid, chap)
    assert got == [
        {
            "record_id": rec["id"],
            "line_id": rec["entries"][0]["line_id"],
            "line_name": "线甲",
            "serial": 1,
            "closes_seed": None,
            "closes_line": False,
            "plants": [],
            "text": SENT,
            "start": span_of(SENT)[0],
            "end": span_of(SENT)[1],
            "status": "ok",
        }
    ]


def test_a_record_on_two_lines_gives_one_mark_per_line_ordered_by_serial(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap, name="线乙")
    other = lines.create_line(tmp_path, nid, "线甲")  # 后建，serial 更大
    first = rec["entries"][0]["line_id"]
    lines.set_entries(tmp_path, nid, rec["id"], [(other["id"], "", None, True), (first,)])
    got = marks(tmp_path, nid, chap)
    assert [(m["line_name"], m["closes_line"], m["serial"]) for m in got] == [("线乙", False, 1), ("线甲", True, 2)]
    assert {m["record_id"] for m in got} == {rec["id"]}


def test_pending_records_and_pending_lines_are_not_marks(tmp_path, nid, chap):
    _mark(tmp_path, nid, chap, text="伦纳德来了。", state=lines.PENDING)
    pending_line = lines.create_line(tmp_path, nid, "候选线", state=lines.PENDING)
    lines.add_record(tmp_path, nid, pending_line["id"], SENT, chapter_id=chap, start=0, end=3)
    assert marks(tmp_path, nid, chap) == []


def test_records_of_other_chapters_are_not_included(tmp_path, nid, vol, chap):
    other = plan.add_card_chapter(tmp_path, nid, CA, "另一章", BODY, volume=vol)["id"]
    _mark(tmp_path, nid, other)
    assert marks(tmp_path, nid, chap) == []


def test_marks_follow_a_hand_edited_body_and_show_stale_ones(tmp_path, nid, chap):
    _mark(tmp_path, nid, chap)
    _mark(tmp_path, nid, chap, name="线乙", text="伦纳德来了。")
    edited = "插进来的一段。\n\n" + BODY.replace("伦纳德来了。", "伦纳德没来。")
    got = {m["line_name"]: m for m in marks(tmp_path, nid, chap, edited)}
    assert got["线甲"]["status"] == "relocated" and edited[got["线甲"]["start"] : got["线甲"]["end"]] == SENT
    assert got["线乙"]["status"] == "stale" and got["线乙"]["start"] is None


def test_a_record_without_a_position_is_relocated_by_text(tmp_path, nid, chap):
    _mark(tmp_path, nid, chap, span=False)
    assert marks(tmp_path, nid, chap)[0]["status"] == "relocated"


def test_no_body_means_no_marks(tmp_path, nid, chap):
    _mark(tmp_path, nid, chap)
    assert marks(tmp_path, nid, chap, "") == []
    assert marks(tmp_path, nid, chap, " \n ") == []


def test_a_deleted_chapter_leaves_no_marks_for_it(tmp_path, nid, vol, chap):
    _mark(tmp_path, nid, chap)
    plan.delete_chapter(tmp_path, nid, vol, CA, chap)
    assert marks(tmp_path, nid, chap) == []


# ---- set_span ----


def test_set_span_updates_position_and_text_together(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap)
    start, end = span_of("第二段，唐泰斯走了。")
    assert lines.set_span(tmp_path, nid, rec["id"], start, end) == {
        "start": start,
        "end": end,
        "text": "第二段，唐泰斯走了。",
    }
    stored = lines.read_line(tmp_path, nid, rec["entries"][0]["line_id"])["records"][0]
    assert (stored["start"], stored["end"], stored["text"]) == (start, end, "第二段，唐泰斯走了。")
    assert marks(tmp_path, nid, chap)[0]["status"] == "ok"


def test_set_span_trims_whitespace_and_works_across_blank_lines(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap)
    start = BODY.index("第二段")
    end = BODY.index("没有人") + 3
    got = lines.set_span(tmp_path, nid, rec["id"], start - 3, end)  # 起点往前多选了三个换行
    assert got["start"] == start and got["text"] == BODY[start:end] and "\n \n" in got["text"]


def test_set_span_rejects_bad_ranges(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap)
    for start, end in ((-1, 5), (5, 5), (6, 5), (0, len(BODY) + 1), (None, 5), (True, 5), ("0", 5)):
        with pytest.raises(InvalidInput):
            lines.set_span(tmp_path, nid, rec["id"], start, end)
    blank = BODY.index("\n \n")
    with pytest.raises(InvalidInput, match="空白"):
        lines.set_span(tmp_path, nid, rec["id"], blank, blank + 3)


def test_set_span_rejects_text_over_the_record_limit(tmp_path, nid, vol):
    long = "字" * (lines.RECORD_TEXT_MAX + 5)
    plan.add_card(tmp_path, nid, CA, "", "# 甲卡\n正文", volume=vol)
    chap = plan.add_card_chapter(tmp_path, nid, CA, "长章", long, volume=vol)["id"]
    line = lines.create_line(tmp_path, nid, "线")
    rec = lines.add_record(tmp_path, nid, line["id"], "字字", chapter_id=chap, start=0, end=2)
    with pytest.raises(InvalidInput, match="最长"):
        lines.set_span(tmp_path, nid, rec["id"], 0, len(long))
    assert lines.set_span(tmp_path, nid, rec["id"], 0, lines.RECORD_TEXT_MAX)["end"] == lines.RECORD_TEXT_MAX


def test_set_span_needs_a_chapter_that_is_done(tmp_path, nid, vol, chap):
    no_chapter = lines.add_record(tmp_path, nid, lines.create_line(tmp_path, nid, "乙")["id"], "原文")
    with pytest.raises(InvalidInput, match="归属"):
        lines.set_span(tmp_path, nid, no_chapter["id"], 0, 2)
    rec = _mark(tmp_path, nid, chap)
    plan.write_chapter_partial(tmp_path, nid, CA, "标题", BODY, chapter_id=chap, volume=vol)
    with pytest.raises(InvalidInput, match="没写完"):
        lines.set_span(tmp_path, nid, rec["id"], 0, 3)
    plan.delete_chapter(tmp_path, nid, vol, CA, chap)
    with pytest.raises(InvalidInput):  # 章被删后记录的 chapter_id 置空
        lines.set_span(tmp_path, nid, rec["id"], 0, 3)
    with pytest.raises(NotFound):
        lines.set_span(tmp_path, nid, fake_id("zzzz"), 0, 3)


def test_set_span_moves_the_record_on_every_line_it_belongs_to(tmp_path, nid, chap):
    rec = _mark(tmp_path, nid, chap)
    other = lines.create_line(tmp_path, nid, "线乙")
    lines.set_entries(tmp_path, nid, rec["id"], [(rec["entries"][0]["line_id"],), (other["id"],)])
    start, end = span_of("伦纳德来了。")
    lines.set_span(tmp_path, nid, rec["id"], start, end)
    assert {(m["start"], m["end"]) for m in marks(tmp_path, nid, chap)} == {(start, end)}


# ---- 路由 ----


@pytest.fixture
def api(tmp_path, nid, vol, chap):
    client = TestClient(create_app(Service(tmp_path, lambda: None, CAST_GUIDE, plan_guide=PLAN_GUIDE)))
    base = f"/api/novels/{nid}"
    return client, base, f"{base}/volumes/{vol}/cards/{CA}/chapters/{chap}/marks"


def test_marks_route_returns_marks_and_checks_the_chapter_belongs_to_the_card(tmp_path, nid, vol, chap, api):
    client, _, url = api
    rec = _mark(tmp_path, nid, chap)
    got = client.get(url).json()
    assert [m["record_id"] for m in got] == [rec["id"]] and got[0]["status"] == "ok"
    other_card = fake_id("cardb")
    plan.add_card(tmp_path, nid, other_card, "", "# 乙\n正文", volume=vol)
    wrong = url.replace(CA, other_card)
    assert client.get(wrong).status_code == 404


def test_marks_route_of_a_planned_chapter_is_empty(tmp_path, nid, vol, api):
    client, base, _ = api
    planned = plan.add_planned_chapter(tmp_path, nid, CA, volume=vol)["id"]
    assert client.get(f"{base}/volumes/{vol}/cards/{CA}/chapters/{planned}/marks").json() == []


def test_span_route_updates_and_reports_errors(tmp_path, nid, chap, api):
    client, base, url = api
    rec = _mark(tmp_path, nid, chap)
    start, end = span_of("伦纳德来了。")
    r = client.put(f"{base}/records/{rec['id']}/span", json={"start": start, "end": end})
    assert r.status_code == 200 and r.json()["text"] == "伦纳德来了。"
    assert client.get(url).json()[0]["start"] == start
    assert client.put(f"{base}/records/{rec['id']}/span", json={"start": 5, "end": 5}).status_code == 400
    assert client.put(f"{base}/records/{fake_id('zzzz')}/span", json={"start": 0, "end": 3}).status_code == 404
    assert client.put(f"{base}/records/{rec['id']}/span", json={"start": "a"}).status_code == 422
