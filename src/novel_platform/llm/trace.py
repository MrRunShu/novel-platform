"""排查用的轨迹记录：每次模型调用、每次工具执行、补完流程的问答、聊天的停止，各在这本书的 轨迹.jsonl 里记一行。
页面不展示它。环境变量 NOVEL_TRACE=0 关掉（默认开）。写失败只记日志，不影响功能。

模型和工具这两种靠 langchain 回调记，和用量统计挂在同一处（Service.callbacks_for），各调用点不用管。
块名、角色（提示词名）、聊天对话 id 从运行配置的 metadata 里认。
"""

import logging
import os
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from novel_platform.llm import test_input
from novel_platform.llm.usage import block_of
from novel_platform.storage import state

SESSION_KEY = "chat_session"  # 运行配置 metadata 里放对话 id 的键
_ROLE_KEY, _BLOCK_KEY = "trace_role", "trace_block"
_log = logging.getLogger(__name__)

# 开始了还没结束的调用。放模块级：聊天里工具内部的模型调用会同时挂着两个本类实例（继承来的和模型自带的），
# 按 run_id 共用一份，谁先结束谁写，只记一行
_running: dict = {}


def labels(role: str, tags: list[str]) -> dict:
    """放进运行配置 metadata 的角色和块名。不靠标签认：langchain 合并内外层运行的标签时会排序，分不出哪个是内层的；
    metadata 是内层盖掉外层。"""
    return {_ROLE_KEY: role, _BLOCK_KEY: block_of(tags)}


def enabled() -> bool:
    return os.environ.get("NOVEL_TRACE", "1").strip().lower() not in ("0", "false", "off", "no")


def record(root: Path, novel_id: str, kind: str, **fields) -> None:
    """记一行。值为空的字段不写。"""
    if not enabled():
        return
    try:
        kept = {k: v for k, v in fields.items() if v not in (None, "", [], {})}
        state.append_trace(root, novel_id, {"kind": kind, **kept})
    except Exception:
        _log.warning("记录轨迹失败", exc_info=True)


def _who(metadata: dict | None) -> dict:
    metadata = metadata or {}
    return {
        k: metadata.get(key, "") for k, key in (("session", SESSION_KEY), ("block", _BLOCK_KEY), ("role", _ROLE_KEY))
    }


def _new_input(messages: list) -> list:
    """这一次调用新带上的消息：最后一条 AI 回复之后的那些（单次调用就是除系统提示词外的全部）。"""
    last = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), -1)
    return [m for m in messages[last + 1 :] if not isinstance(m, SystemMessage)]


class TraceHandler(BaseCallbackHandler):
    run_inline = True  # 同 UsageHandler：返回之前写完

    def __init__(self, root: Path, novel_id: str) -> None:
        self.root = Path(root)
        self.novel_id = novel_id

    def on_chat_model_start(self, serialized, messages, *, run_id, tags=None, metadata=None, **kwargs) -> None:
        batch = messages[0]
        _running[run_id] = {
            **_who(metadata),
            "system": "\n\n".join(m.text for m in batch if isinstance(m, SystemMessage)),
            # 测试补充输入约定好不落盘（见 test_input.py），记到它的标记为止
            "input": [{"type": m.type, "text": m.text.split(test_input.MARK)[0]} for m in _new_input(batch)],
        }

    def _finish(self, kind: str, run_id, **fields) -> None:
        started = _running.pop(run_id, None)
        if started is not None:
            record(self.root, self.novel_id, kind, **started, **fields)

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        message = getattr(response.generations[0][0], "message", None)
        usage = getattr(message, "usage_metadata", None) or {}
        self._finish(
            "model",
            run_id,
            reply=message.text if message else response.generations[0][0].text,
            tool_calls=[{"name": c["name"], "args": c["args"]} for c in getattr(message, "tool_calls", [])],
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
        )

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._finish("model", run_id, error=repr(error))

    def on_tool_start(self, serialized, input_str, *, run_id, tags=None, metadata=None, inputs=None, **kwargs) -> None:
        _running[run_id] = {
            **_who(metadata),
            "tool": (serialized or {}).get("name", ""),
            "args": {k: v for k, v in inputs.items() if k not in ("state", "tool_call_id")}  # 注入的参数不记
            if isinstance(inputs, dict)
            else input_str,
        }

    def on_tool_end(self, output, *, run_id, **kwargs) -> None:
        self._finish("tool", run_id, result=output.text if isinstance(output, ToolMessage) else str(output))

    def on_tool_error(self, error, *, run_id, **kwargs) -> None:
        # ask_user 的暂停也走这里：记下卡停住了，回答在恢复后的那次执行里
        self._finish("tool", run_id, error=repr(error))
