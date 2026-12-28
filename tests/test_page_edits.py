"""最近的改动：作者在页面上改过的算几处、怎么说、怎么一起撤，AI 读到了哪些。模型一律是假的。"""

import json
import sqlite3
import time
from contextlib import closing

import builders
import pytest
from conftest import FakeToolChat, ai_message, chat_session
from fake_models import FakeModels
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, ToolMessage
from skill_kit import NoSkills
from sqlalchemy import text as sql

from novel_platform.app import create_app
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.service import Service
from novel_platform.storage import (
    changes,
    characters,
    db,
    entries,
    kinds,
    lines,
    novels,
    page_edits,
    route,
    setting_changes,
    setting_edit,
)
from novel_platform.storage.models import PageEdit
from novel_platform.userskills import roles

EMPTY = {"unread": 0, "total": 0, "last_batch": [], "items": []}


class Desk:
    """一本书和它的接口，像页面一样改；script 是聊天假模型的回复。"""

    def __init__(self, root, script=()):
        self.root = root
        self.model = FakeToolChat(script=list(script))
        self.svc = Service(root, FakeModels(lambda: self.model))
        self.http = TestClient(create_app(self.svc))
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid, body="# 夜奔\n\n## 核心\n他要连夜离开。")

    def call(self, method, path, body=None, status=200):
        got = self.http.request(method, f"/api/novels/{self.nid}{path}", json=body)
        assert got.status_code == status, got.text
        return got.json()

    def edits(self):
        return self.call("GET", "/edits")

    def one(self):
        [item] = self.edits()["items"]
        return item

    def told(self):
        """没读的 [(kind, text)]，旧的在前。"""
        return [(x["kind"], x["text"]) for x in self.edits()["items"][::-1] if not x["read"]]

    def want(self, text):
        return self.call("POST", "/requirements", {"side": "want", "text": text})["id"]

    def entry(self, name="灰河镇", one="一座靠河的小镇", **more):
        kind = self.call("GET", "/world")["kinds"][0]["id"]
        return self.call("POST", "/world/entries", {"kind_id": kind, "name": name, "one": one, **more})["id"]

    def undo(self, item, status=200, **body):
        return self.call("POST", f"/edits/{item['id']}/undo", body or {"confirm": False}, status)

    def say(self, text="接着聊", **more):
        return list(self.svc.chat.send(self.nid, chat_session(self.svc, self.nid), "lines", text, **more))

    def sent(self):
        """最近一次发给聊天模型的、他这一轮的内容。"""
        return next(m for m in reversed(self.model.seen[-1]) if isinstance(m, HumanMessage)).content

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


# ---- 怎样算一处 ----


def test_a_new_book_has_nothing_and_a_requirement_is_one(desk):
    assert desk.edits() == EMPTY
    note = desk.want("主角怕水")
    item = desk.one()
    assert {k: item[k] for k in ("kind", "text", "before", "where", "ref", "read", "direct", "by_ai")} == {
        "kind": "add", "text": "主角怕水", "before": "", "where": "世界观 · 我的要求", "ref": f"requirement:{note}",
        "read": False, "direct": False, "by_ai": False,
    }  # fmt: skip
    assert (desk.edits()["unread"], desk.edits()["total"]) == (1, 1)


def test_three_edits_in_a_row_are_one_and_undo_goes_back_to_the_first(desk):
    note = desk.do(lambda s: _note(s, "主角怕水"))
    for text in ("主角怕火", "主角怕高", "主角怕黑"):
        desk.call("PUT", f"/requirements/{note}", {"text": text})
    item = desk.one()
    assert (item["kind"], item["text"], item["before"], len(item["changes"])) == ("edit", "主角怕黑", "主角怕水", 3)
    assert desk.undo(item) == {"done": True, "lost": [], "kept": []}
    assert desk.edits() == EMPTY
    assert [x["text"] for x in desk.call("GET", "/world")["requirements"]["want"]] == ["主角怕水"]


def _note(s, text):
    from novel_platform.storage import author_notes

    return author_notes.add(s, author_notes.WANT, text).id


def test_added_then_changed_is_still_an_addition_and_added_then_removed_is_nothing(desk):
    note = desk.want("主角怕水")
    desk.call("PUT", f"/requirements/{note}", {"text": "主角怕火"})
    assert desk.told() == [("add", "主角怕火")]
    desk.call("DELETE", f"/requirements/{note}")
    assert desk.edits() == EMPTY


