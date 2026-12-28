"""作者在页面上做完一件事，AI 主动回他一次：改了要求、处理完一次审核、处理完一批待确认的设定。模型一律是假的。"""

import builders
import pytest
from conftest import ai_message, chat_session, raised, reviewed
from review_kit import Book
from test_api_chat import _sse
from test_api_opening import Page
from test_page_edits import Desk

from novel_platform.storage import characters, entries, kinds, page_edits, setting_changes, setting_edit


def _respond(http, nid, sid, why="requirements", status=200, scope="lines", review_id=""):
    body = {"page_scope": scope, "why": why, "review_id": review_id}
    with http.stream("POST", f"/api/novels/{nid}/chat/{sid}/respond", json=body) as got:
        assert got.status_code == status, got.read()
        return _sse(got) if status == 200 else got.read()


def _desk(tmp_path, *script):
    desk = Desk(tmp_path, script)
    return desk, chat_session(desk.svc, desk.nid)


# ---- 我的要求 ----


def test_two_requirements_get_one_reply_and_both_are_read(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("明白：他怕水，结尾在海边。"))
    desk.want("主角怕水")
    desk.want("结尾要在海边")
    events = _respond(desk.http, desk.nid, sid)
    assert events[0] == ("notice", events[0][1]) and events[-1] == ("done", {"pending": False})
    shown = {k: v for k, v in events[0][1].items() if k != "uuid"}
    assert shown == {"why": "requirements", "count": 2, "text": "你加了 2 条要求", "review_id": ""}
    text = desk.sent()
    assert "主角怕水" in text and "结尾要在海边" in text and "## 作者说的话" not in text and "你加了 2 条要求" in text
    assert desk.edits()["unread"] == 0
    assert _respond(desk.http, desk.nid, sid, status=204) == b""  # 同一批只回一次
    told = desk.call("GET", f"/chat/{sid}")["messages"]
    assert told == [
        {"role": "notice", **events[0][1]},
        {"role": "assistant", "uuid": told[1]["uuid"], "text": "明白：他怕水，结尾在海边。"},
    ]


def test_what_was_done_is_counted_by_kind(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("好。"), ai_message("好。"))
    one, two = desk.want("主角怕水"), desk.want("结尾要在海边")
    _respond(desk.http, desk.nid, sid)
    desk.call("PUT", f"/requirements/{one}", {"text": "主角怕火"})
    desk.call("DELETE", f"/requirements/{two}")
    desk.want("不写感情线")
    assert _respond(desk.http, desk.nid, sid)[0][1]["text"] == "你加了 1 条、改了 1 条、删了 1 条要求"


def test_changing_a_setting_gets_no_reply_of_its_own(tmp_path):
    desk, sid = _desk(tmp_path)
    desk.entry()
    for why in ("requirements", "settings"):
        _respond(desk.http, desk.nid, sid, why, status=204)
    assert desk.edits()["unread"] == 1 and desk.model.seen == []


def test_what_he_says_first_takes_them_along(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("好。"))
    desk.want("主角怕水")
    desk.say()
    _respond(desk.http, desk.nid, sid, status=204)


def test_a_failed_reply_leaves_them_unread_and_trying_again_adds_no_row(tmp_path):
    desk, sid = _desk(tmp_path)
    desk.want("主角怕水")
    assert _respond(desk.http, desk.nid, sid)[-1][0] == "error"
    assert desk.edits()["unread"] == 1
    desk.model.script = [*[None] * desk.model.i, ai_message("明白。")]
    assert _respond(desk.http, desk.nid, sid)[-1][0] == "done"
    assert [x["role"] for x in desk.call("GET", f"/chat/{sid}")["messages"]] == ["notice", "assistant"]
    assert desk.edits()["unread"] == 0


def test_busy_is_a_conflict_and_nothing_is_lost(tmp_path):
    asked = {"title": "什么出身？", "options": [{"text": "孤儿"}, {"text": "贵族"}]}
    desk, sid = _desk(tmp_path, ai_message("", ("ask_user", asked)))
    desk.want("主角怕水")
    with builders.busy_card(desk.svc, desk.nid, desk.card):
        _respond(desk.http, desk.nid, sid, status=409)
    assert desk.edits()["unread"] == 1
    desk.say()
    desk.want("结尾要在海边")
    _respond(desk.http, desk.nid, sid, status=409)  # 停着一张问题卡
    assert desk.call("GET", f"/chat/{sid}")["pending"]["title"] == "什么出身？"


