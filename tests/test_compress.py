"""上下文压缩：交给模型的永远装得下现在这个模型；平常不动一个字；压不下来说清楚；真的停得下来。

Cap 是像服务商一样会拒绝的假模型：收到的字数（连系统提示、工具说明）超过容量就报错。"""

import itertools
import json
import random
import threading
import time
import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import (
    GUIDE,
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    chat_session,
    leave_opening,
    session_rows,
    usage_of,
)
from fake_keys import MemoryKeys
from fake_models import ROOMY
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field
from test_chat import make, say
from test_chat_control import names, roles, users, wait_until

from novel_platform.app import create_app
from novel_platform.chat import compress, thinking
from novel_platform.chat.compress import Budget
from novel_platform.errors import LLMError
from novel_platform.llm.models import Models, Task
from novel_platform.llm.providers import Interface, ModelFacts, Provider
from novel_platform.llm.usage import estimate_tokens, head
from novel_platform.service import Service
from novel_platform.storage import transcript
from novel_platform.storage.app_settings import SettingsStore


class Cap(BaseChatModel):
    capacity: int = 10**9
    reply: str = "好的。"
    reports: str = "真数"  # 真数、0、不报
    slow: float = 0  # 每次回复前等多久
    refuses_summary: bool = False
    log: list = Field(default_factory=list)  # [(哪种调用, 用了多少, 消息)]
    tools_size: int = 0

    @property
    def _llm_type(self) -> str:
        return "cap"

    def bind_tools(self, tools, **kwargs):
        shown = json.dumps([convert_to_openai_tool(t) for t in tools], ensure_ascii=False)
        return self.model_copy(update={"tools_size": estimate_tokens(shown), "log": self.log})

    def _answer(self, messages) -> AIMessage:
        size = self.tools_size + sum(estimate_tokens(m.text) for m in messages)
        kind = (
            "总结"
            if "要并进摘要的对话" in messages[-1].text
            else ("想" if len(messages) == 2 and self.thinks(messages) else "聊")
        )
        self.log.append((kind, size, messages))
        if self.slow:
            time.sleep(self.slow)
        if size > self.capacity:
            raise RuntimeError(f"maximum context length is {self.capacity}, got {size}")
        if kind == "总结" and self.refuses_summary:
            raise RuntimeError("服务商出错")
        text = "摘" * 300 if kind == "总结" else self.reply
        usage = {"真数": usage_of(size, estimate_tokens(text)), "0": usage_of(0, 0), "不报": None}[self.reports]
        return AIMessage(text, usage_metadata=usage)

    @staticmethod
    def thinks(messages) -> bool:
        return "## 这本书现在的设定" in messages[-1].text

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._answer(messages))])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs: Any):
        answer = self._answer(messages)
        yield ChatGenerationChunk(message=AIMessageChunk(answer.content, usage_metadata=answer.usage_metadata))


class Talk:
    """一个对话和它能换的几个模型 {名字: Cap}；软件认的容量就是 Cap 的容量。"""

    def __init__(self, tmp_path, **models: Cap):
        self.models = models
        interface = Interface("langchain-core", "langchain_core", lambda name, *_: models[name], None)
        facts = tuple((name, ModelFacts(m.capacity)) for name, m in models.items())
        home = Provider("home", "本地", interface, "http://127.0.0.1:1", facts, needs_key=False)
        store = SettingsStore(tmp_path / "set" / "s.json", MemoryKeys())
        self.svc = Service(tmp_path / "书", Models(store, (home,)), GUIDE, PLAN_GUIDE)
        self.settings = store
        store.connect("home", None)
        self.use(next(iter(models)))
        self.nid = self.svc.create_novel("书")
        leave_opening(self.svc, self.nid)
        self.sid = chat_session(self.svc, self.nid, "world")

    def use(self, name: str) -> None:
        self.model = self.models[name]
        self.settings.assign("chat", "home", name)

    def say(self, text: str = "接着说") -> list[str]:
        """说一句，返回事件名；同时查：没有一次调用超过容量。"""
        before = len(self.model.log)
        events = names(say(self.svc, self.nid, text))
        for kind, size, _ in self.model.log[before:]:
            assert size <= self.model.capacity, f"{kind} 用了 {size}，超过 {self.model.capacity}"
        return events

    def turn_with_tools(self, sizes: list[int]) -> None:
        """记进一轮：作者一句话，AI 依次读了几份这么长的内容，最后回一句。"""
        turn = [
            HumanMessage(
                "读一下", id=_id(), additional_kwargs={"chat": {"text": "读一下", "quote": None, "modifier": None}}
            )
        ]
        for size in sizes:
            call = {"id": _id(), "name": "read_content", "args": {}}
            turn += [AIMessage("", tool_calls=[call], id=_id())]
            turn += [ToolMessage("文" * size, tool_call_id=call["id"], name="read_content", id=_id(), artifact=[])]
        for message in [*turn, AIMessage("好", id=_id())]:
            transcript.append(self.svc.root, self.nid, self.sid, message)


