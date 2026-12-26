"""聊天记忆（会话文件当前这一支的消息）上的纯函数：半截的工具调用怎么补、哪张卡在等作者、停止和重试怎么记、
页面历史怎么还原。不读写任何库，输入输出都是消息列表或字典。
"""

from typing import Iterator, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from novel_platform.storage import transcript

INTERRUPTED = "（这一步被中断了）"
SKIPPED_BY_SAYING = "作者没有回答这张卡，直接说了别的话。"
STOP_MARK = "（作者在这里点了停止）"
ASK_TOOL = "ask_user"
_SKILL_TOOL = "find_skills"


# ---- 半截的工具调用 ----


def closing_results(message: AIMessage, results: list[ToolMessage], ask_note: str) -> list[ToolMessage]:
    """给 message 里没有返回的工具调用补上返回，模型才肯接受这段历史：ask_user 用 ask_note，其余记为被中断。
    results 是已经有的返回。"""
    answered = {m.tool_call_id for m in results}
    return [
        ToolMessage(
            ask_note if call["name"] == ASK_TOOL else INTERRUPTED,
            tool_call_id=call["id"],
            name=call["name"],
            id=f"{message.id}:{call['id']}",  # 压缩边界按 id 记位置，补出来的每次要一样
            artifact=_unanswered(call) if ask_note == SKIPPED_BY_SAYING else [],
        )
        for call in message.tool_calls
        if call["id"] not in answered
    ]


def _unanswered(call: dict) -> list[dict]:
    if call["name"] != ASK_TOOL:
        return []
    return [{"event": "asked", "data": {"title": call["args"].get("title", ""), "answer": ""}}]


def messages_of(recorded: list) -> list[BaseMessage]:
    """记下的消息补齐半截的工具调用（只在读的时候补，不写回文件）：停止、出错、进程被杀、没回答的卡都会留下。"""
    out, at = [], 0
    while at < len(recorded):
        message = recorded[at]
        out.append(message)
        at += 1
        if not getattr(message, "tool_calls", None):
            continue
        results = []
        while at < len(recorded) and isinstance(recorded[at], ToolMessage):
            results.append(recorded[at])
            at += 1
        said = at < len(recorded) and isinstance(recorded[at], HumanMessage)
        out += results + closing_results(message, results, SKIPPED_BY_SAYING if said else INTERRUPTED)
    return out


def interrupts_of(recorded: list) -> Optional[tuple[str, dict]]:
    """停着等作者回答的卡：(那条回复的 id, ask_user 调用)；没有是 None。
    还没有结果的 ask_user 调用、后面又没有别人说话，就是在等。"""
    results = []
    for message in reversed(recorded):
        if not isinstance(message, ToolMessage):
            break
        results.append(message.tool_call_id)
    else:
        return None
    return next(
        (
            (message.id, c)
            for c in getattr(message, "tool_calls", [])
            if c["name"] == ASK_TOOL and c["id"] not in results
        ),
        None,
    )


def stopped_message(partial: str) -> AIMessage:
    """停止时记进记忆的那一条：模型看得到自己被停了，页面历史只显示停之前说出来的字。"""
    content = f"{partial}\n{STOP_MARK}" if partial else STOP_MARK
    return AIMessage(content, additional_kwargs={"stopped": partial})


def retried_message_id(messages: list, text: str) -> Optional[str]:
    """ "重试"时要接着跑的那一句话的 id：最后一句作者的话就是 text，且它还没有得到完整的回复。
    没记下来（出错太早）或已经答完的返回 None，按新的一句话处理。"""
    human = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
    if human is None or human.additional_kwargs["chat"]["text"] != text:
        return None
    last = messages[-1]
    done = isinstance(last, AIMessage) and bool(last.text.strip()) and not last.tool_calls
    return None if done else human.id


def materials(messages: list) -> dict[str, str]:
    """随作者的话带过的材料，每一块最近一次的全文 {哪一块: 全文}（每句带了哪几块记在 additional_kwargs["material"]）。"""
    out: dict[str, str] = {}
    for message in messages:
        if isinstance(message, HumanMessage):
            out |= message.additional_kwargs.get("material", {})
    return out


