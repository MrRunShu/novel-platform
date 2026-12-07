"""上下文压缩。简单方案，最终方案待定。

对话一直累积；交给模型的那一段超过 COMPRESS_AT 个字符时，把较早的轮次用一次模型调用总结成一段摘要，之后发
"摘要 + 最近若干完整轮次"。记忆（检查点）里的原始消息一条不动，页面历史仍然看得到全部。
摘要缓存在记忆的状态里（{'text': 摘要, 'upto': 已总结到的消息 id}），随对话一起删；没超限就不重新总结。
"一轮"从作者的一句话开始：只在轮与轮之间下刀，工具调用和它的返回不会被拆开。
"""

import json
import logging
from typing import Callable, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

COMPRESS_AT = 80_000  # 交给模型的历史超过这么多字符就压缩（工具调用的参数也算）
KEEP_RECENT = 30_000  # 压缩后原样保留的最近轮次大约这么多字符；本轮不管多长都保留
_CLIP = 600  # 给总结模型看的工具参数、工具返回各截到这么长
_SKILL_TOOLS = ("read_skill", "list_skills")
_HEADER = "## 更早的对话（已压缩成摘要）"
_log = logging.getLogger(__name__)


def _skills_forgotten(message):
    """早先轮次查技巧的工具结果换成一句占位：技巧原文很长，用完就不该一直占着上下文。
    用 model_copy 生成新消息，不改检查点里的那一份。"""
    if not isinstance(message, ToolMessage) or message.name not in _SKILL_TOOLS:
        return message
    if message.name == "list_skills":
        return message.model_copy(update={"content": "（看过技巧目录，原文已省略）"})
    names = [n for e in message.artifact or [] if e["event"] == "skill_read" for n in e["data"]["names"]]
    if not names:  # 没查到：结果本来就只有一句话
        return message
    return message.model_copy(update={"content": f"（查过技巧「{'、'.join(names)}」，原文已省略，需要时再查）"})


def _size(message: BaseMessage) -> int:
    calls = getattr(message, "tool_calls", None)
    return len(str(message.content)) + (len(json.dumps([c["args"] for c in calls], ensure_ascii=False)) if calls else 0)


def _recent_start(messages: list) -> int:
    """原样保留的部分从哪一条开始：往前一轮一轮地加，直到再加一轮就超过 KEEP_RECENT；本轮一定在内。"""
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if not starts:
        return 0
    keep = starts[-1]
    for begin in reversed(starts[:-1]):
        if sum(map(_size, messages[begin:])) > KEEP_RECENT:
            break
        keep = begin
    return keep


def _transcript(summary: str, messages: list) -> str:
    """给总结模型看的一段文字：作者原话（不带每轮附上的素材）、AI 的话、做过什么。"""
    lines = ["已有的摘要：", summary, ""] if summary else []
    lines.append("要并进摘要的对话：")
    for m in messages:
        if isinstance(m, HumanMessage):
            lines.append(f"作者：{m.additional_kwargs.get('chat', {}).get('text') or m.text}")
        elif isinstance(m, AIMessage):
            if m.text.strip():
                lines.append(f"AI：{m.text}")
            lines += [f"AI 调用 {c['name']}：{json.dumps(c['args'], ensure_ascii=False)[:_CLIP]}" for c in m.tool_calls]
        elif isinstance(m, ToolMessage):
            lines.append(f"{m.name} 返回：{m.text[:_CLIP]}")
    return "\n".join(lines)


def _with_summary(summary: str, messages: list) -> list:
    """摘要接在第一句话前面：消息序列仍然从作者的话开始，不用另加一条系统消息。"""
    if not summary or not messages:
        return messages
    first = messages[0].model_copy(update={"content": f"{_HEADER}\n{summary}\n\n{messages[0].content}"})
    return [first, *messages[1:]]


def context_for(messages: list, cache: Optional[dict], summarize: Callable[[str], str]) -> tuple[list, Optional[dict]]:
    """返回 (交给模型的消息, 新的缓存；这次没有重新总结就是 None)。summarize 收一段对话文字、返回摘要。
    总结失败时只发最近的完整轮次（连同已有的旧摘要），下次再试。"""
    summary, begin = "", 0
    if cache:
        at = next((i for i, m in enumerate(messages) if m.id == cache["upto"]), None)
        if at is not None:
            summary, begin = cache["text"], at + 1
    rest = messages[begin:]
    current = next((i for i in range(len(rest) - 1, -1, -1) if isinstance(rest[i], HumanMessage)), 0)
    rest = [*(_skills_forgotten(m) for m in rest[:current]), *rest[current:]]
    if len(summary) + sum(map(_size, rest)) <= COMPRESS_AT:
        return _with_summary(summary, rest), None
    cut = _recent_start(rest)
    if not cut:  # 超长的就是本轮自己：没有可压的
        return _with_summary(summary, rest), None
    try:
        new = summarize(_transcript(summary, rest[:cut]))
    except Exception:
        _log.warning("对话摘要没做成，这次只带最近的几轮", exc_info=True)
        return _with_summary(summary, rest[cut:]), None
    return _with_summary(new, rest[cut:]), {"text": new, "upto": rest[cut - 1].id}