def _id() -> str:
    return str(uuid.uuid4())


def _broken(*_):
    raise RuntimeError("总结失败")


# ---- 换成小模型、内容特别长 ----


def test_switching_to_a_much_smaller_model_keeps_the_talk_going(tmp_path):
    talk = Talk(tmp_path, big=Cap(capacity=1_000_000), small=Cap(capacity=32_000))
    for _ in range(20):
        assert talk.say("字" * 4_000)[-1] == "done"
    assert talk.model.log[-1][1] > 80_000
    talk.use("small")
    events = talk.say()
    assert events[-1] == "done" and "error" not in events and "context_summarized" in events
    assert [k for k, *_ in talk.model.log].count("总结") > 1  # 一次装不下，分了几批
    summaries = [m for k, _, m in talk.model.log if k == "总结"]
    assert all("已有的摘要" in m[-1].text for m in summaries[1:])  # 每批都并进上一批的
    done = len(talk.model.log)
    assert talk.say()[-1] == "done"
    assert [k for k, *_ in talk.model.log[done:]] == ["聊"]  # 下一句不再压


def test_long_tool_results_from_earlier_turns_fit_the_small_model(tmp_path):
    talk = Talk(tmp_path, small=Cap(capacity=32_000))
    for _ in range(20):
        talk.turn_with_tools([8_000])
    for _ in range(4):
        events = talk.say()
        assert events[-1] == "done" and "error" not in events


def test_one_turn_that_is_too_long_by_itself_still_goes_on(tmp_path):
    """本轮 20 步工具结果，自己就装不下：前几步并进摘要，作者的话还在。"""
    messages = [HumanMessage("把 20 份都读一遍", id="h")]
    for n in range(20):
        call = {"id": f"c{n}", "name": "read_content", "args": {}}
        messages += [AIMessage("", tool_calls=[call], id=f"a{n}")]
        messages += [ToolMessage("文" * 8_000, tool_call_id=f"c{n}", name="read_content", id=f"t{n}")]
    budget = Budget(25_600, 30_400, 10_000)
    out, cache = compress.fit(messages, None, lambda *_: "摘要：读过前几份", budget)
    assert budget.fixed + sum(estimate_tokens(m.text) for m in out) <= budget.full_at
    assert isinstance(out[0], HumanMessage) and "把 20 份都读一遍" in out[0].text and "读过前几份" in out[0].text
    assert isinstance(out[1], AIMessage) and out[-1].tool_call_id == "c19"
    assert all(
        isinstance(a, AIMessage) == isinstance(b, ToolMessage) for a, b in itertools.pairwise(out[1:])
    )  # 一步没有拆开
    more = [*messages, AIMessage("读完了", id="end")]
    again, new = compress.fit(more, cache, _broken, budget)
    assert new is None and again[: len(out)] == out


