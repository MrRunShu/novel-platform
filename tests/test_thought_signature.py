"""思考签名（T7 免费部分）：带签名的工具调用经过压缩窗口、记进会话文件再读出，交给 Gemini 时签名还是原样，
不会被换成「跳过校验」的占位。_parse_chat_history 是库的内部函数，库升级可能改名，只在这里和排查脚本里用。"""

import base64

from fake_models import ROOMY
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_google_genai.chat_models import SKIP_THOUGHT_SIGNATURE_VALIDATOR, _parse_chat_history

from novel_platform.chat import compress
from novel_platform.storage import chat_sessions, novels, transcript

SIGNATURE = b"real-thought-signature"
_SIGNATURES_KEY = "__gemini_function_call_thought_signatures__"  # 库把工具调用的签名放在这里


def _history() -> list:
    call = {"name": "read_content", "args": {"ref": "entry:abc"}, "id": "c1", "type": "tool_call"}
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


def _through_session_file(root, messages: list) -> list:
    """记进会话文件再读出来（聊天记忆就是这样存的）。"""
    nid = novels.create(root, "书")
    sid = chat_sessions.create(root, nid, started_on="lines")["id"]
    for message in messages:
        transcript.append(root, nid, sid, message)
    return transcript.branch(root, nid, sid).messages


def test_a_tool_call_signature_survives_the_window_and_the_session_file(tmp_path):
    shown, _ = compress.fit(
        _through_session_file(tmp_path, _history()), None, lambda *_: "", compress.Budget(ROOMY, ROOMY)
    )
    _, contents = _parse_chat_history(shown, model="gemini-3.6-flash")
    [call] = [p for c in contents if c.role == "model" for p in c.parts if p.function_call]
    assert call.thought_signature == SIGNATURE
    assert call.thought_signature != SKIP_THOUGHT_SIGNATURE_VALIDATOR.encode()