def test_changing_it_back_by_hand_is_nothing(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="一座小镇"))
    desk.call("PUT", f"/world/entries/{entry}", {"one": "一座大镇"})
    assert desk.told() == [("edit", "灰河镇：一座大镇")] and desk.one()["before"] == "一座小镇"
    desk.call("PUT", f"/world/entries/{entry}", {"one": "一座小镇"})
    assert desk.edits() == EMPTY


def test_undone_is_gone_and_redone_is_back(desk):
    desk.want("主角怕水")
    [change] = desk.one()["changes"]
    desk.call("POST", f"/changes/{change}/undo")
    assert desk.edits() == EMPTY
    desk.call("POST", f"/changes/{change}/redo")
    assert desk.told() == [("add", "主角怕水")]


def test_touched_again_after_it_was_read_is_another_one(desk):
    note = desk.want("主角怕水")
    page_edits.mark_read(desk.root, desk.nid, desk.one()["changes"], "一")
    desk.call("PUT", f"/requirements/{note}", {"text": "主角怕火"})
    now = desk.edits()
    assert [(x["kind"], x["text"], x["before"], x["read"]) for x in now["items"]] == [
        ("edit", "主角怕火", "主角怕水", False),
        ("add", "主角怕水", "", True),
    ]
    assert (now["unread"], now["total"], now["last_batch"]) == (1, 2, [now["items"][1]["id"]])
    desk.call("DELETE", f"/requirements/{note}")  # 读过了再删：不抵消
    assert desk.told() == [("del", "主角怕水")]
    assert desk.edits()["items"][0]["ref"] == f"requirement:{note}" and not desk.edits()["items"][0]["by_ai"]


def test_a_setting_the_ai_wrote_can_be_deleted_and_brought_back(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="一座小镇", source="ai", pending=True))
    desk.call("DELETE", f"/world/entries/{entry}")
    item = desk.one()
    assert (item["kind"], item["text"]) == ("del", "灰河镇：一座小镇") and item["ref"] == f"kind:{kinds.PLACE}"
    assert item["by_ai"]
    assert desk.undo(item)["done"] and desk.edits() == EMPTY
    assert [x["name"] for x in desk.call("GET", "/world")["entries"]] == ["灰河镇"]


def test_who_wrote_what_he_deleted(desk):
    mine, theirs = (
        desk.do(lambda s, n=n, by=by: entries.create(s, kinds.PLACE, n, source=by))
        for n, by in (("甲镇", "self"), ("乙镇", "ai"))
    )
    other = desk.do(lambda s: entries.create(s, kinds.PLACE, "丙镇", source="ai"))
    desk.call("PUT", f"/world/entries/{other}", {"one": "改了一下"})  # 改不算删
    for entry in (mine, theirs):
        desk.call("DELETE", f"/world/entries/{entry}")
    assert [(x["text"], x["by_ai"]) for x in desk.edits()["items"][::-1]] == [
        ("丙镇：改了一下", False),
        ("甲镇", False),
        ("乙镇", True),
    ]


def test_taking_one_thing_off_a_person_says_what_it_was(desk):
    who = desk.do(lambda s: characters.create(s, "林默", intro="撑船的人", source="ai"))
    for name in ("剑术", "水性"):
        first = {"value": f"{name}一级"}
        desk.do(lambda s, n=name, f=first: characters.add_item(s, who, "能力", n, setting_changes.OPENING, **f))
    [person] = desk.call("GET", "/world")["people"]
    items = [x for x in person["items"] if x["name"] != "剑术一级"]
    desk.call("PUT", f"/world/people/{who}", {"items": items, "items_seen": [x["id"] for x in person["items"]]})
    item = desk.one()
    assert (item["kind"], item["text"], item["before"]) == ("edit", "林默：去掉了能力「剑术」：剑术一级", "")
    assert desk.undo(item)["done"] and len(desk.call("GET", "/world")["people"][0]["items"]) == 2


