"""退回、分叉、搜索、查看发给模型的内容：都走页面用的接口。B4、B6 真跑 AI 动手的路由，退回后比对整库和章文件。"""

import sqlite3
import threading

import builders
import pytest
from conftest import (
    NO_PROBLEMS,
    FakeToolChat,
    ai_message,
    fake_id,
    outline_reply,
    pinned_card,
    raised,
    reviewed,
    split_reply,
    stored_memory,
    update_reply,
)
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform import inbox, outline
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.llm import test_input, trace
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import (
    cardstore,
    chapterstore,
    db,
    kinds,
    novels,
    reviews,
    route,
    shelf,
)
from novel_platform.writing import reviewing

DOC_ID = fake_id("dc01")
CARD_TEXT = "# 初见\n\n## 核心\n两人相遇"
OUTLINE = (
    "## 这一卷讲什么\n主角入山拜师，在试炼里立足。\n\n## 想要、阻碍、卷末状态\n- 他想要：活下来\n\n"
    "## 主线（✦ AI 建议）\n- 主角在山门前：想拜入山门；守门弟子刁难；被留下\n"
)
CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"
UPDATE = update_reply(新出场=[{"名字": "阿蛮", "是什么": "人物", "档位": "工具人", "一句话": "船家的孙女"}])
ASK = ("ask_user", {"title": "主角什么出身？", "options": [{"text": "孤儿"}, {"text": "贵族"}]})


