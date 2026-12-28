"""上下文压缩。

对话一直累积；用到一定的 token（多少由 llm.models 按模型的容量定），就把较早的轮次总结成一段摘要，之后发
"摘要 + 最近若干完整轮次"；本轮自己就装不下时，摘要连本轮前几步一起收，太长的工具结果截短。交给模型的永远装得下，
装不下就报错。会话文件里的原始消息一条不动，页面历史仍然看得到全部。
摘要缓存在会话文件的压缩边界行里（{'text': 摘要, 'upto': 已总结到的消息 id, 'material': 被压进摘要的几块材料 {哪一块: 原文}（后面又带过的不在内）,
'forget_upto': 查到的技巧原文换成占位换到哪一条, 'seen_upto': 压缩时最后一条是哪条, 'clip': 到那一条为止的工具结果每条最多留多少字，None 是不截}），读最后一条。
"一轮"从作者的一句话开始，"一步"是一次模型回复连同它调的工具的返回，不会被拆开。
"""

import json
import logging
from dataclasses import dataclass
from itertools import takewhile
from typing import Callable, NamedTuple

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from novel_platform.chat import memory
from novel_platform.errors import InputTooLong
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.usage import estimate_tokens, head, length_for
from novel_platform.stopping import Stopped
from novel_platform.storage import transcript

KEEP_SHARE = 3 / 8  # 压缩后原样留下的最近几轮，占「压完对话该有多长」的多少
_SUMMARY_SHARE, _SUMMARY_MIN, _SUMMARY_MAX = 10, 2000, 8000  # 摘要最多写原文的几分之一，以及上下限（字）
_SUMMARY_NOTES = 80  # 拼进去的那几个标题、说明
_CLIP = 600  # 给总结模型看的工具参数、工具返回各截到这么长；交给聊天模型的工具结果截短时，至少也留这么长
_HEADER = "## 更早的对话（已压缩成摘要）"
_log = logging.getLogger(__name__)


def size(message: BaseMessage) -> int:
    """估一条消息占多少 token。只算文字和工具参数：AI 消息的 content 里还有思考摘要和思考签名，它们不是对话内容。"""
    calls = getattr(message, "tool_calls", None)
    args = json.dumps([c["args"] for c in calls], ensure_ascii=False) if calls else ""
    return estimate_tokens(message.text + args)


def _transcript(messages: list) -> str:
    """给总结模型看的一段文字：作者原话（不带每轮附上的素材）、AI 的话、做过什么。"""
    lines = []
    for m in messages:
        if notice := transcript.notice_of(m):
            lines.append(f"（程序记下的）{notice['text']}")
        elif isinstance(m, HumanMessage):
            lines.append(f"作者：{m.additional_kwargs.get('chat', {}).get('text') or m.text}")
        elif isinstance(m, AIMessage):
            if m.text.strip():
                lines.append(f"AI：{m.text}")
            lines += [f"AI 调用 {c['name']}：{json.dumps(c['args'], ensure_ascii=False)[:_CLIP]}" for c in m.tool_calls]
        elif isinstance(m, ToolMessage):
            lines.append(f"{m.name} 返回：{m.text[:_CLIP]}")
    return "\n".join(lines)


def _with_summary(summary: str, material: dict[str, str], messages: list) -> list:
    """摘要和被压进摘要的那几块材料接在第一句话前面：消息序列仍然从作者的话开始，不用另加一条系统消息。"""
    head = [p for p in (f"{_HEADER}\n{summary}" if summary else "", *material.values()) if p]
    if not head or not messages:
        return messages
    first = messages[0].model_copy(update={"content": "\n\n".join([*head, messages[0].content])})
    return [first, *messages[1:]]


def _index(messages: list, message_id: str | None) -> int | None:
    return next((i for i, m in enumerate(messages) if m.id == message_id), None) if message_id else None


def _last_human(messages: list) -> HumanMessage | None:
    return next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)


def _clipped(message: BaseMessage, most: int | None) -> BaseMessage:
    """太长的工具结果只留开头 most 个字；None 是不截。"""
    if most is None or not isinstance(message, ToolMessage) or len(message.text) <= most:
        return message
    note = f"（后面还有 {len(message.text) - most} 字，装不下，已略去）"
    return message.model_copy(update={"content": f"{message.text[:most]}\n{note}"})


