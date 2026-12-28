import json
import threading
import time
import weakref
from pathlib import Path
from typing import Any

import builders
import keyring
import pytest
import this_copy
from fake_brief import brief_reply
from fake_embedder import FakeEmbedder
from fake_keys import OffLimits
from fake_models import FakeModels
from langchain_core.language_models import BaseChatModel, FakeListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field
from sqlalchemy import select
from ui_kit import ui_site  # noqa: F401  五份浏览器检查共用的浏览器

from novel_platform.chat import memory
from novel_platform.chat.page import parse
from novel_platform.chat.tools import build_tools
from novel_platform.chat.work_tools import ToolContext
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.skills import index
from novel_platform.storage import chat_sessions, db, shelf, transcript, volumestore
from novel_platform.storage.ids import ID_LEN
from novel_platform.storage.models import AuthorMarks

this_copy.check()

STREAM_CHUNK = 5  # FakeChat 流式时每块的字符数


@pytest.fixture(autouse=True)
def _empty_skill_library(monkeypatch, tmp_path_factory):
    """技巧库默认指向空目录：空库时检索返回空、不加任何文本，现有按顺序放回复的假模型测试不受影响。
    要测技巧库的测试自己 monkeypatch SKILLS_DIR（指向 write_skill 造的临时小库，绝不能指向真库 prompts/skills）。"""
    empty = tmp_path_factory.mktemp("no_skills")
    monkeypatch.setenv("SKILLS_DIR", str(empty))


@pytest.fixture
def tale(tmp_path):
    """make(某几步的回复, 别的 Teller 参数) -> tale.Tale。"""
    from fake_story import Teller  # 它们要用这个文件里的 FakeChat，放在顶部会成环
    from tale import Tale

    return lambda odd=None, **kw: Tale(tmp_path, Teller(odd, **kw))


@pytest.fixture(autouse=True)
def _own_settings_and_keys(monkeypatch, tmp_path_factory):
    """设置指到临时目录，系统钥匙串一碰就失败：测试绝不能碰用户的那一份。"""
    monkeypatch.setenv("SETTINGS_DIR", str(tmp_path_factory.mktemp("settings")))
    keyring.set_keyring(OffLimits())
    OffLimits.touched.clear()
    yield
    assert not OffLimits.touched, f"测试碰了系统钥匙串：{OffLimits.touched}"


@pytest.fixture(autouse=True)
def fake_embedder():
    """每个测试都注入假向量化器（不联网、结果固定），测完恢复成「没注入」，免得一个测试的注入漏到下一个。
    测试要看 query 或调用次数，就把 fake_embedder 写进参数。"""
    embedder = FakeEmbedder().install()
    yield embedder
    index.clear_embedder()


NO_PROBLEMS = '{"问题": []}'


def reviewed(*small: dict, big: list[dict] = ()) -> str:
    """审一段的回复：small 是 slip 造的小毛病，big 是 raised 造的、要作者定的。"""
    return json.dumps({"小改": list(small), "要作者定": list(big)}, ensure_ascii=False)


def slip(quote: str, text: str = "和前一章重复", how: str = "", **more) -> dict:
    return {"第几章": 1, "原句": quote, "毛病": text, "怎么改": how, **more}


def raised(n: int, text: str, how: str = "", op: str = "", **more) -> dict:
    """第 n 章的一条意见；op 是「改图」那一格，more 是它要写的别的几格。"""
    return {"第几章": n, "毛病": text, "怎么改": how, "改图": op, **more}


REVIEWED = reviewed()  # 什么都没挑出来
# 写章前后陪着的几次调用默认怎么答：想好了、没有毛病。测的不是它们的测试，就不用把它们的回复排进 responses
SIDES = {
    "chapter_think": "先接住上一章，再往下走。",
    "stage_review": REVIEWED,
    "chapter_brief": brief_reply,
    "newcomers": '{"新的": []}',
} | dict.fromkeys(("chapter_check", "card_check"), NO_PROBLEMS)
SIDES["story_so_far"] = "他们一路走到了这里，路上丢了船，又得了一盏灯，和船家说定了过江的价钱，欠下的那一条命还没有还上，谁也没有再提起。"
SIDES |= dict.fromkeys(("recall_ask", "recall_check"), '{"问话": []}')  # 不用去前文里找


