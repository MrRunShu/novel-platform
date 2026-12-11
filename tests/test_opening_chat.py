"""开书时的聊天：作者的话和按钮由聊天交给开书流程，流程的结果变成聊天事件和聊天记忆（chat/opening.py）。
流程图本身的行为在 test_flow_graph；这里测聊天这一侧：事件、记忆、停止、出错、按钮、总览。"""

import threading
from typing import Any

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    chat_session,
    leave_opening,
    talk_reply,
)
from fastapi.testclient import TestClient
from pydantic import Field
from test_api_chat import _post, _sid, _sse
from test_chat import ASK_QUESTION
from test_chat import make as make_plain_chat
from test_chat import say as plain_say
from test_chat_control import wait_until
from test_flow_graph import CAST_GUIDE, DOC_CAST, DOC_S1, DRAFT, ENTRY, FOLLOW

from novel_platform import overview
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.service import Service
from novel_platform.storage import docs, state, undo

SAVE_HINT = "点稿子下面的「存下，下一步」就写进去了"


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


class Failing(FakeToolChat):
    """脚本里放异常的那一次调用直接抛出（调用次数照样记）。"""

    def _next(self, messages):
        item = super()._next(messages)
        if isinstance(item, Exception):
            raise item
        return item


class Gated(FakeToolChat):
    """第 hold 次调用（从 0 数）开始时停住，等测试放行：模拟"模型还在想"。"""

    hold: int = 0
    gate: Any = Field(default_factory=threading.Event)
    reached: Any = Field(default_factory=threading.Event)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.i == self.hold and not self.reached.is_set():
            self.reached.set()
            self.gate.wait(10)
        return super()._generate(messages, stop, run_manager, **kwargs)


def make(tmp_path, script=(), model=None):
    """两步的小指导文件（s1 写总纲、cast 写两个派系）。script 里的字符串是模型的回复，异常原样抛出。"""
    fake = model or Failing(script=[s if isinstance(s, Exception) else ai_message(s) for s in script], strict=True)
    svc = Service(tmp_path, lambda: fake, CAST_GUIDE, plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel("书"), fake


def send(svc, nid, text, **kwargs):
    return list(chat_send(svc, nid, "world", text, **kwargs))


def press(svc, nid, move):
    return list(svc.chat.step(nid, chat_session(svc, nid, "world"), move))


def names(events):
    return [e["event"] for e in events]


def of(events, name):
    return [e["data"] for e in events if e["event"] == name]


def spoken(events):
    return "".join(d["text"] for d in of(events, "token"))


def doc_text(svc, nid, name):
    return docs.find_by_name(svc.root, nid, name, svc.categories)["text"]


# ---- 事件 ----


def test_opening_events_a_round_of_questions_has_token_and_step_and_no_option_cards(tmp_path):
    svc, nid, _ = make(tmp_path, [FOLLOW])
    client = TestClient(create_app(svc))
    sid = _sid(client, nid)
    events = _post(client, f"/api/novels/{nid}/chat/{sid}", {"text": "玄幻"})
    assert [n for n, _ in events] == ["token", "step", "done"]
    assert not {"options", "card"} & {n for n, _ in events}
    token, step = events[0][1], events[1][1]
    assert token["text"] == "主角叫什么？"
    assert step == {
        "step_id": "s1",
        "title": "故事核",
        "index": 0,
        "total": 2,
        "phase": "question",
        "question": "主角叫什么？",
        "skipped": [],
        "asked": 1,
        "followups": 1,
        "can_revise": False,
    }
    assert events[-1][1] == {"pending": False}


def test_opening_events_review_carries_the_draft_and_the_last_step_carries_the_way_to_the_volume(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, ENTRY, DRAFT, DOC_CAST])
    review = send(svc, nid, "玄幻")
    assert names(review) == ["flow_draft", "step", "done"]  # 回应是空的就不发 token
    assert of(review, "flow_draft") == [
        {
            "scope": "world",
            "task": "s1",
            "title": "故事核",
            "version": 1,
            "revisions": 0,
            "docs": [{"name": "总纲", "text": "总纲全文"}],
            "can_revise": True,
        }
    ]
    assert of(review, "step")[0]["phase"] == "review"
    press(svc, nid, "save")
    send(svc, nid, "主角入山")
    done = press(svc, nid, "save")
    [step] = of(done, "step")
    assert (step["phase"], step["step_id"], step["index"], step["total"]) == ("done", "cast", 1, 2)
    assert step["next"]["primary"]["target"].startswith(f"#/n/{nid}/volume/")
    assert names(done)[-1] == "done"