class Book:
    """一本书和它的页面客户端。模型按 script 依次回复。"""

    def __init__(self, root, model=None):
        self.root = root
        self.model = model or FakeToolChat(script=[], tokens=(7, 3))
        self.restart()
        self.nid = builders.book(self.svc.root, "书")
        pinned_card(root, self.nid, DOC_ID, "原来的总纲")
        self.vol = builders.volume(root, self.nid)
        self.line = builders.create_line(root, self.nid, "旧线")["id"]
        self.sid = self.new_session()

    def restart(self):
        """换一套应用对象，数据还是那个目录。"""
        self.svc = Service(self.root, FakeModels(lambda: self.model))
        self.client = TestClient(create_app(self.svc))

    # ---- 页面 ----

    def url(self, tail=""):
        return f"/api/novels/{self.nid}{tail}"

    def card_url(self, card, tail=""):
        return self.url(f"/cards/{card}{tail}")

    def call(self, method, url, body=None, session=None, status=200):
        headers = {"X-Chat-Session": session or self.sid}
        res = self.client.request(method, url, json=body, headers=headers)
        assert res.status_code == status, res.text
        return res

    def post(self, url, body=None, **kwargs):
        res = self.call("POST", url, body, **kwargs)
        if res.headers["content-type"].startswith("text/event-stream"):
            assert "event: done" in res.text and "event: error" not in res.text, res.text
        elif (res.json() or {}).get("job"):  # 在后台跑：等它做完再往下
            builders.finish_jobs(self.svc, self.nid)
            job = self.svc.jobs.snapshot(self.nid)["jobs"][-1]
            assert job["state"] == "done", job
        return res

    def new_session(self):
        sid = self.post(self.url("/chat-sessions"), {"started_on": "lines"}, session="-").json()["id"]
        self.call("PUT", self.url(f"/chat-sessions/{sid}"), {"title": "测试"}, session="-")  # 有名字就不另起名
        return sid

    def reply(self, *replies):
        """接下来模型依次回这些。"""
        self.model.script.extend(ai_message(r) if isinstance(r, str) else r for r in replies)

    def say(self, text, *replies, scope=None, sid=None, **body):
        """默认在整卷页上说：那里有问题卡；改书名之类的工具要到世界观页（scope="lines"）。"""
        sid, scope = sid or self.sid, scope or f"volume:{self.vol}"
        self.reply(*replies)
        self.post(self.url(f"/chat/{sid}"), {"page_scope": scope, "text": text, **body}, session=sid)
        assert self.model.i == len(self.model.script), "脚本没用完"

    def history(self, sid=None):
        return self.call("GET", self.url(f"/chat/{sid or self.sid}")).json()

    def turns(self, sid=None):
        return [m["uuid"] for m in self.history(sid)["messages"] if m["role"] == "user"]

    def rewind(self, turn=None, sid=None):
        sid = sid or self.sid
        turn = turn or self.turns(sid)[0]
        return self.post(self.url(f"/chat/{sid}/rewind"), {"uuid": turn}, session=sid).json()["kept"]

    # ---- 比对 ----

    def tables(self, name):
        path = self.root / self.nid / name
        if not path.is_file():
            return {}
        conn = sqlite3.connect(path)
        try:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            out = {}
            for table in names:
                if table in (
                    "change_log",
                    "changes",
                    "file_token",
                    "jobs",
                    "chapter_plans",
                    "reworks",
                    "drafts",
                    "reviews",
                    "newcomers",
                ):  # 后台活干到哪一步、分章的方案、改好等他定的正文、起草好等他定的、审过哪几章不跟着退回
                    continue
                columns = [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")')]
                rows = [
                    {
                        c: v for c, v in zip(columns, row) if c not in ("line_serial", "last_used")
                    }  # 流水号、对话最近使用时间
                    for row in conn.execute(f'SELECT * FROM "{table}"')
                ]
                if rows:
                    out[table] = sorted(rows, key=repr)
            return out
        finally:
            conn.close()

    def snapshot(self):
        """整库、书目录里的其它文件（改动记录、后台活、流水号、最近使用时间、会话和记录、用量除外）。"""
        book = self.root / self.nid
        files = {
            p.relative_to(book).as_posix(): p.read_text(encoding="utf-8")
            for p in book.rglob("*")
            if p.is_file()
            and p.relative_to(book).parts[0] not in ("会话", "轨迹")
            and ".db" not in p.name
            and p.name != "用量.jsonl"
        }
        return {"book": self.tables("book.db"), "files": files}

    # ---- 造数据（在对话第一句之前，等于作者早就有的东西） ----

    def card(self, *, planned=0, done=0, **kwargs):
        cid = cardstore.new_card_id(self.root, self.nid)
        shelf.add_card(self.root, self.nid, cid, CARD_TEXT, volume_id=self.vol, **kwargs)
        for n in range(planned):
            builders.planned_chapter(self.root, self.nid, cid, story=f"任务{n + 1}", end_state=f"章末{n + 1}")
        for n in range(done):
            builders.add_card_chapter(self.root, self.nid, cid, f"第{n}章", f"正文{n}")
        return cid

    def chapters(self, card):
        return chapterstore.read_card_chapters(self.root, self.nid, card, statuses=chapterstore.CHAPTER_STATUSES)


# ---- B6：每条 AI 路由各真跑一次再退回 ----


def _split_chapters(b):
    cid = b.card()
    builders.steps(b.root, b.nid, cid, "桥断了")
    b.reply(split_reply([(1, 1)]), outline_reply("桥断了。"))
    return f"/cards/{cid}/chapter-plan", {}


def _outline(b):
    cid = b.card()
    b.reply('{"新的": []}', _STAGE_CARD)
    return f"/cards/{cid}/outline", {"kind": "stage"}


def _newcomers(b):
    cid = b.card()
    b.reply('{"新的": []}')
    return f"/cards/{cid}/newcomers", {}


_STAGE_CARD = '{"名字": "过江", "处境": "桥断了", "阶段目标": "过江", "节奏": "平稳"}'


def _stage(b) -> str:
    return builders.do(b.root, b.nid, route.add_stage, b.card(done=1), {"name": "过江"}, route.USER)


def _another_turn(b):
    stage = _stage(b)
    b.reply('{"转折点": "船家认得他", "来由": ""}')
    return f"/stages/{stage}/turn", {}


def _end_stage(b):
    stage = _stage(b)
    b.reply(reviewed(big=[raised(1, "没有变化")]))  # 结束以后在后台审一次，审出来的跟着一起退
    return f"/stages/{stage}/end", None


def _rework(b):
    cid = b.card(done=1)
    chapter = b.chapters(cid)[0]
    b.reply("慢下来。\n【第 1 段】\n为什么：慢一点\n他慢慢打听。", NO_PROBLEMS)
    note = {"chapter_id": chapter["id"], "index": 0, "before": chapter["body"], "text": "再慢一点"}
    return f"/cards/{cid}/rework", {"notes": [note]}


def _write_chapter(b):
    cid = b.card(planned=1)
    b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)
    return f"/cards/{cid}/chapters/write", {"items": [{"mode": "new"}]}