class FakeChat(FakeListChatModel):
    """按顺序返回预设文本（用完即抛错，不循环），并记下每次收到的 (系统提示词, 用户消息)。
    sides 里的角色不占 responses，也不记进 calls：{提示词名: 回复}，回复是一串时一次用一个，最后一个一直用，是函数时收用户消息现算；
    它们收到的用户消息记在 side_calls [(提示词名, 用户消息)]。"""

    calls: list = Field(default_factory=list)
    sides: dict = Field(default_factory=lambda: dict(SIDES))
    side_calls: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def asked(self, role: str) -> list[str]:
        """sides 里这个角色每次收到的用户消息。"""
        return [user for name, user in self.side_calls if name == role]

    def _side(self, messages) -> str | None:
        role = next((x for x in self.sides if messages[0].content.startswith(load_prompt(x))), None)
        if role is None:
            return None
        self.side_calls.append((role, messages[-1].content))
        reply = self.sides[role]
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        return reply(messages[-1].content) if callable(reply) else reply

    def _call(self, messages, stop=None, run_manager=None, **kwargs: Any) -> str:
        if (side := self._side(messages)) is not None:
            return side
        self.calls.append((messages[0].content, messages[-1].content))
        if self.i >= len(self.responses):
            raise RuntimeError("预设响应已用完")
        return super()._call(messages, stop, run_manager, **kwargs)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs: Any):
        """FakeListChatModel._stream 自己读 responses、不走 _call：不覆写就记不到 calls，也不会在用尽时抛错。"""
        text = self._call(messages, stop, run_manager, **kwargs)
        for start in range(0, len(text), STREAM_CHUNK):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[start : start + STREAM_CHUNK]))

    _astream = BaseChatModel._astream  # 后台活走异步：别用 FakeListChatModel 自己那份，照旧经过上面的 _stream

    def refill(self, *replies: str) -> None:
        """把预设回复整个换掉、下标归零。

        FakeListChatModel 读到最后一条后会把下标绕回 0，所以出错暂停后往 responses 末尾追加的回复读不到。"""
        self.responses[:] = list(replies)
        self.i = 0


class GateChat(FakeChat):
    """流式输出到第 hold_at 块时停住（reached 置位），等 release 才往下出。用来让一次写章停在半路。
    from_call：前面已经有过这么多次调用才停（连续写章时让后面某一章停住）。"""

    hold_at: int = 6
    from_call: int = 0
    reached: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        for n, chunk in enumerate(super()._stream(messages, stop, run_manager, **kwargs)):
            if n == self.hold_at and len(self.calls) > self.from_call and not self.release.is_set():
                self.reached.set()
                self.release.wait(20)
            yield chunk


def chat_tools(svc, nid: str, scope: str = "lines", **said) -> dict:
    """作者在 scope 这一页时聊天的工具 {名字: 工具}。said 是 said（他这句话）、quoted、may_act。"""
    return {t.name: t for t in build_tools(ToolContext(svc, nid, parse(scope), **said))}


def usage_of(tokens_in: int, tokens_out: int, cache: int | None = None, think: int | None = None) -> dict:
    """一份 usage_metadata；给了 cache / think 就像 Gemini 一样带上缓存命中和思考的明细。"""
    usage = {"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out}
    if cache is not None:
        usage["input_token_details"] = {"cache_read": cache}
    if think is not None:
        usage["output_token_details"] = {"reasoning": think}
    return usage


class UsageChat(BaseChatModel):
    """按顺序返回预设文本，每次回复都带 usage_metadata（输入 tokens_in、输出 tokens_out，给了 tokens_cache、tokens_think
    再带明细）；流式时文本拆成两块，用量只在最后一块上，和真实模型的习惯一致。"""

    responses: list
    tokens_in: int = 10
    tokens_out: int = 5
    tokens_cache: int | None = None
    tokens_think: int | None = None
    model_name: str = "usage-fake"
    i: int = 0

    @property
    def _llm_type(self) -> str:
        return "usage-fake"

    def bind_tools(self, tools, **kwargs):
        return self

    def _next(self) -> str:
        text = self.responses[self.i]
        self.i += 1
        return text

    def _usage(self) -> dict:
        return usage_of(self.tokens_in, self.tokens_out, self.tokens_cache, self.tokens_think)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        message = AIMessage(content=self._next(), usage_metadata=self._usage())
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs: Any):
        text = self._next()
        half = len(text) // 2
        yield ChatGenerationChunk(message=AIMessageChunk(content=text[:half]))
        yield ChatGenerationChunk(message=AIMessageChunk(content=text[half:], usage_metadata=self._usage()))


_SESSIONS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()  # 测试用：服务 -> {(书, 页面范围): 对话 id}


def chat_session(svc, nid: str, scope: str = "lines") -> str:
    """测试用：给 (书, 页面范围) 建一个对话并取好名字，返回它的 id；同一个范围再调用拿到同一个。
    取了名字就不会触发自动起名（起名会多调一次模型，吃掉假模型的脚本、污染 fake.seen）。"""
    known = _SESSIONS.setdefault(svc, {})
    key = (nid, scope)
    if key not in known:
        made = svc.chat.create_session(nid, started_on=scope)
        chat_sessions.set_title(svc.root, nid, made["id"], "测试")
        known[key] = made["id"]
    return known[key]


