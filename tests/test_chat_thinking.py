"""世界观页先想后答：回复前单独想一次（自己读技巧），答卡后也想；别的页面不变；停止、出错、刷新、压缩。"""

import json
import threading
from typing import Any

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_history,
    chat_send,
    chat_session,
    quiet_picker,
    write_skill,
)
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import Field

from novel_platform.chat import compress, memory
from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import ability_proposal, docs, novels, plan, state

pytestmark = pytest.mark.thinking

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
QUESTION = {"id": "q", "header": "走法", "question": "偏哪一路？", "options": [], "multi": False}
ASK = ("ask_user", {"type": "question", "card": {"questions": [QUESTION]}})
ANSWER = {"answers": {"q": {"choices": [], "text": "两种都要"}}}
READ = ("read_skill", {"name": "松紧循环"})
THOUGHT = "## 结论\n- 先问他偏哪一路"


@pytest.fixture(autouse=True)
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    write_skill(root, "松紧循环", cell="01_故事引擎", 层="全书", 正文="松紧循环的原文")
    write_skill(root, "卖点一句话", cell="02_总纲", 层="全书", 保底="是", 正文="卖点的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script, **kwargs):
    fake = kwargs.pop("model", None) or FakeToolChat(script=list(script), strict=True, **kwargs)
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    outline = docs.find_by_name(svc.root, nid, "大纲", svc.categories)
    docs.write_doc(svc.root, nid, outline["id"], "大纲全文：手册多出三页")
    return svc, nid, fake


def requests(fake, prompt: str) -> list[list]:
    head = load_prompt(prompt)[:40]
    return [r for r in fake.seen if isinstance(r[0], SystemMessage) and r[0].content.startswith(head)]


def of(events, name: str) -> list[dict]:
    return [e["data"] for e in events if e["event"] == name]


def tokens(events) -> str:
    return "".join(d["text"] for d in of(events, "token"))


def said_of(request) -> str:
    return [m.content for m in request if isinstance(m, HumanMessage)][-1]


def shown(history) -> list[dict]:
    return [m for m in history["messages"] if m.get("event") in ("thought", "think_failed")]


@pytest.mark.parametrize("opening", [True, False])
def test_the_world_page_thinks_with_skills_before_replying(tmp_path, opening):
    thought = AIMessage(content=[{"type": "thinking", "thinking": "内部想法"}, {"type": "text", "text": THOUGHT}])
    svc, nid, fake = make(tmp_path, [ai_message("先读一条。", READ), thought, ai_message("回复")])
    if not opening:
        for step in GUIDE["steps"]:
            state.mark_world_done(svc.root, nid, step["id"])
    events = list(chat_send(svc, nid, "world", "聊聊卖点"))

    assert [e["event"] for e in events if e["event"] != "token"] == ["thinking", "thought", "done"]
    assert tokens(events) == "回复"  # 思考的字不混进回复
    [data] = of(events, "thought")
    assert data["skills"] == ["松紧循环"]
    assert data["text"] == f"先读一条。\n\n{THOUGHT}\n\n## 模型内部思考摘要\n内部想法"

    first, second = requests(fake, "chat_think")
    assert first[0].content.startswith(load_prompt("chat_think"))
    assert "- 松紧循环：" in first[0].content and "- 卖点一句话：" in first[0].content
    assert "松紧循环的原文" not in first[0].content
    asked = first[1].content
    assert "大纲全文：手册多出三页" in asked and asked.endswith("## 作者说的话\n聊聊卖点")
    assert ("## 开书要用的材料" in asked) == opening
    assert "松紧循环的原文" in second[-1].content

    [reply] = requests(fake, "chat_world")
    assert reply[0].content == load_prompt("chat_world")
    assert f"## 回复前想好的\n先读一条。\n\n{THOUGHT}\n\n## 当前位置" in said_of(reply)
    assert "内部想法" not in said_of(reply) and "原文" not in said_of(reply)
    assert shown(chat_history(svc, nid)) == [{"role": "event", "event": "thought", "data": data}]


def test_the_think_input_carries_the_earlier_talk_and_people(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想一"), ai_message("回一"), ai_message("想二"), ai_message("回二")])
    faction = docs.find_by_name(svc.root, nid, "未分配", svc.categories)
    docs.add_person(svc.root, nid, faction["id"], {"name": "林默", "body": "新员工的全文", "tags": []})
    list(chat_send(svc, nid, "world", "第一句"))
    list(chat_send(svc, nid, "world", "第二句", quote={"ref": "doc:abcabcabcabc", "text": "引的这段"}))
    asked = requests(fake, "chat_think")[1][1].content
    assert "作者：第一句\nAI：回一" in asked and "新员工的全文" in asked
    assert "引的这段" in asked and asked.endswith("## 作者说的话\n第二句")
    assert "想一" not in asked  # 上一轮的思考不算对话


def test_answering_a_card_thinks_again_and_the_thought_is_not_the_authors_words(tmp_path):
    script = [ai_message("想一"), ai_message("", ASK), ai_message("", READ), ai_message(THOUGHT), ai_message("好")]
    svc, nid, fake = make(tmp_path, script)
    list(chat_send(svc, nid, "world", "聊聊"))
    events = list(chat_answer(svc, nid, "world", ANSWER))

    assert [e["event"] for e in events if e["event"] != "token"] == ["thinking", "thought", "done"]
    assert tokens(events) == "好"
    [data] = of(events, "thought")
    assert data == {"skills": ["松紧循环"], "text": THOUGHT}
    asked = requests(fake, "chat_think")[1][1].content
    assert asked.endswith("## 作者在卡上的回答\n作者的回答：\n- 偏哪一路？：两种都要")
    result = requests(fake, "chat_world")[-1][-1]
    assert isinstance(result, ToolMessage)
    assert result.content.endswith(f"两种都要\n\n## 回复前想好的\n{THOUGHT}")

    history = chat_history(svc, nid)
    assert len(shown(history)) == 2
    [card] = [m["data"] for m in history["messages"] if m.get("event") == "asked"]
    assert card["answers"] == ["偏哪一路？：两种都要"]
    assert memory.author_words(stored_messages(svc, nid)) == ["聊聊", "偏哪一路？：两种都要"]


def test_an_empty_reply_after_a_card_is_still_reported(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("想"), ai_message("", ASK), ai_message("想"), ai_message("")])
    list(chat_send(svc, nid, "world", "聊聊"))
    events = list(chat_answer(svc, nid, "world", ANSWER))
    assert [e["event"] for e in events] == ["thinking", "thought", "error"]


@pytest.mark.parametrize("page", ["volume", "card", "new_card", "deduce"])
def test_other_pages_and_deduce_do_not_think(tmp_path, page):
    svc, nid, fake = make(tmp_path, [ai_message("", ASK), ai_message("好")])
    svc.get_pick_model = lambda: FakeToolChat(script=[ai_message('{"names": []}')])
    volume = plan.first_volume(svc.root, nid)
    card = plan.add_card(svc.root, nid, plan.new_card_id(svc.root, nid), "", "# 卡", volume=volume)
    scope = {"volume": f"volume:{volume}", "card": f"card:{card['id']}", "new_card": f"volume:{volume}"}.get(
        page, "world"
    )
    sid = chat_session(svc, nid, scope, deduce=page == "deduce")
    kwargs = {"new_card_page": page == "new_card"}
    events = list(svc.chat.send(nid, sid, scope, "聊聊", **kwargs))
    waiting = svc.chat.history(nid, sid)["pending"]
    events += list(svc.chat.answer(nid, sid, scope, ANSWER, interrupt_id=waiting["interrupt_id"], **kwargs))
    assert not {"thinking", "thought", "think_failed"} & {e["event"] for e in events}
    assert requests(fake, "chat_think") == [] and len(fake.seen) == 2
    assert "回复前想好的" not in str([m.content for m in fake.seen[-1][1:]])


class Failing(FakeToolChat):
    """脚本里放异常的那一次调用直接抛出。"""

    def _next(self, messages):
        item = super()._next(messages)
        if isinstance(item, Exception):
            raise item
        return item


def test_a_failed_think_still_replies_and_says_why(tmp_path):
    svc, nid, fake = make(tmp_path, [], model=Failing(script=[RuntimeError("想的时候断了"), ai_message("照常回复")]))
    events = list(chat_send(svc, nid, "world", "聊聊"))
    assert tokens(events) == "照常回复" and events[-1]["event"] == "done"
    [failed] = of(events, "think_failed")
    assert "想的时候断了" in failed["reason"]
    assert "回复前想好的" not in said_of(fake.seen[-1])
    assert shown(chat_history(svc, nid)) == [{"role": "event", "event": "think_failed", "data": failed}]


def test_a_think_that_writes_nothing_counts_as_failed(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message(""), ai_message("照常回复")])
    events = list(chat_send(svc, nid, "world", "聊聊"))
    assert "空内容" in of(events, "think_failed")[0]["reason"] and tokens(events) == "照常回复"