def _retry_update(b):
    cid = b.card(done=1)
    chapter = b.chapters(cid)[0]["id"]
    chapterstore.update_chapter(b.root, b.nid, cid, chapter, {"update_error": "上次失败"})
    b.reply(
        NO_PROBLEMS, update_reply(新出场=[{"名字": "阿蛮", "是什么": "人物", "档位": "工具人", "一句话": "船家的孙女"}])
    )
    return f"/cards/{cid}/chapters/{chapter}/update/retry", None


def _review(b):
    cid = b.card(done=1)
    b.reply(reviewed(big=[raised(1, "没有变化")]))
    return f"/cards/{cid}/reviews", None


def _review_again(b):
    cid = b.card(done=1)
    b.reply("读不出来", "还是读不出来")
    reviewing.start_asked(b.svc, b.nid, cid)
    builders.finish_jobs(b.svc, b.nid)
    [review] = builders.do(b.root, b.nid, reviews.listing, cid)
    b.reply(reviewed(big=[raised(1, "没有变化")]))
    return f"/reviews/{review['id']}/go-on", None


def _decide(b):
    entry = builders.entry(b.root, b.nid, kinds.PLACE, "AI 想的镇子", pending=True)
    return "/world/decide", {"verb": "accept", "refs": [entry]}


def _pending(verb):
    def case(b):
        line = builders.create_line(b.root, b.nid, "AI 提的线", state="pending")["id"]
        return f"/pending/{line}/{verb}", None

    return case


def _inbox(kind, make, key="yes"):
    """先造出一件待处理（make），再答它。kind 是编号冒号前面那一截。"""

    def case(b):
        make(b)
        [item] = [x for x in inbox.listing(b.svc, b.nid) if x["id"].startswith(f"{kind}:")]
        return f"/inbox/{item['id']}/act", {"key": key}

    return case


def _new_card(b):
    b.card(planned=1, source="ai", pending="new")


def _draft(b):
    b.reply(_STAGE_CARD)
    outline.draft(b.svc, b.nid, b.card(), "stage")
    builders.finish_jobs(b.svc, b.nid)


def _failed_writing(b):
    cid = b.card(planned=1)

    def fail(job):
        raise InvalidInput("断了")

    todo = [{"mode": "new", "chapter_id": b.chapters(cid)[0]["id"]}]
    detail = {"todo": todo, "rest": False, "auto": False, "done": [], "notes": []}
    b.svc.jobs.start(b.nid, cid, "write", "写第 1 章", fail, detail)
    builders.finish_jobs(b.svc, b.nid)
    b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)


_CARD = "/api/novels/{novel_id}/cards/{card_id}"
_NOVEL = "/api/novels/{novel_id}"
# 路由 -> (造数据并给出请求, 书的内容该不该变)
CASES = {
    _CARD + "/outline": (_outline, False),
    _CARD + "/newcomers": (_newcomers, False),
    _NOVEL + "/stages/{stage_id}/turn": (_another_turn, False),
    _NOVEL + "/stages/{stage_id}/end": (_end_stage, True),
    _CARD + "/chapter-plan": (_split_chapters, True),
    _CARD + "/rework": (_rework, False),
    _CARD + "/chapters/write": (_write_chapter, True),
    _CARD + "/chapters/{chapter_id}/update/retry": (_retry_update, True),
    _CARD + "/reviews": (_review, True),
    _NOVEL + "/reviews/{review_id}/go-on": (_review_again, True),
    _NOVEL + "/world/decide": (_decide, True),
    _NOVEL + "/pending/{obj_id}/accept": (_pending("accept"), True),
    _NOVEL + "/pending/{obj_id}/reject": (_pending("reject"), True),
}
_ACT = _NOVEL + "/inbox/{item_id}/act"
# 同一个接口答不同的事，各跑一次
ANSWERS = {
    "收下新线": _inbox("pending", lambda b: builders.create_line(b.root, b.nid, "AI 提的线", state="pending")),
    "采纳故事卡": _inbox("card", _new_card),
    "不要故事卡": _inbox("card", _new_card, "no"),
    "定阶段卡": _inbox("idea", _draft),
    "接着写": _inbox("job", _failed_writing),
}


