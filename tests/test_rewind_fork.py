"""退回、分叉、搜索、查看发给模型的内容：都走页面用的接口。B4、B6 真跑 AI 动手的路由，退回后比对整库和章文件。"""

import json
import sqlite3
import threading
import uuid

import builders
import pytest
from conftest import (
    GUIDE,
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    fake_id,
    leave_opening,
    pin_ids,
    plan_reply,
    stored_memory,
)
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.llm import test_input, trace
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    abilities,
    ability_proposal,
    cardstore,
    chapterstore,
    db,
    docs,
    lines,
    novels,
    shelf,
    transcript,
    turns,
)

DOC_ID = fake_id("dc01")
CARD_TEXT = "# 初见\n\n## 核心\n两人相遇"
OUTLINE = (
    "## 这一卷讲什么\n主角入山拜师，在试炼里立足。\n\n## 想要、阻碍、卷末状态\n- 他想要：活下来\n\n"
    "## 主线（✦ AI 建议）\n- 主角在山门前：想拜入山门；守门弟子刁难；被留下\n"
)
CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"
UPDATE = json.dumps({"线记录": [{"线": "旧线", "原文": "第一段正文。"}]}, ensure_ascii=False)
RESPOND = json.dumps(
    {"say": "够了", "action": "draft", "question": "", "fixed": 0, "skipped": []},
    ensure_ascii=False,
)
WORLD_DRAFT = "【总纲】\n主角漂到荒岛，最后打赢区域 boss"
OPENING_ANSWER = {"action": "answer", "answers": {"idea": {"text": "掉在海中央；卷末打赢"}}}
QCARD = {
    "questions": [
        {
            "id": "q1",
            "header": "出身",
            "question": "主角什么出身？",
            "options": [{"label": "孤儿", "description": "无依无靠"}, {"label": "贵族", "description": "锦衣玉食"}],
            "multi": False,
        }
    ]
}
ASK = ("ask_user", {"type": "question", "card": QCARD})
ANSWER = {"answers": {"q1": {"choices": ["孤儿"], "text": ""}}}


def _guide():
    """小指导文件，多一份"能力与规则"（能力与规则的提议要落进它）。"""
    raw = {
        "docs": [{"name": n, "spec": "写法", "category": "故事基础"} for n in ("总纲", "主角卡", abilities.DOC_NAME)],
        "steps": [
            {
                "id": "s1",
                "title": "故事核",
                "intro": "讲什么",
                "docs": ["总纲"],
                "questions": [{"id": "idea", "header": "想法", "question": "想法？", "multi": False}],
            }
        ],
    }
    return parse_guide(json.dumps(raw, ensure_ascii=False))


