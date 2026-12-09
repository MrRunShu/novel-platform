"""排查用的轨迹记录：每次模型调用、每次工具执行、聊天的停止，各记一行，放在这本书的 轨迹/ 下。
记到哪个文件：属于某一次活（Job，比如写一章）的记进这次活自己的文件；其余的是聊天对话本身，记进对话的文件。
聊天里发起的活放在那个对话名下，对话文件里有一行 subtask 指过去。目录结构见 storage/state.py。
页面上改东西的请求（撤销、采纳、手改……）也算对话经过，由 ActionTrace 中间件记进请求头里那个对话的文件。
页面不展示它。环境变量 NOVEL_TRACE=0 关掉（默认开）。写失败只记日志，不影响功能。

模型和工具这两种靠 langchain 回调记，和用量统计挂在同一处（Service.callbacks_for），各调用点不用管。
块名、角色（提示词名）、聊天对话 id 从运行配置的 metadata 里认。哪一次活则绑在回调实例上（Service.model_for 传入）：
写章是流式生成器，每一段可能跑在不同线程上，上下文变量传不过去，跟着模型对象走才不会丢。
"""

import logging
import os
import re
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.runnables import ensure_config
from starlette.concurrency import run_in_threadpool

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm import test_input
from novel_platform.llm.usage import block_of, details
from novel_platform.storage import ids, novels, state
from novel_platform.storage.files import file_lock

SESSION_KEY = "chat_session"  # 运行配置 metadata 里放对话 id 的键
_ROLE_KEY, _BLOCK_KEY = "trace_role", "trace_block"
_log = logging.getLogger(__name__)

# 开始了还没结束的调用。放模块级：聊天里工具内部的模型调用会同时挂着两个本类实例（继承来的和模型自带的），
# 按 run_id 共用一份，谁先结束谁写，只记一行
_running: dict = {}

# 长得像 API key 的串（含服务商打了星号的片段）：服务商的报错原文里可能带着
_KEY_LIKE = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-|AIza)[A-Za-z0-9_\-*]{8,}"
    r"|(?<=Bearer )[A-Za-z0-9_\-.*]{16,}"
    r"|(?<=key=)[A-Za-z0-9_\-*]{16,}"
    r"|\*{4,}[A-Za-z0-9]+"
)


def redact(text: str) -> str:
    """错误原文落盘、给页面看之前过一遍，把像 key 的串换掉。"""
    return _KEY_LIKE.sub("（密钥已隐藏）", text)


def labels(role: str, tags: list[str]) -> dict:
    """放进运行配置 metadata 的角色和块名。不靠标签认：langchain 合并内外层运行的标签时会排序，分不出哪个是内层的；
    metadata 是内层盖掉外层。"""
    return {_ROLE_KEY: role, _BLOCK_KEY: block_of(tags)}


def enabled() -> bool:
    return os.environ.get("NOVEL_TRACE", "1").strip().lower() not in ("0", "false", "off", "no")


def current_session() -> str:
    """现在是哪个聊天对话在干活；页面按钮、后台线程里是空串。聊天工具里能认出来，是因为 langchain 把运行配置放在上下文变量里。"""
    return ensure_config().get("metadata", {}).get(SESSION_KEY, "")


class Job:
    """一次活：它的记录都进同一个文件。在发起它的地方建（对话 id 这时认）；文件到第一次有东西可记时才建，
    没调到模型的动作不留空文件。"""

    def __init__(self, what: str, session: str = "") -> None:
        self.what = what  # 中文短名，进文件名
        self.session = session or current_session()  # 另起线程发起的认不出来，由调用方给
        self.file = ""


def _file_of(root: Path, novel_id: str, job: Job) -> str:
    """第一次用到时占文件、写首行；聊天发起的同时在对话文件里记一行指过来。"""
    with file_lock:
        if not job.file:
            job.file = state.new_task_trace_file(root, novel_id, job.session, job.what)
            _append(root, novel_id, job.file, "task", what=job.what, from_session=job.session)
            if job.session:
                chat = state.chat_trace_file(job.session)
                _append(root, novel_id, chat, "subtask", file=job.file, what=job.what)
    return job.file


def _append(root: Path, novel_id: str, to: str, kind: str, **fields) -> None:
    """往 to 这个轨迹文件记一行。"""
    kept = {k: v for k, v in fields.items() if v not in (None, "", [], {})}
    state.append_trace(root, novel_id, to, {"kind": kind, **kept})


def record(root: Path, novel_id: str, kind: str, *, job: Job | None = None, **fields) -> None:
    """记一行。给了 job 记进那次活的文件，没给就记进 fields 里 session 那个对话的文件。值为空的字段不写。"""
    if not enabled():
        return
    try:
        file = _file_of(root, novel_id, job) if job else state.chat_trace_file(fields["session"])
        _append(root, novel_id, file, kind, **fields)
    except Exception:
        _log.warning("记录轨迹失败", exc_info=True)


# ---- 页面操作 ----

