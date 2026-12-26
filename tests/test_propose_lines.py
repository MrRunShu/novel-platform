"""聊天里加一条故事线、采纳拒绝，
以及待确认明细（proposals.pending_items）和章页的 /proposals 与清理、条数共用同一个选取口径。"""

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, chat_tools
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import NotFound
from novel_platform.service import Service
from novel_platform.storage import card_proposals, cardstore, chapterstore, db, lines, novels, proposals
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card


def book(tmp_path, responses=(), model=None):
    model = model or FakeChat(responses=list(responses))
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = builders.volume(tmp_path, nid)
    return svc, nid, vol, builders.card(tmp_path, nid, vol, body="# 入山\n\n主角入山拜师"), model


def attached(tmp_path, nid, card):
    with novels.session(tmp_path, nid) as s:
        return list(s.get(Card, card).attached_lines)


def propose(tmp_path, nid, card, name, role):
    """一条等他点头、挂在这张卡上的新线。"""
    line = lines.create_line(tmp_path, nid, name, role, state="pending")
    cardstore.set_card_console(tmp_path, nid, card, {"attached_lines": [line["id"]]})


def line_row(tmp_path, nid, name):
    return next(x for x in lines.list_lines(tmp_path, nid) if x["name"] == name)


# ---- 聊天里加一条线 ----


def test_a_line_asked_for_in_chat_waits_for_his_nod(tmp_path):
    svc, nid, *_ = book(tmp_path)
    save = chat_tools(svc, nid, "lines")["save_setting"].func
    text, [proposed] = save(target="故事线", cells={"name": "红祭司", "role": "查清仪式"}, summary="加一条线")
    assert proposed["event"] == "proposed" and "点头才算数" in text
    row = line_row(tmp_path, nid, "红祭司")
    assert (row["state"], row["role"]) == ("pending", "查清仪式")
    again, events = save(target="故事线", cells={"name": "红祭司"}, summary="又一条")
    assert again.startswith("失败，库里什么都没改") and events == []


# ---- 采纳、拒绝 ----


def test_a_pending_lines_role_can_be_edited_before_adopting(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)
    propose(tmp_path, nid, card, "甲", "作用甲")
    a = line_row(tmp_path, nid, "甲")["id"]
    client = TestClient(create_app(svc))
    assert client.put(f"/api/novels/{nid}/lines/{a}", json={"role": "改后的作用"}).json() == {"ok": True}
    [waiting] = client.get(f"/api/novels/{nid}/inbox", params={"card": card}).json()
    assert [(x["name"], x["text"]) for x in waiting["groups"][0]["items"]] == [("甲", "改后的作用")]
    assert client.post(f"/api/novels/{nid}/pending/{a}/accept").json()["change_id"]
    row = line_row(tmp_path, nid, "甲")
    assert (row["state"], row["role"]) == ("", "改后的作用")


def test_card_detail_tells_attached_pending_lines_from_unattached_candidates_and_reject_unattaches(tmp_path):
    svc, nid, _, card, _ = book(tmp_path)
    propose(tmp_path, nid, card, "甲", "作用甲")
    cand = lines.create_line(tmp_path, nid, "写完后提的", "作用", state="pending")
    lines.add_record(tmp_path, nid, cand["id"], "正文里的一句", card_id=card, state="pending")
    client = TestClient(create_app(svc))
    detail = client.get(f"/api/novels/{nid}/cards/{card}").json()
    a = line_row(tmp_path, nid, "甲")["id"]
    assert {l["name"]: l["attached"] for l in detail["pending_lines"]} == {"甲": True, "写完后提的": False}
    assert detail["attached_lines"] == [a]
    client.post(f"/api/novels/{nid}/pending/{a}/reject")
    detail = client.get(f"/api/novels/{nid}/cards/{card}").json()
    assert detail["attached_lines"] == [] and [l["name"] for l in detail["pending_lines"]] == ["写完后提的"]


# ---- 待确认明细：和 drop_proposals、pending_counts 同一口径 ----