def test_bad_requests_are_refused(tmp_path):
    desk, sid = _desk(tmp_path)
    _respond(desk.http, desk.nid, sid, "别的", status=422)
    _respond(desk.http, desk.nid, sid, "review", status=404, review_id="abcdefghijkl")
    _respond(desk.http, desk.nid, "abcdefghijkl", status=404)


def test_the_ai_can_only_propose(tmp_path):
    name = "白塔"
    calls = [
        ("save_setting", {"target": "地点", "cells": {"name": name}, "summary": "加白塔"}),
        ("save_setting", {"target": "种类", "cells": {"name": "歌谣"}, "summary": "加种类"}),
        ("edit_content", {"ref": "card:x", "new_text": "改了", "summary": "改卡"}),
        ("plan_stage", {}),
    ]
    desk, sid = _desk(tmp_path, ai_message("", *calls), ai_message("提了一条。"))
    calls[0][1]["target"] = next(x["name"] for x in desk.call("GET", "/world")["kinds"])
    desk.want("要有一座塔")
    before = desk.call("GET", f"/cards/{desk.card}")
    events = [name for name, _ in _respond(desk.http, desk.nid, sid)]
    assert "proposed" in events and "changed" not in events and "started" not in events
    [made] = desk.call("GET", "/world")["entries"]
    assert made["name"] == name and desk.call("GET", f"/cards/{desk.card}") == before
    assert "歌谣" not in [x["name"] for x in desk.call("GET", "/world")["kinds"]]
    assert [x["id"][:8] for x in desk.call("GET", "/inbox") if x["id"].startswith("pending:")] == ["pending:"]


def test_it_can_be_taken_back_and_forked_like_a_sentence(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("明白。"))
    desk.want("主角怕水")
    row = _respond(desk.http, desk.nid, sid)[0][1]["uuid"]
    assert desk.call("POST", f"/chat/{sid}/fork", {"uuid": row})["id"] != sid
    desk.call("POST", f"/chat/{sid}/rewind", {"uuid": row})
    assert desk.call("GET", f"/chat/{sid}")["messages"] == [] and desk.edits()["unread"] == 1


def test_searching_what_was_said_does_not_find_it(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("明白。"))
    desk.want("主角怕水")
    _respond(desk.http, desk.nid, sid)
    assert desk.http.get(f"/api/novels/{desk.nid}/chat-sessions/search", params={"q": "你加了"}).json() == []


def test_the_question_the_opening_is_asking_is_not_answered(tmp_path):
    page = Page(tmp_path)
    page.say("想写一个撑船人的故事")
    asked, form = page.opening["card"], [x for x in page.call("GET", "inbox") if x["id"].startswith("open:")]
    assert asked and form
    page.post("requirements", side="want", text="主角怕水")
    sid = page.svc.chat.create_session(page.nid, started_on="world")["id"]
    events = _respond(page.http, page.nid, sid, scope="world")
    assert events[0][0] == "notice" and events[-1][0] == "done"
    page.settle()
    assert page.opening["card"] == asked
    assert [x for x in page.call("GET", "inbox") if x["id"].startswith("open:")] == form
    assert page.call("GET", "edits")["unread"] == 0


# ---- 一次审核 ----


@pytest.fixture
def b(tmp_path):
    big = [raised(1, "没有变化", how="加一处转折"), raised(1, "收得太急", how="多写两句")]
    return Book(tmp_path, stage_review=reviewed(big=big))


def test_the_last_decision_of_a_review_gets_one_reply_with_every_opinion(b):
    chapter = b.write("一", ends_stage=True)
    [review] = b.reviews()
    sid = chat_session(b.svc, b.nid)
    first, second = b.items("issue:")

    def respond(status=200):
        return _respond(b.client, b.nid, sid, "review", status, review_id=review["id"])

    respond(204)  # 一条都没定
    b.act(first, "ignore", text="就要这么平")
    respond(204)  # 还有一条
    now = b.paragraph(chapter, 0)
    body = {"edits": [{"chapter_id": chapter, "index": 0, "before": now, "value": "船家把刀扔进了河。"}]}
    b.call("PUT", f"/cards/{b.card}/paragraphs", body)
    b.act(second, "line")
    b.model.refill("好，第一条照旧。")
    events = respond()
    assert events[0][1]["text"] == "你处理完了第 1 章的审核" and events[0][1]["count"] == 2
    text = b.model.calls[-1][1]
    assert "没有变化（建议：加一处转折） → 他不改" in text and "收得太急（建议：多写两句） → 他留作故事线" in text
    assert "他自己改了正文" in text and now in text and "船家把刀扔进了河。" in text and "就要这么平" in text
    respond(204)


