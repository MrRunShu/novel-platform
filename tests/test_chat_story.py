"""大活接进聊天：正有事在问作者时他打的字算什么；从聊天里把一本书从第一句话走到写完一章再退回。"""

import json
import re
import time

import builders
import fake_app
import fake_world
import pytest
from conftest import FakeToolChat, ai_message, chat_history, chat_send, chat_tools
from fake_story import Teller, new, thought
from fastapi.testclient import TestClient
from test_deduce import AIMS, Tale

from novel_platform import deduce, inbox
from novel_platform.chat import todo
from novel_platform.chat.todo import picked_in
from novel_platform.chat.work_tools import Remark
from novel_platform.storage import author_notes, chapterstore, chat_sessions, novels

FORK = ("deduce_think", 1)
WAYS = [{"key": "o1", "text": "绕路", "effect": ""}, {"key": "o2", "text": "硬闯", "effect": ""}]
YES_NO = [{"key": "yes", "text": "要", "effect": ""}, {"key": "no", "text": "换一件事", "effect": ""}]
ISSUE = [{"key": k, "text": x, "effect": ""} for k, x in (("fix", "解决"), ("line", "留作故事线"), ("ignore", "忽略"))]


# ---- 他打的字算不算选了 ----


@pytest.mark.parametrize(
    ("options", "said", "found"),
    [
        (WAYS, "绕路", ("o1", "")),
        (WAYS, "那就硬闯吧", ("o2", "")),
        (WAYS, "第二个，他胆子大", ("o2", "他胆子大")),
        (WAYS, "选1", ("o1", "")),
        (YES_NO, "要，但是只在夜里查", ("yes", "但是只在夜里查")),
        (YES_NO, "好的", ("yes", "")),
        (YES_NO, "不要", ("no", "")),
        (ISSUE, "忽略", ("ignore", "")),
    ],
)
def test_a_choice_said_in_plain_words_counts(options, said, found):
    assert picked_in({"options": options}, said) == found


@pytest.mark.parametrize(
    ("options", "said"),
    [
        (WAYS, "绕路会怎样？"),
        (WAYS, "绕路是不是太平了"),
        (WAYS, "别绕路"),
        (WAYS, "绕路，硬闯，我都喜欢"),
        (YES_NO, "要不先聊聊主角"),
        (YES_NO, "我想要一把刀"),
        (YES_NO, "这条规矩是谁定的"),
        (ISSUE, "这个问题怎么解决"),
        (ISSUE, "先不管它"),
    ],
)
def test_anything_less_plain_does_not(options, said):
    assert picked_in({"options": options}, said) is None


def test_a_yes_to_what_the_ai_just_asked_is_not_an_answer_to_the_push():
    assert picked_in({"options": YES_NO}, "要", "要我把书名改了吗？") is None
    assert picked_in({"options": YES_NO}, "要", "他会冷一点。") == ("yes", "")


# ---- 推演停着、推着的时候说话 ----


class _Mixed(Teller):
    """推演照讲故事的来；聊天照 script 来，发出去的消息记在 seen。"""

    chat: FakeToolChat

    def bind_tools(self, tools, **kwargs):
        return self.chat


def _stopped(tmp_path, *script, odd=None) -> tuple[Tale, FakeToolChat, dict]:
    """停在第 1 步等他选路的推演，和聊天用的假模型。"""
    chat = FakeToolChat(script=list(script))
    t = Tale(tmp_path, _Mixed(odd or {FORK: thought("桥断了", 走向不同=True)}, chat=chat))
    job = t.push("ask")
    assert job["state"] == "waiting"
    return t, chat, job


def _say(t: Tale, text: str) -> list[dict]:
    return list(chat_send(t.svc, t.nid, f"card:{t.card}", text))


def _heard(chat: FakeToolChat) -> str:
    return next(m.content for m in reversed(chat.seen[-1]) if m.type == "human")