@dataclass(frozen=True)
class Budget:
    """一次调用能用多少 token。fixed 是对话以外的开销：系统提示和工具说明。"""

    compact_at: int  # 用到这么多就压缩
    full_at: int  # 最多用这么多
    fixed: int = 0
    model: str = ""  # 哪个模型：别的模型报的用量不能拿来用

    @property
    def most(self) -> int:
        """对话最多能占多少。"""
        return self.full_at - self.fixed

    @property
    def wanted(self) -> int:
        """压缩以后对话占多少合适；固定开销自己就过了压缩点时，也给对话留一点。"""
        return max(self.compact_at - self.fixed, self.most // 8)

    @property
    def summary(self) -> int:
        """摘要最多占多少。"""
        return min(_SUMMARY_MAX, self.most // 4)

    def spent(self) -> dict:
        """记在这次回复上（additional_kwargs["spent"]），以后才知道它报的用量是哪个模型、多大的固定开销。"""
        return {"model": self.model, "fixed": self.fixed}


class TooBig(InputTooLong):
    """压到底也装不下。"""

    def __init__(self, needed: int, budget: Budget):
        super().__init__(
            f"这次要发的内容约 {needed} token，超过了「对话」用的模型能收的 {budget.full_at}。"
            "请在「设置」里给「对话」换容量更大的模型；如果上下文长度填小了，请改正。"
        )


class _View(NamedTuple):
    """交给模型的样子：摘要、材料，然后是对话的后一段 rest。从一轮的中间切开时，said 是那一轮作者的话：它总要在。"""

    summary: str
    material: dict[str, str]
    said: HumanMessage | None
    rest: list

    def talk(self) -> list:
        return [self.said, *self.rest] if self.said else self.rest

    def messages(self) -> list:
        return _with_summary(self.summary, self.material, self.talk())

    def size(self) -> int:
        return sum(map(size, self.messages()))

    def without(self, cut: int) -> "_View":
        """前 cut 条并进摘要以后的样子，摘要还空着。被并掉的材料接在摘要后面；留下的里又带过整块的不接。"""
        if not cut:
            return self
        dropped, rest = self.rest[:cut], self.rest[cut:]
        said = None if isinstance(rest[0], HumanMessage) else _last_human([self.said, *dropped])
        newer = memory.told_whole([said, *rest])
        older = {**self.material, **memory.materials(dropped)}
        return _View("", {k: text for k, text in older.items() if k not in newer}, said, rest)


def _view(messages: list, cache: dict | None) -> _View:
    """同一份缓存下每次换占位、截短的边界都一样，所以每次交给模型的都是上一次原样在后面接新内容（缓存命中靠这个）；
    边界只在压缩那一刻往后挪。"""
    cache = cache or {}
    forget_upto, seen_upto, at = (_index(messages, cache.get(k)) for k in ("forget_upto", "seen_upto", "upto"))
    shown = list(messages)
    for i in range(0 if forget_upto is None else forget_upto + 1):
        shown[i] = memory.forgotten(shown[i])
    for i in range(0 if seen_upto is None else seen_upto + 1):
        shown[i] = _clipped(shown[i], cache.get("clip"))
    if at is None:
        return _View("", {}, None, shown)
    rest = shown[at + 1 :]
    said = _last_human(shown[: at + 1]) if rest and not isinstance(rest[0], HumanMessage) else None
    return _View(cache["text"], cache.get("material", {}), said, rest)


def used_tokens(messages: list, cache: dict | None, budget: Budget) -> int:
    """现在再发一次大约要用多少 token：最后一次回复时服务商报的数，加上之后新增的和多出来的固定开销。
    服务商没报、那次是别的模型回的、或上次压缩以后还没有回复过，报的数都不作准，整段估。"""
    seen = _index(messages, (cache or {}).get("seen_upto"))
    last = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), -1)
    if last > (-1 if seen is None else seen):
        usage = messages[last].usage_metadata
        spent = messages[last].additional_kwargs.get("spent", {})
        if usage and usage["input_tokens"] and spent.get("model") == budget.model:
            thought = (usage.get("output_token_details") or {}).get("reasoning", 0)  # 想的过程不会再发回去
            more = max(0, budget.fixed - spent["fixed"]) + sum(map(size, messages[last + 1 :]))
            return usage["input_tokens"] + usage["output_tokens"] - thought + more
    return budget.fixed + _view(messages, cache).size()