def test_a_half_done_review_rides_along_with_his_next_sentence(b):
    b.write("一", ends_stage=True)
    [review] = b.reviews()
    first, second = b.items("issue:")
    b.act(first, "ignore")
    b.model.refill("好。", "都定了。")
    sid = chat_session(b.svc, b.nid)
    list(b.svc.chat.send(b.nid, sid, "lines", "先聊别的"))
    text = b.model.calls[-1][1]
    assert "没有变化" in text and "他不改" in text and "收得太急（建议：多写两句） → 他还没定" in text
    b.act(second, "ignore")  # 剩下的定完了，再回一次
    assert _respond(b.client, b.nid, sid, "review", review_id=review["id"])[-1][0] == "done"


def test_suggestions_left_alone_do_not_hold_the_reply_back(tmp_path):
    big = [raised(1, "没有变化"), raised(1, "缺一章", op="加一章", 写什么="渡口的夜")]
    b = Book(tmp_path, stage_review=reviewed(big=big))
    b.write("一", ends_stage=True)
    [review] = b.reviews()
    b.act(b.items("issue:")[0], "ignore")
    assert [x["kind"] for x in b.items("map:")] == ["tip"]
    b.model.refill("好。")
    assert (
        _respond(b.client, b.nid, chat_session(b.svc, b.nid), "review", review_id=review["id"])[0][1]["why"] == "review"
    )
    assert "加一章：渡口的夜 → 他还没定" in b.model.calls[-1][1]


# ---- 一批待确认的设定 ----


def _pending(desk, *names):
    return [
        desk.do(lambda s, n=n: entries.create(s, kinds.PLACE, n, intro=f"{n}的样子", source="ai", pending=True))
        for n in names
    ]


def test_settings_he_kept_as_they_are_get_no_reply(tmp_path):
    desk, sid = _desk(tmp_path)
    ids = _pending(desk, "灰河镇", "白塔")
    desk.call("POST", "/world/decide", {"verb": "accept", "refs": [f"entry:{i}" for i in ids]})
    _respond(desk.http, desk.nid, sid, "settings", status=204)
    assert desk.model.seen == []


def test_settings_with_some_dropped_or_changed_get_one(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("好。"))
    keep, drop, change = _pending(desk, "灰河镇", "白塔", "渡口")
    desk.call("PUT", f"/world/entries/{change}", {"one": "一个废弃的渡口"})
    desk.call("POST", "/world/decide", {"verb": "reject", "refs": [f"entry:{drop}"]})
    _respond(desk.http, desk.nid, sid, "settings", status=204)  # 灰河镇还没定
    [item] = [x for x in desk.call("GET", "/inbox") if x["id"].startswith("pending:")]
    desk.call("POST", f"/inbox/{item['id']}/act", {"key": "yes"})
    events = _respond(desk.http, desk.nid, sid, "settings")
    assert events[0][1]["text"] == "你处理完了待确认的设定：留下 1 样，改了 1 样，删了 1 样"
    text = desk.sent()
    assert (
        "- 留下：灰河镇：灰河镇的样子" in text
        and "他删掉了（世界观 · 地点），原来写的是：「白塔」：白塔的样子" in text
        and "一个废弃的渡口" in text
    )
    _respond(desk.http, desk.nid, sid, "settings", status=204)
    assert keep and desk.do(lambda s: setting_edit.waiting(s)) == {}


def _hero(desk, pending=True):
    """AI 写的主角：同一件事写在能力里，身份那段话里又带了一句。"""
    cells = {"tier": "主角", "intro": "撑船的人", "identity": "渡口长大，练过剑术，刚满一级。", "source": "ai"}
    who = desk.do(lambda s: characters.create(s, "林默", pending=True, **cells))
    first = {"value": "剑术一级", "pending": True}
    item = desk.do(lambda s: characters.add_item(s, who, "能力", "剑术", setting_changes.OPENING, **first))
    if not pending:  # 早就点过头了
        desk.do(lambda s: setting_edit.accept(s, who, item))
    return who, item