def test_every_ai_route_has_a_case():
    assert {*CASES, _ACT} == set(trace.AI_ROUTES)


@pytest.mark.parametrize("what", [*CASES, *ANSWERS])
def test_rewinding_undoes_what_each_ai_route_wrote(tmp_path, what):
    b = Book(tmp_path)
    b.say("开始", "好")
    case, writes = CASES.get(what) or (ANSWERS[what], True)
    tail, body = case(b)
    before = b.snapshot()
    b.post(b.url(tail), body)
    assert b.model.i == len(b.model.script), "脚本没用完"
    assert (b.snapshot() != before) is writes
    assert b.rewind() == []
    assert b.snapshot() == before


_AUTHOR = {
    ("PUT", ""),
    ("DELETE", ""),
    ("POST", "/volumes"),
    ("PUT", "/volumes/{volume_id}"),
    ("DELETE", "/volumes/{volume_id}"),
    ("POST", "/volumes/{volume_id}/demote"),
    ("POST", "/cards/{card_id}/stages"),
    ("POST", "/cards/{card_id}/stages/split"),
    ("POST", "/cards/{card_id}/stages/group"),
    ("PUT", "/stages/{stage_id}"),
    ("DELETE", "/stages/{stage_id}"),
    ("DELETE", "/stages/{stage_id}/draft"),
    ("POST", "/stages/{stage_id}/confirm"),
    ("POST", "/stages/{stage_id}/settle"),
    ("POST", "/cards/{card_id}/settings"),
    ("POST", "/stages/{stage_id}/range"),
    ("POST", "/stages/{stage_id}/merge"),
    ("POST", "/shelf/move"),
    ("POST", "/cards"),
    ("POST", "/cards/{card_id}/promote"),
    ("PUT", "/cards/{card_id}"),
    ("DELETE", "/cards/{card_id}"),
    ("PUT", "/cards/{card_id}/console"),
    ("POST", "/cards/{card_id}/chapters"),
    ("PUT", "/cards/{card_id}/chapters/{chapter_id}/outline"),
    ("POST", "/cards/{card_id}/steps"),
    ("PUT", "/cards/{card_id}/steps/{step_id}"),
    ("DELETE", "/cards/{card_id}/steps/{step_id}"),
    ("DELETE", "/cards/{card_id}/chapters/{chapter_id}"),
    ("POST", "/jobs/{job_id}/stop"),
    ("DELETE", "/jobs/{job_id}"),
    ("POST", "/changes/{change_id}/undo"),
    ("POST", "/edits/{edit_id}/undo"),
    ("POST", "/changes/{change_id}/redo"),
    ("POST", "/lines"),
    ("PUT", "/lines/{line_id}"),
    ("DELETE", "/lines/{line_id}"),
    ("POST", "/lines/{line_id}/merge"),
    ("POST", "/lines/{line_id}/end"),
    ("DELETE", "/lines/{line_id}/end"),
    ("POST", "/lines/{line_id}/use"),
    ("POST", "/steps/line"),
    ("PUT", "/steps/{step_id}/lines"),
    ("DELETE", "/steps/{step_id}/lines/{line_id}"),
    ("POST", "/seeds/{seed_id}/close"),
    ("DELETE", "/seeds/{seed_id}/close"),
    ("PUT", "/cards/{card_id}/paragraphs"),
    ("POST", "/reviews/{review_id}/back"),
    ("POST", "/reviews/{review_id}/ideas/{idea_id}/restore"),
    ("POST", "/seeds"),
    ("PUT", "/seeds/{seed_id}"),
    ("DELETE", "/seeds/{seed_id}"),
    ("PUT", "/world/tags"),
    ("POST", "/world/kinds"),
    ("PUT", "/world/kinds/{kind_id}"),
    ("DELETE", "/world/kinds/{kind_id}"),
    ("POST", "/world/kinds/{kind_id}/sort"),
    ("POST", "/world/entries"),
    ("PUT", "/world/entries/{entry_id}"),
    ("DELETE", "/world/entries/{entry_id}"),
    ("PUT", "/world/entries/{entry_id}/spare"),
    ("POST", "/world/entries/{entry_id}/move"),
    ("POST", "/world/people"),
    ("PUT", "/world/people/{person_id}"),
    ("DELETE", "/world/people/{person_id}"),
    ("POST", "/world/relations"),
    ("PUT", "/world/relations/{relation_id}"),
    ("DELETE", "/world/relations/{relation_id}"),
    ("POST", "/world/changes"),
    ("PUT", "/world/changes/{change_id}"),
    ("DELETE", "/world/changes/{change_id}"),
    ("PUT", "/world/systems"),
    ("DELETE", "/world/systems/{system_id}"),
    # 蓝本和开书页面上点的：后台那一段不在这次请求里，算在对话头上就只退得回一半，所以都用单独的撤销。
    # 聊天里做的由聊天把那句话交给 Opening、Blending，整件一起退
    *(("POST", "/blueprint/" + x) for x in ("use", "replace", "save", "mix", "check", "blend")),
    *(("POST", "/blueprint/blend/" + x) for x in ("stop", "redo", "adopt", "undo")),
    ("DELETE", "/blueprint/blend"),
    ("DELETE", "/blueprint/use"),
    ("PUT", "/blueprint/blend/source"),
    ("PUT", "/blueprint/clashes/{clash_id}"),
    ("POST", "/requirements"),
    ("PUT", "/requirements/{note_id}"),
    ("DELETE", "/requirements/{note_id}"),
    ("PUT", "/opening/mode"),
    *(("POST", "/opening/" + x) for x in ("revise", "reask", "stop", "resume")),
    # 推演整次一次改动，用单独的撤销，不跟聊天退回
    ("POST", "/cards/{card_id}/push/reroute"),
    ("POST", "/card-ideas"),
    ("POST", "/cards/{card_id}/push/aims"),  # 只想给他看，不写书
    # 展开梗概、采纳草稿、重推一个阶段、写卷纲、升级，同样各有自己的撤销
    ("POST", "/cards/{card_id}/stages/expand"),
    *(("POST", "/stages/{stage_id}/" + x) for x in ("draft/accept", "repush")),
}
# 回复在后台线程里跑，由 chat/agent.py 自己登记
_CHAT = {("POST", "/chat/{session_id}" + x) for x in ("", "/answer", "/respond")}
_PROVIDER = "/api/settings/providers/{provider}"
# 和书的内容无关
_UNRELATED = {
    ("POST", "/api/novels"),
    ("PUT", _PROVIDER),
    ("DELETE", _PROVIDER),
    ("PUT", _PROVIDER + "/models"),
    ("DELETE", _PROVIDER + "/models"),
    ("PUT", _PROVIDER + "/favorites"),
    ("POST", _PROVIDER + "/models/refresh"),
    ("POST", "/api/settings/look-up"),
    *(("PUT", "/api/settings/" + x) for x in ("tasks/{task}", "default", "compact-at")),
    ("PUT", "/api/test-input/{role}"),
    ("DELETE", "/api/test-input/{role}"),
    *(("POST", "/api/skills" + x) for x in ("", "/look")),
    *((x, "/api/skills/{skill_id}") for x in ("PUT", "DELETE")),
    ("PUT", "/api/skills/{skill_id}/on"),
    ("POST", "/api/storage/open"),
    ("POST", "/api/storage/pick"),
    ("POST", "/api/storage/look"),
    ("POST", "/api/storage/move"),
    ("PUT", "/api/test-input-dry-run"),
    ("POST", _NOVEL + "/opened"),
    ("POST", _NOVEL + "/skills"),  # 这本书在用哪几个 Skill：不是书的内容，撤销、退回都不碰
    ("DELETE", _NOVEL + "/skills/{skill_id}"),
    ("POST", _NOVEL + "/chat-sessions"),
    ("PUT", _NOVEL + "/chat-sessions/{session_id}"),
    ("DELETE", _NOVEL + "/chat-sessions/{session_id}"),
    *(("POST", _NOVEL + "/chat/{session_id}/" + x) for x in ("stop", "compact", "rewind", "fork")),
}


