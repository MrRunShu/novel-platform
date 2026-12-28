"""聊天的一轮：调模型 → 有工具调用就按顺序执行、结果记下 → 再调模型，直到没有工具调用或弹出了卡。

消息记在哪里这里不知道：history() 给现在的全部消息，record() 记一条。
"""

import uuid
from collections.abc import Callable, Generator
from contextlib import closing

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage, message_chunk_to_message
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from novel_platform import stopping
from novel_platform.chat.memory import CHOOSE_SKILL
from novel_platform.chat.running import RunningReply
from novel_platform.chat.skill_tools import CHAT_ROLE
from novel_platform.errors import LLMError, describe_errors
from novel_platform.llm import trace
from novel_platform.userskills.offer import Offer

# 一次回复最多调这么多次模型，防它调工具停不下来
MAX_MODEL_CALLS = 3335


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _invalid_arguments(exc) -> str:
    return f"失败，库里什么都没改：参数不合格：{describe_errors(exc)}。改好参数再调"


def _execute(
    tools: dict[str, BaseTool], call: dict, messages: list[BaseMessage], config: RunnableConfig
) -> ToolMessage:
    """执行一个工具调用。要看对话的工具（参数里有 state）由这里把当前消息传进去。"""
    tool = tools.get(call["name"])
    if tool is None:
        content = f"失败，库里什么都没改：没有这个工具：{call['name']}；可用：{'、'.join(tools)}"
        return ToolMessage(content, tool_call_id=call["id"], name=call["name"], status="error")
    args = call["args"]
    if "state" in tool.get_input_schema().model_fields:
        args = {**args, "state": {"messages": messages}}
    return tool.invoke({**call, "args": args, "type": "tool_call"}, config)


def defined(tools: list[BaseTool]) -> list[dict]:
    """工具发给模型的样子，去掉不说明问题的：每格的默认值、可以是空的、格子不限（本来就不限）、换行后的缩进。"""
    return [_plain(convert_to_openai_tool(x)) for x in tools]


def _plain(node):
    if isinstance(node, list):
        return [_plain(x) for x in node]
    if isinstance(node, str):
        return "\n".join(line.strip() for line in node.split("\n"))
    if not isinstance(node, dict):
        return node
    kinds = [x for x in node.get("anyOf", ()) if x != {"type": "null"}]
    if len(kinds) == 1:
        node = {**{k: v for k, v in node.items() if k != "anyOf"}, **kinds[0]}
    return {k: _plain(v) for k, v in node.items() if not _says_nothing(k, v)}


def _says_nothing(key: str, value) -> bool:
    return (key == "default" and not isinstance(value, dict)) or (key == "additionalProperties" and value is True)


def run(
    model: BaseChatModel,
    tools: list[BaseTool],
    system: str,
    *,
    history: Callable[[], list[BaseMessage]],
    window: Callable[[list[BaseMessage]], tuple[list[BaseMessage], bool]],
    record: Callable[[BaseMessage], None],
    reply: RunningReply,
    config: RunnableConfig,
    offer: Offer,
) -> Generator[dict, None, tuple[dict | None, bool]]:
    """发出事件 token、working、context_summarized 和工具产生的事件。
    window(全部消息) 返回 (交给模型的消息, 这次是否刚做了压缩)。
    offer 是这一轮带着的 Skill，全文由 window 放进去；这里发出去以前查一遍，漏了当场报错。
    返回 (停着等作者的卡或 None, 有没有任何产出)；什么都没产出时，模型的空回复不记。
    作者点了停止抛 Stopped；模型和工具的异常原样抛出。"""
    shown = defined(tools)
    bound = model.bind_tools(shown)
    by_name = {tool.name: tool for tool in tools}
    for tool in tools:
        tool.handle_validation_error = _invalid_arguments
    produced = False
    # 绑了什么工具只有这里知道；只随模型调用的配置走，工具里面的调用拿不到
    called = {**config, "metadata": {**config.get("metadata", {}), trace.TOOLS_KEY: shown}}
    for _ in range(MAX_MODEL_CALLS):
        reply.before_model()
        messages, summarized = window(history())
        if summarized:
            yield _event("context_summarized")
        if offer.left_out(CHAT_ROLE, "\n".join(x.text for x in messages)):
            raise RuntimeError("聊天这一次漏带了这本书的 Skill")
        line_id = str(uuid.uuid4())  # 停止时按它认出这段话记下了没有
        full, announced = None, set()
        # 模型调用的 run_id 就是这条回复的行 id：页面按回复找得到那次调用（见 storage/requests.py）
        asked = {**called, "run_id": uuid.UUID(line_id)}
        with closing(stopping.stream(bound, [SystemMessage(system), *messages], asked)) as chunks:
            for chunk in chunks:
                full = chunk if full is None else full + chunk
                if reply.stopped:  # 停了之后的字不要
                    continue
                if chunk.text:
                    produced = produced or bool(chunk.text.strip())
                    reply.add_text(line_id, chunk.text)
                    yield _event("token", text=chunk.text)
                for call in chunk.tool_call_chunks:
                    if call["name"] and call["index"] not in announced:
                        announced.add(call["index"])
                        produced = True
                        yield _event("working", tool=call["name"])
        answer: AIMessage = message_chunk_to_message(full)
        answer.id = line_id
        if not (produced or answer.tool_calls):
            return None, False
        record(answer)
        if not answer.tool_calls:
            return None, produced
        card = None
        # 先认清指定哪个 Skill 再开工：同一次回复里先开了活的，那件就带不上
        for call in sorted(answer.tool_calls, key=lambda x: x["name"] != CHOOSE_SKILL):
            result = _execute(by_name, call, history(), config)
            events = result.artifact or []
            asked = next((e["data"] for e in events if e["event"] == "card"), None)
            if asked is not None:  # 这个调用先不记结果：作者答了才有
                card = card or {**asked, "id": line_id}
                continue
            record(result)
            for event in events:
                produced = True
                yield event
        if card is not None:
            return card, produced
    raise LLMError(f"这次回复调用模型的次数到了上限（{MAX_MODEL_CALLS}），已停下")
