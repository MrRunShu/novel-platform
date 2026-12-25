"""世界观页先想后答：回复前单独想一次（自己读技巧），答卡后也想；别的页面不变；停止、出错、刷新、压缩。"""

import threading
from typing import Any

import builders
import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_history,
    chat_memory,
    chat_send,
    chat_session,
    session_rows,
    write_skill,
)
from fake_models import ROOMY, FakeModels
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import Field

from novel_platform.chat import compress, memory
from novel_platform.chat.tools import build_tools
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import abilities, cardstore, kinds, novels, shelf, state

pytestmark = pytest.mark.thinking

QUESTION = {"id": "q", "header": "走法", "question": "偏哪一路？", "options": [], "multi": False}
ASK = ("ask_user", {"type": "question", "card": {"questions": [QUESTION]}})
ANSWER = {"answers": {"q": {"choices": [], "text": "两种都要"}}}
# 世界观页的普通对话没有问题卡，答卡后再想一次靠确认卡
CONFIRM = {
    "type": "confirm",
    "text": "先问你偏哪一路？",
    "primary_label": "都要",
    "secondary_label": "再想想",
    "primary_action": "dismiss",
}
ASK_CONFIRM = ("ask_user", CONFIRM)
READ = ("find_skills", {"query": "松紧循环的原文"})
THOUGHT = "## 结论\n- 先问他偏哪一路"


