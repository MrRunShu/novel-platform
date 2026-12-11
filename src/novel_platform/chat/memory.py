"""聊天记忆（一串 langchain 消息）上的纯函数：半截的工具调用怎么补、停止和重试怎么记、页面历史怎么还原。
不读写任何库，输入输出都是消息列表或字典。
"""

import re
from typing import Iterator, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from novel_platform.llm import context

INTERRUPTED = "（这一步被中断了）"
SKIPPED_BY_SAYING = "作者没有回答这张卡，直接说了别的话。"
STOP_MARK = "（作者在这里点了停止）"
ASK_TOOL = "ask_user"
_INTERRUPT = "__interrupt__"  # langgraph 的暂停在检查点里用的键
# ask_user 的工具结果里，只有这几种开头说明卡真的到过作者面前（别的是"没弹出卡"之类给模型的话）
# "作者点了「"带引号：点了停止时工具回的说明也以"作者点了"开头，那不是对卡的回答
_ASKED_PREFIXES = ("作者的回答", "作者跳过", "作者点了「", "作者没有回答")


def messages_of(found) -> list[BaseMessage]:
    """检查点元组里的消息；没有检查点是空列表。"""
    return found.checkpoint["channel_values"].get("messages", []) if found else []


def interrupts_of(found) -> list:
    """检查点里停着的全部暂停（正常最多一个；旧数据里一轮弹过两张卡的会有两个）。"""
    writes = found.pending_writes if found else []
    return [item for _, channel, value in writes if channel == _INTERRUPT for item in value]


# ---- 半截的工具调用 ----


def _unanswered(messages: list) -> list[dict]:
    """最后一条带工具调用的 AI 消息里还没有 ToolMessage 回应的调用。只看最后一条：补过之后更早的都是齐的。"""
    last = next((i for i in range(len(messages) - 1, -1, -1) if getattr(messages[i], "tool_calls", None)), None)
    if last is None:
        return []
    answered = {m.tool_call_id for m in messages[last + 1 :] if isinstance(m, ToolMessage)}
    return [call for call in messages[last].tool_calls if call["id"] not in answered]


def _saved_results(found) -> dict[str, ToolMessage]:
    """已经做完、但整一步还没提交的工具结果（同一步里另一个工具没做完时会这样）。"""
    results = {}
    for _, channel, value in found.pending_writes if found else []:
        if channel == "messages":
            for message in value if isinstance(value, list) else [value]:
                if isinstance(message, ToolMessage):
                    results[message.tool_call_id] = message
    return results


def closing_results(found, ask_note: str) -> list[ToolMessage]:
    """给没有回应的工具调用补上返回，模型才肯接受这段历史。做完了的用真结果（改过的东西历史里要看得到），
    等着作者的 ask_user 用 ask_note，其余记为被中断。"""
    saved = _saved_results(found)
    return [
        saved.get(call["id"])
        or ToolMessage(
            ask_note if call["name"] == ASK_TOOL else INTERRUPTED, tool_call_id=call["id"], name=call["name"]
        )
        for call in _unanswered(messages_of(found))
    ]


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
            yield {"role": "user", **message.additional_kwargs["chat"]}
            if shown := message.additional_kwargs.get("think"):  # 回复前想过（或没想成）：排在这句话后面
                yield {"role": "event", **shown}
        elif isinstance(message, AIMessage):
            calls.update({c["id"]: c for c in message.tool_calls})
            extra = message.additional_kwargs
            stopped = extra.get("stopped")
            # 记了 shown 的（固定流程出稿的那条）：content 里的稿摘要是给模型看的，作者看 shown
            text = extra["shown"] if "shown" in extra else message.text if stopped is None else stopped
            if text.strip():
                yield {"role": "assistant", "text": text}
            if stopped is not None:
                yield {"role": "event", "event": "stopped", "data": {}}
            yield from ({"role": "event", **e} for e in extra.get("events", []) if e["event"] in event_names)
        elif isinstance(message, ToolMessage):
            if message.name == ASK_TOOL and message.tool_call_id in calls:
                data = _asked(calls[message.tool_call_id], context.card_answer_part(message.text))
                if data is not None:
                    yield {"role": "event", "event": "asked", "data": data}
            yield from ({"role": "event", **e} for e in message.artifact or [] if e["event"] in event_names)