CHATTER = (
    "这座桥是谁修的？",
    "我昨天看了个电影，也是断桥",
    "岑野小时候怕水吗",
    "你觉得这本书会有人看吗？",
    "好累啊",
    "绕路是不是太平了",
    "要不先聊聊主角",
    "他弟弟以后也要出场",
    "哈哈哈",
    "先放着",
)


def test_ten_lines_about_other_things_never_answer_for_him(tmp_path):
    t, chat, job = _stopped(tmp_path, *[ai_message("嗯，说说看。")] * len(CHATTER))
    for text in CHATTER:
        _say(t, text)
        assert "问题还摆在那里" in _heard(chat)
    assert t.svc.jobs.read(t.nid, job["id"])["detail"]["question"] == job["detail"]["question"]
    assert t.steps[0]["choice"] == ""


def test_a_plain_choice_goes_straight_to_the_push(tmp_path):
    t, chat, job = _stopped(tmp_path, ai_message("行，硬闯。"))
    _say(t, "硬闯，他等不及了")
    t.wait(job)
    assert t.steps[0]["choice"] == "硬闯" and "他选了「硬闯」" in _heard(chat)
    [done] = [m["data"] for m in _history(t) if m.get("event") == "done"]
    assert done["title"] == "他怎么办？" and done["answer"].startswith("硬闯")


def test_the_ai_may_answer_a_fork_only_with_his_own_words(tmp_path):
    t, _, job = _stopped(tmp_path)
    key = job["detail"]["question"]["options"][1]["key"]
    tool = chat_tools(t.svc, t.nid, f"card:{t.card}", said="他脾气急，肯定直接冲过去")["answer_question"].func
    assert tool(key=key, words="就硬闯")[0].startswith("失败")  # 他没说过这几个字
    assert tool(key="o9", words="直接冲过去")[0].startswith("失败")
    assert not tool(key=key, words="肯定直接冲过去")[0].startswith("失败")
    t.wait(job)
    assert t.steps[0]["choice"] == "硬闯"


def test_a_new_rule_is_never_guessed_even_by_the_tool(tmp_path):
    rule = new("路引", kind="规矩", hinders=True)
    t, chat, job = _stopped(tmp_path, ai_message("嗯。"), odd={FORK: thought("关口要路引", 新东西=[rule])})
    question = job["detail"]["question"]
    assert question["about"] == "new"
    _say(t, "这规矩听着挺有意思")
    assert "没有点明选哪个" in _heard(chat)
    tool = chat_tools(t.svc, t.nid, f"card:{t.card}", said="这规矩听着挺有意思")["answer_question"].func
    assert "要他自己点" in tool(key="yes", words="挺有意思")[0]
    assert t.svc.jobs.read(t.nid, job["id"])["detail"]["question"] == question
    assert not todo.can_answer_by_words({"about": "way", "adds": [{"ref": "entry:x"}]})  # 选路顺带加规矩的也不行


def test_what_he_says_while_it_is_pushing_is_passed_on(tmp_path):
    chat = FakeToolChat(script=[ai_message("好。")])
    t = Tale(tmp_path, _Mixed(chat=chat, hold_on=("deduce_think", 3)))
    job = deduce.start(t.svc, t.nid, t.card, mode="auto", aims=AIMS)
    assert t.teller.reached.wait(20)
    _say(t, "后面冷一点")
    assert t.look["run"]["said"] == [{"n": 3, "text": "后面冷一点"}] and "已经转过去了" in _heard(chat)
    t.teller.release.set()
    t.wait(job)
    assert _history(t)[-1]["data"]["title"] == "推演「过江」推完了"  # 做完留一份交代，能整次撤
    assert _history(t)[-1]["data"]["change_id"] == t.look["run"]["id"]


def _history(t: Tale) -> list[dict]:
    return chat_history(t.svc, t.nid, f"card:{t.card}")["messages"]


def test_the_ai_hears_what_was_finished_since_he_last_spoke(tmp_path):
    t, chat, job = _stopped(tmp_path, ai_message("好。"), ai_message("看到了。"))
    _say(t, "绕路")
    t.wait(job)
    _say(t, "推得怎么样")
    assert "## 上一轮以后做完的事\n- 推演「过江」推完了：推好了" in _heard(chat)