def volume_page(svc, nid: str) -> str:
    """一卷的整卷页的范围。书默认没有卷：没有就新建一卷，有了就一直用排在最前面的那一卷（同一个页面才是同一个对话）。"""
    volumes = volumestore.list_volumes(svc.root, nid)
    return f"volume:{volumes[0]['id'] if volumes else builders.volume(svc.root, nid)}"


def chat_send(svc, nid: str, scope: str, text: str, **kwargs):
    """测试用：在页面范围 scope 上、对这个范围专用的对话发一句话（返回事件迭代器）。
    平常聊天的测试都在线库页说：在世界观页对一本空书说话，是在开书。"""
    return svc.chat.send(nid, chat_session(svc, nid, scope), scope, text, **kwargs)


def chat_answer(svc, nid: str, scope: str, key: str, text: str = ""):
    """像页面一样回答现在停着的那张问题卡；没有卡时 id 给空串，由被测代码报错。"""
    sid = chat_session(svc, nid, scope)
    pending = svc.chat.history(nid, sid)["pending"]
    return svc.chat.answer(nid, sid, scope, card_id=pending["id"] if pending else "", key=key, text=text)


def chat_history(svc, nid: str, scope: str = "lines") -> dict:
    return svc.chat.history(nid, chat_session(svc, nid, scope))


def chat_memory(svc, nid: str, scope: str = "lines") -> list:
    """这个范围专用的对话记在会话文件里的消息（模型看到的那份记忆）。"""
    return stored_memory(svc, nid, chat_session(svc, nid, scope))


def stored_memory(svc, nid: str, session_id: str) -> list:
    return memory.messages_of(transcript.branch(svc.root, nid, session_id).messages)


def session_rows(root, nid: str, session_id: str) -> list[dict]:
    """会话文件里树外的记录（模型调用、工具执行、排查记录），kind 是行的种类。"""
    tree = ("user", "assistant", "tool_result", "system", "action", "rewind", "blob")
    return [{**x, "kind": x["type"]} for x in transcript.rows(root, nid, session_id) if x["type"] not in tree]


