"""所有角色共用的一次模型调用 ask()，和调用失败的统一说法。"""

import logging
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING, Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from novel_platform import stopping
from novel_platform.config import PROMPTS_DIR
from novel_platform.errors import AgentOutputError, InputTooLong, LLMError, ServiceDown
from novel_platform.llm import test_input, trace
from novel_platform.llm.context import joined
from novel_platform.llm.usage import block_tag
from novel_platform.userskills import roles

if TYPE_CHECKING:
    from novel_platform.userskills.offer import Offer

_log = logging.getLogger(__name__)


def load_prompt(name: str) -> str:
    """读 prompts/{name}.md。读这个目录的文件只在这里写一处。"""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


EMPTY_REPLY = "模型返回了空内容，请重试"
_LIMITED = "被限流或额度用完了，请稍后重试，或检查账户额度"
_BAD_KEY = "API 密钥无效或没有权限，请在「设置」里检查"
_TIMED_OUT = "等模型回复超时了，请重试；反复超时就检查网络"
_ORIGINAL_MAX = 300  # 提示后面括号里的原文最多这么长

# 调用失败按 HTTP 状态码归类成人话和该怎么做：(最小码, 最大码, 说明)。认不出的归到"调用模型失败：原说明"
_STATUS_HINTS = (
    (402, 402, "账户余额不足，请充值后重试"),
    (429, 429, _LIMITED),
    (500, 599, "模型服务商那边出错了，请稍后重试"),
)
# 没有状态码时按异常类型名归类：不 import 各家的异常类（项目支持多个提供方），名字里带这些词就算
_NAME_HINTS = (
    ("Timeout", _TIMED_OUT),
    ("Connection", "连不上模型服务，请检查网络后重试"),
)
# 有些提供方的异常既没有状态码、类型名也看不出来，只能看原文（小写后找这些词）
_TEXT_HINTS = (
    (("429", "quota", "rate limit", "resource_exhausted", "resource exhausted", "too many requests"), _LIMITED),
    (("timed out", "timeout", "deadline"), _TIMED_OUT),
    (("no generations", "empty response", "no content"), EMPTY_REPLY),
)


# 太长了收不下，各家的说法。限流也会提 token，所以先排除 429
_TOO_LONG = re.compile(
    r"context[ _](length|window)|maximum context|prompt is too long|input is too long|too many (input )?tokens|"
    r"input token count|maximum number of tokens|reduce the length|(输入|内容|上下文).{0,8}(过长|太长|超过|超出|超长|超限)",
    re.IGNORECASE,
)


def status_of(exc: Exception) -> int | None:
    """服务商返回的 HTTP 状态码；openai、anthropic 放在 status_code，google 放在 code（openai 的 code 是一段文字），
    httpx 放在 response 上。"""
    places = (exc, "status_code"), (exc, "code"), (getattr(exc, "response", None), "status_code")
    codes = (getattr(where, name, None) for where, name in places)
    return next((c for c in codes if isinstance(c, int)), None)


def is_bad_key(exc: Exception) -> bool:
    """服务商说密钥不对或没有权限。Google 的密钥不对是 400，只能看原文。"""
    words = ("api key not valid", "api_key_invalid", "invalid api key")
    return status_of(exc) in (401, 403) or any(w in str(exc).lower() for w in words)


def call_failed(exc: Exception) -> LLMError:
    """调用模型失败的统一说法（写章、规划、聊天都走这里）：openai / httpx / google 的异常种类很多，包成我们自己的类型。"""
    full = trace.redact(str(exc))  # 先过滤再截断：截在 key 中间就认不出了
    original = full[:_ORIGINAL_MAX]
    code = status_of(exc)
    if code != 429 and _TOO_LONG.search(full):
        return InputTooLong(f"要发给模型的内容太长，它收不下（{original}）")
    by_status = (h for low, high, h in _STATUS_HINTS if code and low <= code <= high)
    by_name = (h for word, h in _NAME_HINTS if word in type(exc).__name__)
    by_text = (h for words, h in _TEXT_HINTS if any(w in original.lower() for w in words))
    hint = (
        (_BAD_KEY if is_bad_key(exc) else None) or next(by_status, None) or next(by_name, None) or next(by_text, None)
    )
    if hint is None:
        return LLMError(f"调用模型失败：{full or (f'服务商返回 {code}，没有说原因' if code else type(exc).__name__)}")
    kind = LLMError if hint == EMPTY_REPLY else ServiceDown
    return kind(f"{hint}（{original}）" if original else hint)