_NOVEL_PATH = re.compile(r"/api/novels/([^/]+)(?:/.*)?")
# 页面自己发的、不是作者的操作：进书记一次、每次换页记位置、打开卡片记看过的章
_AUTOMATIC = re.compile(r"/api/novels/[^/]+/(?:opened|last-position|volumes/[^/]+/cards/[^/]+/seen)")
_ACTION_TEXT_MAX = 20000


def _clip(raw: bytes) -> str:
    text = redact(raw.decode("utf-8", "replace"))  # 先过滤再截断：截在 key 中间就认不出了
    if len(text) <= _ACTION_TEXT_MAX:
        return text
    return f"{text[:_ACTION_TEXT_MAX]}…（已截断，原文 {len(text)} 字）"


def _record_action(root: Path, novel_id: str, session: str, **fields) -> None:
    try:
        try:
            novels.novel_dir(root, novel_id)
        except (NotFound, InvalidInput):
            return  # 没有这本书（含刚删掉的）：没地方记
        if not re.fullmatch(ids.ID_PATTERN, session):  # 请求头是外面来的，要拼进路径
            session = ""
        file = state.chat_trace_file(session) if session else state.PAGE_ACTIONS_FILE
        _append(root, novel_id, file, "action", session=session, **fields)
    except Exception:
        _log.warning("记录页面操作失败", exc_info=True)


class ActionTrace:
    """ASGI 中间件：某本书的写请求各记一行（方法、路径、请求体、状态码、失败时的响应体）。
    只旁听收发的消息、原样转交，流式响应不受影响。成功的在响应开头记，失败的等错误文字收齐再记；都在发给页面之前。"""

    def __init__(self, app, root: Path) -> None:
        self.app = app
        self.root = Path(root)

    async def __call__(self, scope, receive, send) -> None:
        found = None
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            found = _NOVEL_PATH.fullmatch(scope["path"])
        if not found or _AUTOMATIC.fullmatch(scope["path"]) or not enabled():
            return await self.app(scope, receive, send)

        asked, answered = bytearray(), bytearray()
        status, written = 0, False

        async def write(code: int, error: str) -> None:
            nonlocal written
            written = True
            query = scope.get("query_string", b"").decode("latin-1")
            await run_in_threadpool(  # 写文件要等锁，不能占着事件循环
                _record_action,
                self.root,
                found[1],
                dict(scope["headers"]).get(b"x-chat-session", b"").decode("latin-1"),
                method=scope["method"],
                path=scope["path"] + (f"?{query}" if query else ""),
                body=_clip(bytes(asked)),
                status=code,
                error=error,
            )

        async def listen():
            message = await receive()
            if message["type"] == "http.request":
                asked.extend(message.get("body", b""))
            return message

        async def watch(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if status < 400:
                    await write(status, "")
            elif message["type"] == "http.response.body" and status >= 400:
                answered.extend(message.get("body", b""))
                if not message.get("more_body"):
                    await write(status, _clip(bytes(answered)))
            await send(message)

        try:
            await self.app(scope, listen, watch)
        except Exception as exc:
            if not written:  # 没人认领的异常由更外层回 500
                await write(500, redact(repr(exc)))
            raise


def _who(metadata: dict | None) -> dict:
    metadata = metadata or {}
    return {
        k: metadata.get(key, "") for k, key in (("session", SESSION_KEY), ("block", _BLOCK_KEY), ("role", _ROLE_KEY))
    }


def _new_input(messages: list) -> list:
    """这一次调用新带上的消息：最后一条 AI 回复之后的那些（单次调用就是除系统提示词外的全部）。"""
    last = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)), -1)
    return [m for m in messages[last + 1 :] if not isinstance(m, SystemMessage)]


def thinking_of(message) -> str:
    """回复里的思考摘要（Gemini 开 include_thoughts 后 content 是一串块，思考块 type 为 thinking）。"""
    content = getattr(message, "content", None)
    if not isinstance(content, list):
        return ""
    return "".join(b.get("thinking", "") for b in content if isinstance(b, dict) and b.get("type") == "thinking")


class TraceHandler(BaseCallbackHandler):
    run_inline = True  # 同 UsageHandler：返回之前写完

    def __init__(self, root: Path, novel_id: str, job: Job | None = None) -> None:
        self.root = Path(root)
        self.novel_id = novel_id
        self.job = job

    def on_chat_model_start(self, serialized, messages, *, run_id, tags=None, metadata=None, **kwargs) -> None:
        batch = messages[0]
        _running[run_id] = {
            # 聊天工具里发起的调用上，继承来的对话回调（没有 job）和模型自带的都会走到这里，先后不定：有 job 的算数
            "job": self.job or _running.get(run_id, {}).get("job"),
            **_who(metadata),
            "model": (metadata or {}).get("ls_model_name", ""),  # langchain 各家聊天模型都在这里报自己的型号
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
        cache, think = details(usage)
        self._finish(
            "model",
            run_id,
            reply=message.text if message else response.generations[0][0].text,
            tool_calls=[{"name": c["name"], "args": c["args"]} for c in getattr(message, "tool_calls", [])],
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
            tokens_cache=cache,
            tokens_think=think,
            thinking=thinking_of(message),
        )

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._finish("model", run_id, error=redact(repr(error)))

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
        self._finish("tool", run_id, error=redact(repr(error)))