class Book:
    """一本开完书的书和它的页面客户端。模型按 script 依次回复。"""

    def __init__(self, root, model=None):
        self.root = root
        self.model = model or FakeToolChat(script=[], tokens=(7, 3))
        self.restart()
        self.nid = self.svc.create_novel("书")
        leave_opening(self.svc, self.nid)
        pin_ids(root, self.nid, self.svc.categories, {"总纲": DOC_ID})
        docs.write_doc(root, self.nid, DOC_ID, "原来的总纲")
        self.vol = builders.volume(root, self.nid)
        self.line = lines.create_line(root, self.nid, "旧线")["id"]
        self.sid = self.new_session()

    def restart(self):
        """换一套应用对象，数据还是那个目录。"""
        self.svc = Service(
            self.root, FakeModels(lambda: self.model), GUIDE_WITH_RULES, PLAN_GUIDE, check_chapter_end=False
        )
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
        if url.endswith(("/chapters/write", "/resume")):  # 写章在后台跑：等它写完再往下
            builders.finish_jobs(self.svc, self.nid)
            job = self.svc.jobs.snapshot(self.nid)["jobs"][-1]
            assert job["state"] == "done", job
        return res

    def new_session(self):
        sid = self.post(self.url("/chat-sessions"), {"started_on": "world"}, session="-").json()["id"]
        self.call("PUT", self.url(f"/chat-sessions/{sid}"), {"title": "测试"}, session="-")  # 有名字就不另起名
        return sid

    def reply(self, *replies):
        """接下来模型依次回这些。"""
        self.model.script.extend(ai_message(r) if isinstance(r, str) else r for r in replies)

    def say(self, text, *replies, scope=None, sid=None, **body):
        """默认在整卷页上说：那里有问题卡；改书名之类的工具要到世界观页（scope="world"）。"""
        sid, scope = sid or self.sid, scope or f"volume:{self.vol}"
        self.reply(*replies)
        self.post(self.url(f"/chat/{sid}"), {"page_scope": scope, "text": text, **body}, session=sid)
        assert self.model.i == len(self.model.script), "脚本没用完"

    def _in_turn(self, run, sid=None):
        """聊天推开书流程时的样子：改动算在这个对话的一句新话头上。"""
        sid, turn = sid or self.sid, str(uuid.uuid4())
        with turns.during(sid, turn):
            transcript.action(self.root, self.nid, sid, turn, "POST", "/flow")
            return run()

    def start_flow(self):
        return self._in_turn(lambda: self.svc.start_flow(self.nid, ["s1"]))

    def reply_flow(self, reply, sid=None):
        return self._in_turn(lambda: self.svc.reply_flow(self.nid, reply), sid)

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
                if table in ("change_log", "changes", "file_token", "jobs"):  # 后台活干到哪一步不跟着退回
                    continue
                columns = [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")')]
                rows = [
                    {
                        c: v for c, v in zip(columns, row) if c not in ("line_serial", "last_used")
                    }  # 流水号、对话最近使用时间
                    for row in conn.execute(f'SELECT * FROM "{table}"')
                ]
                if rows:  # 没开过流程时 flow.db 里连表都没有
                    out[table] = sorted(rows, key=repr)
            return out
        finally:
            conn.close()

    def snapshot(self):
        """整库、流程进度、书目录里的其它文件（改动记录、后台活、流水号、最近使用时间、会话和记录、用量除外）。"""
        book = self.root / self.nid
        files = {
            p.relative_to(book).as_posix(): p.read_text(encoding="utf-8")
            for p in book.rglob("*")
            if p.is_file()
            and p.relative_to(book).parts[0] not in ("会话", "轨迹")
            and ".db" not in p.name
            and p.name != "用量.jsonl"
        }
        return {"book": self.tables("book.db"), "flow": self.tables(novels.FLOW_DB), "files": files}

    # ---- 造数据（在对话第一句之前，等于作者早就有的东西） ----

    def card(self, *, planned=0, done=0, **kwargs):
        cid = cardstore.new_card_id(self.root, self.nid)
        shelf.add_card(self.root, self.nid, cid, CARD_TEXT, volume_id=self.vol, **kwargs)
        for n in range(planned):
            row = chapterstore.add_planned_chapter(self.root, self.nid, cid, task=f"任务{n + 1}")
            chapterstore.update_chapter(self.root, self.nid, cid, row["id"], {"end_state": f"章末{n + 1}"})
        for n in range(done):
            chapterstore.add_card_chapter(self.root, self.nid, cid, f"第{n}章", f"正文{n}")
        return cid

    def chapters(self, card):
        return chapterstore.read_card_chapters(self.root, self.nid, card, statuses=chapterstore.CHAPTER_STATUSES)


GUIDE_WITH_RULES = _guide()


# ---- B6：每条 AI 路由各真跑一次再退回 ----


def _plan_generate(b):
    cid = b.card()
    b.reply(plan_reply(2))
    return f"/cards/{cid}/plan/generate", None


def _annotate(b):
    cid = b.card(planned=2)
    first = b.chapters(cid)[0]["id"]
    changed = {"target": f"chapter:{first}", "field": "task", "value": "慢慢打听"}
    b.reply(json.dumps({"changes": [changed], "reply": "改了"}, ensure_ascii=False))
    note = {"target": {"kind": "chapter_task", "chapter_id": first}, "text": "再慢一点"}
    return f"/cards/{cid}/annotations/apply", {"notes": [note]}


def _accept(b):
    return f"/cards/{b.card(planned=1, source='ai', pending='new')}/accept", None


def _reject(b):
    return f"/cards/{b.card(planned=1, source='ai', pending='new')}/reject", None


def _write_chapter(b):
    cid = b.card(planned=1)
    b.reply(CHAPTER, "罗兰入席。", UPDATE)
    return f"/cards/{cid}/chapters/write", {"items": [{"mode": "new"}]}


def _resume(b):
    cid = b.card(planned=1)

    def stopped(job):
        raise Stopped

    detail = {"items": [{"mode": "new", "chapter_id": None}], "rest": False, "wrote": 0, "done": []}
    job = b.svc.jobs.start(b.nid, cid, "write", "写第 1 章", stopped, detail)
    builders.finish_jobs(b.svc, b.nid)
    b.reply(CHAPTER, "罗兰入席。", UPDATE)
    return f"/jobs/{job['id']}/resume", None


def _retry_update(b):
    cid = b.card(done=1)
    chapter = b.chapters(cid)[0]["id"]
    chapterstore.update_chapter(b.root, b.nid, cid, chapter, {"update_error": "上次失败"})
    b.reply(json.dumps({"线记录": [{"线": "旧线", "原文": "正文0"}]}, ensure_ascii=False))
    return f"/cards/{cid}/chapters/{chapter}/update/retry", None


def _proposal(b):
    ability_proposal.propose(b.root, b.nid, "改概述", {"overview": "新概述"}, b.svc.categories)


def _abilities_accept(b):
    _proposal(b)
    return "/abilities/proposal/accept", None


def _abilities_reject(b):
    _proposal(b)
    return "/abilities/proposal/reject", None


def _pending(verb):
    def case(b):
        line = lines.create_line(b.root, b.nid, "AI 提的线", state="pending")["id"]
        return f"/pending/{line}/{verb}", None

    return case


_CARD = "/api/novels/{novel_id}/cards/{card_id}"
_NOVEL = "/api/novels/{novel_id}"
# 路由 -> (造数据并给出请求, 书的内容该不该变)
CASES = {
    _CARD + "/plan/generate": (_plan_generate, True),
    _CARD + "/annotations/apply": (_annotate, True),
    _CARD + "/accept": (_accept, True),
    _CARD + "/reject": (_reject, True),
    _CARD + "/chapters/write": (_write_chapter, True),
    _CARD + "/chapters/{chapter_id}/update/retry": (_retry_update, True),
    _NOVEL + "/jobs/{job_id}/resume": (_resume, True),
    _NOVEL + "/abilities/proposal/accept": (_abilities_accept, True),
    _NOVEL + "/abilities/proposal/reject": (_abilities_reject, True),
    _NOVEL + "/pending/{obj_id}/accept": (_pending("accept"), True),
    _NOVEL + "/pending/{obj_id}/reject": (_pending("reject"), True),
}


def test_every_ai_route_has_a_case():
    assert set(CASES) == set(trace.AI_ROUTES)


@pytest.mark.parametrize("route", CASES)
def test_rewinding_undoes_what_each_ai_route_wrote(tmp_path, route):
    b = Book(tmp_path)
    b.say("开始", "好")
    case, writes = CASES[route]
    tail, body = case(b)
    before = b.snapshot()
    b.post(b.url(tail), body)
    assert b.model.i == len(b.model.script), "脚本没用完"
    assert (b.snapshot() != before) is writes
    assert b.rewind() == []
    assert b.snapshot() == before


def test_rewinding_undoes_each_step_of_the_opening_flow(tmp_path):
    b = Book(tmp_path)
    b.say("开始", "好")
    before = b.snapshot()
    b.start_flow()
    assert b.snapshot() != before
    assert b.rewind() == [] and b.snapshot() == before
    b.say("再开始", "好")
    b.reply(RESPOND, WORLD_DRAFT)
    b.start_flow()
    b.reply_flow(OPENING_ANSWER)
    assert b.svc.pending_flow(b.nid) == {"pending": False}  # 这本书标成了开完
    assert b.rewind() == [] and b.snapshot() == before


# 作者自己动手的：不记，所以不会被退回撤掉
_AUTHOR = {
    ("PUT", "/genres"),
    ("PUT", ""),
    ("DELETE", ""),
    ("PUT", "/docs/{doc_id}"),
    ("PUT", "/docs/{faction_id}/intro"),
    ("POST", "/factions"),
    ("POST", "/docs/{faction_id}/people"),
    ("PUT", "/docs/{faction_id}/people/{person_id}"),
    ("POST", "/volumes"),
    ("PUT", "/volumes/{volume}"),
    ("PUT", "/volumes/{volume}/outline"),
    ("PUT", "/volumes/{volume}/console"),
    ("DELETE", "/volumes/{volume}"),
    ("POST", "/volumes/{volume}/demote"),
    ("POST", "/shelf/move"),
    ("POST", "/cards"),
    ("POST", "/cards/{card_id}/promote"),
    ("PUT", "/cards/{card_id}"),
    ("DELETE", "/cards/{card_id}"),
    ("PUT", "/cards/{card_id}/console"),
    ("POST", "/cards/{card_id}/restore"),
    ("PUT", "/cards/{card_id}/endpoint"),
    ("POST", "/cards/{card_id}/chapters"),
    ("PUT", "/cards/{card_id}/chapters/{chapter_id}/plan"),
    ("PUT", "/cards/{card_id}/chapters/{chapter_id}"),
    ("DELETE", "/cards/{card_id}/chapters/{chapter_id}"),
    ("POST", "/jobs/{job_id}/stop"),
    ("DELETE", "/jobs/{job_id}"),
    ("POST", "/cards/{card_id}/shifts"),
    ("PUT", "/cards/{card_id}/shifts/{shift_id}"),
    ("DELETE", "/cards/{card_id}/shifts/{shift_id}"),
    ("PUT", "/abilities"),
    ("POST", "/changes/{change_id}/undo"),
    ("POST", "/changes/{change_id}/redo"),
    ("POST", "/lines"),
    ("PUT", "/lines/{line_id}"),
    ("DELETE", "/lines/{line_id}"),
    ("POST", "/lines/{line_id}/merge"),
    ("POST", "/lines/{line_id}/records"),
    ("PUT", "/records/{record_id}/entries"),
    ("PUT", "/records/{record_id}/marks"),
    ("PUT", "/records/{record_id}/span"),
    ("POST", "/records/{record_id}/spawn"),
    ("DELETE", "/records/{record_id}"),
    ("POST", "/seeds"),
    ("PUT", "/seeds/{seed_id}"),
    ("DELETE", "/seeds/{seed_id}"),
    ("POST", "/people/{person_id}/states"),
    ("POST", "/people/{person_id}/resources"),
    ("PUT", "/resources/{resource_id}"),
    ("DELETE", "/resources/{resource_id}"),
    ("POST", "/resources/{resource_id}/changes"),
    ("PUT", "/resource-changes/{change_id}"),
    ("DELETE", "/resource-changes/{change_id}"),
}
# 回复在后台线程里跑，由 chat/agent.py 自己登记
_CHAT = {("POST", "/chat/{session_id}" + x) for x in ("", "/step", "/answer")}
_PROVIDER = "/api/settings/providers/{provider}"
# 和书的内容无关
_UNRELATED = {
    ("POST", "/api/novels"),
    ("PUT", _PROVIDER),
    ("DELETE", _PROVIDER),
    ("PUT", _PROVIDER + "/models"),
    ("DELETE", _PROVIDER + "/models"),
    ("PUT", _PROVIDER + "/favorites"),
    *(("PUT", "/api/settings/" + x) for x in ("tasks/{task}", "default", "compact-at")),
    ("PUT", "/api/test-input/{role}"),
    ("DELETE", "/api/test-input/{role}"),
    ("PUT", "/api/test-input-dry-run"),
    ("POST", _NOVEL + "/opened"),
    ("POST", _CARD + "/seen"),
    ("POST", _NOVEL + "/chat-sessions"),
    ("PUT", _NOVEL + "/chat-sessions/{session_id}"),
    ("DELETE", _NOVEL + "/chat-sessions/{session_id}"),
    *(("POST", _NOVEL + "/chat/{session_id}/" + x) for x in ("stop", "compact", "rewind", "fork")),
}


def test_every_write_route_is_sorted_into_one_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    app = create_app(Service(tmp_path, FakeModels(lambda: None), GUIDE, PLAN_GUIDE))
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
    noted = b.card(planned=2)
    written = b.card(planned=1)
    first_chapter = b.chapters(noted)[0]["id"]
    before = b.snapshot()

    b.say("开始", "好")
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
    b.say(
        "改设定、书名",
        ai_message("", edit, ("set_book", {"title": "新书名"})),
        "好",
        scope="world",
    )
    b.say("记卷基调", ai_message("", ("set_volume_notes", {"tone": "冷"})), "好", scope=f"volume:{b.vol}")
    b.say("问我", ai_message("", ASK))
    card = b.history()["pending"]
    b.reply(ai_message("", ("edit_content", {**edit[1], "new_text": "答卡后又改"})), "好")
    b.post(
        b.url(f"/chat/{b.sid}/answer"),
        {"page_scope": "world", "answer": ANSWER, "interrupt_id": card["interrupt_id"]},
    )
    b.post(b.card_url(accepted, "/accept"))
    b.post(b.card_url(rejected, "/reject"))
    changed = {"target": f"chapter:{first_chapter}", "field": "task", "value": "慢慢打听"}
    b.reply(json.dumps({"changes": [changed], "reply": "改了"}, ensure_ascii=False))
    note = {"target": {"kind": "chapter_task", "chapter_id": first_chapter}, "text": "再慢一点"}
    b.post(b.card_url(noted, "/annotations/apply"), {"notes": [note]})
    b.start_flow()
    b.reply(RESPOND, WORLD_DRAFT)
    b.reply_flow(OPENING_ANSWER)
    saved = b.reply_flow({"action": "save"})
    assert "打赢区域 boss" in docs.get_doc(tmp_path, b.nid, DOC_ID)["text"], saved
    b.start_flow()  # 走完就清空了断点：再开一次，留一条停在半路的流程
    b.reply(CHAPTER, "罗兰入席。", UPDATE)
    b.post(b.card_url(written, "/chapters/write"), {"items": [{"mode": "new"}]})

    results = [m.text for m in stored_memory(b.svc, b.nid, b.sid) if m.type == "tool"]
    assert len(results) == 5 and not [x for x in results if "失败" in x or "用不了" in x], results
    after = b.snapshot()
    assert novels.get_meta(tmp_path, b.nid)["title"] == "新书名"
    assert len(after["book"]["cards"]) == 4 and after["book"]["line_records"] and after["flow"] != before["flow"]
    if restarted:
        db.dispose(tmp_path, b.nid)
        b.restart()
    assert b.rewind() == []
    assert b.snapshot() == before
    assert b.history()["messages"] == []


def test_hand_edits_stay_and_are_reported(tmp_path):
    b = Book(tmp_path)
    other = docs.find_by_name(tmp_path, b.nid, "主角卡", b.svc.categories)["id"]
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "AI 改的总纲", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好")
    b.call("PUT", b.url(f"/docs/{DOC_ID}"), {"body": "手改的总纲"})
    b.call("PUT", b.url(f"/docs/{other}"), {"body": "手写的主角"})
    kept = b.rewind()
    assert [(k["table"], k["key"], k["reason"]) for k in kept] == [("docs", {"id": DOC_ID}, "后来又改过")]
    assert docs.get_doc(tmp_path, b.nid, DOC_ID)["text"] == "手改的总纲"
    assert docs.get_doc(tmp_path, b.nid, other)["text"] == "手写的主角"


def test_answering_a_shared_card_in_a_fork_can_be_rewound(tmp_path):
    b = Book(tmp_path)
    b.say("问我", ai_message("", ASK))
    b.say("先聊别的", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    pending = b.history(made)["pending"]
    before = b.snapshot()
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "答卡后改的", "summary": "换了总纲"})
    b.reply(ai_message("", edit), "好")
    body = {"page_scope": "world", "answer": ANSWER, "interrupt_id": pending["interrupt_id"]}
    b.post(b.url(f"/chat/{made}/answer"), body, session=made)
    assert b.snapshot() != before
    # 新对话里能退的只有共有的那句话：提问不撤，回答之后写的要撤
    assert b.rewind(sid=made) == []
    assert b.snapshot() == before