def test_every_write_route_is_sorted_into_one_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    app = create_app(Service(tmp_path, FakeModels(lambda: None)))
    found = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
        if method != "get"
    }
    kinds = [
        {("POST", path) for path in trace.AI_ROUTES},
        {(m, _NOVEL + path) for m, path in _AUTHOR | _CHAT},
        _UNRELATED,
    ]
    assert found - set().union(*kinds) == set(), "新路由要归类：AI 动手的加进 llm/trace.py 的 AI_ROUTES"
    assert set().union(*kinds) - found == set()
    assert sum(map(len, kinds)) == len(set().union(*kinds))


# ---- B4、B7：聊天和页面按钮混着做一遍 ----


@pytest.mark.parametrize("restarted", [False, True], ids=["B4", "B7重启后"])
def test_rewinding_to_the_first_sentence_undoes_everything_together(tmp_path, restarted):
    b = Book(tmp_path)
    accepted = b.card(planned=1, source="ai", pending="new")
    rejected = b.card(planned=1, source="ai", pending="new")
    written = b.card(planned=1)
    before = b.snapshot()

    b.say("开始", "好")
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
    b.say(
        "改设定、书名",
        ai_message("", edit, ("save_setting", {"target": "书", "cells": {"title": "新书名"}, "summary": "改书名"})),
        "好",
        scope="lines",
    )
    b.say("以后都别写恐怖片", ai_message("", ("note_author", {"kind": "不要", "words": "别写恐怖片"})), "好")
    b.say("问我", ai_message("", ASK))
    card = b.history()["pending"]
    b.reply(ai_message("", ("edit_content", {**edit[1], "new_text": "答卡后又改"})), "好")
    b.post(
        b.url(f"/chat/{b.sid}/answer"),
        {"page_scope": "lines", "id": card["id"], "key": "o1"},
    )
    b.post(b.url(f"/inbox/card:{accepted}/act"), {"key": "yes"})
    b.post(b.url(f"/inbox/card:{rejected}/act"), {"key": "no"})
    b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)
    b.post(b.card_url(written, "/chapters/write"), {"items": [{"mode": "new"}]})

    results = [m.text for m in stored_memory(b.svc, b.nid, b.sid) if m.type == "tool"]
    assert len(results) == 5 and not [x for x in results if "失败" in x or "用不了" in x], results
    after = b.snapshot()
    assert novels.get_meta(tmp_path, b.nid)["title"] == "新书名"
    assert len(after["book"]["cards"]) == 4 and after["book"]["characters"]
    if restarted:
        db.dispose(tmp_path, b.nid)
        b.restart()
    assert b.rewind() == []
    assert b.snapshot() == before
    assert b.history()["messages"] == []