# ---- 「不要」 ----


def test_a_complaint_becomes_a_rule_he_can_change_and_take_back(tmp_path, monkeypatch):
    app, made = fake_app.build(tmp_path)
    svc, client, nid = app.state.service, TestClient(app), made["novel_id"]
    rule = {
        "same": ["n1"],
        "where": "以后都别写恐怖片",
        "rule": "不写吓人的死法",
        "why": "他不爱看",
        "edge": "受伤可以写",
    }
    monkeypatch.setitem(fake_world.REPLIES, "tidy_no", lambda user, n: rule)
    with novels.session(tmp_path, nid) as s:  # 以前说过一次同样的事，这回才要整理
        author_notes.add(s, author_notes.NO, "别吓人")
    list(chat_send(svc, nid, "lines", "以后都别写恐怖片"))
    row = _wait_for(lambda: [m["data"] for m in chat_history(svc, nid)["messages"] if m.get("event") == "rule"])[0]
    assert row["text"] == "我记成：不写吓人的死法"
    url = f"/api/novels/{nid}/requirements/{row['note_id']}"
    assert client.put(url, json={"text": "不写血腥"}).json()["text"] == "不写血腥"
    assert client.delete(url).json()["change_id"]


def test_the_chat_rewrites_a_paragraph_he_dislikes_but_only_after_he_agrees(tmp_path):
    app, made = fake_app.build(tmp_path)
    svc, nid = app.state.service, made["novel_id"]
    card = builders.card(tmp_path, nid)
    chapter = builders.chapter(tmp_path, nid, card, body="他翻开手册。\n\n灯灭了。\n\n有人敲门。")
    tool = chat_tools(svc, nid, f"card:{card}")["revise_text"]
    remark = {"chapter": f"chapter:{chapter}", "sentence": "灯灭了", "opinion": "写慢一点"}
    text, [started] = tool.func(remarks=[Remark(**remark)])
    assert started["data"]["kind"] == "rework" and "还没做完" in text
    builders.finish_jobs(svc, nid)
    assert chapterstore.read_card_chapters(tmp_path, nid, card)[0]["body"].split("\n\n")[1] == "灯灭了。"
    [item] = inbox.listing(svc, nid, card)
    inbox.act(svc, nid, item["id"], inbox.Reply("yes"))
    assert chapterstore.read_card_chapters(tmp_path, nid, card)[0]["body"].split("\n\n")[1] != "灯灭了。"
    assert "找不到" in tool.func(remarks=[Remark(**{**remark, "sentence": "没有这一句"})])[0]


def test_asking_in_chat_to_write_to_the_end_shows_a_confirmation_and_starts_nothing(tmp_path):
    a = Author(tmp_path)
    card = builders.card(tmp_path, a.nid)
    a.page = f"card:{card}"
    a.say("后面都交给你，一路写到写完")
    [confirm] = [m["data"]["card"] for m in a.history() if m.get("event") == "confirm"]
    assert confirm["id"] == f"relay:{card}" and "最后一章" in confirm["body"]
    assert a.svc.jobs.holder(a.nid, card) is None and a.reports() == []


def _wait_for(check, seconds: float = 10):
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, "等超时了"
        time.sleep(0.02)
    return found


# ---- 从第一句话走到写完一章 ----