def test_answering_seeing_and_chatting_do_not_count(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", source="ai", pending=True))
    desk.call("POST", "/world/decide", {"verb": "accept", "refs": [f"entry:{entry}"]})
    other = desk.do(lambda s: entries.create(s, kinds.PLACE, "白河镇", source="ai", pending=True))
    [item] = [x for x in desk.call("GET", "/inbox") if x["id"].startswith("pending:")]
    desk.call("POST", f"/inbox/{item['id']}/act", {"key": "no"})
    desk.call("POST", "/volumes", {"premise": "他要出海"})
    assert other and [x["where"] for x in desk.edits()["items"]] == ["卷「未命名的卷」 · 卷纲"]


def test_what_the_ai_changes_in_a_chat_does_not_count(tmp_path):
    cells = {"target": "地点", "cells": {"name": "灰河镇"}, "summary": "加了灰河镇"}
    desk = Desk(tmp_path, [ai_message("", ("save_setting", cells)), ai_message("加好了。")])
    cells["target"] = desk.call("GET", "/world")["kinds"][0]["name"]
    assert "changed" in [x["event"] for x in desk.say("加一个灰河镇")]
    assert desk.edits() == EMPTY


def test_a_card_gone_without_a_trace_takes_its_edits_along(desk):
    desk.call("PUT", f"/cards/{desk.card}", {"scenes": ["桥上告别"]})
    assert desk.told() == [("edit", "桥上告别")]
    desk.call("DELETE", f"/cards/{desk.card}")
    assert desk.edits() == EMPTY


# ---- 每一种写入口 ----


def test_every_kind_of_edit_says_what_and_where(desk):
    d = desk
    world = d.call("GET", "/world")
    kind = d.call("POST", "/world/kinds", {"name": "歌谣", "lead": "流传的歌"})["id"]
    town = d.entry()
    d.call("PUT", f"/world/entries/{town}", {"rules": ["天黑以后不能过桥"]})
    who = d.call("POST", "/world/people", {"name": "林默", "one": "一个撑船的人"})["id"]
    other = d.call("POST", "/world/people", {"name": "小满", "one": "爱唱歌"})["id"]
    d.call("POST", "/world/relations", {"person_id": who, "to": other, "now": "把她当妹妹"})
    d.call("PUT", "/world/tags", {"tags": ["玄幻", "修炼", "热血"]})
    d.call("PUT", f"/cards/{d.card}/console", {"core": "他要在天亮前过河。"})
    stage = d.call("POST", f"/cards/{d.card}/stages", {"premise": "先过河，再进城"})["id"]
    d.call("PUT", f"/stages/{stage}", {"goal": "把货送过河"})
    step = d.call("POST", f"/cards/{d.card}/steps", {"event": "桥断了"})["id"]
    d.call("PUT", f"/cards/{d.card}/steps/{step}", {"choice": "游过去"})
    line = d.call("POST", "/lines", {"name": "旧案", "intro": "查清父亲的死"})["id"]
    chapter = builders.chapter(d.root, d.nid, d.card, body="他过了河。\n\n天亮了。")
    seed = d.call("POST", "/seeds", {"text": "墙上的猎枪", "chapter_no": 1})["id"]
    todo = d.call("POST", f"/cards/{d.card}/chapters", {"title": "进城", "story": "他混进了城门"})["id"]
    volume = d.call("POST", "/volumes", {"premise": "他要出海"})["id"]
    d.call("PUT", f"/volumes/{volume}", {"ending": "他看见了海"})
    items = {x["ref"]: x for x in d.edits()["items"]}
    said = [(x["kind"], x["where"], x["text"], x["ref"]) for x in d.edits()["items"][::-1]]
    place = next(x["name"] for x in world["kinds"])
    assert said == [
        ("add", "世界观 · 种类", "歌谣：装什么：流传的歌", f"kind:{kind}"),
        ("add", f"世界观 · {place}", "灰河镇：一座靠河的小镇；规则：天黑以后不能过桥", f"entry:{town}"),
        ("add", "世界观 · 人物", "小满：爱唱歌", f"person:{other}"),
        ("add", "世界观 · 人物", "林默：一个撑船的人；和小满的关系：把她当妹妹", f"person:{who}"),
        ("edit", "世界观 · 流派和基调", "玄幻、修炼、热血", "page:world"),
        ("edit", "故事卡「夜奔」 · 卡纲", "他要在天亮前过河。", f"card:{d.card}"),
        ("add", "故事卡「夜奔」 · 阶段", "梗概：先过河，再进城；把货送过河", f"stage:{stage}"),
        ("add", "故事卡「夜奔」 · 路线图", "桥断了；选择：游过去", f"step:{step}"),
        ("add", "故事线", "旧案：查清父亲的死", f"line:{line}"),
        ("add", "伏笔", "墙上的猎枪", f"seed:{seed}"),
        ("add", "故事卡「夜奔」 · 第 2 章 · 章纲", "进城：章纲：他混进了城门", f"chapter:{todo}"),
        ("add", "卷「未命名的卷」 · 卷纲", "本卷梗概：他要出海", f"volume:{volume}"),
        ("add", "卷「未命名的卷」 · 完结条件", "他看见了海", f"volume:{volume}"),
    ]
    assert not any(x["direct"] for x in items.values()) and d.edits()["unread"] == 13
    assert chapter


def test_a_power_system_is_told_by_the_lines_that_changed(desk):
    made = desk.call("PUT", "/world/systems", {"name": "修行", "text": "一步一步往上", "layers": [], "items": []})
    assert desk.told() == [("add", "修行：一步一步往上")]
    page_edits.mark_read(desk.root, desk.nid, desk.one()["changes"], "一")
    desk.call("PUT", "/world/systems", _system(made))
    item = desk.edits()["items"][0]
    assert (item["kind"], item["ref"], item["where"]) == ("edit", f"system:{made['id']}", "世界观 · 力量体系")
    assert "一天一层" in item["text"] and "一步一步往上" in item["before"]
    desk.call("DELETE", f"/world/systems/{made['id']}")
    assert [x for x, _ in desk.told()] == ["del"]


def _system(made):
    return {k: v for k, v in made.items() if k != "change_id"} | {"text": "一天一层"}


# ---- 直接改好的 ----


def test_wording_in_a_chapter_is_listed_and_undone_but_not_told(tmp_path):
    desk = Desk(tmp_path, [ai_message("好。")])
    chapter = builders.chapter(desk.root, desk.nid, desk.card, body="他过了河。\n\n天亮了。")

    def edit(index, before, value):
        body = {"edits": [{"chapter_id": chapter, "index": index, "before": before, "value": value}]}
        desk.call("PUT", f"/cards/{desk.card}/paragraphs", body)

    edit(0, "他过了河。", "他游过了河。")
    edit(0, "他游过了河。", "他走过了桥。")
    edit(1, "天亮了。", "天还黑着。")
    now = desk.edits()
    assert (now["unread"], now["total"]) == (0, 2)  # 同一段接着改两次是一处，另一段是另一处
    assert [(x["text"], x["before"], x["direct"], x["read"]) for x in now["items"]] == [
        ("天还黑着。", "天亮了。", True, True),
        ("他走过了桥。", "他过了河。", True, True),
    ]
    assert (
        now["items"][0]["where"] == "故事卡「夜奔」 · 第 1 章 · 正文" and now["items"][0]["ref"] == f"chapter:{chapter}"
    )
    desk.say()
    assert "他走过了桥" not in desk.sent() and "他刚才在左边改了" not in desk.sent()
    assert [x["name"] for x in desk.undo(now["items"][1])["lost"]] == ["第 1 章 · 章（夜奔）"]  # 后来又改过这一章：先问
    assert desk.undo(now["items"][0])["done"] and desk.undo(now["items"][1])["done"]
    assert desk.call("GET", f"/chapters/{chapter}")["body"] == "他过了河。\n\n天亮了。"


def test_names_colours_and_order_are_direct(desk):
    d = desk
    volume = builders.volume(d.root, d.nid, "上卷")
    chapter = builders.planned_chapter(d.root, d.nid, d.card, title="过河")
    line, step = builders.line(d.root, d.nid, "旧案"), builders.steps(d.root, d.nid, d.card, "桥断了")[0]
    first, second = (d.do(lambda s, n=n: entries.create(s, kinds.PLACE, n)) for n in ("甲", "乙"))
    d.http.put(f"/api/novels/{d.nid}", json={"title": "新书名"})
    d.call("PUT", f"/volumes/{volume}", {"name": "下卷"})
    d.call("PUT", f"/cards/{d.card}/chapters/{chapter}/outline", {"title": "渡河"})
    d.call("PUT", f"/cards/{d.card}", {"body": "# 夜行\n\n## 核心\n他要连夜离开。"})
    d.call("PUT", f"/lines/{line}", {"color": "#aa3344"})
    d.call("POST", "/steps/line", {"step_ids": [step], "line_id": line})
    d.call("POST", f"/world/entries/{second}/move", {"d": -1})
    d.call("POST", "/shelf/move", {"id": d.card, "volume_id": volume})
    now = d.edits()
    assert now["unread"] == 0 and all(x["direct"] and x["read"] for x in now["items"])
    assert [(x["where"], x["text"]) for x in now["items"][::-1]] == [
        ("书名", "新书名"),
        ("卷「下卷」 · 卷名", "下卷"),
        ("故事卡「夜行」 · 第 1 章 · 章名", "渡河"),
        ("故事卡「夜行」 · 卡名", "夜行"),
        ("故事线 · 颜色", "旧案：#aa3344"),
        ("故事卡「夜行」 · 归哪条线", "改了几步归哪条故事线"),
        ("世界观 · 地点", "乙"),
        ("故事卡「夜行」 · 先后次序", "夜行"),
    ]
    for item in now["items"]:
        assert d.undo(item)["done"], item
    assert d.edits() == EMPTY and first
    assert novels.get_meta(d.root, d.nid)["title"] == "测试书"
    assert [x.get("name") for x in d.call("GET", "/shelf")][:1] and d.call("GET", f"/volumes/{volume}")["cards"] == []


def test_renaming_a_setting_is_told(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="一座小镇"))
    desk.call("PUT", f"/world/entries/{entry}", {"name": "白河镇"})
    item = desk.one()
    assert (item["text"], item["before"], item["direct"], item["read"]) == ("白河镇", "灰河镇", False, False)


