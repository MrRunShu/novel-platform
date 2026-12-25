"""看稿时作者说话：先判断是讨论还是改稿（flow/graph 的 consult 节点），每一版稿都作为聊天消息记下（chat/opening.py），
页面历史给每一版标 live、新对话补上正停着的那一版（ChatManager.history）。开书的助手来自 test_opening_chat。
"""

import threading

import pytest
from conftest import PLAN_GUIDE, chat_history, chat_memory, chat_session, stored_memory, talk_reply
from fake_models import FakeModels
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from test_flow_graph import DOC_CAST, ENTRY, MULTI_GUIDE, reply
from test_opening_chat import DOC_S1, DRAFT, Failing, Gated, make, of, press, send, spoken

from novel_platform.app import create_app
from novel_platform.chat import memory
from novel_platform.llm.client import load_prompt
from novel_platform.service import FLOW_DB, Service
from novel_platform.storage import novels, transcript

DISCUSS = talk_reply("discuss")  # say 是「我听明白了」
REVISE = talk_reply("revise")  # say 是「好，我按这个改。」
NO_MORE = "这一步改稿的次数用完了"
TALKED_SECTION = "## 这一版看稿以来聊过的"
REVISED = DOC_S1 + "，改过一稿"


class Page:
    """开书第 1 步。start 说第一句话：模型不再追问（DRAFT），接着出第 1 稿，停在看稿。script 从第 1 稿的回复写起。"""

    def __init__(self, tmp_path, script=(), model=None):
        script = [DRAFT, *script]
        self.svc, self.nid, self.chat = make(tmp_path, script, model)
        self.root, self.scope = tmp_path, "world"
        self.client = TestClient(create_app(self.svc))

    def send(self, text) -> list[dict]:
        return send(self.svc, self.nid, text)

    def start(self) -> list[dict]:
        return self.send("玄幻")

    def press(self, move) -> list[dict]:
        return press(self.svc, self.nid, move)

    def pending(self) -> dict:
        return self.svc.pending_flow(self.nid)

    def user_of(self, n: int) -> str:
        """假模型第 n 次（从 0 数）收到的用户消息。"""
        return self.chat.seen[n][-1].content

    def drafts_called(self) -> int:
        return sum(seen[0].content == load_prompt("worldbuild_draft") for seen in self.chat.seen)

    def flow_drafts(self) -> list[dict]:
        """这个对话历史里的每一版稿（data）。"""
        messages = chat_history(self.svc, self.nid)["messages"]
        return [m["data"] for m in messages if m.get("event") == "flow_draft"]


# ---- B1-B4：看稿时讨论、改稿、改稿上限 ----


def test_b1_talking_about_the_draft_does_not_redraft_it(tmp_path):
    page = Page(tmp_path, [DOC_S1, DISCUSS])
    page.start()
    events = page.send("这一卷的故事我感觉用起承转合有点不合适")
    assert spoken(events) == "我听明白了"
    assert of(events, "step")[0]["phase"] == "review"
    assert of(events, "flow_draft") == []
    assert page.drafts_called() == 1
    pending = page.pending()
    assert (pending["revisions"], pending["can_revise"]) == (0, True)


def test_b2_saying_revise_after_a_talk_redrafts_with_the_talk_and_then_clears_it(tmp_path):
    page = Page(tmp_path, [DOC_S1, DISCUSS, REVISE, REVISED, DISCUSS])
    page.start()
    page.send("这一卷的故事我感觉用起承转合有点不合适")
    revised = page.send("改吧")
    [draft] = of(revised, "flow_draft")
    assert draft["version"] == 2
    redraft = page.user_of(4)
    assert "起承转合有点不合适" in redraft and "改吧" in redraft
    page.send("这版怎么样")
    talked = page.user_of(5).split(TALKED_SECTION, 1)[1].split("## 作者这句话", 1)[0]
    assert "起承转合" not in talked


def test_b3_b4_only_real_revisions_count_and_none_after_the_limit(tmp_path):
    page = Page(tmp_path, [DOC_S1, DISCUSS, DISCUSS, DISCUSS, REVISE, REVISED, REVISE, REVISED, REVISE])
    page.start()
    for text in ("聊一句", "再聊一句", "还想聊"):
        page.send(text)
    pending = page.pending()
    assert (pending["can_revise"], pending["revisions"]) == (True, 0)
    page.send("改一下")
    page.send("再改一下")
    assert page.pending()["can_revise"] is False
    # B4：次数用完，模型说改也不改
    drafts = page.drafts_called()
    events = page.send("再改一下")
    assert page.drafts_called() == drafts
    assert spoken(events).startswith("好，我按这个改。") and NO_MORE in spoken(events)
    assert of(events, "step")[0]["phase"] == "review"


# ---- B5：一稿两份文件 ----