def test_a_single_huge_tool_result_is_cut_short(tmp_path):
    call = {"id": "c", "name": "read_content", "args": {}}
    messages = [HumanMessage("读", id="h"), AIMessage("", tool_calls=[call], id="a")]
    messages += [ToolMessage("文" * 50_000, tool_call_id="c", name="read_content", id="t")]
    out, cache = compress.fit(messages, None, _broken, Budget(25_600, 30_400, 10_000))
    assert len(out[-1].text) < 20_400 and "装不下，已略去" in out[-1].text and 600 < cache["clip"] < 50_000
    assert len(messages[-1].text) == 50_000


def test_what_cannot_fit_says_what_really_helps():
    messages = [HumanMessage("字" * 40_000, id="h")]
    with pytest.raises(compress.TooBig) as caught:
        compress.fit(messages, None, _broken, Budget(25_600, 30_400, 10_000))
    assert "换容量更大的模型" in str(caught.value) and "重试" not in str(caught.value)
    with pytest.raises(compress.TooBig):  # 固定开销自己就装不下
        compress.fit([HumanMessage("嗨", id="h")], None, _broken, Budget(5_000, 7_600, 10_000))


# ---- 固定开销、用量、不许每轮都压 ----


def _fixed(talk: Talk) -> int:
    return talk.svc.chat._fixed_tokens(talk.nid, "world", talk.svc.chat._mode(talk.nid, "world"))


def test_fixed_costs_above_the_chosen_share_do_not_cause_a_compression_every_turn(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=32_000, reply="答" * 200))
    talk.settings.set_compact_at(20)
    assert _fixed(talk) > 6_400 * 0.9  # 前提：系统提示和工具说明已经占满压缩点
    for _ in range(12):
        assert talk.say()[-1] == "done"
    assert [k for k, *_ in talk.model.log].count("总结") <= 2


@pytest.mark.parametrize("reports", ["0", "不报"])
def test_without_a_usage_report_everything_is_estimated_and_still_fits(tmp_path, reports):
    talk = Talk(tmp_path, m=Cap(capacity=32_000, reply="答" * 2_000, reports=reports))
    talk.settings.set_compact_at("off")
    compressed = [("context_summarized" in talk.say()) for _ in range(18)]
    assert any(compressed) and not all(compressed[1:])
    assert chat_history(talk.svc, talk.nid)["used_tokens"] > _fixed(talk)


def test_usage_is_what_the_provider_reported_plus_what_came_after():
    messages = [*_said(0, 9_000), *_said(1, 30_000), HumanMessage("十个字" * 10, id="now")]
    assert compress.used_tokens(messages, None, B) == 30_036
    assert compress.used_tokens(_said(0), None, B) == 505  # 没报：估，连固定开销
    zero = AIMessage("回", id="z", usage_metadata=usage_of(0, 0), additional_kwargs=SPENT)
    assert compress.used_tokens([HumanMessage("问", id="h"), zero], None, B) == 504
    thought = AIMessage("回", id="z", usage_metadata=usage_of(1_000, 900, think=800), additional_kwargs=SPENT)
    assert compress.used_tokens([thought], None, B) == 1_100  # 想的过程不会再发回去


B = Budget(ROOMY, ROOMY, 500, "甲")
SPENT = {"spent": B.spent()}


def _said(n: int, tokens: int | None = None) -> list:
    usage = usage_of(tokens - 10, 10) if tokens else None
    reply = AIMessage(f"回{n}", id=f"a{n}", usage_metadata=usage, additional_kwargs=SPENT)
    return [HumanMessage(f"第{n}句", id=f"h{n}"), reply]


def test_a_report_from_another_model_or_page_is_not_taken_as_is():
    messages = _said(0, 9_000)
    assert compress.used_tokens(messages, None, B) == 9_000
    assert compress.used_tokens(messages, None, replace(B, fixed=3_500)) == 12_000  # 这一页多出来的固定开销
    assert compress.used_tokens(messages, None, replace(B, fixed=100)) == 9_000
    assert compress.used_tokens(messages, None, replace(B, model="乙")) == 505  # 别的模型数的不算，整段估