# ---- 一起撤 ----


def test_undo_asks_first_and_moves_nothing_until_confirmed(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="原来"))
    for text in ("第一次", "第二次"):
        desk.call("PUT", f"/world/entries/{entry}", {"one": text, "when": text})
    with changes.editing(desk.root, desk.nid, by_author=False, summary="AI 改的") as (s, _):
        setting_edit.edit(s, f"entry:{entry}", {"intro": "后来的"})
    before = desk.call("GET", "/world")
    asked = desk.undo(desk.one())
    assert not asked["done"] and [x["name"] for x in asked["lost"]] == ["灰河镇"]
    assert desk.call("GET", "/world") == before and len(desk.one()["changes"]) == 2
    assert desk.undo(desk.one(), confirm=True)["done"]
    [now] = desk.call("GET", "/world")["entries"]
    assert (now["one"], now["when"]) == ("原来", "") and desk.edits() == EMPTY


def test_undo_says_why_it_cannot_and_what_is_gone(desk):
    d = desk
    who = d.call("POST", "/world/people", {"name": "林默"})["id"]
    d.do(lambda s: route.add_step(s, route.add_stage(s, d.card, {}, "user"), {"event": "桥断了"}, "user", changes=[],
                                  uses=[f"person:{who}"]))  # fmt: skip
    refused = d.undo(d.one(), status=400)
    assert "林默" in refused["detail"] and d.told() == [("add", "林默")]
    d.call("POST", "/edits/没有这一处/undo", {}, status=404)
    gone = d.one()
    d.do(lambda s: s.execute(sql("DELETE FROM steps")))
    d.undo(gone)
    d.undo(gone, status=404)