def test_a_skipped_fixed_question_is_shown_with_its_reason(tmp_path):
    from test_flow_graph import MULTI_GUIDE, reply

    skipping = reply(
        "ask", say="明白。", question="主角叫什么？", fixed=3, skipped=[{"n": 2, "reason": "你已经说过了"}]
    )
    fake = Failing(script=[ai_message(skipping)])
    svc = Service(tmp_path, lambda: fake, MULTI_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    first = send(svc, nid, "甲")  # 第 1 题回答完：模型决定跳过第 2 题
    assert spoken(first) == "明白。\n\n（先不问第 2 题：你已经说过了）\n\n主角叫什么？"
    assert of(first, "step")[0]["skipped"] == [{"n": 2, "reason": "你已经说过了"}]


# ---- 记忆 ----


def test_opening_memory_the_chat_after_the_opening_sees_the_questions_and_answers(tmp_path):
    svc, nid, fake = make(tmp_path, [FOLLOW, DRAFT, DOC_S1, ENTRY, "接着聊"])
    send(svc, nid, "玄幻")
    send(svc, nid, "叫林风")
    press(svc, nid, "save")
    history = chat_history(svc, nid)["messages"]
    assert [m["text"] for m in history if m["role"] == "user"] == ["玄幻", "叫林风", "（点了「存下，下一步」）"]
    assistant = [m["text"] for m in history if m["role"] == "assistant"]
    assert assistant[0] == "主角叫什么？" and "起草了" not in assistant[1]  # 摘要只留给模型
    [drafted] = [m["data"] for m in history if m.get("event") == "flow_draft"]
    assert drafted["docs"][0]["name"] == "总纲"
    leave_opening(svc, nid)
    send(svc, nid, "现在聊别的")
    seen = "\n".join(m.text for m in fake.seen[-1])
    for part in ("玄幻", "主角叫什么？", "叫林风", "起草了：总纲"):
        assert part in seen
    assert "总纲全文" not in seen  # 稿全文不进聊天记忆


# ---- 停止 ----


@pytest.mark.parametrize("during", ["respond", "draft"])
def test_opening_stop_keeps_the_progress_and_the_next_sentence_goes_on(tmp_path, during):
    script = [FOLLOW, FOLLOW, DRAFT, DOC_S1] if during == "respond" else [DRAFT, DOC_S1, DOC_S1, DOC_S1 + "再加一句"]
    fake = Gated(script=[ai_message(s) for s in script], hold=0 if during == "respond" else 1, strict=True)
    svc, nid, _ = make(tmp_path, model=fake)
    sid = chat_session(svc, nid, "world")
    got = []
    events = chat_send(svc, nid, "world", "玄幻")
    thread = threading.Thread(target=lambda: got.extend(events))
    thread.start()
    assert fake.reached.wait(5)
    assert svc.chat.stop(nid, sid) == {"stopped": True, "busy": False}
    thread.join(5)
    assert names(got)[-2:] == ["stopped", "done"]
    fake.gate.set()  # 被停掉的那次这时才醒过来：它做的事不许留下
    assert svc.pending_flow(nid, "world") == {"pending": False}  # 流程在节点中间，不在暂停点上；这一查也等它走完
    assert not svc.chat.is_busy(nid, sid)

    if during == "respond":
        events = send(svc, nid, "叫林风")  # 先续跑被停的回应（追问第 1 次），把新问题给作者看，再把这句话当回答
        assert "error" not in names(events) and spoken(events) == "主角叫什么？"
        shown, answered = of(events, "step")
        assert (shown["phase"], shown["followups"]) == ("question", 1)
        assert (answered["phase"], answered["followups"], answered["asked"]) == ("review", 1, 1)  # 追问只算了一次
        assert "叫林风" in fake.seen[-2][-1].content  # 他的话送进了回应，没有丢
    else:
        events = send(svc, nid, "可以")
        assert "error" not in names(events) and spoken(events) == SAVE_HINT
        assert svc.pending_flow(nid, "world")["kind"] == "review"  # 续跑把被停的起草补完了
    kinds = [m.get("event") or m["role"] for m in svc.chat.history(nid, sid)["messages"]]
    assert kinds[:3] == ["user", "stopped", "user"]  # 停止记下了，作者的话在它前面


def test_opening_stop_does_not_leave_the_stopped_reply_writing_into_the_flow(tmp_path):
    fake = Gated(script=[ai_message(DRAFT), ai_message(DOC_S1)], hold=0, strict=True)
    svc, nid, _ = make(tmp_path, model=fake)
    sid = chat_session(svc, nid, "world")
    events = chat_send(svc, nid, "world", "玄幻")
    thread = threading.Thread(target=lambda: list(events))
    thread.start()
    assert fake.reached.wait(5)
    svc.chat.stop(nid, sid)
    thread.join(5)
    fake.gate.set()
    svc.pending_flow(nid, "world")  # 等被停掉的那次走完
    assert len(fake.seen) == 1  # 它醒来后想接着起草，被掐断了，没有第二次模型调用
    assert state.world_done(svc.root, nid) == [] and doc_text(svc, nid, "总纲") == ""


# ---- 出错 ----


def test_opening_error_a_retry_counts_once_and_keeps_one_user_message(tmp_path):
    svc, nid, fake = make(tmp_path, [RuntimeError("断了"), FOLLOW])
    failed = send(svc, nid, "玄幻")
    assert names(failed) == ["error"] and "断了" in of(failed, "error")[0]["message"]
    assert svc.pending_flow(nid, "world")["kind"] == "error"  # 进度还在原地
    retried = send(svc, nid, "玄幻", retry=True)
    assert names(retried) == ["token", "step", "done"] and of(retried, "step")[0]["followups"] == 1
    assert len(fake.seen) == 2  # 失败一次、重试一次
    assert [m["text"] for m in chat_history(svc, nid)["messages"] if m["role"] == "user"] == ["玄幻"]


def test_opening_error_history_shows_the_paused_error_until_a_retry_clears_it(tmp_path):
    svc, nid, _ = make(tmp_path, [RuntimeError("断了"), FOLLOW])
    send(svc, nid, "玄幻")
    last = chat_history(svc, nid)["messages"][-1]  # 离开页面再回来：报错不进记忆，按流程现状补一项
    assert last["event"] == "flow_error"
    assert last["data"]["scope"] == "world" and "断了" in last["data"]["message"]
    assert last["data"]["retry_text"] == "玄幻"
    send(svc, nid, last["data"]["retry_text"], retry=True)
    assert all(m.get("event") != "flow_error" for m in chat_history(svc, nid)["messages"])


def test_opening_error_any_sentence_after_an_error_retries(tmp_path):
    svc, nid, _ = make(tmp_path, [RuntimeError("断了"), DRAFT, DOC_S1])
    send(svc, nid, "玄幻")
    retried = send(svc, nid, "再试一次")
    assert of(retried, "step")[0]["phase"] == "review"


# ---- 审稿时打字 ----


def test_opening_typed_ok_does_not_save_and_does_not_call_the_model(tmp_path):
    svc, nid, fake = make(tmp_path, [DRAFT, DOC_S1, talk_reply("revise"), DOC_S1 + "\n再强一点"])
    send(svc, nid, "玄幻")
    calls = len(fake.seen)
    for word in ("可以", " 好的 ", "OK", "ok", "行", "存下"):
        events = send(svc, nid, word)
        assert names(events) == ["token", "done"] and spoken(events) == SAVE_HINT
    assert len(fake.seen) == calls and doc_text(svc, nid, "总纲") == "" and state.world_done(svc.root, nid) == []
    revised = send(svc, nid, "再强一点")  # 别的话先判断是讨论还是改稿（这里判成改稿），再起草
    assert len(fake.seen) == calls + 2
    [draft] = of(revised, "flow_draft")
    assert "再强一点" in draft["docs"][0]["text"] and of(revised, "step")[0]["phase"] == "review"
    assert "再强一点" in fake.seen[-1][-1].content  # 修改要求送进了起草


# ---- 按钮 ----


def test_opening_buttons_skip_step_needs_no_model_and_asks_the_next_first_question(tmp_path):
    svc, nid, fake = make(tmp_path, [])  # 脚本是空的：谁调了模型谁就报错
    events = press(svc, nid, "skip_step")  # 还没说过话：先启动，再跳过
    assert fake.seen == [] and state.world_done(svc.root, nid) == ["s1"]
    assert spoken(events) == "这一步先跳过。\n\n角色是什么？"  # 下一步第 1 题的原文
    [step] = of(events, "step")
    assert (step["step_id"], step["index"], step["phase"], step["asked"]) == ("cast", 1, "question", 1)
    last = press(svc, nid, "skip_step")
    assert of(last, "step")[0]["phase"] == "done" and state.world_done(svc.root, nid) == ["s1", "cast"]
    assert fake.seen == []


def test_opening_buttons_save_writes_the_draft_and_goes_to_the_next_step(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, ENTRY])
    send(svc, nid, "玄幻")
    assert doc_text(svc, nid, "总纲") == ""  # 看稿时还没写进库
    events = press(svc, nid, "save")
    assert doc_text(svc, nid, "总纲") == "总纲全文" and state.world_done(svc.root, nid) == ["s1"]
    assert of(events, "step")[0]["step_id"] == "cast" and spoken(events).startswith("已存下。")