def test_usage_reported_before_a_compression_no_longer_counts():
    BIG = Budget(40_000, 95_000, 500, "甲")  # noqa: N806
    messages = [*_said(0), *_said(1), *_said(2, 41_000), HumanMessage("现在", id="now")]
    out, cache = compress.fit(messages, None, lambda *_: "摘要", BIG)
    assert cache["seen_upto"] == "now" and out[0].content.startswith("## 更早的对话")
    assert compress.used_tokens(messages, cache, BIG) < 1_100
    again, new = compress.fit([*messages, *_said(3)], cache, _broken, BIG)
    assert new is None and again[: len(out)] == out
    assert compress.used_tokens([*messages, *_said(3, 12_000)], cache, BIG) == 12_000


# ---- 平常情况、压缩点 ----


def test_below_the_line_every_request_starts_with_the_last_one_unchanged(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=1_000_000))
    for n in range(6):
        talk.say(f"第{n}句" + "字" * 500)
    asked = [m for k, _, m in talk.model.log if k == "聊"]
    assert len(asked) == 6
    for earlier, later in itertools.pairwise(asked):
        assert [(m.type, m.content) for m in later[: len(earlier)]] == [(m.type, m.content) for m in earlier]


def test_compression_starts_at_the_chosen_share_of_the_context(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=100_000, reply="答" * 5_000))
    talk.settings.set_compact_at(40)
    used = []
    while "context_summarized" not in talk.say():
        used.append(chat_history(talk.svc, talk.nid)["used_tokens"])
    assert used[-1] >= 40_000 - 100 > used[-2]  # 用到 4 万，下一句发之前压
    assert "context_summarized" not in talk.say()


def test_with_automatic_compression_off_it_waits_until_nearly_full(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=100_000, reply="答" * 5_000))
    talk.settings.set_compact_at("off")
    used = [0]
    while "context_summarized" not in talk.say():
        used.append(chat_history(talk.svc, talk.nid)["used_tokens"])
    assert used[-1] >= 95_000 - 100 > used[-2]


def test_old_turns_are_summarized_once_and_cached():
    calls = []

    def summarize(*given):
        calls.append(given)
        return "摘要甲"

    messages = [HumanMessage(f"第{i}句" + "长" * 200, id=f"h{i}") for i in range(6)]
    assert compress.fit(messages[:2], None, summarize, Budget(600, ROOMY)) == (messages[:2], None) and calls == []
    out, cache = compress.fit(messages, None, summarize, Budget(600, ROOMY))
    assert (cache["text"], cache["upto"], cache["forget_upto"]) == ("摘要甲", "h3", "h4") and len(out) == 2
    assert "摘要甲" in out[0].content and "第4句" in out[0].content
    assert messages[4].content.startswith("第4句")  # 原消息没被改
    again, new = compress.fit(messages, cache, summarize, Budget(600, ROOMY))
    assert again == out and new is None and len(calls) == 1


def test_a_long_chat_is_compressed_but_history_stays_complete(tmp_path):
    svc, nid, fake = make(
        tmp_path, [ai_message("回一"), ai_message("定了：主角叫罗兰"), ai_message("回二")], strict=True
    )
    svc.models.compact_at = 600
    say(svc, nid, "主角叫罗兰" + "。" * 600)
    assert "context_summarized" in names(say(svc, nid, "第二句"))
    last = fake.seen[-1]
    assert len(last) == 2 and "更早的对话（已压缩成摘要）" in last[1].content and "主角叫罗兰" in last[1].content
    assert "作者：主角叫罗兰" in fake.seen[1][-1].content  # 总结用的是作者原话
    traced = session_rows(tmp_path, nid, chat_session(svc, nid, "world"))  # 压缩那次也记在对话自己的会话文件里
    assert [x["role"] for x in traced] == ["chat_world", "chat_summary", "chat_world"]
    history = chat_history(svc, nid)
    assert history["context_summarized"] is True and len(users(history)) == 2
    assert roles(history) == ["user", "assistant", "user", "assistant"]


# ---- 总结失败 ----