def test_a_card_being_worked_on_is_left_alone(desk):
    desk.call("PUT", f"/cards/{desk.card}", {"scenes": ["桥上告别"]})
    item = desk.one()
    with builders.busy_card(desk.svc, desk.nid, desk.card):
        assert "正在" in desk.undo(item, status=409)["detail"]
    assert desk.one() == item


# ---- 聊天读到了 ----


def test_the_next_message_carries_them_and_a_reply_marks_them_read(tmp_path):
    desk = Desk(tmp_path, [ai_message("知道了。"), ai_message("嗯。")])
    desk.want("主角怕水")
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="一座小镇"))
    desk.call("PUT", f"/world/entries/{entry}", {"one": "一座大镇"})
    other = desk.do(lambda s: entries.create(s, kinds.PLACE, "白塔", intro="守夜人的塔", source="ai"))
    desk.call("DELETE", f"/world/entries/{other}")
    position = desk.svc.jobs.snapshot(desk.nid)["cursor"]
    desk.say()
    text = desk.sent()
    assert "他刚才在左边改了：" in text and "- 加了（世界观 · 我的要求）：主角怕水" in text
    assert "灰河镇：一座大镇。原来是：一座小镇" in text and "他删掉了" in text and "白塔：守夜人的塔" in text
    now = desk.edits()
    assert (now["unread"], now["total"], len(now["last_batch"])) == (0, 3, 3)
    assert ("edits", {}) in [(name, data) for _, name, data in desk.svc.jobs.feed(desk.nid).since(position)]
    desk.say("再说一句")
    assert "他刚才在左边改了" not in desk.sent()


def test_a_failed_reply_marks_nothing_and_a_retry_does(tmp_path):
    desk = Desk(tmp_path, [])  # 脚本用完就抛错
    note = desk.want("主角怕水")
    assert desk.say("在吗")[-1]["event"] == "error"
    assert desk.told() == [("add", "主角怕水")]
    desk.call("PUT", f"/requirements/{note}", {"text": "主角怕火"})  # 等的时候又改了
    desk.model.script = [*[None] * desk.model.i, ai_message("在。")]
    assert desk.say("在吗", retry=True)[-1]["event"] == "done"
    assert "主角怕水" in desk.sent() and "主角怕火" not in desk.sent()
    assert desk.told() == [("edit", "主角怕火")]  # 没带去的那一次还是没读