def test_hand_edits_stay_and_are_reported(tmp_path):
    b = Book(tmp_path)
    other = b.card()
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "AI 改的总纲", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好")
    cardstore.write_card(tmp_path, b.nid, DOC_ID, "手改的总纲")
    cardstore.write_card(tmp_path, b.nid, other, "手写的主角")
    kept = b.rewind()
    assert [(k["table"], k["key"], k["reason"]) for k in kept] == [("cards", {"id": DOC_ID}, "后来又改过")]
    assert cardstore.read_card(tmp_path, b.nid, DOC_ID)["body"] == "手改的总纲"
    assert cardstore.read_card(tmp_path, b.nid, other)["body"] == "手写的主角"


def test_answering_a_shared_card_in_a_fork_can_be_rewound(tmp_path):
    b = Book(tmp_path)
    b.say("问我", ai_message("", ASK))
    b.say("先聊别的", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    pending = b.history(made)["pending"]
    before = b.snapshot()
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "答卡后改的", "summary": "换了总纲"})
    b.reply(ai_message("", edit), "好")
    body = {"page_scope": "lines", "id": pending["id"], "key": "o1"}
    b.post(b.url(f"/chat/{made}/answer"), body, session=made)
    assert b.snapshot() != before
    # 新对话里能退的只有共有的那句话：提问不撤，回答之后写的要撤
    assert b.rewind(sid=made) == []
    assert b.snapshot() == before


