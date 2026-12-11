"""看稿时作者说话：先判断是讨论还是改稿（flow/graph 的 consult 节点），每一版稿都作为聊天消息记下（chat/opening.py），
页面历史给每一版标 live、新对话补上正停着的那一版（ChatManager.history）。

卷纲一步用 test_outline_step 的 page_with_mainline_done，世界观用 test_opening_chat 的 make/send，主线用 test_mainline_flow 的 Page。
"""

import threading

import pytest
from conftest import PLAN_GUIDE, chat_history, chat_memory, chat_session, talk_reply
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from test_mainline_flow import NEW_LINE, RESPOND_DRAFT, THREE, Page, events_named, mainline, node, systems
from test_flow_graph import DOC_CAST, ENTRY, MULTI_GUIDE, reply
from test_opening_chat import DOC_S1, DRAFT, Failing, Gated, doc_text, make, of, press, send
from test_outline_step import OUTLINE, REVISED, page_with_mainline_done, user_of

from novel_platform.chat import memory
from novel_platform.llm.client import load_prompt
from novel_platform.service import FLOW_DB, Service
from novel_platform.storage import novels

DISCUSS = talk_reply("discuss")  # say 是「我听明白了」
REVISE = talk_reply("revise")  # say 是「好，我按这个改。」
NO_MORE = "这一步改稿的次数用完了"
TALKED_SECTION = "## 这一版看稿以来聊过的"


def outline_drafts(page) -> int:
    """卷纲起草调过几次。"""
    return systems(page.chat).count(load_prompt("plan_outline_draft"))


def flow_drafts(page, **kwargs) -> list[dict]:
    """这个卷页对话历史里的每一版稿（data）。"""
    sid = chat_session(page.svc, page.nid, page.scope)
    messages = page.svc.chat.history(page.nid, sid, **kwargs)["messages"]
    return [m["data"] for m in messages if m.get("event") == "flow_draft"]


def spoken(events) -> str:
    return "".join(d["text"] for d in events_named(events, "token"))


# ---- B1-B4：卷纲看稿时讨论、改稿、改稿上限 ----


@pytest.mark.volume_flow
def test_b1_talking_about_the_outline_does_not_redraft_it(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE, DISCUSS])
    page.send("写吧")
    events = page.send("这一卷的故事我感觉用起承转合有点不合适")
    assert spoken(events) == "我听明白了"
    assert events_named(events, "step")[0]["phase"] == "review"
    assert events_named(events, "flow_draft") == []
    assert outline_drafts(page) == 1
    pending = page.pending()
    assert (pending["revisions"], pending["can_revise"]) == (0, True)


@pytest.mark.volume_flow
def test_b2_saying_revise_after_a_talk_redrafts_with_the_talk_and_then_clears_it(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE, DISCUSS, REVISE, REVISED, DISCUSS])
    page.send("写吧")
    page.send("这一卷的故事我感觉用起承转合有点不合适")
    revised = page.send("改吧")
    [draft] = events_named(revised, "flow_draft")
    assert draft["version"] == 2
    redraft = user_of(page, 3)
    assert "起承转合有点不合适" in redraft and "改吧" in redraft
    page.send("这版怎么样")
    talked = user_of(page, 4).split(TALKED_SECTION, 1)[1].split("## 作者这句话", 1)[0]
    assert "起承转合" not in talked


@pytest.mark.volume_flow
def test_b3_b4_only_real_revisions_count_and_none_after_the_limit(tmp_path):
    page = page_with_mainline_done(
        tmp_path, [OUTLINE, DISCUSS, DISCUSS, DISCUSS, REVISE, REVISED, REVISE, REVISED, REVISE]
    )
    page.send("写吧")
    for text in ("聊一句", "再聊一句", "还想聊"):
        page.send(text)
    pending = page.pending()
    assert (pending["can_revise"], pending["revisions"]) == (True, 0)
    page.send("改一下")
    page.send("再改一下")
    assert page.pending()["can_revise"] is False
    # B4：次数用完，模型说改也不改
    drafts = outline_drafts(page)
    events = page.send("再改一下")
    assert outline_drafts(page) == drafts
    assert spoken(events).startswith("好，我按这个改。") and NO_MORE in spoken(events)
    assert events_named(events, "step")[0]["phase"] == "review"


# ---- B5：世界观页同样适用 ----


