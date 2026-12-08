"""思考签名（T7 免费部分）：带签名的工具调用经过压缩窗口、存进聊天检查点再读出，交给 Gemini 时签名还是原样，
不会被换成「跳过校验」的占位。_parse_chat_history 是库的内部函数，库升级可能改名，只在这里和排查脚本里用。"""

import base64
import sqlite3

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_google_genai.chat_models import SKIP_THOUGHT_SIGNATURE_VALIDATOR, _parse_chat_history
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite import SqliteSaver

from novel_platform.chat import compress

SIGNATURE = b"real-thought-signature"
_SIGNATURES_KEY = "__gemini_function_call_thought_signatures__"  # 库把工具调用的签名放在这里


def _history() -> list:
    call = {"name": "read_content", "args": {"ref": "doc:abc"}, "id": "c1", "type": "tool_call"}
    return [
        HumanMessage("看看设定", id="h1"),
        AIMessage(
            content=[{"type": "thinking", "thinking": "先读设定"}],
            tool_calls=[call],
            additional_kwargs={_SIGNATURES_KEY: {"c1": base64.b64encode(SIGNATURE).decode()}},
            id="a1",
        ),
        ToolMessage("设定原文", tool_call_id="c1", name="read_content", id="t1"),
    ]


def _through_checkpoint(messages: list) -> list:
    """存进 SqliteSaver 再读出来（聊天记忆就是这样存的）。"""
    with sqlite3.connect(":memory:", check_same_thread=False) as conn:
        saver = SqliteSaver(conn)
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {"messages": messages}
        checkpoint["channel_versions"] = {"messages": 1}
        config = {"configurable": {"thread_id": "t", "checkpoint_ns": ""}}
        saved = saver.put(config, checkpoint, {}, {"messages": 1})
        return saver.get_tuple(saved).checkpoint["channel_values"]["messages"]


def test_a_tool_call_signature_survives_the_window_and_the_checkpoint():
    shown, _ = compress.context_for(_through_checkpoint(_history()), None, lambda text: "")
    _, contents = _parse_chat_history(shown, model="gemini-3.6-flash")
    [call] = [p for c in contents if c.role == "model" for p in c.parts if p.function_call]
    assert call.thought_signature == SIGNATURE
    assert call.thought_signature != SKIP_THOUGHT_SIGNATURE_VALIDATOR.encode()