def test_retrying_a_shared_sentence_in_a_fork_can_be_rewound(tmp_path):
    b = Book(tmp_path)
    b.reply(ai_message(""))  # 空回复：这句话记下了、没答上
    res = b.call("POST", b.url(f"/chat/{b.sid}"), {"page_scope": "world", "text": "改总纲"})
    assert "event: error" in res.text
    b.say("先聊别的", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    before = b.snapshot()
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "重试改的", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好", sid=made, retry=True)
    assert b.turns(made) == b.turns()[:1] and b.snapshot() != before
    assert b.rewind(sid=made) == []
    assert b.snapshot() == before


# ---- B8、B9 ----


def test_fork_at_the_third_sentence(tmp_path):
    b = Book(tmp_path)
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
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
    cards = b.call("GET", b.url(f"/volumes/{b.vol}/cards")).json()
    for card in cards:
        chapters = b.call("GET", b.card_url(card["id"], "/chapters")).json()
        assert [c["position"] for c in chapters] == list(range(1, len(chapters) + 1))
    stored = sorted(c["position"] for c in b.snapshot()["book"].get("cards", []))
    assert stored == list(range(1, len(cards) + 1))


def test_a_line_recreated_by_the_author_blocks_the_restore(tmp_path):
    b = Book(tmp_path)
    proposed = lines.create_line(tmp_path, b.nid, "同名", state="pending")["id"]
    b.say("开始", "好")
    b.post(b.url(f"/pending/{proposed}/reject"))
    mine = b.post(b.url("/lines"), {"name": "同名"}).json()["id"]
    kept = b.rewind()
    assert [(k["table"], k["key"]["id"]) for k in kept] == [("lines", proposed)]
    assert [x["id"] for x in b.call("GET", b.url("/lines")).json() if x["name"] == "同名"] == [mine]
    assert_positions_in_order(b)


def test_a_flow_pushed_by_another_session_stays_whole(tmp_path):
    b = Book(tmp_path)
    other = b.new_session()
    b.say("开始", "好")
    b.start_flow()
    b.reply(RESPOND, WORLD_DRAFT)
    b.reply_flow(OPENING_ANSWER, sid=other)
    flow = b.tables(novels.FLOW_DB)
    kept = b.rewind()
    assert [(k["table"], k["reason"]) for k in kept] == [("flow", "这条固定步骤后来又往下走过，整条保留")]
    assert b.tables(novels.FLOW_DB) == flow
    with novels.session(tmp_path, b.nid) as s:  # 开完书的书不再认进行中的流程：先当没开完
        novels.get_book(s, b.nid).world_done = []
    assert b.svc.pending_flow(b.nid)["kind"] == "review"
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
    b.reply(CHAPTER, "罗兰入席。", UPDATE)
    model.armed = True
    b.call("POST", b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})  # 马上返回，章在后台写
    try:
        assert model.started.wait(10)
        before, session = b.snapshot(), (tmp_path / b.nid / "会话" / f"{b.sid}.jsonl").read_bytes()
        res = b.call("POST", b.url(f"/chat/{b.sid}/rewind"), {"uuid": turn}, status=400)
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
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "改后的总纲", "summary": "换了总纲"})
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

    # 固定步骤
    at = len(b.model.seen)
    b.start_flow()
    b.reply(RESPOND, WORLD_DRAFT)
    b.reply_flow(OPENING_ANSWER)
    flow = [x for x in b.call("GET", b.url(f"/requests?session={b.sid}")).json() if x["job"]]
    assert [x["job"] for x in flow] == ["补完世界观"] * 2
    for row, sent in zip(flow, b.model.seen[at:]):
        _check_seen(b, row["id"], sent)

    # 起草
    at = len(b.model.seen)
    draft = ("draft_content", {"target": f"outline:{b.vol}", "brief": "写一稿"})
    b.say("起草", ai_message("", draft), OUTLINE, "好")
    [row] = [x for x in b.call("GET", b.url("/requests")).json() if x["job"].startswith("起草")]
    assert row["session"] == b.sid
    _check_seen(b, row["id"], b.model.seen[at + 1])

    # 写章：按章能找到
    cid = b.card(planned=1)
    chapter = b.chapters(cid)[0]["id"]
    at = len(b.model.seen)
    b.reply(CHAPTER, "罗兰入席。", UPDATE)
    b.post(b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})
    wrote = b.call("GET", b.url(f"/requests?chapter={chapter}")).json()
    assert [x["role"] for x in wrote] == ["plan_chapter_draft", "chapter_summary", "line_update"]
    for row, sent in zip(wrote, b.model.seen[at:]):
        _check_seen(b, row["id"], sent)
    assert _check_seen(b, wrote[0]["id"], b.model.seen[at])["system"] == load_prompt("plan_chapter_draft")