def _config(tags: list[str], role: str) -> dict:
    """运行配置：tags 带块名（用量统计按它归块），metadata 给排查轨迹认块名和角色。"""
    return {"tags": tags, "metadata": trace.labels(role, tags)}


def invoke_text(model: BaseChatModel, messages: list, *, tags: list[str], role: str = "") -> str:
    """调用一次模型，返回回复文本。tags 交给回调（用量统计按它归块）；调用失败和空回复都包成 LLMError。
    role 是提示词名：排查轨迹记它，测试补充输入按它找该角色的补充文字（见 test_input.py）。
    所在的活被叫停时抛 Stopped（见 stopping.py），不算调用失败。"""
    reply = _invoke(model, test_input.apply(role, messages), _config(tags, role)).text
    if not reply:
        raise LLMError(EMPTY_REPLY)
    return reply


def _invoke(model: BaseChatModel, messages: list, config: dict) -> AIMessage:
    try:
        return stopping.invoke(model, messages, config)
    except stopping.Stopped:
        raise
    except Exception as exc:
        raise call_failed(exc) from exc


_LOOK_UPS = 4  # 一次提问里最多让模型查几回资料，一回可以查好几样
_ENOUGH = "查得够多了，不再给你看。照手上有的直接写出回答。"


def _with_tools(model: BaseChatModel, messages: list, tools: Sequence[BaseTool], *, tags: list[str], role: str) -> str:
    """同 invoke_text，只是模型回答之前能用 tools 查资料。"""
    messages, config = test_input.apply(role, messages), _config(tags, role)
    config["metadata"][trace.TOOLS_KEY] = [convert_to_openai_tool(x) for x in tools]
    # 给模型绑工具会丢掉它身上带的回调，用量和轨迹靠那些回调
    bound = model.bind_tools(list(tools)).with_config(getattr(model, "config", {}))
    for turn in range(_LOOK_UPS + 2):
        reply = _invoke(bound, messages, config)
        if not reply.tool_calls:
            if not reply.text:
                raise LLMError(EMPTY_REPLY)
            return reply.text
        messages = [*messages, reply, *(_look_up(tools, call, turn) for call in reply.tool_calls)]
    raise LLMError("模型一直在查资料，没有写出回答，请重试")


def _look_up(tools: Sequence[BaseTool], call: dict, turn: int) -> ToolMessage:
    tool = next((x for x in tools if x.name == call["name"]), None)
    if turn < _LOOK_UPS and tool:
        return tool.invoke({**call, "type": "tool_call"})
    return ToolMessage(_ENOUGH, tool_call_id=call["id"], name=call["name"])


def stream_text(
    model: BaseChatModel, messages: list, *, tags: list[str], role: str = "", offer: "Offer | None" = None
) -> Iterator[str]:
    """流式调用一次模型，逐块给出文本。出错、被叫停和一块文本都没有的空回复，规则和 invoke_text 相同。
    offer 是带着的 Skill，该带的没给就报错；它的全文由这里放在作者那段话最前面，调用方不用管。"""
    if role:
        roles.require(role, offer is not None)
    with skills_blamed(offer):
        if offer and (given := offer.full(role)):
            at = next(i for i, x in enumerate(messages) if isinstance(x, HumanMessage))
            put = HumanMessage(joined(given, messages[at].text))
            messages = [*messages[:at], put, *messages[at + 1 :]]
        yield from _stream(model, messages, tags=tags, role=role)