@pytest.fixture(autouse=True)
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    write_skill(root, "松紧循环", purpose="松紧循环的原文")
    write_skill(root, "卖点一句话", purpose="卖点的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script, **kwargs):
    fake = kwargs.pop("model", None) or FakeToolChat(script=list(script), strict=True, **kwargs)
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    builders.entry(svc.root, nid, kinds.LAW, "员工手册", intro="比别人的多出三页")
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


def test_the_world_page_thinks_with_skills_before_replying(tmp_path):
    thought = AIMessage(content=[{"type": "thinking", "thinking": "内部想法"}, {"type": "text", "text": THOUGHT}])
    svc, nid, fake = make(tmp_path, [ai_message("先读一条。", READ), thought, ai_message("回复")])
    events = list(chat_send(svc, nid, "world", "聊聊卖点"))

    assert [e["event"] for e in events if e["event"] != "token"] == ["thinking", "thought", "done"]
    assert tokens(events) == "回复"  # 思考的字不混进回复
    [data] = of(events, "thought")
    assert data["skills"] == ["松紧循环", "卖点一句话"]  # 搜到的标题列表（库里只有这两条）
    assert data["text"] == f"先读一条。\n\n{THOUGHT}\n\n## 模型内部思考摘要\n内部想法"

    first, second = requests(fake, "chat_think")
    assert first[0].content.startswith(load_prompt("chat_think"))
    assert "## 技巧目录" not in first[0].content and "## 技巧目录" not in first[1].content  # B22：没有目录了
    assert "松紧循环的原文" not in first[0].content
    asked = first[1].content
    assert "员工手册（力量与规则）：比别人的多出三页" in asked and asked.endswith("## 作者说的话\n聊聊卖点")
    assert "## 开书要用的材料" not in asked
    assert "松紧循环的原文" in second[-1].content

    [reply] = requests(fake, "chat_world")
    assert reply[0].content == load_prompt("chat_world")
    assert f"## 回复前想好的\n先读一条。\n\n{THOUGHT}\n\n## 当前位置" in said_of(reply)
    assert "内部想法" not in said_of(reply) and "原文" not in said_of(reply)
    assert shown(chat_history(svc, nid)) == [{"role": "event", "event": "thought", "data": data}]


def test_the_think_input_carries_the_earlier_talk_and_people(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想一"), ai_message("回一"), ai_message("想二"), ai_message("回二")])
    builders.character(svc.root, nid, "林默", identity="新员工的全文")
    list(chat_send(svc, nid, "world", "第一句"))
    list(chat_send(svc, nid, "world", "第二句", quote={"ref": "entry:abcabcabcabc", "text": "引的这段"}))
    asked = requests(fake, "chat_think")[1][1].content
    assert "作者：第一句\nAI：回一" in asked and "新员工的全文" in asked
    assert "引的这段" in asked and asked.endswith("## 作者说的话\n第二句")
    assert "想一" not in asked  # 上一轮的思考不算对话


def test_answering_a_card_thinks_again_and_the_thought_is_not_the_authors_words(tmp_path):
    script = [
        ai_message("想一"),
        ai_message("", ASK_CONFIRM),
        ai_message("", READ),
        ai_message(THOUGHT),
        ai_message("好"),
    ]
    svc, nid, fake = make(tmp_path, script)
    list(chat_send(svc, nid, "world", "聊聊"))
    events = list(chat_answer(svc, nid, "world", "secondary"))

    assert [e["event"] for e in events if e["event"] != "token"] == ["thinking", "thought", "done"]
    assert tokens(events) == "好"
    [data] = of(events, "thought")
    assert data == {"skills": ["松紧循环", "卖点一句话"], "text": THOUGHT}
    asked = requests(fake, "chat_think")[1][1].content
    assert asked.endswith("## 作者在卡上的回答\n作者点了「再想想」。")
    result = requests(fake, "chat_world")[-1][-1]
    assert isinstance(result, ToolMessage)
    assert result.content.endswith(f"再想想」。\n\n## 回复前想好的\n{THOUGHT}")

    history = chat_history(svc, nid)
    assert len(shown(history)) == 2
    [card] = [m["data"] for m in history["messages"] if m.get("event") == "asked"]
    assert card["label"] == "再想想"
    assert memory.author_words(stored_messages(svc, nid)) == ["聊聊"]


def test_an_empty_reply_after_a_card_is_still_reported(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("想"), ai_message("", ASK_CONFIRM), ai_message("想"), ai_message("")])
    list(chat_send(svc, nid, "world", "聊聊"))
    events = list(chat_answer(svc, nid, "world", "secondary"))
    assert [e["event"] for e in events] == ["thinking", "thought", "error"]


@pytest.mark.parametrize("page", ["volume", "card"])
def test_other_pages_do_not_think(tmp_path, page):
    svc, nid, fake = make(tmp_path, [ai_message("", ASK), ai_message("好")])
    volume = builders.volume(svc.root, nid)
    card = shelf.add_card(svc.root, nid, cardstore.new_card_id(svc.root, nid), "# 卡", volume_id=volume)
    scope = {"volume": f"volume:{volume}", "card": f"card:{card['id']}"}[page]
    sid = chat_session(svc, nid, scope)
    events = list(svc.chat.send(nid, sid, scope, "聊聊"))
    waiting = svc.chat.history(nid, sid)["pending"]
    events += list(svc.chat.answer(nid, sid, scope, ANSWER, interrupt_id=waiting["interrupt_id"]))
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
    script = [None] if during == "say" else [ai_message("想"), ai_message("", ASK_CONFIRM), None]
    svc, nid, fake = make(tmp_path, [], model=Drip(script=script))
    sid = chat_session(svc, nid, "world")
    if during == "say":
        events = chat_send(svc, nid, "world", "聊聊")
    else:
        list(chat_send(svc, nid, "world", "聊聊"))
        events = chat_answer(svc, nid, "world", "secondary")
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
        assert card["label"] == "再想想"


def test_the_think_call_is_recorded_in_usage_and_trace(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", READ), ai_message(THOUGHT), ai_message("回复")], tokens=(7, 3))
    list(chat_send(svc, nid, "world", "聊聊"))
    assert [u["block"] for u in state.read_usage(svc.root, nid)] == ["聊天思考", "聊天思考", "聊天"]
    models = [r for r in session_rows(svc.root, nid, chat_session(svc, nid)) if r["kind"] == "request"]
    expected = [("chat_think", "聊天思考")] * 2 + [("chat_world", "聊天")]
    assert [(r["role"], r["block"]) for r in models] == expected


def test_compressing_replaces_earlier_thoughts_with_a_short_note(tmp_path, monkeypatch):
    long = "很长的思考" * 400
    script = [
        ai_message(long),
        ai_message("", ASK_CONFIRM),
        ai_message(long),
        ai_message("回一"),
        ai_message("想二"),
        ai_message("摘要"),
        ai_message("回二"),
    ]
    svc, nid, fake = make(tmp_path, script)
    list(chat_send(svc, nid, "world", "第一句"))
    list(chat_answer(svc, nid, "world", "secondary"))
    stored = stored_messages(svc, nid)
    now = HumanMessage("现在这句", id="now", additional_kwargs={"chat": {"text": "现在这句"}})
    older = HumanMessage("更早的" * 10, id="old", additional_kwargs={"chat": {"text": "更早"}})
    monkeypatch.setattr(compress, "_start", lambda view, budget: 1)
    out, _ = compress.fit([older, *stored, now], None, lambda *_: "摘要", compress.Budget(100, ROOMY))
    text = "\n".join(m.text for m in out)
    assert "很长的思考" not in text
    assert text.count("（回复前想过，原文已省略）") == 2 and "再想想" in text
    assert "很长的思考" in "\n".join(m.text for m in stored)  # 记忆里的原消息不变


def think_input(fake) -> str:
    """最近一次思考调用的用户消息。"""
    return requests(fake, "chat_think")[-1][1].content


def test_the_think_input_shows_the_latest_unsaved_draft(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    volume = builders.volume(svc.root, nid)

    def say(text, *script):
        fake.script += [ai_message("想"), *script]
        list(chat_send(svc, nid, "world", text))

    draft = ai_message("", ("draft_outline", {"volume": f"outline:{volume}", "brief": "写"}))
    first, second = ("## 这一卷讲什么\n第一稿", "## 这一卷讲什么\n第二稿")
    say("起草卷纲", draft, ai_message(first), ai_message("行吗"))
    say("重写", draft, ai_message(second), ai_message("行吗"))
    say("改第二段", ai_message("好"))
    asked = think_input(fake)
    assert "## 还没写进库的稿" in asked and "第二稿" in asked and "第一稿" not in asked

    saved = memory.open_draft(stored_messages(svc, nid))
    say("可以，写进去", ai_message("", ("save_draft", {"draft_id": saved["draft_id"]})), ai_message("写了"))
    say("接着聊", ai_message("好"))
    assert "还没写进库的稿" not in think_input(fake)  # 入库了就不再算稿


def test_the_think_input_shows_the_powers_the_pending_proposal_and_the_book(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    with novels.session(svc.root, nid) as s:
        novels.rename(s, "手册多三页")

    def system(name, text):
        return [{"op": "add", "parent": "root", "kind": "system", "data": {"name": name, "text": text}}]

    with novels.session(svc.root, nid) as s:
        novels.set_tags(s, ["悬疑", "", "冷"])
        abilities.apply(s, system("夜班等级", "熬得越久越高"))
        abilities.propose(s, "再加一套", system("手册残页", "午夜才看得见"))
    list(chat_send(svc, nid, "world", "聊聊规则"))
    asked = think_input(fake)
    assert "## 作品\n书名：手册多三页；流派和基调：悬疑、冷" in asked
    now, waiting = asked.split("## 还没点头的力量体系改动")
    assert "夜班等级" in now and "熬得越久越高" in now and "手册残页" not in now
    assert "再加一套" in waiting and "手册残页" in waiting and "午夜才看得见" in waiting


def test_the_think_input_shows_secrets_and_later_plans_once(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    faction = builders.entry(svc.root, nid, kinds.FACTION, "夜班组")
    builders.character(
        svc.root, nid, "林默", identity="新员工的全文", main=faction, secret="来找人", later="会当上组长"
    )
    list(chat_send(svc, nid, "world", "聊聊"))
    asked = think_input(fake)
    assert asked.count("新员工的全文") == 1 and "林默（夜班组）" in asked
    assert "秘密：来找人" in asked and "以后的打算：会当上组长" in asked


def test_the_world_page_reply_and_the_think_step_both_use_find_skills_and_no_catalog_is_listed(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("想"), ai_message("好")])
    list(chat_send(svc, nid, "world", "聊聊"))
    assert "## 技巧目录" not in "\n".join(str(m.content) for r in fake.seen for m in r)  # B22
    page = "world"
    tools = {t.name for t in build_tools(svc.chat._tool_context(nid, page, svc.chat._mode(page)))}
    assert {n for n in tools if "skill" in n} == {"find_skills"}


def stored_messages(svc, nid) -> list:
    return chat_memory(svc, nid)
