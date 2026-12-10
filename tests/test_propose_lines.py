"""聊天里给卡提线（propose_lines）：校验、一个事务、不进候选线、聊天建议卡（feed）、采纳拒绝，
以及待确认明细（proposals.pending_items）和章页的 /proposals 与清理、条数共用同一个选取口径。"""

import pytest
from conftest import FakeToolChat, ai_message, chat_send, usable_tools
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_plan_card import book

from novel_platform import overview
from novel_platform.chat.agent import Page
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, db, lines, novels, plan, proposals, resources
from novel_platform.storage.models import Card


def attached(tmp_path, nid, card):
    with novels.session(tmp_path, nid) as s:
        return list(s.get(Card, card).attached_lines)


def propose(tmp_path, nid, vol, card, new_lines=(), attach=()):
    return cardplan.propose_lines(tmp_path, nid, card, list(new_lines), list(attach), volume=vol)


def line_row(tmp_path, nid, name):
    return next(x for x in lines.list_lines(tmp_path, nid) if x["name"] == name)


# ---- 存储：propose_lines ----


def test_new_lines_become_pending_lines_attached_to_the_card_and_not_candidates(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    done = propose(tmp_path, nid, vol, card, [{"name": "红祭司", "role": "查清仪式"}])
    assert done == {
        "created": ["红祭司"],
        "attached": ["红祭司"],
        "kept": [],
        "replannable": True,
    }
    row = line_row(tmp_path, nid, "红祭司")
    assert (row["state"], row["role"]) == ("pending", "查清仪式")
    assert attached(tmp_path, nid, card) == [row["id"]]
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, card).candidate_lines == []  # 重新规划只清"规划建的"，这条不能被清