def test_b5b_talking_at_a_two_file_draft_only_adds_words_and_the_one_card_stays_live(tmp_path):
    """用户截图：每说一句话，同样的两份稿（一个事件里两个文件）就再出现一次。讨论只回话，稿子在聊天记录里只有一份。"""
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, ENTRY, DRAFT, DOC_CAST, DISCUSS, DISCUSS, DISCUSS])
    send(svc, nid, "玄幻")
    press(svc, nid, "save")
    first = send(svc, nid, "主角入山")
    assert [d["version"] for d in of(first, "flow_draft")] == [1]
    for text in ("反派会不会太脸谱化", "再想想", "还有一个想法"):
        talked = send(svc, nid, text)
        assert of(talked, "flow_draft") == [] and of(talked, "step")[0]["phase"] == "review"
        assert of(talked, "step")[0]["can_revise"] is True
    history = chat_history(svc, nid)["messages"]
    cast = [m["data"] for m in history if m.get("event") == "flow_draft" and m["data"]["task"] == "cast"]
    assert [(d["version"], d["live"]) for d in cast] == [(1, True)]  # 刷新后一张稿，仍能存
    pending = svc.pending_flow(nid)
    assert (pending["kind"], pending["revisions"], pending["can_revise"]) == ("review", 0, True)


# ---- B6-B8：每一版稿留在历史里，模型只看摘要，刷新后知道哪一版能存 ----


def test_b6_b7_every_version_stays_in_the_history_and_the_model_sees_only_the_note(tmp_path):
    page = Page(tmp_path, [DOC_S1, REVISE, REVISED])
    page.start()
    page.send("改吧")
    drafts = page.flow_drafts()
    assert [d["version"] for d in drafts] == [1, 2]
    assert [d["docs"][0]["text"] for d in drafts] == ["总纲全文", "总纲全文，改过一稿"]
    assert [d["live"] for d in drafts] == [False, True]
    history = chat_history(page.svc, page.nid, page.scope)["messages"]
    assert all("起草了" not in m["text"] for m in history if m["role"] == "assistant")
    # B7
    with_drafts = [m for m in chat_memory(page.svc, page.nid, page.scope) if m.additional_kwargs.get("events")]
    assert len(with_drafts) == 2
    for message in with_drafts:
        assert isinstance(message, AIMessage) and "（起草了：" in message.content
        assert "总纲全文" not in message.content
        assert message.additional_kwargs["events"][0]["event"] == "flow_draft"


def test_b8_after_a_refresh_only_the_last_version_is_live_and_none_after_saving(tmp_path):
    page = Page(tmp_path, [DOC_S1, REVISE, REVISED, ENTRY])
    page.start()
    page.send("改吧")
    sid = chat_session(page.svc, page.nid, page.scope)
    url = f"/api/novels/{page.nid}/chat/{sid}?scope={page.scope}"

    def lives() -> list[bool]:
        got = page.client.get(url)
        assert got.status_code == 200, got.text
        return [m["data"]["live"] for m in got.json()["messages"] if m.get("event") == "flow_draft"]

    assert lives() == [False, True]
    page.press("save")
    assert lives() == [False, False]
    assert [d["saved"] for d in page.flow_drafts()] == [False, True]  # 只有存下的最后一版算存下


def test_a_skipped_step_marks_no_version_as_saved(tmp_path):
    page = Page(tmp_path, [DOC_S1])
    page.start()
    page.press("skip_step")
    [drafted] = page.flow_drafts()
    assert (drafted["live"], drafted["saved"]) == (False, False)


# ---- B9：判断出错可以重试，作者的话不丢 ----


def test_b9_a_failed_judgement_retries_with_the_original_sentence(tmp_path):
    page = Page(tmp_path, [DOC_S1, RuntimeError("断了"), DISCUSS])
    page.start()
    failed = page.send("车队之间其实很残酷")
    assert "error" in [e["event"] for e in failed]
    assert page.pending()["kind"] == "error"
    page.send("重试")
    assert page.pending()["kind"] == "review"
    said = page.user_of(3).split("## 作者这句话", 1)[1]
    assert "车队之间其实很残酷" in said and "重试" not in said


# ---- B10、B11：卷页主线 ----


# ---- B12：停在 consult 时点停止再说话，不重复记稿 ----


def test_b12_stopping_during_the_judgement_does_not_record_the_draft_twice(tmp_path):
    # 第 3 次调用（判断）停住；被停掉的那次醒来会吃掉一条回复，续跑和新说的一句各一条
    script = [AIMessage(x) for x in (DRAFT, DOC_S1, DISCUSS, DISCUSS, DISCUSS)]
    page = Page(tmp_path, model=Gated(script=script, hold=2, strict=True))
    page.start()
    sid = chat_session(page.svc, page.nid, page.scope)
    events = page.svc.chat.send(page.nid, sid, page.scope, "车队之间其实很残酷")
    thread = threading.Thread(target=lambda: list(events))
    thread.start()
    assert page.chat.reached.wait(5)
    page.svc.chat.stop(page.nid, sid)
    thread.join(5)
    page.chat.gate.set()
    page.svc.pending_flow(page.nid)  # 等被停掉的那次走完
    page.send("再说一句")
    assert len(page.flow_drafts()) == 1
    with_drafts = [m for m in chat_memory(page.svc, page.nid, page.scope) if m.additional_kwargs.get("events")]
    assert len(with_drafts) == 1


# ---- B13、B14：新对话、对不上的稿 ----