def test_the_test_supplement_is_shown_only_as_its_mark(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVEL_TEST_INPUTS", "1")
    b = Book(tmp_path)
    test_input.put("plan_chapter_draft", "只给开发看的补充")
    try:
        cid = b.card(planned=1)
        b.reply(CHAPTER, "罗兰入席。", UPDATE)
        b.post(b.card_url(cid, "/chapters/write"), {"items": [{"mode": "new"}]})
    finally:
        test_input.reset()
    first = b.call("GET", b.url("/requests")).json()[0]
    sent = b.call("GET", b.url(f"/requests/{first['id']}")).json()["messages"][0]["content"]
    assert sent == b.model.seen[0][1].content.split(test_input.MARK)[0] + test_input.MARK
    assert "只给开发看的补充" not in "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.jsonl"))


def test_an_unknown_call_is_404(tmp_path):
    b = Book(tmp_path)
    b.call("GET", b.url("/requests/nothing"), status=404)


def test_shared_changes_are_listed_and_undone_once_no_branch_keeps_the_sentence(tmp_path):
    b = Book(tmp_path)
    before = b.snapshot()["book"]["docs"]
    edit = ("edit_content", {"ref": f"doc:{DOC_ID}", "new_text": "AI 改的总纲", "summary": "换了总纲"})
    b.say("改总纲", ai_message("", edit), "好")
    b.say("第二句", "好")
    made = b.post(b.url(f"/chat/{b.sid}/fork"), {"uuid": b.turns()[1]}).json()["id"]
    kept = b.rewind()
    assert [(k["table"], k["name"], k["reason"]) for k in kept if k["table"] == "docs"] == [
        ("docs", "总纲", "另一个对话里也有这句")
    ]
    assert docs.get_doc(tmp_path, b.nid, DOC_ID)["text"] == "AI 改的总纲"
    assert b.rewind(sid=made) == []  # 原对话已经退掉了这句：不算共有
    assert b.snapshot()["book"]["docs"] == before