def test_attach_resolves_names_and_refs_and_keeps_lines_already_attached(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    a = lines.create_line(tmp_path, nid, "甲线", "作用")
    b = lines.create_line(tmp_path, nid, "乙线", "作用")
    propose(tmp_path, nid, vol, card, attach=["甲线"])
    done = propose(tmp_path, nid, vol, card, attach=["甲线", f"line:{b['id']}"])
    assert done["kept"] == ["甲线"]  # 已挂着：不重复挂
    assert done["attached"] == ["乙线"]
    assert attached(tmp_path, nid, card) == [a["id"], b["id"]]


def test_attach_takes_plain_names_and_stores_ids(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    main = lines.create_line(tmp_path, nid, "主线", "作用")
    other = lines.create_line(tmp_path, nid, "另一条线", "作用")
    done = propose(tmp_path, nid, vol, card, attach=["主线", f"line:{other['id']}"])
    assert done["attached"] == ["主线", "另一条线"]
    assert plan.read_card(tmp_path, nid, card, volume=vol)["attached_lines"] == [main["id"], other["id"]]
    with pytest.raises(InvalidInput):
        propose(tmp_path, nid, vol, card, attach=[{"line": "主线", "kind": "伏笔"}])


@pytest.mark.parametrize(
    ("new_lines", "attach", "message"),
    [
        ([{"name": "", "role": "x"}], [], "线名不能为空"),
        ([{"name": "已有线", "role": "x"}], [], "已有一条叫「已有线」"),  # 重名：已确认的
        ([{"name": "候选线", "role": "x"}], [], "已有一条叫「候选线」"),  # 重名：待确认的也算
        ([{"name": "新线", "role": "x"}, {"name": "新线", "role": "y"}], [], "已有一条叫「新线」"),  # 同一次调用里重名
        ([], ["不存在"], "没有已确认的线「不存在」"),
        ([], ["候选线"], "没有已确认的线「候选线」"),  # 待确认的线不能 attach
        ([], [{"line": "已有线"}], "attach 的每一项"),
        ([{"name": "x" * 61, "role": ""}], [], "线名"),
    ],
)
def test_bad_proposals_are_refused_and_change_nothing(tmp_path, new_lines, attach, message):
    _, nid, vol, card, _ = book(tmp_path)
    lines.create_line(tmp_path, nid, "已有线", "作用")
    lines.create_line(tmp_path, nid, "候选线", "作用", state="pending")
    before = lines.list_lines(tmp_path, nid)
    with pytest.raises(InvalidInput, match=message):
        # 前一条合格、后一条不合格：整个调用都不能留下痕迹
        propose(tmp_path, nid, vol, card, [{"name": "先建的", "role": "x"}, *new_lines], attach)
    assert lines.list_lines(tmp_path, nid) == before and attached(tmp_path, nid, card) == []


def test_an_empty_proposal_is_refused(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    with pytest.raises(InvalidInput, match="至少要给一条"):
        propose(tmp_path, nid, vol, card)


def test_propose_needs_the_card_to_be_in_that_volume(tmp_path):
    _, nid, vol, _, _ = book(tmp_path)
    with pytest.raises(NotFound):
        propose(tmp_path, nid, vol, plan.new_card_id(tmp_path, nid), [{"name": "新线", "role": ""}])


def test_replannable_is_false_once_the_card_has_a_written_chapter(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    assert propose(tmp_path, nid, vol, card, [{"name": "甲", "role": ""}])["replannable"] is True
    with db.session(tmp_path, nid) as s:
        from novel_platform.storage.models import Chapter

        s.scalars(select(Chapter).where(Chapter.card_id == card)).first().status = plan.DONE
    assert propose(tmp_path, nid, vol, card, [{"name": "乙", "role": ""}])["replannable"] is False


def test_chat_proposed_lines_survive_a_replan_and_stay_out_of_the_planning_input(tmp_path):
    from conftest import plan_reply

    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3), plan_reply(3)])
    propose(tmp_path, nid, vol, card, [{"name": "聊出来的线", "role": "作用"}])
    svc.plan_card_chapters(nid, vol, card)
    user = fake.calls[0][1]
    assert "聊出来的线" not in user  # 待确认的线不进规划输入：线库里的线、用户指定要推进的线两处都不含
    svc.plan_card_chapters(nid, vol, card)  # 再规划一次：清的是"上次规划建的"候选线
    assert line_row(tmp_path, nid, "聊出来的线")["state"] == "pending"
    assert attached(tmp_path, nid, card) == [line_row(tmp_path, nid, "聊出来的线")["id"]]


# ---- 聊天工具 ----


def tools_of(svc, nid, scope):
    return {t.name: t for t in usable_tools(svc.chat._tool_context(nid, Page(scope)))}


def test_the_tool_exists_only_in_card_chats(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    assert "propose_lines" in tools_of(svc, nid, f"card:{card}")
    assert "propose_lines" not in tools_of(svc, nid, f"volume:{vol}")
    assert "propose_lines" not in tools_of(svc, nid, "world")


def test_the_tool_reports_what_was_done_and_tells_the_model_not_to_call_it_adopted(tmp_path):
    svc, nid, _, card, _ = book(tmp_path)
    lines.create_line(tmp_path, nid, "旧线", "作用")
    tool = tools_of(svc, nid, f"card:{card}")["propose_lines"]
    text, events = tool.func(
        summary="引入红祭司",
        new_lines=[{"name": "红祭司", "role": "查清仪式"}],
        attach=["旧线"],
    )
    assert (
        "红祭司" in text
        and "已挂到这张卡：红祭司、旧线" in text
        and "重新规划" in text
        and "不要说已经加入线库" in text
    )
    assert events[0]["event"] == "proposed"
    again, _ = tool.func(summary="x", attach=["旧线"])
    assert "本来就挂在这张卡上：旧线" in again
    bad, events = tool.func(summary="x", new_lines=[{"name": "红祭司", "role": ""}])
    assert bad.startswith("失败，库里什么都没改：没提成：") and events == []


def test_the_tool_text_says_so_when_the_card_cannot_be_replanned(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    with db.session(tmp_path, nid) as s:
        from novel_platform.storage.models import Chapter

        s.get(Chapter, chapter["id"]).status = plan.DONE
    text, _ = tools_of(svc, nid, f"card:{card}")["propose_lines"].func(
        summary="x", new_lines=[{"name": "甲", "role": ""}]
    )
    assert "不能重新规划" in text


def test_a_fake_model_can_drive_the_tool_through_a_real_chat(tmp_path):
    call = ("propose_lines", {"summary": "引入红祭司", "new_lines": [{"name": "红祭司", "role": "查清仪式"}]})
    model = FakeToolChat(script=[ai_message("", call), ai_message("提了一条线。")])
    svc, nid, _, card, _ = book(tmp_path, model=model)
    events = list(chat_send(svc, nid, f"card:{card}", "这一章要引入红祭司这条线"))
    assert "proposed" in [e["event"] for e in events]
    assert line_row(tmp_path, nid, "红祭司")["state"] == "pending"
    assert attached(tmp_path, nid, card) == [line_row(tmp_path, nid, "红祭司")["id"]]


# ---- 聊天建议卡（feed）、采纳、拒绝 ----


def test_feed_lists_attached_pending_lines_and_adopting_or_rejecting_goes_through_pending(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    propose(tmp_path, nid, vol, card, [{"name": "甲", "role": "作用甲"}, {"name": "乙", "role": "作用乙"}])
    client = TestClient(create_app(svc))
    feed = [i for i in client.get(f"/api/novels/{nid}/volumes/{vol}/suggestions").json() if i["kind"] == "lines"]
    assert [(i["name"], i["one_line"], i["card_id"], i["target"]) for i in feed] == [
        ("甲", "作用甲", card, "card"),
        ("乙", "作用乙", card, "card"),
    ]
    assert all("act" not in i for i in feed)
    a, b = (line_row(tmp_path, nid, n)["id"] for n in "甲乙")
    assert [i["key"] for i in feed] == [a, b]
    base = f"/api/novels/{nid}/pending"
    assert client.post(f"{base}/{a}/accept").json() == {"ok": True}
    assert client.post(f"{base}/{b}/reject").json() == {"ok": True}
    assert not [i for i in overview.suggestion_feed(tmp_path, nid, vol) if i["kind"] == "lines"]
    assert line_row(tmp_path, nid, "甲")["state"] == ""  # 采纳：成了线库里的线，仍挂在卡上
    assert attached(tmp_path, nid, card) == [a]  # 拒绝：线和引用都清掉
    assert client.post(f"{base}/{a}/accept").status_code == 400  # 重复采纳


def test_a_pending_lines_role_can_be_edited_before_adopting(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    propose(tmp_path, nid, vol, card, [{"name": "甲", "role": "作用甲"}])
    a = line_row(tmp_path, nid, "甲")["id"]
    client = TestClient(create_app(svc))
    assert client.put(f"/api/novels/{nid}/lines/{a}", json={"role": "改后的作用"}).json() == {"ok": True}
    assert [i["one_line"] for i in overview.suggestion_feed(tmp_path, nid, vol) if i["kind"] == "lines"] == [
        "改后的作用"
    ]
    assert client.post(f"/api/novels/{nid}/pending/{a}/accept").json() == {"ok": True}
    row = line_row(tmp_path, nid, "甲")
    assert (row["state"], row["role"]) == ("", "改后的作用")


def test_card_detail_tells_attached_pending_lines_from_unattached_candidates_and_reject_unattaches(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    propose(tmp_path, nid, vol, card, [{"name": "甲", "role": "作用甲"}])
    cand = lines.create_line(tmp_path, nid, "规划候选", "作用", state="pending")
    with db.session(tmp_path, nid) as s:
        s.get(Card, card).candidate_lines = [cand["id"]]
    client = TestClient(create_app(svc))
    detail = client.get(f"/api/novels/{nid}/volumes/{vol}/cards/{card}").json()
    a = line_row(tmp_path, nid, "甲")["id"]
    assert {l["name"]: l["attached"] for l in detail["pending_lines"]} == {"甲": True, "规划候选": False}
    assert detail["attached_lines"] == [a]
    client.post(f"/api/novels/{nid}/pending/{a}/reject")
    detail = client.get(f"/api/novels/{nid}/volumes/{vol}/cards/{card}").json()
    assert detail["attached_lines"] == [] and [l["name"] for l in detail["pending_lines"]] == ["规划候选"]


def test_candidate_lines_from_planning_are_not_in_the_chat_feed(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    cand = lines.create_line(tmp_path, nid, "规划候选", "作用", state="pending")
    with db.session(tmp_path, nid) as s:
        s.get(Card, card).candidate_lines = [cand["id"]]
    assert not [i for i in overview.suggestion_feed(tmp_path, nid, vol) if i["kind"] == "lines"]
    assert [l["name"] for l in cardplan.pending_lines(tmp_path, nid, card, volume=vol)] == ["规划候选"]  # 控制台里有


# ---- 待确认明细：和 drop_proposals、pending_counts 同一口径 ----


def pending_world(tmp_path, nid, vol, card):
    """一张卡、两章：各有待确认的记录、资源变化和新线候选；另一张卡也有一条，不该混进来。"""
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    ch1, ch2 = (
        c["id"] for c in plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)
    )
    with db.session(tmp_path, nid) as s:
        from novel_platform.storage.models import Chapter, Faction, Person

        s.add(Faction(id="fac000000001", position=1, name="小队"))
        s.add(Person(id="per000000001", faction_id="fac000000001", position=1, name="罗兰"))
        for chapter in (ch1, ch2):
            s.get(Chapter, chapter).status = plan.DONE
    confirmed = lines.create_line(tmp_path, nid, "旧线", "作用")
    cand = lines.create_line(tmp_path, nid, "新线", "新线的作用", state="pending")
    lines.add_record(tmp_path, nid, confirmed["id"], "原文一", card_id=card, chapter_id=ch1, state="pending")
    lines.add_record(tmp_path, nid, cand["id"], "原文二", card_id=card, chapter_id=ch2, state="pending")
    res = resources.add_resource(tmp_path, nid, "per000000001", "怀表", state="pending")
    resources.add_change(tmp_path, nid, res["id"], "获得", card_id=card, chapter_id=ch1, state="pending")
    return ch1, ch2, cand, res


def test_pending_items_describe_lines_records_and_resource_changes_by_chapter(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    ch1, ch2, cand, res = pending_world(tmp_path, nid, vol, card)
    first = cardplan.chapter_pending_items(tmp_path, nid, card, ch1, volume=vol)
    assert [(i["kind"], i["name"], i["tag"], i["text"]) for i in first] == [
        ("record", "旧线", "", "原文一"),
        ("resource", "罗兰 · 怀表", "获得", "持有"),
    ]
    assert first[1]["id"] == res["id"]  # 新资源还待确认：采纳、拒绝认资源，变化跟着走
    second = cardplan.chapter_pending_items(tmp_path, nid, card, ch2, volume=vol)
    assert [(i["kind"], i["name"], i["text"]) for i in second] == [
        ("line", "新线", "新线的作用"),
        ("record", "新线", "原文二"),
    ]
    assert second[0]["id"] == cand["id"]
    with pytest.raises(NotFound):
        cardplan.chapter_pending_items(tmp_path, nid, card, "nosuchchap00", volume=vol)


def test_items_counts_and_cleanup_agree_on_what_belongs_to_a_chapter(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    ch1, ch2, _, _ = pending_world(tmp_path, nid, vol, card)
    with novels.session(tmp_path, nid) as s:
        every = proposals.pending_items(s, [], card)
        assert proposals.pending_counts(s, card) == {
            k: sum(i["kind"] == kind for i in every)
            for k, kind in (("records", "record"), ("resources", "resource"), ("lines", "line"))
        }
        ids_in_ch2 = {i["id"] for i in proposals.pending_items(s, [ch2])}
    resources.clear_chapter_proposals(tmp_path, nid, ch2)  # 重写第 2 章：它名下的待确认东西清掉
    with novels.session(tmp_path, nid) as s:
        left = {i["id"] for i in proposals.pending_items(s, [], card)}
        assert not ids_in_ch2 & left  # 明细里属于第 2 章的，清理都清了
        assert [i["name"] for i in proposals.pending_items(s, [ch1])] == ["旧线", "罗兰 · 怀表"]  # 第 1 章的没动


def test_card_proposals_route_carries_items_and_the_chapter_route_filters_one_chapter(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    ch1, ch2, _, _ = pending_world(tmp_path, nid, vol, card)
    client = TestClient(create_app(svc))
    base = f"/api/novels/{nid}/volumes/{vol}/cards/{card}"
    got = client.get(f"{base}/proposals").json()
    assert (got["records"], got["resources"], got["lines"]) == (2, 1, 1) and len(got["items"]) == 4
    assert len(client.get(f"{base}/chapters/{ch1}/proposals").json()) == 2
    assert len(client.get(f"{base}/chapters/{ch2}/proposals").json()) == 2
    assert client.get(f"{base}/chapters/nosuchchap00/proposals").status_code == 404
    detail = client.get(base).json()
    assert [l["name"] for l in detail["pending_lines"]] == ["新线"]  # 卡详情带着，控制台一次取到


def test_a_record_on_several_lines_is_listed_once(tmp_path):
    _, nid, vol, card, _ = book(tmp_path)
    ch1, *_ = pending_world(tmp_path, nid, vol, card)
    a, b = lines.create_line(tmp_path, nid, "丙", ""), lines.create_line(tmp_path, nid, "丁", "")
    rec = lines.add_record(tmp_path, nid, a["id"], "汇流的原文", card_id=card, chapter_id=ch1, state="pending")
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"],)])
    items = cardplan.chapter_pending_items(tmp_path, nid, card, ch1, volume=vol)
    assert [i["id"] for i in items].count(rec["id"]) == 1
    assert cardplan.pending_proposals(tmp_path, nid, card, volume=vol)["records"] == 3