def test_b13_a_new_conversation_sees_the_paused_draft(tmp_path):
    page = Page(tmp_path, [DOC_S1])
    page.start()
    made = page.svc.chat.create_session(page.nid, started_on="world")
    messages = page.svc.chat.history(page.nid, made["id"], page_scope=page.scope)["messages"]
    last = messages[-1]
    assert last["event"] == "flow_draft"
    data = last["data"]
    assert (data["task"], data["live"]) == ("s1", True)
    assert data["docs"] == page.pending()["docs"]
    stored = stored_memory(page.svc, page.nid, made["id"])
    assert memory.flow_drafts(stored) == []


def test_b14_live_needs_the_same_draft_text(tmp_path):
    page = Page(tmp_path, [DOC_S1])
    page.start()
    sid = chat_session(page.svc, page.nid, page.scope)
    [recorded] = page.flow_drafts()
    other = {**recorded, "docs": [{"name": recorded["docs"][0]["name"], "text": "另一份稿"}]}
    other.pop("live")
    event = {"event": "flow_draft", "data": other}
    stray = AIMessage("（起草了：总纲）", additional_kwargs={"shown": "", "events": [event]})
    transcript.append(page.root, page.nid, sid, stray)
    drafts = page.flow_drafts()
    assert drafts[-2]["docs"][0]["text"] == "另一份稿" and drafts[-2]["live"] is False
    assert drafts[-1]["live"] is True and drafts[-1]["docs"] == page.pending()["docs"]


def test_a_draft_left_by_the_old_volume_steps_is_shown_but_never_live(tmp_path):
    """老对话里还留着卷页固定步骤的稿和节拍的事件：历史照样打得开，那份稿不能存，节拍的事件不画。"""
    page = Page(tmp_path, [DOC_S1])
    page.start()
    sid = chat_session(page.svc, page.nid)
    old = {
        "scope": f"volume:{'a' * 12}", "task": "outline", "title": "卷纲", "version": 1, "revisions": 0,
        "docs": [{"name": "卷纲", "text": "旧卷纲稿"}], "can_revise": True,
    }  # fmt: skip
    events = [{"event": "flow_draft", "data": old}, {"event": "beats_edited", "data": {"change_id": "x"}}]
    transcript.append(page.root, page.nid, sid, AIMessage("", additional_kwargs={"shown": "", "events": events}))
    drafts = page.flow_drafts()
    assert [(d["scope"], d["live"]) for d in drafts] == [("world", True), (old["scope"], False)]
    shown = chat_history(page.svc, page.nid)["messages"]
    assert "beats_edited" not in [m.get("event") for m in shown]


# ---- 改动前就停在看稿的老检查点（没有 talks、talk）----


def _drop_new_fields(page) -> None:
    """把流程检查点改成改动前的样子：状态里没有 talks、talk 两个键（暂停照旧停在看稿）。"""
    with novels.checkpoints(page.root, page.nid, FLOW_DB) as conn:
        saver = SqliteSaver(conn)
        found = saver.get_tuple({"configurable": {"thread_id": f"{page.nid}:{page.scope}"}})
        checkpoint = found.checkpoint
        for key in ("talks", "talk"):
            checkpoint["channel_values"].pop(key, None)
            checkpoint["channel_versions"].pop(key, None)
        saver.put(found.parent_config, checkpoint, found.metadata, {})
        stored = saver.get_tuple({"configurable": {"thread_id": f"{page.nid}:{page.scope}"}}).checkpoint
        assert "talks" not in stored["channel_values"]


@pytest.mark.parametrize("verdict", ["discuss", "revise"])
def test_an_old_checkpoint_without_the_talk_fields_can_still_talk(tmp_path, verdict):
    page = Page(tmp_path, [DOC_S1, talk_reply(verdict), REVISED])
    page.start()
    _drop_new_fields(page)
    events = page.send("这一卷的故事我感觉用起承转合有点不合适")
    assert "error" not in [e["event"] for e in events]
    assert page.pending()["kind"] == "review"
    assert len(of(events, "flow_draft")) == (1 if verdict == "revise" else 0)


# ---- 回到看稿时不重复「先不问第 N 题」----


@pytest.mark.parametrize("failing", [False, True])
def test_back_at_the_review_only_the_reply_is_said_not_the_skipped_questions(tmp_path, failing):
    skips = [{"n": 2, "reason": "你已经说过了"}, {"n": 3, "reason": "你已经说过了"}]
    script = [reply("draft", say="好。", skipped=skips), DOC_S1, *([RuntimeError("断了")] if failing else []), DISCUSS]
    fake = Failing(script=[s if isinstance(s, Exception) else AIMessage(s) for s in script], strict=True)
    svc = Service(tmp_path, FakeModels(lambda: fake), MULTI_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    first = send(svc, nid, "甲")
    assert "先不问第 2 题" in spoken(first)
    talked = send(svc, nid, "这个设定是不是太普通")
    if failing:  # 判断出错，再说一句就重试：出错之后回到看稿也一样
        assert "error" in [e["event"] for e in talked]
        talked = send(svc, nid, "重试")
    assert spoken(talked) == "我听明白了"
