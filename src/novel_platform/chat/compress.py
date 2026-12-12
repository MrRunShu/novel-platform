"""上下文压缩。简单方案，最终方案待定。

对话一直累积；交给模型的那一段超过 COMPRESS_AT 个字符时，把较早的轮次用一次模型调用总结成一段摘要，之后发
"摘要 + 最近若干完整轮次"。会话文件里的原始消息一条不动，页面历史仍然看得到全部。
摘要缓存在会话文件的压缩边界行里（{'text': 摘要, 'upto': 已总结到的消息 id, 'material': 被压进摘要的最近一份材料,
'forget_upto': 技巧原文和回复前的思考换成占位换到哪一条}），读最后一条；没超限就不重新总结。
"一轮"从作者的一句话开始：只在轮与轮之间下刀，工具调用和它的返回不会被拆开。
"""

import json
import logging
from typing import Callable, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from novel_platform.chat import memory
from novel_platform.llm import context

COMPRESS_AT = 80_000  # 交给模型的历史超过这么多字符就压缩（工具调用的参数也算）
KEEP_RECENT = 30_000  # 压缩后原样保留的最近轮次大约这么多字符；本轮不管多长都保留
_CLIP = 600  # 给总结模型看的工具参数、工具返回各截到这么长
_SKILL_TOOLS = ("find_skills", "read_skill", "list_skills")  # 后两个是旧对话的历史里还有的旧工具
_HEADER = "## 更早的对话（已压缩成摘要）"
_THOUGHT_NOTE = "（回复前想过，原文已省略）"
_log = logging.getLogger(__name__)


def _thought_forgotten(message):
    """作者那一轮消息里、卡的回答后面的思考换成占位。"""
    if isinstance(message, HumanMessage) and message.additional_kwargs.get("think", {}).get("event") == "thought":
        content = context.without_thought(message.content, _THOUGHT_NOTE)
    elif isinstance(message, ToolMessage) and any(e["event"] == "thought" for e in message.artifact or []):
        content = f"{context.card_answer_part(message.content)}\n\n{_THOUGHT_NOTE}"
    else:
        return message
    return message.model_copy(update={"content": content})


def _forget(message):
    """早先轮次的长原文换成一句占位：查技巧的工具结果、作者那一轮消息里挑出的技巧、回复前的思考。
    它们很长，用完就不该一直占着上下文。用 model_copy 生成新消息，不改传进来的那一份。"""
    return _skills_forgotten(_thought_forgotten(message))


def _skills_forgotten(message):
    """技巧原文换成占位。新消息里技巧只在搜技巧的工具结果里；作者消息里的「挑出的技巧」一节是旧对话留下的。"""
    if isinstance(message, HumanMessage) and message.additional_kwargs.get("picked"):
        note = f"（这一轮挑过技巧「{'、'.join(message.additional_kwargs['picked'])}」，原文已省略）"
        content = context.without_picked(message.content, note)
        return message if content == message.content else message.model_copy(update={"content": content})
    if not isinstance(message, ToolMessage) or message.name not in _SKILL_TOOLS:
        return message
    if message.name == "list_skills":
        return message.model_copy(update={"content": "（看过技巧目录，原文已省略）"})
    names = [n for e in message.artifact or [] if e["event"] == "skill_read" for n in e["data"]["names"]]
    if not names:  # 没查到：结果本来就只有一句话
        return message
    return message.model_copy(update={"content": f"（查过技巧「{'、'.join(names)}」，原文已省略，需要时再查）"})


def _size(message: BaseMessage) -> int:
    """只算文字和工具参数：AI 消息的 content 里还有思考摘要和思考签名，它们不是对话内容，算进去压缩会提早。"""
    calls = getattr(message, "tool_calls", None)
    return len(message.text) + (len(json.dumps([c["args"] for c in calls], ensure_ascii=False)) if calls else 0)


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


def _with_summary(summary: str, material: str, messages: list) -> list:
    """摘要和被压进摘要的那份材料接在第一句话前面：消息序列仍然从作者的话开始，不用另加一条系统消息。"""
    head = [p for p in (f"{_HEADER}\n{summary}" if summary else "", material) if p]
    if not head or not messages:
        return messages
    first = messages[0].model_copy(update={"content": "\n\n".join([*head, messages[0].content])})
    return [first, *messages[1:]]


def _index(messages: list, message_id: Optional[str]) -> Optional[int]:
    return next((i for i, m in enumerate(messages) if m.id == message_id), None) if message_id else None


def _forgotten(messages: list, upto: Optional[int]) -> list:
    """upto 及之前的消息换上占位，之后的原样。"""
    if upto is None:
        return list(messages)
    return [_forget(m) if i <= upto else m for i, m in enumerate(messages)]


def _carried_material(dropped: list, kept: list, old: str) -> str:
    """压缩（成功或失败）后接在摘要后面的材料：保留部分里带过材料就不用另接（那份更新）；
    否则用被丢掉那一段里最近一次的，那一段里也没有就沿用旧缓存的。"""
    if memory.last_material(kept):
        return ""
    return memory.last_material(dropped) or old


def context_for(messages: list, cache: Optional[dict], summarize: Callable[[str], str]) -> tuple[list, Optional[dict]]:
    """返回 (交给模型的消息, 新的缓存；这次没有重新总结就是 None)。summarize 收一段对话文字、返回摘要。
    同一份缓存下每次调用换占位的边界都一样，所以每次交给模型的都是上一次原样在后面接新内容（缓存命中靠这个）；
    边界只在压缩那一刻往后挪。总结失败时只发最近的完整轮次（连同已有的旧摘要和材料），下次再试。"""
    cache = cache or {}
    summary, material, begin = "", "", 0
    at = _index(messages, cache.get("upto"))
    if at is not None:
        summary, material, begin = cache["text"], cache.get("material", ""), at + 1
    shown = _forgotten(messages, _index(messages, cache.get("forget_upto")))
    rest = shown[begin:]
    if len(summary) + len(material) + sum(map(_size, rest)) <= COMPRESS_AT:
        return _with_summary(summary, material, rest), None
    cut = _recent_start(rest)
    if not cut:  # 超长的就是本轮自己：没有可压的
        return _with_summary(summary, material, rest), None
    material = _carried_material(messages[begin : begin + cut], messages[begin + cut :], material)
    try:
        new = summarize(_transcript(summary, rest[:cut]))
    except Exception:
        _log.warning("对话摘要没做成，这次只带最近的几轮", exc_info=True)
        return _with_summary(summary, material, rest[cut:]), None
    current = next(i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage))
    forget_upto = current - 1 if current > 0 else None
    cache = {
        "text": new,
        "upto": messages[begin + cut - 1].id,
        "material": material,
        "forget_upto": messages[forget_upto].id if forget_upto is not None else "",
    }
    return _with_summary(new, material, _forgotten(messages, forget_upto)[begin + cut :]), cache
