"""聊天记忆（会话文件当前这一支的消息）上的纯函数：半截的工具调用怎么补、哪张卡在等作者、停止和重试怎么记、
页面历史怎么还原。不读写任何库，输入输出都是消息列表或字典。
"""

import re
from typing import Iterator, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from novel_platform.llm import context
from novel_platform.storage import transcript

INTERRUPTED = "（这一步被中断了）"
SKIPPED_BY_SAYING = "作者没有回答这张卡，直接说了别的话。"
STOP_MARK = "（作者在这里点了停止）"
ASK_TOOL = "ask_user"
_SKILL_TOOLS = ("find_skills", "read_skill", "list_skills")  # 后两个是旧对话的历史里还有的旧工具
_THOUGHT_NOTE = "（回复前想过，原文已省略）"
# ask_user 的工具结果里，只有这几种开头说明卡真的到过作者面前（别的是"没弹出卡"之类给模型的话）
# "作者点了「"带引号：点了停止时工具回的说明也以"作者点了"开头，那不是对卡的回答
_ASKED_PREFIXES = ("作者的回答", "作者跳过", "作者点了「", "作者没有回答")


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
        )
        for call in message.tool_calls
        if call["id"] not in answered
    ]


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


def last_material(messages: list) -> str:
    """最近一次随作者的话带过的材料原文（记在 additional_kwargs["material"]）；从没带过是空串。"""
    for message in reversed(messages):
        if isinstance(message, HumanMessage) and "material" in message.additional_kwargs:
            return message.additional_kwargs["material"]
    return ""


# ---- 长原文用完换成占位 ----


def _thought_forgotten(message):
    """作者那一轮消息里、卡的回答后面的思考换成占位。"""
    if isinstance(message, HumanMessage) and message.additional_kwargs.get("think", {}).get("event") == "thought":
        content = context.without_thought(message.content, _THOUGHT_NOTE)
    elif isinstance(message, ToolMessage) and any(e["event"] == "thought" for e in message.artifact or []):
        content = f"{context.card_answer_part(message.content)}\n\n{_THOUGHT_NOTE}"
    else:
        return message
    return message.model_copy(update={"content": content})


def forgotten(message):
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


# ---- 起草：作者的原话和稿子 ----


def _card_reply(message: BaseMessage, prefixes: tuple[str, ...]) -> bool:
    return isinstance(message, ToolMessage) and message.name == ASK_TOOL and message.text.startswith(prefixes)


def author_words(messages: list) -> list[str]:
    """作者在这个对话里说过的原话，按先后：说的每一句，加问题卡上的回答（连问题一起）。"""
    words = []
    for message in messages:
        if isinstance(message, HumanMessage):
            words.append(message.additional_kwargs["chat"]["text"])
        elif _card_reply(message, ("作者的回答",)):
            answer = context.card_answer_part(message.text)
            words += [line[2:] for line in answer.split("\n") if line.startswith("- ")]
    return words


def _spoken(messages: list) -> Iterator[tuple[str, str]]:
    """对话里双方说的话 (谁, 原文)：作者说的、问题卡的回答、AI 说的话。"""
    for message in messages:
        if isinstance(message, AIMessage):
            who, text = "AI", message.text
        else:
            who, text = "作者", "；".join(author_words([message]))
        if text.strip():
            yield who, text


def talk(messages: list) -> list[str]:
    """整段对话的原话，一条一项，不截。"""
    return [f"{who}：{text.strip()}" for who, text in _spoken(messages)]


def recent_talk(messages: list, turns: int = 3, clip: int = 300) -> list[str]:
    """最近 turns 轮对话的要点，一条一行、各截到 clip 字。"""
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if not starts:
        return []
    return [f"{who}：{' '.join(text.split())[:clip]}" for who, text in _spoken(messages[starts[-turns:][0] :])]


def drafts_in(messages: list) -> dict[str, dict]:
    """这个对话里出过的稿 {稿号: 稿子事件的数据 + replied（出稿后作者回过话没有）+ saved（写进库没有）}，按出稿先后。
    稿子就存在出稿那次工具结果的事件里，写进库的事件带着同一个稿号，所以不另开表。"""
    found: dict[str, dict] = {}
    for message in messages:
        if isinstance(message, HumanMessage) or _card_reply(message, ("作者的回答", "作者点了「")):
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


def open_drafts(messages: list) -> list[dict]:
    """每一处最近的那一稿里还没写进库的。"""
    latest = {(d["ref"], d["name"]): d for d in drafts_in(messages).values()}
    return [d for d in latest.values() if not d["saved"]]


# ---- 页面历史 ----


def _skipped_card(args: dict) -> dict:
    """没回答的卡原样给页面（和 card 事件同一个形状），页面才列得出问过什么、有哪些选项。"""
    if args.get("type") != "confirm":
        return {"type": "question", "card": args["card"]}
    return {
        "type": "confirm",
        "text": args.get("text", ""),
        "primary": {"label": args.get("primary_label", "")},
        "secondary": {"label": args.get("secondary_label") or "先看看"},
    }


def _asked(call: dict, result: str) -> Optional[dict]:
    """一张聊天问题卡的"问了什么、怎么答的"；卡没弹到作者面前返回 None。"""
    if not result.startswith(_ASKED_PREFIXES):
        return None
    args = call["args"]
    kind = args.get("type")
    clicked = re.match(r"作者点了「(.*?)」", result)
    skipped = result.startswith(("作者跳过", "作者没有回答"))
    return {
        **({"card": _skipped_card(args)} if skipped else {}),
        "type": kind,
        "text": args.get("text", "") if kind == "confirm" else "",
        "questions": [q["question"] for q in (args.get("card") or {}).get("questions", [])],
        "answers": [line[2:] for line in result.split("\n") if line.startswith("- ")],
        "label": clicked[1] if clicked else "",
        "skipped": skipped,
    }


def flow_drafts(messages: list) -> list[dict]:
    """记忆里所有 flow_draft 事件（固定流程出的每一版稿）的 data，按先后。"""
    return [
        e["data"]
        for m in messages
        if isinstance(m, AIMessage)
        for e in m.additional_kwargs.get("events", [])
        if e["event"] == "flow_draft"
    ]


def history_items(messages: list, event_names: tuple[str, ...]) -> Iterator[dict]:
    """页面刷新后要看到的东西，按发生顺序。"""
    calls: dict[str, dict] = {}
    for message in messages:
        if isinstance(message, HumanMessage):
            yield {"role": "user", "uuid": message.id, **message.additional_kwargs["chat"]}
            if shown := message.additional_kwargs.get("think"):  # 回复前想过（或没想成）：排在这句话后面
                yield {"role": "event", **shown}
        elif isinstance(message, AIMessage):
            calls.update({c["id"]: c for c in message.tool_calls})
            extra = message.additional_kwargs
            stopped = extra.get("stopped")
            text = transcript.shown_text(message)
            if text.strip():
                yield {"role": "assistant", "uuid": message.id, "text": text}
            if stopped is not None:
                yield {"role": "event", "event": "stopped", "data": {}}
            yield from ({"role": "event", **e} for e in extra.get("events", []) if e["event"] in event_names)
        elif isinstance(message, ToolMessage):
            if message.name == ASK_TOOL and message.tool_call_id in calls:
                data = _asked(calls[message.tool_call_id], context.card_answer_part(message.text))
                if data is not None:
                    yield {"role": "event", "event": "asked", "data": data}
            yield from ({"role": "event", **e} for e in message.artifact or [] if e["event"] in event_names)