def test_b5_the_world_steps_talk_before_redrafting_too(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, DISCUSS, REVISE, DOC_S1 + "再改"])
    send(svc, nid, "玄幻")
    talked = send(svc, nid, "这个设定是不是太普通")
    assert of(talked, "flow_draft") == [] and doc_text(svc, nid, "总纲") == ""
    revised = send(svc, nid, "改一下")
    [draft] = of(revised, "flow_draft")
    assert draft["version"] == 2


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
    pending = svc.pending_flow(nid, "world")
    assert (pending["kind"], pending["revisions"], pending["can_revise"]) == ("review", 0, True)


# ---- B6-B8：每一版稿留在历史里，模型只看摘要，刷新后知道哪一版能存 ----


@pytest.mark.volume_flow
def test_b6_b7_every_version_stays_in_the_history_and_the_model_sees_only_the_note(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE, REVISE, REVISED])
    page.send("写吧")
    page.send("改吧")
    drafts = flow_drafts(page)
    assert [d["version"] for d in drafts] == [1, 2]
    assert [d["docs"][0]["text"] for d in drafts] == [OUTLINE, REVISED]
    assert [d["live"] for d in drafts] == [False, True]
    history = chat_history(page.svc, page.nid, page.scope)["messages"]
    assert all("起草了" not in m["text"] for m in history if m["role"] == "assistant")
    # B7
    with_drafts = [m for m in chat_memory(page.svc, page.nid, page.scope) if m.additional_kwargs.get("events")]
    assert len(with_drafts) == 2
    for message in with_drafts:
        assert isinstance(message, AIMessage) and "（起草了：" in message.content
        assert OUTLINE not in message.content and REVISED not in message.content
        assert message.additional_kwargs["events"][0]["event"] == "flow_draft"


@pytest.mark.volume_flow
def test_b8_after_a_refresh_only_the_last_version_is_live_and_none_after_saving(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE, REVISE, REVISED])
    page.send("写吧")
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
    assert [d["saved"] for d in flow_drafts(page)] == [False, True]  # 只有存下的最后一版算存下


@pytest.mark.volume_flow
def test_a_skipped_step_marks_no_version_as_saved(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE])
    page.send("写吧")
    page.press("skip_step")
    [drafted] = flow_drafts(page)
    assert (drafted["live"], drafted["saved"]) == (False, False)


# ---- B9：判断出错可以重试，作者的话不丢 ----


@pytest.mark.volume_flow
def test_b9_a_failed_judgement_retries_with_the_original_sentence(tmp_path):
    page = page_with_mainline_done(tmp_path)
    page.chat = Failing(script=[AIMessage(OUTLINE), RuntimeError("断了"), AIMessage(DISCUSS)], strict=True)
    page.send("写吧")
    failed = page.send("车队之间其实很残酷")
    assert "error" in [e["event"] for e in failed]
    assert page.pending()["kind"] == "error"
    page.send("重试")
    assert page.pending()["kind"] == "review"
    said = user_of(page, 2).split("## 作者这句话", 1)[1]
    assert "车队之间其实很残酷" in said and "重试" not in said


# ---- B10、B11：卷页主线 ----


@pytest.mark.volume_flow
def test_b10_the_old_mainline_card_stays_in_the_history(tmp_path):
    revised = (node("被渔船救起"), node("卷末夺船"))
    script = [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE), REVISE, mainline(*revised, line=NEW_LINE)]
    page = Page(tmp_path, script)
    page.send("掉在海中央")
    page.send("换一个开头")
    first, second = flow_drafts(page)
    assert [n["goal"] for n in first["preview"]["nodes"]] == [n["目标"] for n in THREE]
    assert [n["goal"] for n in second["preview"]["nodes"]] == ["被渔船救起", "卷末夺船"]
    assert (first["live"], second["live"]) == (False, True)


@pytest.mark.volume_flow
def test_b11_saving_the_mainline_still_shows_the_outline_draft(tmp_path):
    page = Page(tmp_path, [RESPOND_DRAFT, mainline(*THREE, line=NEW_LINE), DISCUSS, OUTLINE], outline_done=False)
    page.send("掉在海中央")
    page.send("这条线节奏怎么样")  # 聊过再采纳：采纳的仍是这一版
    saved = page.press("save")
    [outline] = events_named(saved, "flow_draft")
    assert (outline["task"], outline["version"]) == ("outline", 1)
    main, drafted = flow_drafts(page)
    assert (main["task"], main["live"], main["saved"]) == ("mainline", False, True)  # 采纳过的那一版
    assert (drafted["task"], drafted["live"], drafted["saved"]) == ("outline", True, False)


# ---- B12：停在 consult 时点停止再说话，不重复记稿 ----