def test_retrying_a_shared_sentence_in_a_fork_can_be_rewound(tmp_path):
    b = Book(tmp_path)
    b.reply(ai_message(""))  # 空回复：这句话记下了、没答上
    res = b.call("POST", b.url(f"/chat/{b.sid}"), {"page_scope": "lines", "text": "改总纲"})
    assert "event: error" in res.text
    b.say("先聊别的", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    before = b.snapshot()
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "重试改的", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好", sid=made, retry=True)
    assert b.turns(made) == b.turns()[:1] and b.snapshot() != before
    assert b.rewind(sid=made) == []
    assert b.snapshot() == before


# ---- B8、B9 ----


def test_fork_at_the_third_sentence(tmp_path):
    b = Book(tmp_path)
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
    b.say("一", ai_message("", edit), "回一")
    b.say("二", "回二")
    b.say("三", "回三")
    path = tmp_path / b.nid / "会话" / f"{b.sid}.jsonl"
    original, before = path.read_bytes(), b.snapshot()
    listed_before = before["book"].pop("chat_sessions")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[2]}).json()
    spoken = [m["text"] for m in b.history(made["id"])["messages"] if m["role"] != "event"]
    assert spoken == ["一", "回一", "二", "回二"]
    after = b.snapshot()
    assert len(after["book"].pop("chat_sessions")) == len(listed_before) + 1
    assert path.read_bytes() == original and after == before
    listed = b.call("GET", b.url("/chat-sessions")).json()
    assert made["id"] in [s["id"] for s in listed]
    reply = [m for m in b.history(made["id"])["messages"] if m["role"] == "assistant"][0]
    assert b.call("GET", b.url(f"/requests/{reply['uuid']}")).json()["reply"]["text"] == "回一"


def test_search_returns_the_session_and_sentence(tmp_path):
    b = Book(tmp_path)
    other = b.new_session()
    b.say("长颈鹿", "好")
    b.say("第二句", "蓝鲸回复")
    b.say("犀牛", "好", sid=other)

    def search(word):
        return b.call("GET", b.url(f"/chat-sessions/search?q={word}")).json()

    [hit] = search("犀牛")
    assert hit == {"session_id": other, "title": "测试", "uuid": b.turns(other)[0], "role": "user", "text": "犀牛"}
    [hit] = search("蓝鲸")
    assert (hit["session_id"], hit["role"], hit["text"]) == (b.sid, "assistant", "蓝鲸回复")
    b.rewind(b.turns()[1])
    assert search("蓝鲸") == [] and len(search("长颈鹿")) == 1


# ---- B13：退不动的时候说实话 ----


def assert_positions_in_order(b):
    cards = cardstore.read_cards(b.root, b.nid, b.vol)
    for card in cards:
        assert [c["position"] for c in b.chapters(card["id"])] == list(range(1, len(b.chapters(card["id"])) + 1))
    stored = sorted(c["position"] for c in b.snapshot()["book"]["cards"] if c["volume_id"])
    assert stored == list(range(1, len(cards) + 1))


def test_a_line_recreated_by_the_author_blocks_the_restore(tmp_path):
    b = Book(tmp_path)
    proposed = builders.create_line(tmp_path, b.nid, "同名", state="pending")["id"]
    b.say("开始", "好")
    b.post(b.url(f"/pending/{proposed}/reject"))
    mine = b.post(b.url("/lines"), {"name": "同名"}).json()["id"]
    kept = b.rewind()
    assert [(k["table"], k["key"]["id"]) for k in kept] == [("lines", proposed)]
    assert [x["id"] for x in b.call("GET", b.url("/lines")).json()["lines"] if x["name"] == "同名"] == [mine]
    assert_positions_in_order(b)


# ---- B14：有活在跑不让退 ----


class Gated(FakeToolChat):
    """armed 之后的下一次调用停在半路，等放行。"""

    armed: bool = False
    started: object = None
    release: object = None

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.armed:
            self.armed = False
            self.started.set()
            assert self.release.wait(10)
        yield from super()._stream(messages, stop, run_manager, **kwargs)


def test_rewind_is_refused_while_a_chapter_is_being_written(tmp_path):
    model = Gated(script=[], started=threading.Event(), release=threading.Event())
    b = Book(tmp_path, model)
    cid = b.card(planned=1)
    b.say("开始", "好")
    turn = b.turns()[0]
    b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)
    model.armed = True
    b.call("POST", b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})  # 马上返回，章在后台写
    try:
        assert model.started.wait(10)
        before, session = b.snapshot(), (tmp_path / b.nid / "会话" / f"{b.sid}.jsonl").read_bytes()
        res = b.call("POST", b.url(f"/chat/{b.sid}/rewind"), {"uuid": turn}, status=409)
        assert "还在干活" in res.json()["detail"]
        assert b.snapshot() == before and (tmp_path / b.nid / "会话" / f"{b.sid}.jsonl").read_bytes() == session
    finally:
        model.release.set()
        builders.finish_jobs(b.svc, b.nid)
    assert b.rewind() == []