def test_the_step_route_validates_the_move_and_only_works_while_opening(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    client = TestClient(create_app(svc))
    sid = _sid(client, nid)
    url = f"/api/novels/{nid}/chat/{sid}/step"
    assert client.post(url, json={"move": "revise"}).status_code == 422
    with client.stream("POST", url, json={"move": "skip_step"}) as response:
        assert response.status_code == 200
        assert [n for n, _ in _sse(response)] == ["token", "step", "done"]
    deduce = _sid(client, nid, deduce=True)
    assert client.post(f"/api/novels/{nid}/chat/{deduce}/step", json={"move": "save"}).status_code == 400
    leave_opening(svc, nid)
    assert client.post(url, json={"move": "skip_step"}).status_code == 400


def test_a_reply_that_is_still_running_blocks_the_next_sentence(tmp_path):
    fake = Gated(script=[ai_message(DRAFT), ai_message(DOC_S1)], hold=0, strict=True)
    svc, nid, _ = make(tmp_path, model=fake)
    events = chat_send(svc, nid, "world", "玄幻")
    thread = threading.Thread(target=lambda: list(events))
    thread.start()
    assert fake.reached.wait(5)
    with pytest.raises(InvalidInput, match="正在回复"):
        chat_send(svc, nid, "world", "再来")
    fake.gate.set()
    thread.join(5)
    wait_until(lambda: not svc.chat.is_busy(nid, chat_session(svc, nid, "world")))


# ---- 没有问题卡 ----


def test_no_question_card_on_the_world_page_but_the_deduce_chat_still_gets_it(tmp_path):
    svc, nid, fake = make_plain_chat(
        tmp_path, [ai_message("", ASK_QUESTION), ai_message("好"), ai_message("", ASK_QUESTION)]
    )
    events = plain_say(svc, nid)
    assert "card" not in names(events) and spoken(events) == "好"
    [result] = [m.content for m in fake.seen[-1] if m.type == "tool"]
    assert "用不了问题卡" in result and result.startswith("失败，库里什么都没改：")
    deduce = plain_say(svc, nid, deduce=True)
    assert names(deduce)[-2:] == ["card", "done"]


# ---- 总览 ----


def test_overview_flow_follows_the_flow_and_is_null_when_there_is_none(tmp_path):
    svc, nid, _ = make(tmp_path, [FOLLOW, DRAFT, DOC_S1])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/overview"
    assert client.get(url).json()["world"]["flow"] is None
    assert not (tmp_path / nid / "flow.db").exists()  # 查询不为没开过的书建断点库
    send(svc, nid, "玄幻")
    flow = client.get(url).json()["world"]["flow"]
    assert (flow["step_id"], flow["title"], flow["index"], flow["total"]) == ("s1", "故事核", 0, 2)
    assert (flow["phase"], flow["question"], flow["skipped"], flow["docs"]) == ("question", "主角叫什么？", [], [])
    send(svc, nid, "叫林风")
    flow = client.get(url).json()["world"]["flow"]
    assert flow["phase"] == "review" and flow["docs"] == [{"name": "总纲", "text": "总纲全文"}]
    assert flow["can_revise"] is True
    press(svc, nid, "skip_step")
    press(svc, nid, "skip_step")
    assert client.get(url).json()["world"]["flow"] is None  # 走完了，断点清掉


def test_the_overview_function_without_a_flow_has_a_null_flow(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    block = overview.world_block(tmp_path, nid, svc.steps, svc.categories)
    assert block["flow"] is None and block["opening"] is True


def test_a_book_that_is_not_opening_never_routes_to_the_flow(tmp_path):
    svc, nid, fake = make(tmp_path, ["普通回复"])
    leave_opening(svc, nid)
    events = send(svc, nid, "聊聊")
    assert spoken(events) == "普通回复" and "step" not in names(events)
    assert not (tmp_path / nid / "flow.db").exists()


def test_finish_says_no_once_the_reply_was_stopped_on_the_spot():
    from novel_platform.chat.running import RunningReply

    reply = RunningReply()
    assert reply.request_stop() == "now" and reply.finish() is False
    fresh = RunningReply()
    assert fresh.finish() is True and fresh.request_stop() == "no"


def test_opening_typed_ok_ignores_trailing_punctuation_and_case(tmp_path):
    svc, nid, fake = make(tmp_path, [DRAFT, DOC_S1])
    send(svc, nid, "玄幻")
    for word in ("可以。", "好的！", "ok~", "OK!!", " 行 ，", "存下．"):
        events = send(svc, nid, word)
        assert names(events) == ["token", "done"] and spoken(events) == SAVE_HINT
    assert len(fake.seen) == 2  # 没调过模型
    paused = svc.pending_flow(nid, "world")
    assert paused["kind"] == "review" and paused["can_revise"] is True  # 改稿次数没耗


def test_opening_quote_modifier_and_notes_go_in_front_of_the_answer(tmp_path):
    svc, nid, fake = make(tmp_path, [FOLLOW])
    ref = f"doc:{docs.find_by_name(svc.root, nid, '总纲', svc.categories)['id']}"
    send(
        svc,
        nid,
        "玄幻",
        quote={"ref": ref, "text": "引的这段"},
        modifier={"ref": ref},
        notes=[("拒绝原因", "太老套")],
    )
    asked = fake.seen[-1][-1].content
    front = f"（选中：{ref}）（针对：引的这段）（补充说明「拒绝原因」：太老套）玄幻"
    assert front in asked


def test_opening_legacy_old_question_cards_are_hidden_only_in_the_opening_world_chat(tmp_path, monkeypatch):
    from conftest import quiet_picker

    from novel_platform.chat import agent
    from novel_platform.storage import plan

    svc, nid, _ = make_plain_chat(tmp_path, [ai_message("", ASK_QUESTION)] * 3)
    quiet_picker(svc)
    world = svc.chat.create_session(nid, deduce=False, started_on="world")["id"]
    deduce = svc.chat.create_session(nid, deduce=True, started_on="world")["id"]
    volume = f"volume:{plan.first_volume(svc.root, nid)}"
    list(svc.chat.send(nid, world, volume, "问我"))  # 老版本里世界观页的会话弹过问题卡
    list(svc.chat.send(nid, deduce, "world", "问我"))
    assert svc.chat.history(nid, world)["pending"] is not None
    monkeypatch.setattr(agent, "is_opening", lambda *a: True)
    assert svc.chat.history(nid, world)["pending"] is None
    assert svc.chat.history(nid, deduce)["pending"] is not None  # 推演照旧


def test_opening_legacy_a_book_with_settings_but_no_records_does_not_start_over(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    docs.write_doc(svc.root, nid, docs.find_by_name(svc.root, nid, "总纲", svc.categories)["id"], "已有的总纲")
    events = press(svc, nid, "skip_step")  # 第一步按内容算做完了：队列里只剩 cast
    [step] = of(events, "step")
    assert (step["step_id"], step["total"], step["phase"]) == ("cast", 1, "done")
    assert doc_text(svc, nid, "总纲") == "已有的总纲" and fake.seen == []


def test_opening_legacy_a_book_whose_settings_are_all_written_is_finished_at_once(tmp_path):
    from conftest import GUIDE

    svc = Service(tmp_path, lambda: Failing(script=[]), GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    docs.write_doc(svc.root, nid, docs.find_by_name(svc.root, nid, "总纲", svc.categories)["id"], "已有的总纲")
    events = send(svc, nid, "你好")
    assert of(events, "step")[0]["phase"] == "done" and state.world_done(svc.root, nid) == ["s1"]
    assert "step" in names(events) and doc_text(svc, nid, "总纲") == "已有的总纲"