def test_when_the_summary_fails_nothing_is_dropped(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=40_000, reply="答" * 3_000, refuses_summary=True))
    talk.settings.set_compact_at(40)
    failed_quietly = 0
    while (events := talk.say())[-1] == "done":
        kinds = [k for k, *_ in talk.model.log]
        failed_quietly += "总结" in kinds
        assert "第一" not in events
        assert chat_history(talk.svc, talk.nid)["context_summarized"] is False
    assert failed_quietly and events == ["error"]  # 装得下时照原样发；装不下了才报错
    [error] = [e for e in say(talk.svc, talk.nid, "再来") if e["event"] == "error"]
    assert "可以重试，或新建对话" in error["data"]["message"] and "服务商出错" in error["data"]["message"]
    talk.model.refuses_summary = False
    assert talk.say()[-1] == "done"  # 重试真的管用


def test_a_failed_summary_is_not_tried_again_within_the_same_turn():
    model = Cap(refuses_summary=True)
    summarize = compress.summarizer(model, 95_000)
    for _ in range(3):
        with pytest.raises(LLMError):
            summarize("", "话", 1_000)
    assert len(model.log) == 1


# ---- 回复前想一次 ----


@pytest.mark.thinking
def test_thinking_uses_the_compressed_talk_too(tmp_path):
    talk = Talk(tmp_path, big=Cap(capacity=1_000_000, reply="答" * 2_000), small=Cap(capacity=32_000))
    for _ in range(20):
        talk.say("字" * 2_000)
    talk.use("small")
    events = talk.say()
    assert "thought" in events and "think_failed" not in events and events[-1] == "done"
    [thinking] = [m for k, _, m in talk.model.log if k == "想"]
    assert "摘摘摘" in thinking[-1].text


# ---- 手动压缩、停止 ----


def test_compressing_by_hand_is_immediate_and_refused_when_there_is_nothing_or_it_is_busy(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=1_000_000))
    client = TestClient(create_app(talk.svc))
    url = f"/api/novels/{talk.nid}/chat/{talk.sid}/compact"
    talk.say("只有一句")
    assert "没有可以压缩的内容" in client.post(url).json()["detail"]
    talk.say("第二句")
    before = chat_history(talk.svc, talk.nid)
    answer = client.post(url).json()
    after = chat_history(talk.svc, talk.nid)
    assert answer == {"used_tokens": after["used_tokens"], "stopped": False}
    assert after["context_summarized"] is True and after["messages"] == before["messages"]
    talk.say("第三句")
    last = talk.model.log[-1][2]
    assert "摘摘摘" in last[1].content and "只有一句" not in last[1].content
    waiting = chat_send(talk.svc, talk.nid, "world", "占着")
    assert "正在回复" in client.post(url).json()["detail"]
    waiting.close()


def _stop_during(talk: Talk, kind: str, work) -> tuple[float, object]:
    """另一个线程里做 work，等它的模型调用（kind 那种）开始了点停止；返回 (点了以后多久做完, 结果)。"""
    result, before = [], len(talk.model.log)
    talk.model.slow = 3
    worker = threading.Thread(target=lambda: result.append(work()))
    worker.start()
    wait_until(lambda: any(k == kind for k, *_ in talk.model.log[before:]))
    began = time.monotonic()
    talk.svc.chat.stop(talk.nid, talk.sid)
    worker.join(10)
    talk.model.slow = 0
    return time.monotonic() - began, result[0]


def test_stopping_a_compression_by_hand_is_immediate_and_leaves_no_trace(tmp_path):
    talk = Talk(tmp_path, m=Cap(capacity=1_000_000))
    for _ in range(3):
        talk.say()
    talk.svc.chat.compact(talk.nid, talk.sid)
    talk.say()
    before, cache = chat_history(talk.svc, talk.nid), _cache(talk)
    took, result = _stop_during(talk, "总结", lambda: talk.svc.chat.compact(talk.nid, talk.sid))
    assert took < 1 and result == {"used_tokens": before["used_tokens"], "stopped": True}
    assert chat_history(talk.svc, talk.nid) == before and _cache(talk) == cache
    assert talk.say()[-1] == "done"