# ---- B3：看到的就是发出去的 ----


def _check_seen(b, request_id, sent):
    """查看接口返回的这次调用，和假模型实际收到的 sent 逐字相同。"""
    got = b.call("GET", b.url(f"/requests/{request_id}")).json()
    assert got["system"] == sent[0].content
    assert [(m["type"], m["content"], m.get("tool_calls"), m.get("tool_call_id")) for m in got["messages"]] == [
        (m.type, m.content, getattr(m, "tool_calls", None) or None, getattr(m, "tool_call_id", None)) for m in sent[1:]
    ]
    assert got["usage"] == {"tokens_in": 7, "tokens_out": 3, "tokens_cache": 0, "tokens_think": 0}
    assert got["reply"]["text"] or got["reply"]["tool_calls"]
    return got


def test_what_the_view_shows_is_what_was_sent(tmp_path):
    b = Book(tmp_path)
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
    b.say("改总纲", ai_message("我改。", edit), "好了")
    listed = b.call("GET", b.url(f"/requests?session={b.sid}")).json()
    first, second = listed
    assert first["turn"] == b.turns()[0] and first["job"] == "" and first["role"] == "chat_system"
    got = _check_seen(b, first["id"], b.model.seen[0])
    assert "edit_content" in [t["function"]["name"] for t in got["tools"]]
    assert got["tools"][0]["function"]["parameters"]
    assert [(r["tool"], "已改" in r["result"]) for r in got["tool_results"]] == [("edit_content", True)]
    _check_seen(b, second["id"], b.model.seen[1])
    replies = [m["uuid"] for m in b.history()["messages"] if m["role"] == "assistant"]
    assert replies == [first["id"], second["id"]]

    # 写章：按章能找到
    cid = b.card(planned=1)
    chapter = b.chapters(cid)[0]["id"]
    at = len(b.model.seen)
    b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)
    b.post(b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})
    wrote = b.call("GET", b.url(f"/requests?chapter={chapter}")).json()
    assert [x["role"] for x in wrote] == ["chapter_think", "chapter_write", "chapter_check", "chapter_update"]
    for row, sent in zip(wrote, b.model.seen[at:]):
        _check_seen(b, row["id"], sent)
    assert _check_seen(b, wrote[1]["id"], b.model.seen[at + 1])["system"] == load_prompt("chapter_write")


def test_the_test_supplement_is_shown_only_as_its_mark(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    b = Book(tmp_path)
    test_input.put("chapter_write", "只给开发看的补充")
    try:
        cid = b.card(planned=1)
        b.reply("先入席。", CHAPTER, NO_PROBLEMS, UPDATE)
        b.post(b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})
    finally:
        test_input.remove("chapter_write")
    first = next(x for x in b.call("GET", b.url("/requests")).json() if x["role"] == "chapter_write")
    sent = b.call("GET", b.url(f"/requests/{first['id']}")).json()["messages"][0]["content"]
    assert sent == b.model.seen[1][1].content.split(test_input.MARK)[0] + test_input.MARK
    assert "只给开发看的补充" not in "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.jsonl"))


def test_an_unknown_call_is_404(tmp_path):
    b = Book(tmp_path)
    b.call("GET", b.url("/requests/nothing"), status=404)


def test_shared_changes_are_listed_and_undone_once_no_branch_keeps_the_sentence(tmp_path):
    b = Book(tmp_path)
    before = b.snapshot()["book"]["cards"]
    edit = ("edit_content", {"ref": f"card:{DOC_ID}", "new_text": "AI 改的总纲", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好")
    b.say("第二句", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    kept = b.rewind()
    assert [(k["table"], k["name"], k["reason"]) for k in kept if k["table"] == "cards"] == [
        ("cards", "AI 改的总纲", "另一个对话里也有这句")
    ]
    assert cardstore.read_card(tmp_path, b.nid, DOC_ID)["body"] == "AI 改的总纲"
    assert b.rewind(sid=made) == []  # 原对话已经退掉了这句：不算共有
    assert b.snapshot()["book"]["cards"] == before