def wait_for_title(root, nid: str, session_id: str, timeout: float = 5.0) -> str:
    """自动起名在后台线程里做：等名字出现（或超时返回当前的名字）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        title = chat_sessions.get(root, nid, session_id)["title"]
        if title:
            return title
        time.sleep(0.02)
    return chat_sessions.get(root, nid, session_id)["title"]


def ai_message(text: str = "", *calls: tuple) -> AIMessage:
    """脚本里的一条模型回复：文本 + 若干 (工具名, 参数字典) 的工具调用。"""
    tool_calls = [
        {"name": name, "args": args, "id": f"call_{n}_{name}", "type": "tool_call"}
        for n, (name, args) in enumerate(calls)
    ]
    return AIMessage(content=text, tool_calls=tool_calls)


class FakeToolChat(BaseChatModel):
    """按脚本依次吐出 AIMessage（可带 tool_calls），能驱动聊天的工具循环。
    bind_tools 返回自身：脚本里写什么就调什么，不看工具表。每次调用收到的消息记在 seen 里；
    流式时文本按 STREAM_CHUNK 切块（content 是一串块时一块一个分块，像 Gemini 的思考块加文字块）、工具调用放在最后一块，
    用量（tokens）也只在最后一块上。"""

    script: list
    seen: list = Field(default_factory=list)
    tokens: tuple | None = None  # (输入, 输出) 或 (输入, 输出, 缓存命中, 思考)；None 表示不带 usage_metadata
    strict: bool = False  # 像真实模型一样拒绝不合法的输入序列
    model_name: str = "tool-fake"
    i: int = 0

    @property
    def _llm_type(self) -> str:
        return "tool-fake"

    def bind_tools(self, tools, **kwargs):
        return self

    @staticmethod
    def _check_sequence(messages) -> None:
        body = [m for m in messages if not isinstance(m, SystemMessage)]
        if not body or not isinstance(body[0], HumanMessage):
            raise ValueError("输入必须非空且以 human 消息开头")
        waiting: set[str] = set()  # 已发出、还没收到 ToolMessage 的调用（id 在不同轮里会重名，所以按顺序查）
        for m in body:
            if isinstance(m, ToolMessage):
                waiting.discard(m.tool_call_id)
            elif waiting:
                raise ValueError(f"tool_call {sorted(waiting)} 没有对应的 ToolMessage")
            waiting.update(call["id"] for call in getattr(m, "tool_calls", None) or [])
        if waiting:
            raise ValueError(f"tool_call {sorted(waiting)} 没有对应的 ToolMessage")

    def _next(self, messages) -> AIMessage:
        if self.strict:
            self._check_sequence(messages)
        self.seen.append(list(messages))
        if self.i >= len(self.script):
            raise RuntimeError("预设响应已用完")
        self.i += 1
        return self.script[self.i - 1]

    def _usage(self) -> dict | None:
        if self.tokens is None:
            return None
        return usage_of(*self.tokens)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        message = self._next(messages)
        return ChatResult(
            generations=[ChatGeneration(message=message.model_copy(update={"usage_metadata": self._usage()}))]
        )

    def _stream(self, messages, stop=None, run_manager=None, **kwargs: Any):
        message = self._next(messages)
        content = message.content
        if isinstance(content, list):
            for block in content:
                yield ChatGenerationChunk(message=AIMessageChunk(content=[block]))
        else:
            for start in range(0, len(content), STREAM_CHUNK):
                yield ChatGenerationChunk(message=AIMessageChunk(content=content[start : start + STREAM_CHUNK]))
        chunks = [
            tool_call_chunk(name=c["name"], args=json.dumps(c["args"], ensure_ascii=False), id=c["id"], index=n)
            for n, c in enumerate(message.tool_calls)
        ]
        yield ChatGenerationChunk(
            message=AIMessageChunk(content="", tool_call_chunks=chunks, usage_metadata=self._usage())
        )


def split_reply(*pieces: list[tuple]) -> str:
    """步归成章的合格回复：每段一个列表，每章 (从, 到) 或 (从, 到, 写什么)。"""

    def chapter(first: int, last: int, about: str = "") -> dict:
        return {"从": first, "到": last, "写什么": about or f"写第 {first} 到 {last} 步"}

    body = [{"第几段": n, "章": [chapter(*x) for x in piece]} for n, piece in enumerate(pieces, 1)]
    return json.dumps({"段": body}, ensure_ascii=False)


def update_reply(summary: str = "概述", **parts) -> str:
    """写后更新的合格回复；不给 parts 就是只有概述，什么都没提。"""
    return json.dumps({"概述": summary, **parts}, ensure_ascii=False)


UPDATE = update_reply()


def outline_reply(*stories: str, first: int = 1) -> str:
    """每章那段话的合格回复。first 只管章名从几起，免得几次回复重名。"""
    body = [
        {"第几章": n, "章名": f"章名{n + first - 1}", "章纲": story, "停在": f"{story}的最后一眼"}
        for n, story in enumerate(stories, 1)
    ]
    return json.dumps({"章": body}, ensure_ascii=False)


def make_service(tmp_path, responses):
    fake = FakeChat(responses=list(responses))
    return Service(tmp_path, FakeModels(lambda: fake)), fake


def all_marks(root, novel_id) -> dict[str, list[dict]]:
    """库里全部作者标记 {ref: 标记列表}，测试里用来看哪些 ref 有记录。"""
    with db.session(root, novel_id) as s:
        return {row.ref: row.marks for row in s.scalars(select(AuthorMarks))}


def fake_id(name: str) -> str:
    """测试里手写的 id：把短名补成合法形状的 ID_LEN 位（库里没有这个对象，除非测试自己建）。"""
    return name.ljust(ID_LEN, "0")


def pinned_card(root, novel_id, card_id: str, text: str) -> str:
    """一张故事卡，id 固定成给的值；返回它的引用。脚本化的测试数据（假模型的工具调用、写死的 ref）要在建书之前写好，
    等不到随机 id。"""
    shelf.add_card(root, novel_id, card_id, text)
    return f"card:{card_id}"


def write_skill(
    root: Path,
    title: str,
    *,
    folder: str = "01_测试",
    purpose: str | None = None,
    tips: list[tuple[str, str, str]] | None = None,
) -> Path:
    """在 root 下造一条新格式的技巧文件（root/folder/标题.md）。tips 是 [(小标题, 做法, 适用)]，不给就一条；
    purpose 不给就是「标题的主旨」。文件格式：# 标题 / ## 主旨 / ## 技巧 / ### 小标题 / - 做法： / - 适用： 。"""
    tips = tips if tips is not None else [(f"{title}的小标题", f"{title}的做法", f"{title}的适用场合")]
    lines = [f"# {title}", "", "## 主旨", purpose if purpose is not None else f"{title}的主旨", "", "## 技巧"]
    for heading, practice, fit in tips:
        lines += ["", f"### {heading}", f"- 做法：{practice}", f"- 适用：{fit}"]
    path = root / folder / f"{title}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