def _cache(talk: Talk) -> dict:
    return transcript.branch(talk.svc.root, talk.nid, talk.sid).compaction


@pytest.mark.parametrize("kind", ["总结", "聊"])
def test_stopping_a_reply_that_waits_for_the_model_is_immediate(tmp_path, kind):
    """正在自动压缩、正在等首字，两种都当场断开；没压成，前面的对话都还在。"""
    talk = Talk(tmp_path, m=Cap(capacity=1_000_000, reply="答" * 3_000))
    for _ in range(3):
        talk.say()
    if kind == "总结":
        talk.settings.put_model("home", "m", 40_000)
        talk.settings.set_compact_at(20)
    chat = talk.svc.chat
    took, events = _stop_during(talk, kind, lambda: names(say(talk.svc, talk.nid, "这一句")))
    assert events[-2:] == ["stopped", "done"] and took < 1
    [reply] = [r for r in chat._replies if r.dead]
    assert reply.wait_ended(1)  # 后台线程也跟着退了，不是等模型回完
    assert _cache(talk) is None and "这一句" in users(chat_history(talk.svc, talk.nid))
    assert talk.say("之后")[-1] == "done"


def test_the_estimate_is_on_the_safe_side_for_chinese_and_english():
    assert estimate_tokens("汉字三个字") == 6 and estimate_tokens("abcdefgh") == 4 and estimate_tokens("") == 0
    for text in ("汉" * 999, "a" * 999, "汉a" * 500):
        assert estimate_tokens(head(text, 300)) <= 300


def test_every_task_has_a_name_for_error_messages():
    from novel_platform.llm.models import _TASK_NAMES

    assert set(_TASK_NAMES) == set(Task)


# ---- 换到小模型后的旧摘要、想一次搜到的技巧 ----