class Author:
    """只在聊天里写书的作者：说话、点待处理里的卡。每个请求都要是 200。"""

    def __init__(self, root) -> None:
        fake_app._calls.clear()
        fake_app._teller = Teller({("deduce_think", 3): thought("桥断了", 走向不同=True)})
        app, _ = fake_app.build(root)
        self.svc, self.client, self.root = app.state.service, TestClient(app), root
        self.nid = self.post("/api/novels", {"title": ""})["novel_id"]
        self.url = f"/api/novels/{self.nid}"
        self.sid = self.post(f"{self.url}/chat-sessions", {"started_on": "world"})["id"]
        self.page = "world"

    def post(self, url: str, body: dict) -> dict:
        reply = self.client.post(url, json=body, headers={"X-Chat-Session": getattr(self, "sid", "")})
        assert reply.status_code == 200, f"{url} {reply.status_code} {reply.text}"
        return reply.json()

    def say(self, text: str) -> str:
        body = {"page_scope": self.page, "text": text}
        reply = self.client.post(f"{self.url}/chat/{self.sid}", json=body)
        assert reply.status_code == 200 and "event: error" not in reply.text, reply.text
        self.settle()
        return "".join(json.loads(x)["text"] for x in re.findall(r"event: token\ndata: (.*)", reply.text))

    def settle(self) -> None:
        builders.finish_jobs(self.svc, self.nid)

    def inbox(self) -> list[dict]:
        return self.client.get(f"{self.url}/inbox").json()

    def answer(self, item: dict, key: str, **more) -> None:
        self.post(f"{self.url}/inbox/{item['id']}/act", {"key": key, **more})
        self.settle()

    def history(self) -> list[dict]:
        return self.client.get(f"{self.url}/chat/{self.sid}").json()["messages"]

    def reports(self) -> list[dict]:
        return [m["data"] for m in self.history() if m.get("event") == "report"]


def test_an_author_writes_a_chapter_without_leaving_the_chat(tmp_path):
    a = Author(tmp_path)
    svc, nid = a.svc, a.nid

    # 新书说一句 → 开书 → 主角
    a.say("我想写末日公路，跟着车队逃命")
    for _ in range(40):
        waiting = [x for x in a.inbox() if x["id"].startswith("open:")]
        if not waiting:
            break
        [item] = waiting
        a.answer(item, item["options"][0]["key"])
    assert svc.opening.look(nid)["step"] == "" and a.reports()[-1]["title"] == "世界观和主角都定好了"

    # 第一张卡 → 开推，停两次：一次打字选，一次点卡；推的时候没停过的地方说一句
    a.say("新故事卡：过江")
    [card] = [x["id"] for x in a.client.get(f"{a.url}/shelf").json()]
    a.page = f"card:{card}"
    a.say("开推吧")
    [question] = [x for x in a.inbox() if x["id"].startswith("ask:")]
    a.say("他现在身上还有多少钱")
    assert question in a.inbox()  # 聊别的，问题还摆着
    a.say("绕路")
    assert question not in a.inbox()
    for item in [x for x in a.inbox() if x["id"].startswith("ask:")]:
        a.answer(item, "yes" if item["type"] == "batch" else "ignore")
    push = a.reports()[-1]
    assert push["title"] == "推演「过江」推完了" and push["change_id"]

    # 分章 → 写一章 → 收下变化
    a.say("分章吧")
    assert a.reports()[-1]["title"] == "分好章了"
    a.say("写下一章")
    written = a.reports()[-1]
    assert written["title"].startswith("写好了第 1 章")
    for item in [x for x in a.inbox() if x["type"] == "batch"]:
        a.answer(item, "yes")

    # 撤销一处；推演不跟着退回走，别的跟着
    before = a.say("改名：过江记")
    assert before == "好了。" and novels.get_meta(tmp_path, nid)["title"] == "过江记"
    named = next(m["data"] for m in reversed(a.history()) if m.get("event") == "book_changed")
    a.post(f"{a.url}/changes/{named['change_id']}/undo", {})
    assert novels.get_meta(tmp_path, nid)["title"] != "过江记"
    assert next(m["data"] for m in reversed(a.history()) if m.get("event") == "book_changed")["undone"] is True

    split = next(m for m in a.history() if m["role"] == "user" and m["text"] == "分章吧")
    a.post(f"{a.url}/chat/{a.sid}/rewind", {"uuid": split["uuid"]})
    assert chapterstore.chapter_index(tmp_path, nid, card) == []
    assert deduce.look(svc, nid, card)["run"]["undone"] is False
    assert a.client.get(f"{a.url}/cards/{card}/route").json()["steps"]
    assert chat_sessions.get(tmp_path, nid, a.sid)["title"]