class Drip(FakeToolChat):
    """脚本里的 None：思考吐出一块后停住，等测试放行，之后接着吐。"""

    gate: Any = Field(default_factory=threading.Event)
    reached: Any = Field(default_factory=threading.Event)
    ended: Any = Field(default_factory=threading.Event)
    produced: int = 0

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.script[self.i] is not None:
            yield from super()._stream(messages, stop, run_manager, **kwargs)
            return
        self.i += 1
        self.seen.append(list(messages))
        try:
            for chunk in FakeToolChat(script=[ai_message("想" * 100)])._stream(messages):
                self.produced += 1
                yield chunk
                self.reached.set()
                self.gate.wait(10)
        finally:
            self.ended.set()


@pytest.mark.parametrize("during", ["say", "answer"])
def test_stopping_while_thinking_cuts_it_off_and_no_reply_is_made(tmp_path, during):
    script = [None] if during == "say" else [ai_message("想"), ai_message("", ASK), None]
    svc, nid, fake = make(tmp_path, [], model=Drip(script=script))
    sid = chat_session(svc, nid, "world")
    if during == "say":
        events = chat_send(svc, nid, "world", "聊聊")
    else:
        list(chat_send(svc, nid, "world", "聊聊"))
        events = chat_answer(svc, nid, "world", ANSWER)
    assert next(events)["event"] == "thinking"
    assert fake.reached.wait(5)
    assert svc.chat.stop(nid, sid) == {"stopped": True, "busy": False}
    assert [e["event"] for e in events] == ["stopped", "done"]
    fake.gate.set()
    assert fake.ended.wait(5)
    assert fake.produced < 3 and len(fake.seen) == len(script)  # 掐断了，也没有回复调用
    history = chat_history(svc, nid)
    assert not history["busy"] and history["pending"] is None
    assert history["messages"][-1]["event"] == "stopped"
    if during == "answer":
        [card] = [m["data"] for m in history["messages"] if m.get("event") == "asked"]
        assert card["answers"] == ["偏哪一路？：两种都要"]