def _whole_hero_is_there(text):
    assert "## 这几样现在的样子" in text and "身份和经历：渡口长大，练过剑术，刚满一级。" in text
    assert "看他不要的那件事在别处还有没有留着" in text


def test_dropping_one_thing_the_ai_wrote_brings_what_it_was_and_the_whole_person(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("身份里还留着。"))
    _hero(desk)
    [item] = [x for x in desk.call("GET", "/inbox") if x["id"].startswith("pending:")]
    listed = [x for g in item["groups"] for x in g["items"]]
    keep = [x["id"] for x in listed if "剑术一级" not in x["text"]]
    assert len(keep) == len(listed) - 1
    desk.call("POST", f"/inbox/{item['id']}/act", {"key": "yes", "picks": keep})
    assert "删了 1 样" in _respond(desk.http, desk.nid, sid, "settings")[0][1]["text"]
    text = desk.sent()
    assert "- 不要：林默 · 能力「剑术」：剑术一级" in text
    _whole_hero_is_there(text)


def test_refusing_one_cell_says_what_was_in_it(tmp_path):
    desk, _ = _desk(tmp_path, ai_message("好。"))
    who, _ = _hero(desk)
    [item] = [x for x in desk.call("GET", "/inbox") if x["id"].startswith("pending:")]
    keep = [x["id"] for g in item["groups"] for x in g["items"] if x["id"] != f"{who}.identity"]
    desk.call("POST", f"/inbox/{item['id']}/act", {"key": "yes", "picks": keep})
    desk.say()  # 随他的话带去也写清
    assert "- 不要：林默 · 身份和经历：渡口长大，练过剑术，刚满一级。" in desk.sent()


def test_deleting_one_thing_on_the_person_page_gets_a_reply_too(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("身份里还留着。"))
    who, item = _hero(desk, pending=False)
    _pending(desk, "灰河镇")  # 别的还没定，不用等它
    [person] = desk.call("GET", "/world")["people"]
    assert [x["id"] for x in person["items"]] == [item]
    desk.call("PUT", f"/world/people/{who}", {"items": [], "items_seen": [item]})
    assert _respond(desk.http, desk.nid, sid, "settings")[0][1]["text"] == "你删了 AI 写的 1 样设定"
    text = desk.sent()
    assert "- 能力「剑术」：剑术一级" in text
    _whole_hero_is_there(text)
    _respond(desk.http, desk.nid, sid, "settings", status=204)


def test_deleting_a_rule_or_a_cell_the_ai_wrote_counts_as_well(tmp_path):
    desk, sid = _desk(tmp_path, ai_message("好。"))
    [town] = _pending(desk, "灰河镇")
    desk.do(lambda s: setting_edit.accept(s, town))
    desk.call("PUT", f"/world/entries/{town}", {"one": ""})
    assert _respond(desk.http, desk.nid, sid, "settings")[0][1]["count"] == 1
    assert "- 介绍：灰河镇的样子" in desk.sent() or "- 灰河镇的样子" in desk.sent()


def test_deleting_his_own_gets_none(tmp_path):
    desk, sid = _desk(tmp_path)
    who = desk.call("POST", "/world/people", {"name": "小满", "items": [{"column": "ability", "name": "唱歌"}]})["id"]
    [person] = desk.call("GET", "/world")["people"]
    page_edits.mark_read(desk.root, desk.nid, desk.one()["changes"], "一")
    desk.call("PUT", f"/world/people/{who}", {"items": [], "items_seen": [x["id"] for x in person["items"]]})
    desk.call("DELETE", f"/world/entries/{desk.entry()}")
    _respond(desk.http, desk.nid, sid, "settings", status=204)


def test_settings_while_the_opening_goes_on_get_none(tmp_path):
    page = Page(tmp_path)
    page.say("想写一个撑船人的故事")
    [entry] = [
        builders.do(
            page.svc.root, page.nid, lambda s: entries.create(s, kinds.PLACE, "白塔", source="ai", pending=True)
        )
    ]
    page.post("world/decide", verb="reject", refs=[f"entry:{entry}"])
    sid = page.svc.chat.create_session(page.nid, started_on="world")["id"]
    _respond(page.http, page.nid, sid, "settings", status=204, scope="world")