def test_answering_a_question_card_carries_them_too(tmp_path):
    asked = {"title": "什么出身？", "options": [{"text": "孤儿"}, {"text": "贵族"}]}
    desk = Desk(tmp_path, [ai_message("", ("ask_user", asked)), ai_message("好。")])
    desk.say()
    desk.want("主角怕水")
    sid = chat_session(desk.svc, desk.nid)
    card = desk.svc.chat.history(desk.nid, sid)["pending"]
    list(desk.svc.chat.answer(desk.nid, sid, "lines", card_id=card["id"], key="o1"))
    answer = next(m for m in reversed(desk.model.seen[-1]) if isinstance(m, ToolMessage))
    assert answer.content.startswith("作者的回答：孤儿") and "主角怕水" in answer.content
    assert desk.edits()["unread"] == 0


def test_only_the_latest_thirty_are_written_and_the_rest_stay_unread(tmp_path):
    desk = Desk(tmp_path, [ai_message("好。")])
    for n in range(33):
        desk.want(f"第{n:02}条要求" + "很长" * 300)
    desk.say()
    text = desk.sent()
    text = text[text.index("他刚才在左边改了") :]
    assert "第02条要求" not in text and "第03条要求" in text and "还有 3 处" in text
    assert len(text) < 30 * 260
    assert [x["text"][:3] for x in desk.edits()["items"] if not x["read"]] == ["第02", "第01", "第00"]


def test_rewinding_the_sentence_makes_them_unread_again(tmp_path):
    desk = Desk(tmp_path, [ai_message("好。")])
    desk.want("主角怕水")
    desk.say()
    sid = chat_session(desk.svc, desk.nid)
    said = next(x for x in desk.svc.chat.history(desk.nid, sid)["messages"] if x["role"] == "user")
    desk.svc.chat.rewind(desk.nid, sid, said["uuid"])
    assert desk.told() == [("add", "主角怕水")]


# ---- 大活读到了 ----


def _ask(desk, role, text, reply="好", task=Task.PLOT):
    desk.model.script = [*[None] * desk.model.i, ai_message(reply) if reply else None]
    ask(desk.svc.model_for(desk.nid, task, "写"), role, text, str, offer=NoSkills() if role in roles.CARRY else None)


def test_a_big_call_reads_only_what_was_really_in_it(desk):
    desk.want("主角怕水，从小就怕")
    desk.want("结尾要在海边")
    _ask(desk, "chapter_write", "他的要求：主角怕水，从小就怕。")
    assert desk.told() == [("add", "结尾要在海边")]


def test_small_calls_and_failed_calls_read_nothing(desk):
    desk.want("主角怕水，从小就怕")
    _ask(desk, "chat_title", "主角怕水，从小就怕")
    _ask(desk, "read_author", "主角怕水，从小就怕")
    with pytest.raises(Exception):  # noqa: B017
        _ask(desk, "chapter_write", "主角怕水，从小就怕", reply=None)
    assert desk.edits()["unread"] == 1


def test_a_deletion_is_read_when_its_kind_is_there_without_it(desk):
    keep, gone = desk.want("结尾要在海边"), desk.want("主角怕水，从小就怕")
    page_edits.mark_read(desk.root, desk.nid, [c for x in desk.edits()["items"] for c in x["changes"]], "一")
    early = desk.svc.model_for(desk.nid, Task.PLOT, "写")  # 删以前就开始拼的
    time.sleep(0.01)
    desk.call("DELETE", f"/requirements/{gone}")
    desk.model.script = [ai_message("好")] * 9
    ask(early, "chapter_write", "结尾要在海边", str, offer=NoSkills())
    assert desk.edits()["unread"] == 1
    _ask(desk, "chapter_write", "一段和要求没关系的话")  # 没用到要求这一类
    assert desk.edits()["unread"] == 1
    _ask(desk, "chapter_write", "结尾要在海边；主角怕水，从小就怕")  # 还带着它
    assert desk.edits()["unread"] == 1
    _ask(desk, "chapter_write", "结尾要在海边")
    assert desk.edits()["unread"] == 0 and keep


def test_what_cannot_be_checked_stays_unread(desk):
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "灰河镇", intro="一座小镇"))
    desk.call("PUT", f"/world/entries/{entry}/spare", {"spare": True})
    desk.want("怕水")  # 太短，碰巧也会有
    _ask(desk, "chapter_write", "灰河镇，一座小镇，他怕水")
    assert desk.edits()["unread"] == 2


def test_trouble_in_marking_never_touches_the_writing(desk, monkeypatch):
    desk.want("主角怕水，从小就怕")
    for name in ("shown_in", "mark_read"):
        with monkeypatch.context() as m:
            m.setattr(page_edits, name, lambda *a: 1 / 0)
            _ask(desk, "chapter_write", "主角怕水，从小就怕")
    assert desk.edits()["unread"] == 1