def told_whole(messages: list) -> set[str]:
    """这几句里头一次带就带了整块的材料：不用再靠更早的那份。只带了变的几行的记在 additional_kwargs["changed_only"]。"""
    first: dict[str, bool] = {}
    for message in messages:
        if isinstance(message, HumanMessage):
            partly = message.additional_kwargs.get("changed_only", ())
            for key in message.additional_kwargs.get("material", {}):
                first.setdefault(key, key not in partly)
    return {key for key, whole in first.items() if whole}


def forgotten(message: BaseMessage) -> BaseMessage:
    """早先轮次查到的技巧原文换成一句占位：它们很长，用完就不该一直占着上下文。返回新的一份，不改传进来的。"""
    if not isinstance(message, ToolMessage) or message.name != _SKILL_TOOL:
        return message
    names = [n for e in message.artifact or [] for n in e["data"]["names"]]
    if not names:  # 没查到：结果本来就只有一句话
        return message
    return message.model_copy(update={"content": f"（查过技巧「{'、'.join(names)}」，原文已省略，需要时再查）"})


# ---- 起草：作者的原话和稿子 ----


def asked(message: BaseMessage) -> dict | None:
    """这条是一张问题卡的下场 {title, answer}（answer 空是没回答）；不是就是 None。"""
    if not isinstance(message, ToolMessage) or message.name != ASK_TOOL:
        return None
    return next((e["data"] for e in message.artifact or [] if e["event"] == "asked"), None)


def author_words(messages: list) -> list[str]:
    """作者在这个对话里说过的原话，按先后：说的每一句，加问题卡上的回答（连问题一起）。"""
    words = []
    for message in messages:
        if isinstance(message, HumanMessage):
            words.append(message.additional_kwargs["chat"]["text"])
        elif (card := asked(message)) and card["answer"]:
            words.append(f"{card['title']}：{card['answer']}")
    return words


def drafts_in(messages: list) -> dict[str, dict]:
    """这个对话里出过的稿 {稿号: 稿子事件的数据 + replied（出稿后作者回过话没有）+ saved（写进库没有）}，按出稿先后。
    稿子就存在出稿那次工具结果的事件里，写进库的事件带着同一个稿号，所以不另开表。"""
    found: dict[str, dict] = {}
    for message in messages:
        card = asked(message)
        if isinstance(message, HumanMessage) or (card and card["answer"]):
            for draft in found.values():
                draft["replied"] = True
        if not isinstance(message, ToolMessage):
            continue
        for event in message.artifact or []:
            data = event["data"]
            if event["event"] == "draft":
                found[data["draft_id"]] = {**data, "replied": False, "saved": False}
            elif data.get("draft_id") in found:
                found[data["draft_id"]]["saved"] = True
    return found


def open_draft(messages: list) -> dict | None:
    """最近的那一稿，还没写进库才算。"""
    latest = next(reversed(drafts_in(messages).values()), None)
    return latest if latest and not latest["saved"] else None


# ---- 页面历史 ----


def history_items(messages: list, records: dict[str, list[dict]], event_names: tuple[str, ...]) -> Iterator[dict]:
    """页面刷新后要看到的东西，按发生顺序。records 见 transcript.Branch。"""

    def after(message_id: str) -> Iterator[dict]:
        yield from ({"role": "event", **x} for x in records.get(message_id, ()) if x["event"] != "unclear")

    yield from after("")
    for message in messages:
        if isinstance(message, HumanMessage):
            yield {"role": "user", "uuid": message.id, **message.additional_kwargs["chat"]}
        elif isinstance(message, AIMessage):
            text = transcript.shown_text(message)
            if text.strip():
                yield {"role": "assistant", "uuid": message.id, "text": text}
            if "stopped" in message.additional_kwargs:
                yield {"role": "event", "event": "stopped", "data": {}}
        elif isinstance(message, ToolMessage):
            yield from ({"role": "event", **e} for e in message.artifact or [] if e["event"] in event_names)
        yield from after(message.id)