def test_an_old_summary_too_long_for_the_new_model_is_shortened_first():
    old = {"text": "旧" * 8_000, "upto": "a0", "material": "", "forget_upto": "h0", "seen_upto": "a0", "clip": None}
    messages = [
        *_said(0),
        HumanMessage("字" * 3_000, id="h1"),
        AIMessage("答" * 3_000, id="a1"),
        HumanMessage("五", id="h2"),
    ]
    for capacity in (12_000, 16_000, 24_000, 32_000):
        model = Cap(capacity=capacity)
        budget = Budget(capacity * 80 // 100, capacity * 95 // 100, 3_000)
        out, cache = compress.fit(messages, old, compress.summarizer(model, budget.full_at), budget)
        assert budget.fixed + sum(map(compress.size, out)) <= budget.full_at
        assert all(size <= capacity for _, size, _ in model.log) and out[-1].text.endswith("五")
        assert "旧旧旧" in "".join(m[-1].text for _, _, m in model.log) or not cache  # 旧摘要的内容都给总结的看过


def test_a_sixteen_thousand_model_can_keep_talking(tmp_path):
    talk = Talk(tmp_path, big=Cap(capacity=1_000_000, reply="答" * 1_000), small=Cap(capacity=16_000, reply="答" * 800))
    for _ in range(25):
        talk.say("字" * 1_000)
    talk.svc.chat.compact(talk.nid, talk.sid)
    talk.use("small")
    for _ in range(12):
        assert talk.say()[-1] == "done"


def test_skills_found_while_thinking_are_given_whole_and_only_as_many_as_fit(monkeypatch):
    skills = [SimpleNamespace(name=n, text=f"# {n}\n" + n * 3_000) for n in "甲乙丙"]
    monkeypatch.setattr(thinking.retrieve, "find", lambda query: skills)
    ask = ai_message("", ("find_skills", {"query": "打斗"}))
    model = FakeToolChat(script=[ask, ask, ai_message("想好了")])
    thought = thinking.think(model, "要想的事", {}, full_at=thinking.tokens_for("要想的事") + 7_800)
    first, second = (m.text for m in model.seen[-1] if isinstance(m, ToolMessage))
    assert "甲" * 3_000 in first and "乙" * 3_000 in first and "丙" not in first
    assert second == "没有找到合适的技巧" and thought.skills == ["甲", "乙"]


# ---- 随机对话 ----


def _random_talk(seed: int) -> None:
    """一个随机的对话：随机换模型容量、随机换页面、随机长的话和工具结果、随机不报用量，每次发之前都查规矩。"""
    r = random.Random(seed)
    sizes = [r.choice([8_000, 16_000, 32_000, 128_000]) for _ in range(3)]
    denser = [r.choice([0.6, 1.0]) for _ in sizes]  # 各家的分词：同一段文字数出来的比估的少多少
    messages, cache, before, which, count = [], None, None, 0, 0
    model = Cap(reply="", reports="不报")
    for turn in range(r.randint(3, 14)):
        which = r.randrange(3) if r.random() < 0.2 else which
        capacity = sizes[which]
        model.capacity = capacity
        full = capacity * 95 // 100
        budget = Budget(capacity * r.choice([20, 60, 90]) // 100, full, r.choice([500, 2_000, 4_000]), str(which))
        said = f"「第{turn}句」" + "话" * r.choice([5, 300, 1_500])
        content = "材" * 500 + said if r.random() < 0.2 else said
        extra = {"chat": {"text": said}} | ({"material": "材" * 500} if content != said else {})
        messages.append(HumanMessage(content, id=f"h{turn}", additional_kwargs=extra))
        for _ in range(r.choice([1, 2, 5])):
            try:
                out, new = compress.fit(messages, cache, compress.summarizer(model, full), budget)
            except compress.TooBig:
                own = compress.size(messages[-1 if isinstance(messages[-1], HumanMessage) else 0])
                assert budget.fixed + own + budget.summary > full * 0.3, "明明装得下"
                break
            spent = budget.fixed + sum(map(compress.size, out))
            assert spent * denser[which] <= capacity
            _check_order(out)
            assert said in "".join(m.text for m in out)
            if new is None and before and before[1] == (cache or {}).get("seen_upto"):
                assert out[: len(before[0])] == before[0]  # 没压缩就只在后面接
            cache = new or cache
            before = (out, (cache or {}).get("seen_upto"))
            count += 1
            calls = [
                {"id": f"c{count}-{n}", "name": "read_content", "args": {"ref": "参" * r.choice([3, 200])}}
                for n in range(r.choice([0, 1, 3]))
            ]
            reply = AIMessage("答" * r.choice([10, 1_000]), tool_calls=calls, id=f"a{count}")
            counted = usage_of(int(spent * denser[which]), int(compress.size(reply) * denser[which]))
            reply.usage_metadata = r.choice([counted, usage_of(0, 0), None])
            reply.additional_kwargs["spent"] = budget.spent()
            messages.append(reply)
            for call in calls:
                text = r.choice(["果", "ab "]) * r.choice([20, 2_000, 9_000])
                messages.append(
                    ToolMessage(text, tool_call_id=call["id"], name=call["name"], id="t" + call["id"], artifact=[])
                )
            if not calls:
                break
    assert all(size <= max(sizes) for _, size, _ in model.log)


def _check_order(messages: list) -> None:
    """以作者的话开头；每个工具调用后面紧跟着它的结果，一个不多一个不少。"""
    assert isinstance(messages[0], HumanMessage)
    waiting: set[str] = set()
    for m in messages:
        if isinstance(m, ToolMessage):
            waiting.remove(m.tool_call_id)
        else:
            assert not waiting
            waiting = {c["id"] for c in getattr(m, "tool_calls", [])}
    assert not waiting


@pytest.mark.parametrize("batch", range(4))
def test_random_talks_always_fit_and_keep_their_shape(batch):
    for seed in range(batch * 100, batch * 100 + 100):
        try:
            _random_talk(seed)
        except Exception as exc:
            raise AssertionError(f"种子 {seed}") from exc