def test_the_think_call_is_recorded_in_usage_and_trace(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", READ), ai_message(THOUGHT), ai_message("回复")], tokens=(7, 3))
    list(chat_send(svc, nid, "world", "聊聊"))
    assert [u["block"] for u in state.read_usage(svc.root, nid)] == ["聊天思考", "聊天思考", "聊天"]
    path = svc.root / nid / "轨迹" / f"{chat_session(svc, nid)}.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    models = [r for r in rows if r["kind"] == "model"]
    expected = [("chat_think", "聊天思考")] * 2 + [("chat_world", "聊天")]
    assert [(r["role"], r["block"]) for r in models] == expected


def test_compressing_replaces_earlier_thoughts_with_a_short_note(tmp_path, monkeypatch):
    long = "很长的思考" * 400
    script = [
        ai_message(long),
        ai_message("", ASK),
        ai_message(long),
        ai_message("回一"),
        ai_message("想二"),
        ai_message("摘要"),
        ai_message("回二"),
    ]
    svc, nid, fake = make(tmp_path, script)
    list(chat_send(svc, nid, "world", "第一句"))
    list(chat_answer(svc, nid, "world", ANSWER))
    monkeypatch.setattr(compress, "COMPRESS_AT", 100)
    stored = stored_messages(svc, nid)
    now = HumanMessage("现在这句", id="now", additional_kwargs={"chat": {"text": "现在这句"}})
    older = HumanMessage("更早的" * 10, id="old", additional_kwargs={"chat": {"text": "更早"}})
    monkeypatch.setattr(compress, "_recent_start", lambda messages: 1)
    out, _ = compress.context_for([older, *stored, now], None, lambda text: "摘要")
    text = "\n".join(m.text for m in out)
    assert "很长的思考" not in text
    assert text.count("（回复前想过，原文已省略）") == 2 and "两种都要" in text
    assert "很长的思考" in "\n".join(m.text for m in stored)  # 记忆里的原消息不变


def think_input(fake) -> str:
    """最近一次思考调用的用户消息。"""
    return requests(fake, "chat_think")[-1][1].content


def finish_opening(svc, nid):
    for step in GUIDE["steps"]:
        state.mark_world_done(svc.root, nid, step["id"])


def test_the_think_input_shows_the_latest_unsaved_drafts(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    quiet_picker(svc)  # 起草时挑技巧的调用不能吃掉聊天脚本
    engine = docs.find_by_name(svc.root, nid, "故事引擎", svc.categories)
    world = docs.find_by_name(svc.root, nid, "世界观", svc.categories)

    def draft(doc):
        return ai_message("", ("draft_content", {"target": f"doc:{doc['id']}", "brief": "写"}))

    heads = ("爽点来源", "松紧节奏", "冲突来源", "总基调与文风", "中段燃料")
    engine_text = "\n".join(f"{head}：内容" for head in heads)
    first, second, third = f"{engine_text}\n引擎第一稿", f"{engine_text}\n引擎第二稿", "地理：世界观的稿"
    fake.script += [ai_message("想"), draft(engine), ai_message(first), ai_message("行吗")]
    list(chat_send(svc, nid, "world", "起草引擎"))
    fake.script += [ai_message("想"), draft(engine), ai_message(second), draft(world), ai_message(third)]
    fake.script += [ai_message("行吗")]
    list(chat_send(svc, nid, "world", "重写，再起草世界观"))
    fake.script += [ai_message("想"), ai_message("好")]
    list(chat_send(svc, nid, "world", "改第二段"))
    asked = think_input(fake)
    assert "## 还没写进库的稿" in asked and "引擎第二稿" in asked and "世界观的稿" in asked
    assert "引擎第一稿" not in asked

    [saved] = [d for d in memory.open_drafts(stored_messages(svc, nid)) if d["title"] == "世界观"]
    fake.script += [
        ai_message("想"),
        ai_message("", ("save_draft", {"draft_id": saved["draft_id"]})),
        ai_message("写了"),
    ]
    list(chat_send(svc, nid, "world", "世界观可以，写进去"))
    fake.script += [ai_message("想"), ai_message("好")]
    list(chat_send(svc, nid, "world", "接着聊"))
    drafts = think_input(fake).split("## 还没写进库的稿")[1].split("## 这本书现在的设定")[0]
    assert "引擎第二稿" in drafts and "世界观的稿" not in drafts  # 入库的在设定里给，不再算稿


def test_the_think_input_shows_the_abilities_the_pending_proposal_and_the_book(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    finish_opening(svc, nid)
    novels.rename(svc.root, nid, "手册多三页")
    novels.set_genres(svc.root, nid, ["悬疑"])
    overview = ability_proposal.overview_doc(svc.root, nid, svc.categories)
    docs.write_doc(svc.root, nid, overview["id"], "概述只出现一次")
    add = {"op": "add", "parent": "root", "kind": "rule", "data": {"name": "已有规则", "text": "不能回头"}}
    ability_proposal.propose(svc.root, nid, "先立一条", {"ops": [add], "overview": None}, svc.categories)
    ability_proposal.accept(svc.root, nid, svc.categories)
    new = {**add, "data": {"name": "待定规则", "text": "午夜闭门"}}
    ability_proposal.propose(svc.root, nid, "再立一条", {"ops": [new], "overview": None}, svc.categories)
    list(chat_send(svc, nid, "world", "聊聊规则"))
    asked = think_input(fake)
    assert "## 作品\n书名：手册多三页；题材：悬疑" in asked
    page = svc.chat._tool_context(nid, Page("world"), svc.chat._mode(nid, Page("world"), False))
    [read_abilities] = [t for t in build_tools(page) if t.name == "read_abilities"]
    assert f"## 能力与规则\n{read_abilities.func()[0]}" in asked
    assert asked.count("概述只出现一次") == 1
    waiting = asked.split("## 还没采纳的能力与规则修改")[1]
    assert "再立一条" in waiting and "待定规则" in waiting and "午夜闭门" in waiting


def test_each_person_appears_once_in_the_think_input(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    faction = docs.find_by_name(svc.root, nid, "未分配", svc.categories)
    docs.add_person(svc.root, nid, faction["id"], {"name": "林默", "body": "新员工的全文", "tags": ["主角"]})
    list(chat_send(svc, nid, "world", "聊聊"))
    asked = think_input(fake)
    assert asked.count("新员工的全文") == 1 and "### 林默（未分配）\n标签：主角\n\n新员工的全文" in asked


@pytest.mark.parametrize("opening", [True, False])
def test_the_reply_can_read_the_same_skills_the_think_step_lists(tmp_path, tmp_path_factory, monkeypatch, opening):
    root = tmp_path_factory.mktemp("more_skills")
    write_skill(root, "引擎格子条", cell="01_故事引擎")
    write_skill(root, "全书层条目", 层="全书")
    write_skill(root, "资料条", cell="10_资料库")
    write_skill(root, "想卖点候选", cell="05_别的格子", 层="章")  # 只靠点名读得到
    write_skill(root, "卷页的条", cell="03_卷纲", 层="卷")
    monkeypatch.setenv("SKILLS_DIR", str(root))
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    if not opening:
        finish_opening(svc, nid)
    list(chat_send(svc, nid, "world", "聊聊"))
    catalog = requests(fake, "chat_think")[0][0].content.split("## 技巧目录\n")[1]
    listed = {line[2:].split("：")[0] for line in catalog.splitlines()}
    page = Page("world")
    tools = {t.name: t for t in build_tools(svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, False)))}
    readable = {line[2:].split("：")[0] for line in tools["list_skills"].func()[0].splitlines()}
    assert listed == readable == {"引擎格子条", "全书层条目", "资料条", "想卖点候选"}
    assert "想卖点候选的正文" in tools["read_skill"].func(name="想卖点候选")[0]


def stored_messages(svc, nid) -> list:
    with svc.chat._saver(nid) as saver:
        thread = svc.chat._thread_id(nid, chat_session(svc, nid))
        return memory.messages_of(saver.get_tuple({"configurable": {"thread_id": thread}}))