@contextmanager
def skills_blamed(offer: "Offer | None") -> Iterator[None]:
    """里面因为太长发不出去时，说清其中 Skill 占了多少、去哪里去掉。"""
    try:
        yield
    except InputTooLong as exc:
        if offer and (cost := offer.cost()):
            raise InputTooLong(f"{str(exc).rstrip('。')}。{cost}") from exc
        raise


def _stream(model: BaseChatModel, messages: list, *, tags: list[str], role: str) -> Iterator[str]:
    messages = test_input.apply(role, messages)
    got_text = False
    try:
        # closing：消费方半路放弃时立刻断开和模型的连接，不等垃圾回收
        with closing(stopping.stream(model, messages, _config(tags, role))) as chunks:
            for chunk in chunks:
                if chunk.text:
                    got_text = True
                    yield chunk.text
    except stopping.Stopped:
        raise
    except Exception as exc:
        raise call_failed(exc) from exc
    if not got_text:
        raise LLMError(EMPTY_REPLY)


_LAST = "\n\n## 你上次的输出\n{reply}"
_AGAIN = "先找出错在哪里，只改这几处，别的原样照抄，重新输出完整的一份，格式不变。"


def ask(
    model: BaseChatModel,
    role: str,
    user: str,
    parse: Callable[[str], Any],
    format_retries: int = 0,
    *,
    block: str = "",
    system: str | None = None,
    tools: Sequence[BaseTool] = (),
    lenient: Callable[[str], Any] | None = None,
    heard: Callable[[str], None] | None = None,
    offer: "Offer | None" = None,
):
    """用 prompts/{role}.md 作系统提示词问一次模型，把回复交给 parse。parse 抛 AgentOutputError 时再问 format_retries 次，
    重问时把它上次写的原样还给它，指出哪几处不对，让它只改那几处：不给它看，它只能从头另编一份。原因也记一条日志。
    block 是用量统计的块名，空则记为"未分类"。提示词里有 {{占位符}} 要先填的，调用方自己填好传 system。
    tools 是回答之前能用来查资料的几样工具，每查一回就多一次调用。
    lenient 是最后一次回复改用它来读：再问也没有机会了，不合规矩的那几处丢掉，别的照收。
    heard 边写边收到现在为止的回复，好说做到哪了；带着工具时不会叫它。
    offer 是带着的 Skill（BookSkills.offer 给的）：这一步该给哪几个、怎么说由它定，放在材料最前面，取全文的工具也从它来。
    哪份提示词要带列在 userskills/roles.py，该带的没给就报错，不悄悄漏掉。
    所在的活被叫停时，正在等的这次调用当场断开，抛 Stopped。"""
    roles.require(role, offer is not None)
    if offer:
        user, tools = joined(offer.section(role), user), [*tools, *offer.tools(role)]
    system = load_prompt(role) if system is None else system
    message = user
    with skills_blamed(offer):
        for attempt in range(format_retries + 1):
            messages, tags = [SystemMessage(system), HumanMessage(message)], [block_tag(block)] if block else []
            if tools:
                reply = _with_tools(model, messages, tools, tags=tags, role=role)
            elif heard:
                reply = ""
                for piece in _stream(model, messages, tags=tags, role=role):
                    reply += piece
                    heard(reply)
            else:
                reply = invoke_text(model, messages, tags=tags, role=role)
            try:
                return (lenient if lenient and attempt == format_retries else parse)(reply)
            except AgentOutputError as exc:
                # 只重试"格式不对"。调用失败（LLMError）不会走到这里：网络或鉴权问题，再试也没用。
                if attempt == format_retries:
                    raise
                _log.warning("%s 的回复不合格，第 %d 次重问：%s", role, attempt + 1, exc)
                again = joined(user, offer.again() if offer else "")
                message = f"{again}{_LAST.format(reply=reply.strip())}\n\n上次输出不合格：{exc}\n{_AGAIN}"