# ---- 升级、清理、很多 ----


def test_a_book_of_version_33_is_upgraded_with_everything_in_place(tmp_path):
    desk = Desk(tmp_path, [ai_message("在。")])
    desk.say("你好")
    entry = desk.entry()
    old = changes.read_changes(tmp_path, desk.nid)[0]["change_id"]
    before, sid = desk.call("GET", "/world"), chat_session(desk.svc, desk.nid)
    talk = desk.svc.chat.history(desk.nid, sid)["messages"]
    db.dispose(tmp_path, desk.nid)
    conn = sqlite3.connect(tmp_path / desk.nid / "book.db")
    tables = ("page_edits", "newcomers", "book_skills")
    shape = {x: conn.execute(f"PRAGMA table_info({x})").fetchall() for x in tables}
    for x in tables:
        conn.execute(f"DROP TABLE {x}")
    conn.execute("UPDATE schema_info SET version = 33")
    conn.commit()
    conn.close()
    assert desk.edits() == EMPTY and desk.call("GET", "/world") == before
    assert desk.svc.chat.history(desk.nid, sid)["messages"] == talk
    assert (tmp_path / desk.nid / "book.v33.db").is_file()
    conn = sqlite3.connect(tmp_path / desk.nid / "book.db")
    assert conn.execute("SELECT version FROM schema_info").fetchone() == (36,)
    for x in tables:
        now = conn.execute(f"PRAGMA table_info({x})").fetchall()
        assert [y[1:4] + y[5:] for y in now] == [y[1:4] + y[5:] for y in shape[x]]
    conn.close()
    desk.want("主角怕水")
    assert desk.edits()["unread"] == 1
    assert changes.undo(tmp_path, desk.nid, old)["done"] and entry