@pytest.mark.volume_flow
def test_b12_stopping_during_the_judgement_does_not_record_the_draft_twice(tmp_path):
    page = page_with_mainline_done(tmp_path)
    # 第 1 次调用（判断）停住；被停掉的那次醒来会吃掉一条回复，续跑和新说的一句各一条
    page.chat = Gated(script=[AIMessage(x) for x in (OUTLINE, DISCUSS, DISCUSS, DISCUSS)], hold=1, strict=True)
    page.send("写吧")
    sid = chat_session(page.svc, page.nid, page.scope)
    events = page.svc.chat.send(page.nid, sid, page.scope, "车队之间其实很残酷")
    thread = threading.Thread(target=lambda: list(events))
    thread.start()
    assert page.chat.reached.wait(5)
    page.svc.chat.stop(page.nid, sid)
    thread.join(5)
    page.chat.gate.set()
    page.svc.pending_flow(page.nid, page.scope)  # 等被停掉的那次走完
    page.send("再说一句")
    assert len(flow_drafts(page)) == 1
    with_drafts = [m for m in chat_memory(page.svc, page.nid, page.scope) if m.additional_kwargs.get("events")]
    assert len(with_drafts) == 1


# ---- B13、B14：新对话、对不上的稿 ----


@pytest.mark.volume_flow
def test_b13_a_new_conversation_sees_the_paused_draft(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE])
    page.send("写吧")
    made = page.svc.chat.create_session(page.nid, deduce=False, started_on="world")
    messages = page.svc.chat.history(page.nid, made["id"], page_scope=page.scope)["messages"]
    last = messages[-1]
    assert last["event"] == "flow_draft"
    data = last["data"]
    assert (data["task"], data["live"]) == ("outline", True)
    assert data["docs"] == page.pending()["docs"]
    with page.svc.chat._saver(page.nid) as saver:
        thread = page.svc.chat._thread_id(page.nid, made["id"])
        stored = memory.messages_of(saver.get_tuple({"configurable": {"thread_id": thread}}))
    assert memory.flow_drafts(stored) == []


@pytest.mark.volume_flow
def test_b14_live_needs_the_same_draft_text(tmp_path):
    page = page_with_mainline_done(tmp_path, [OUTLINE])
    page.send("写吧")
    sid = chat_session(page.svc, page.nid, page.scope)
    [recorded] = flow_drafts(page)
    other = {**recorded, "docs": [{"name": recorded["docs"][0]["name"], "text": "另一份稿"}]}
    other.pop("live")
    event = {"event": "flow_draft", "data": other}
    stray = AIMessage("（起草了：卷纲）", additional_kwargs={"shown": "", "events": [event]})
    page.svc.chat._remember(page.nid, page.svc.chat._thread_id(page.nid, sid), None, [stray])
    drafts = flow_drafts(page)
    assert drafts[-2]["docs"][0]["text"] == "另一份稿" and drafts[-2]["live"] is False
    assert drafts[-1]["live"] is True and drafts[-1]["docs"] == page.pending()["docs"]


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


@pytest.mark.volume_flow
@pytest.mark.parametrize("verdict", ["discuss", "revise"])
def test_an_old_checkpoint_without_the_talk_fields_can_still_talk(tmp_path, verdict):
    page = page_with_mainline_done(tmp_path, [OUTLINE, talk_reply(verdict), REVISED])
    page.send("写吧")
    _drop_new_fields(page)
    events = page.send("这一卷的故事我感觉用起承转合有点不合适")
    assert "error" not in [e["event"] for e in events]
    assert page.pending()["kind"] == "review"
    assert len(events_named(events, "flow_draft")) == (1 if verdict == "revise" else 0)


# ---- 回到看稿时不重复「先不问第 N 题」----


@pytest.mark.parametrize("failing", [False, True])
def test_back_at_the_review_only_the_reply_is_said_not_the_skipped_questions(tmp_path, failing):
    skips = [{"n": 2, "reason": "你已经说过了"}, {"n": 3, "reason": "你已经说过了"}]
    script = [reply("draft", say="好。", skipped=skips), DOC_S1, *([RuntimeError("断了")] if failing else []), DISCUSS]
    fake = Failing(script=[s if isinstance(s, Exception) else AIMessage(s) for s in script], strict=True)
    svc = Service(tmp_path, lambda: fake, MULTI_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    first = send(svc, nid, "甲")
    assert "先不问第 2 题" in spoken(first)
    talked = send(svc, nid, "这个设定是不是太普通")
    if failing:  # 判断出错，再说一句就重试：出错之后回到看稿也一样
        assert "error" in [e["event"] for e in talked]
        talked = send(svc, nid, "重试")
    assert spoken(talked) == "我听明白了"