def pending_world(tmp_path, nid, card):
    """一张卡、两章：各有待确认的记录、设定变化和新线候选；另一张卡也有一条，不该混进来。"""
    builders.planned_chapter(tmp_path, nid, card)
    builders.planned_chapter(tmp_path, nid, card)
    ch1, ch2 = (
        c["id"] for c in chapterstore.read_card_chapters(tmp_path, nid, card, statuses=chapterstore.CHAPTER_STATUSES)
    )
    with db.session(tmp_path, nid) as s:
        from novel_platform.storage.models import Chapter

        for chapter in (ch1, ch2):
            s.get(Chapter, chapter).status = chapterstore.DONE
    confirmed = lines.create_line(tmp_path, nid, "旧线", "作用")
    cand = lines.create_line(tmp_path, nid, "新线", "新线的作用", state="pending")
    lines.add_record(tmp_path, nid, confirmed["id"], "原文一", card_id=card, chapter_id=ch1, state="pending")
    lines.add_record(tmp_path, nid, cand["id"], "原文二", card_id=card, chapter_id=ch2, state="pending")
    who = builders.person(tmp_path, nid, "罗兰")
    item = builders.change(tmp_path, nid, who, fields.RESOURCE, "怀表", ch1, pending=True)
    return ch1, ch2, cand, item


def test_pending_items_describe_lines_records_and_setting_changes_by_chapter(tmp_path):
    _, nid, _, card, _ = book(tmp_path)
    ch1, ch2, cand, _ = pending_world(tmp_path, nid, card)
    first = card_proposals.chapter_pending_items(tmp_path, nid, card, ch1)
    assert [(i["kind"], i["name"], i["tag"], i["text"]) for i in first] == [
        ("record", "旧线", "", "原文一"),
        ("setting", "罗兰 · 怀表", "资源", "持有"),
    ]
    second = card_proposals.chapter_pending_items(tmp_path, nid, card, ch2)
    assert [(i["kind"], i["name"], i["text"]) for i in second] == [
        ("line", "新线", "新线的作用"),
        ("record", "新线", "原文二"),
    ]
    assert second[0]["id"] == cand["id"]
    with pytest.raises(NotFound):
        card_proposals.chapter_pending_items(tmp_path, nid, card, "nosuchchap00")


def test_items_counts_and_cleanup_agree_on_what_belongs_to_a_chapter(tmp_path):
    _, nid, _, card, _ = book(tmp_path)
    ch1, ch2, _, _ = pending_world(tmp_path, nid, card)
    with novels.session(tmp_path, nid) as s:
        every = proposals.pending_items(s, [], card)
        assert proposals.pending_counts(s, card) == {
            k: sum(i["kind"] == kind for i in every)
            for k, kind in (("records", "record"), ("settings", "setting"), ("lines", "line"))
        }
        ids_in_ch2 = {i["id"] for i in proposals.pending_items(s, [ch2])}
    with novels.session(tmp_path, nid) as s:
        proposals.drop_proposals(s, [ch2])  # 重写第 2 章：它名下的待确认东西清掉
        left = {i["id"] for i in proposals.pending_items(s, [], card)}
        assert not ids_in_ch2 & left  # 明细里属于第 2 章的，清理都清了
        assert [i["name"] for i in proposals.pending_items(s, [ch1])] == ["旧线", "罗兰 · 怀表"]  # 第 1 章的没动


def test_card_proposals_route_carries_items_and_the_chapter_route_filters_one_chapter(tmp_path):
    svc, nid, _, card, _ = book(tmp_path)
    ch1, ch2, _, _ = pending_world(tmp_path, nid, card)
    client = TestClient(create_app(svc))
    base = f"/api/novels/{nid}/cards/{card}"
    got = client.get(f"{base}/proposals").json()
    assert (got["records"], got["settings"], got["lines"]) == (2, 1, 1) and len(got["items"]) == 4
    assert len(client.get(f"{base}/chapters/{ch1}/proposals").json()) == 2
    assert len(client.get(f"{base}/chapters/{ch2}/proposals").json()) == 2
    assert client.get(f"{base}/chapters/nosuchchap00/proposals").status_code == 404
    detail = client.get(base).json()
    assert [l["name"] for l in detail["pending_lines"]] == ["新线"]  # 卡详情带着，控制台一次取到


def test_a_record_on_several_lines_is_listed_once(tmp_path):
    _, nid, _, card, _ = book(tmp_path)
    ch1, *_ = pending_world(tmp_path, nid, card)
    a, b = lines.create_line(tmp_path, nid, "丙", ""), lines.create_line(tmp_path, nid, "丁", "")
    rec = lines.add_record(tmp_path, nid, a["id"], "汇流的原文", card_id=card, chapter_id=ch1, state="pending")
    lines.set_entries(tmp_path, nid, rec["id"], [(a["id"],), (b["id"],)])
    items = card_proposals.chapter_pending_items(tmp_path, nid, card, ch1)
    assert [i["id"] for i in items].count(rec["id"]) == 1
    assert card_proposals.pending_proposals(tmp_path, nid, card)["records"] == 3