def summarizer(model: BaseChatModel, full_at: int) -> Callable[[str, str, int], str]:
    """用 model 总结：收 (已有的摘要, 要并进去的对话, 摘要最多多少 token)，返回新的摘要。
    一次装不下就分几批，每批并进上一批的摘要。失败过一次，同一轮里就不再试。"""
    prompt = load_prompt("chat_summary")
    failed: list[Exception] = []

    def summarize(summary: str, talk: str, most: int) -> str:
        if failed:
            raise failed[0]
        if estimate_tokens(summary) > most:  # 换到小模型以后，旧摘要自己就太长：当成对话重新总结
            summary, talk = "", f"更早的对话的摘要：\n{summary}\n{talk}"
        limit = min(max(len(talk) // _SUMMARY_SHARE, _SUMMARY_MIN), most // 2)
        system = prompt.replace("{{字数}}", str(limit))
        room = full_at - estimate_tokens(system) - 2 * most - _SUMMARY_NOTES  # 留出上一批的摘要和这一批的回复
        while talk:
            batch = head(talk, max(room, _CLIP))
            talk = talk[len(batch) :]
            old = f"已有的摘要：\n{summary}\n\n" if summary else ""
            user = f"{old}要并进摘要的对话：\n{batch}"
            try:
                reply = ask(model, "chat_summary", user, str.strip, block="聊天压缩", system=system)
            except Exception as exc:
                failed.append(exc)
                raise
            summary = head(reply, most)
        return summary

    return summarize


def _start(view: _View, budget: Budget) -> int:
    """rest 从哪一条起原样留下，前面的并进摘要。能下刀的是各轮的开头，再是本轮各步的开头。
    本轮整个装得下，就从它往前多留几轮，留到合适的长度；装不下就往后，从本轮的哪一步起合适就从哪一步起。"""
    turns = [i for i, m in enumerate(view.rest) if isinstance(m, HumanMessage)]
    now = turns[-1] if turns else 0
    steps = [i for i, m in enumerate(view.rest) if isinstance(m, AIMessage) and i >= now][1:]
    everything = {**view.material, **memory.materials(view.rest)}  # 不管从哪里下刀它们都在
    material = estimate_tokens("".join(everything.values()))
    comfortable = min(budget.wanted, view.size()) * KEEP_SHARE + material
    if view.without(now).size() + (budget.summary if now else 0) <= budget.most:
        # 往前走，不从头试：留下的总是少数，长对话不用把每一轮都量一遍
        earlier = takewhile(lambda i: view.without(i).size() <= comfortable, reversed(turns[:-1]))
        return min(earlier, default=now)
    return next((i for i in steps if view.without(i).size() <= comfortable), steps[-1] if steps else now)


def _clip_for(tools: list, over: int) -> int | None:
    """超出 over，工具结果每条最多留多少字才装得下；没有能截的、或截完剩不下什么是 None。"""
    long = [size(m) for m in tools if size(m) > _CLIP]
    each = (sum(long) - over) // len(long) - _SUMMARY_NOTES if long else 0
    return length_for(each) if each >= _CLIP else None


def compact(
    messages: list, cache: dict | None, summarize: Callable[[str, str, int], str], budget: Budget
) -> dict | None:
    """压缩一次：把较早的并进摘要，特别长的工具结果截短，压完一定装得下。返回新的缓存，没有可压的是 None。
    压到底也装不下抛 TooBig；总结失败原样抛出。"""
    cache = {**(cache or {}), "clip": None}
    view = _view(messages, cache)
    start = _start(view, budget)
    left = view.without(start)
    rewrite = bool(start) or (estimate_tokens(view.summary) > budget.summary and view.size() > budget.most)
    needed = left._replace(summary="").size() + budget.summary + _SUMMARY_NOTES if rewrite else left.size()
    if needed > budget.most:
        clip = _clip_for([m for m in left.rest if isinstance(m, ToolMessage)], needed - budget.most)
        if clip is None:
            raise TooBig(budget.fixed + needed, budget)
        cache["clip"] = clip
    elif not rewrite:
        return None
    if rewrite:
        cache["text"] = summarize(view.summary, _transcript(view.rest[:start]), budget.summary)
    if start:
        current = _index(messages, _last_human(messages).id)
        cache |= {
            "upto": view.rest[start - 1].id,
            "material": left.material,
            "forget_upto": messages[current - 1].id if current else "",
        }
    return {**cache, "seen_upto": messages[-1].id}


def _due(messages: list, cache: dict | None, budget: Budget) -> int:
    """用到多少该压了。刚压过还在压缩点上的，等用掉剩下空间的一半再压，不然每轮都要压一次。"""
    seen = _index(messages, (cache or {}).get("seen_upto"))
    if seen is None:
        return budget.compact_at
    after = budget.fixed + _view(messages[: seen + 1], cache).size()
    return max(budget.compact_at, min((after + budget.full_at) // 2, budget.full_at))


def fit(
    messages: list, cache: dict | None, summarize: Callable[[str, str, int], str], budget: Budget
) -> tuple[list, dict | None]:
    """返回 (交给模型的消息, 新的缓存；这次没有压缩就是 None)。没用到该压的量就一字不动。
    压缩失败：还装得下就照原样发，装不下就报错，不悄悄丢掉前面的对话。"""
    used, new = used_tokens(messages, cache, budget), None
    if used >= _due(messages, cache, budget):
        try:
            new = compact(messages, cache, summarize, budget)
        except Stopped:
            raise
        except Exception as exc:
            if used > budget.full_at:
                if isinstance(exc, TooBig):
                    raise
                raise InputTooLong(f"对话太长，压缩较早的内容时失败了。可以重试，或新建对话。原因：{exc}") from exc
            _log.warning("对话没压缩成，这次照原样发", exc_info=True)
    if new is None and used > budget.full_at:
        raise TooBig(used, budget)
    return _view(messages, new or cache).messages(), new