def test_pruning_takes_the_mark_along(desk, monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(changes, "KEEP_LATEST", 0)
    desk.want("主角怕水")
    assert changes.prune(desk.root, desk.nid, now=datetime.now(timezone.utc) + timedelta(days=99)) == 1
    assert desk.edits() == EMPTY and desk.do(lambda s: s.query(PageEdit).count()) == 0


def test_twelve_hundred_edits_are_listed_quickly(desk):
    chapter = builders.chapter(desk.root, desk.nid, desk.card, body="\n\n".join(["一段正文" * 25] * 30))
    with closing(sqlite3.connect(desk.root / desk.nid / "book.db")) as conn, conn:  # 不经过会记账的连接
        body = json.dumps("# 章\n\n" + "一段正文" * 700, ensure_ascii=False)
        for n in range(1220):
            told = n % 2
            conn.execute("INSERT INTO changes VALUES (?, 'edit', 'user', '', '', '', '', '', ?)", (f"c{n}", f"{n:05}"))
            conn.execute(
                "INSERT INTO page_edits VALUES (?, ?, ?, '', '')",
                (f"c{n}", "told" if told else "direct", f"requirement:n{n}" if told else f"chapter:{chapter}#body"),
            )
            row = {"id": f"'n{n}'", "words": f"'第{n}条'", "rule": "''", "state": "'on'"}
            logged = ("author_notes", "i", json.dumps({"id": f"'n{n}'"}), None, json.dumps(row))
            if told:
                conn.execute(
                    "INSERT INTO author_notes VALUES (?, 'want', ?, 'book', 'on', 'said', '', '', '', '')",
                    (f"n{n}", "x"),
                )
            else:
                new = json.dumps(json.loads(body) + f"\n第{n}段", ensure_ascii=False)
                logged = ("chapters", "f", json.dumps(f"chapters/{chapter}.md"), body, new)
            conn.execute(
                "INSERT INTO change_log (change_id, tbl, op, key, old, new) VALUES (?, ?, ?, ?, ?, ?)",
                (f"c{n}", *logged),
            )
    began = time.perf_counter()
    now = desk.edits()
    spent = time.perf_counter() - began
    assert (now["unread"], now["total"], len(now["items"])) == (610, 1220, 200)
    assert spent < 2, spent


def test_a_person_added_with_something_taken_off_again_is_just_added(desk):
    body = {"name": "林默", "one": "撑船的人", "items": [{"column": "ability", "name": "剑术"}]}
    who = desk.call("POST", "/world/people", body)["id"]
    [person] = desk.call("GET", "/world")["people"]
    desk.call("PUT", f"/world/people/{who}", {"items": [], "items_seen": [x["id"] for x in person["items"]]})
    assert desk.told() == [("add", "林默：撑船的人")]


def test_trouble_in_telling_the_edits_does_not_stop_the_chat(tmp_path, monkeypatch):
    desk = Desk(tmp_path, [ai_message("在。")])
    desk.want("主角怕水")
    monkeypatch.setattr(page_edits, "unread", lambda *a: 1 / 0)
    assert desk.say()[-1]["event"] == "done" and desk.edits()["unread"] == 1


def test_each_thing_the_ai_wrote_and_he_deletes_can_come_back_alone(desk):
    first, second = (
        desk.do(lambda s, n=n: entries.create(s, kinds.PLACE, n, intro=f"{n}的样子", source="ai", pending=True))
        for n in ("灰河镇", "白塔")
    )
    town = desk.do(lambda s: entries.create(s, kinds.PLACE, "渡口", intro="人来人往"))
    rule = desk.do(lambda s: builders.rule(s, town, "天黑以后不开船", pending=True))
    revised = desk.do(lambda s: entries.create(s, kinds.PLACE, "桥", intro="一座木桥"))
    desk.do(lambda s: setting_edit.propose(s, f"entry:{revised}", {"intro": "一座石桥"}))
    who = desk.do(lambda s: characters.create(s, "林默", intro="撑船的人"))
    item = desk.do(
        lambda s: characters.add_item(s, who, "能力", "剑术", setting_changes.OPENING, value="剑术一级", pending=True)
    )
    refs = [f"entry:{first}", f"entry:{second}", f"rule:{rule}", f"entry:{revised}", f"item:{item}"]
    before = desk.call("GET", "/world")
    desk.call("POST", "/world/decide", {"verb": "reject", "refs": [refs[0], "entry:aaaaaaaaaaaa"]}, status=404)
    assert desk.edits() == EMPTY and desk.call("GET", "/world") == before
    done = desk.call("POST", "/world/decide", {"verb": "reject", "refs": refs})
    assert len(done["change_ids"]) == 5 and done["change_id"] == ""
    items = {x["text"]: x for x in desk.edits()["items"]}
    assert {k: (x["where"], x["ref"]) for k, x in items.items()} == {
        "「灰河镇」：灰河镇的样子": ("世界观 · 地点", f"kind:{kinds.PLACE}"),
        "「白塔」：白塔的样子": ("世界观 · 地点", f"kind:{kinds.PLACE}"),
        "渡口 · 规则：天黑以后不开船": ("世界观 · 地点", f"entry:{town}"),
        "桥 · 一座石桥": ("世界观 · 地点", f"entry:{revised}"),
        "林默 · 能力「剑术」：剑术一级": ("世界观 · 人物", f"person:{who}"),
    }
    assert all((x["kind"], x["by_ai"], x["read"]) == ("del", True, False) for x in items.values())
    assert desk.undo(items["「灰河镇」：灰河镇的样子"])["done"]
    back = {x["name"]: x["pending"] for x in desk.call("GET", "/world")["entries"]}
    assert back["灰河镇"] and "白塔" not in back and len(desk.edits()["items"]) == 4
    for x in desk.edits()["items"]:
        assert desk.undo(x)["done"], x
    assert desk.call("GET", "/world") == before and desk.edits() == EMPTY


def test_a_line_the_ai_proposed_and_he_deletes_is_one_too(desk):
    line = desk.do(lambda s: lines.new_line(s, desk.nid, "旧案", "查清父亲的死", state=lines.PENDING).id)
    desk.call("POST", f"/pending/{line}/reject")
    item = desk.one()
    assert (item["kind"], item["text"], item["by_ai"]) == ("del", "故事线「旧案」：查清父亲的死", True)
    assert (item["where"], item["ref"]) == ("故事线", "page:lines")
    assert desk.undo(item)["done"] and desk.edits() == EMPTY


def test_a_deletion_counts_even_when_the_page_says_which_chat_is_open(desk):
    """页面的请求带着开着的那个对话，这种请求的写入算在那个对话头上、能随它退回。"""
    entry = desk.do(lambda s: entries.create(s, kinds.PLACE, "白塔", source="ai", pending=True))
    desk.http.headers["X-Chat-Session"] = chat_session(desk.svc, desk.nid)
    desk.call("POST", "/world/decide", {"verb": "reject", "refs": [f"entry:{entry}"]})
    assert desk.told() == [("del", "「白塔」")]


def test_a_new_story_card_is_told_without_the_section_name():
    assert page_edits._words("body", "# 送箱子\n\n## 核心\n阿吉送箱子") == "送箱子\n\n阿吉送箱子"
