"""记下发给模型什么，和排查用的记录；另有请求入口的中间件 ActionTrace。
记到哪个文件：属于某一次活（Job，比如写一章）的记进这次活自己的文件（轨迹/，见 storage/state.py）；其余的是聊天对话本身，
记进对话的会话文件（见 storage/transcript.py）。聊天里发起的活放在那个对话名下，会话文件里有一行 subtask 指过去。
模型调用（request：系统提示词、全部消息、工具定义、回复、用量；长内容按指纹存一次）和工具执行（tool）页面要看（见
storage/requests.py），一直记。其余的（停止、技巧检索、页面操作……）只给排查，环境变量 NOVEL_TRACE=0 关掉。
写失败只记日志，不影响功能。

模型和工具这两种靠 langchain 回调记，和用量统计挂在同一处（Service.callbacks_for），各调用点不用管。
块名、角色（提示词名）、聊天对话 id 从运行配置的 metadata 里认。哪一次活则绑在回调实例上（Service.model_for 传入）：
写章是流式生成器，每一段可能跑在不同线程上，上下文变量传不过去，跟着模型对象走才不会丢。
"""

import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import SystemMessage, ToolMessage
from langchain_core.runnables import ensure_config
from starlette.concurrency import run_in_threadpool

from novel_platform.errors import BookVersionError, InvalidInput, NotFound
from novel_platform.llm import test_input
from novel_platform.llm.usage import block_of, details
from novel_platform.storage import activity, changelog, chat_sessions, ids, novels, state, transcript, turns
from novel_platform.storage.app_settings import hide_keys
from novel_platform.storage.files import file_lock

SESSION_KEY = "chat_session"  # 运行配置 metadata 里放对话 id 的键
TOOLS_KEY = "trace_tools"  # 运行配置 metadata 里放这次绑的工具定义
_ROLE_KEY, _BLOCK_KEY = "trace_role", "trace_block"
_ALWAYS = ("request", "tool")  # 不受 NOVEL_TRACE 控制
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
    """错误原文落盘、给页面看之前过一遍：去掉用着的密钥，再去掉长得像密钥的串。"""
    return _KEY_LIKE.sub("（密钥已隐藏）", hide_keys(text))


def redact_logs() -> None:
    """让这个程序的日志里不出现密钥：带异常的记录，异常原文可能是服务商的报错。对全部日志生效，启动时调一次。"""
    logging.setLogRecordFactory(_safe_record)


def _safe_record(*args, **kwargs) -> logging.LogRecord:
    record = logging.LogRecord(*args, **kwargs)
    if record.levelno < logging.WARNING and not record.exc_info:
        return record  # 平常的一行（每个请求都有）里没有报错原文
    try:
        record.msg, record.args = redact(record.getMessage()), None
    except (TypeError, ValueError):  # 参数和格式对不上：留给日志库照它的办法报，不能在这里打断干活的代码
        return record
    if record.exc_info:
        record.exc_text = redact(logging.Formatter().formatException(record.exc_info))  # 已经有文字，各处不再自己写
    return record


def labels(role: str, tags: list[str]) -> dict:
    """放进运行配置 metadata 的角色和块名。不靠标签认：langchain 合并内外层运行的标签时会排序，分不出哪个是内层的；
    metadata 是内层盖掉外层。"""
    return {_ROLE_KEY: role, _BLOCK_KEY: block_of(tags)}


def role_of(metadata: dict | None) -> str:
    """这次调用是哪个角色（提示词名）；没写是空串。"""
    return (metadata or {}).get(_ROLE_KEY, "")


def enabled() -> bool:
    return os.environ.get("NOVEL_TRACE", "1").strip().lower() not in ("0", "false", "off", "no")


def current_session() -> str:
    """现在是哪个聊天对话在干活；认不出是空串（没带对话的页面请求、后台线程）。
    聊天工具里从 langchain 放在上下文变量里的运行配置认，页面按钮从正在记的那次改动认。"""
    change = changelog.current()
    return ensure_config().get("metadata", {}).get(SESSION_KEY, "") or (change.session_id if change else "")


class Job:
    """一次活：它的记录都进同一个文件。在发起它的地方建（对话 id 这时认）；文件到第一次有东西可记时才建，
    没调到模型的动作不留空文件。"""

    def __init__(self, what: str, session: str = "", chapter: str = "") -> None:
        self.what = what  # 中文短名，进文件名
        self.chapter = chapter  # 这次活是写哪一章的：写章页按它找
        self.session = session or current_session()  # 另起线程发起的认不出来，由调用方给
        self.file = ""


def _turn() -> str:
    change = changelog.current()
    return change.turn_id if change else ""


def _given(fields: dict) -> dict:
    """值为空的字段不写。"""
    return {k: v for k, v in fields.items() if v not in (None, "", [], {})}


def _file_of(root: Path, novel_id: str, job: Job) -> str:
    """第一次用到时占文件、写首行；聊天发起的同时在会话文件里记一行指过来。"""
    with file_lock:
        if not job.file:
            job.file = state.new_task_trace_file(root, novel_id, job.session, job.what)
            _append(root, novel_id, job.file, "task", what=job.what, from_session=job.session, chapter=job.chapter)
            if job.session:
                fields = _given({"file": job.file, "what": job.what, "turn": _turn()})
                transcript.note(root, novel_id, job.session, "subtask", fields, {})
    return job.file


def _append(root: Path, novel_id: str, to: str, kind: str, blobs: dict | None = None, **fields) -> None:
    """往 to 这个轨迹文件记一行。"""
    state.append_trace(root, novel_id, to, {"kind": kind, **_given(fields)}, blobs)


def record(
    root: Path, novel_id: str, kind: str, *, job: Job | None = None, blobs: dict | None = None, **fields
) -> None:
    """记一行。给了 job 记进那次活的文件，没给就记进 fields 里 session 那个对话的会话文件。值为空的字段不写。
    blobs 是这一行用指纹引用的长文字。"""
    if kind not in _ALWAYS and not enabled():
        return
    try:
        if kind in _ALWAYS:
            fields["turn"] = _turn()
        if job:
            _append(root, novel_id, _file_of(root, novel_id, job), kind, blobs, **fields)
        else:
            transcript.note(root, novel_id, fields["session"], kind, _given(fields), blobs or {})
    except Exception:
        _log.warning("记录轨迹失败", exc_info=True)


# ---- 页面操作 ----

_NOVEL_PATH = re.compile(r"/api/novels/([^/]+)(?:/.*)?")
# 页面自己发的、不是作者的操作：进书记一次
_AUTOMATIC = re.compile(r"/api/novels/[^/]+/opened")
_ACTION_TEXT_MAX = 20000
# 分叉、退回的请求不记进会话文件：分叉时原会话文件一个字节都不变
_NOT_IN_SESSION = re.compile(r"/api/novels/[^/]+/chat/[^/]+/(?:rewind|fork)")

_NOVEL = "/api/novels/{novel_id}"
_CARD = _NOVEL + "/cards/{card_id}"
# AI 动手的页面请求（都是 POST），全部只列在这里：这些请求里的写入能随聊天退回，跑着的时候这本书不让退回。
# 聊天的发话、回答、按钮不在内：回复在后台线程里跑，由 chat/agent.py 自己登记。
AI_ROUTES = (
    *(_CARD + "/" + x for x in ("outline", "newcomers", "chapter-plan", "rework")),
    _CARD + "/chapters/write",
    _CARD + "/chapters/{chapter_id}/update/retry",
    _NOVEL + "/pending/{obj_id}/accept",
    _NOVEL + "/pending/{obj_id}/reject",
    _NOVEL + "/world/decide",
    _NOVEL + "/inbox/{item_id}/act",
    *(_NOVEL + "/stages/{stage_id}/" + x for x in ("turn", "end")),
    _CARD + "/reviews",
    _NOVEL + "/reviews/{review_id}/go-on",
)
_AI_PATH = re.compile("|".join(re.sub(r"\{\w+\}", "[^/]+", path) for path in AI_ROUTES))


def _clip(raw: bytes) -> str:
    text = redact(raw.decode("utf-8", "replace"))  # 先过滤再截断：截在 key 中间就认不出了
    if len(text) <= _ACTION_TEXT_MAX:
        return text
    return f"{text[:_ACTION_TEXT_MAX]}…（已截断，原文 {len(text)} 字）"


def _known_session(root: Path, novel_id: str, header: str) -> str:
    """请求头里的对话 id；不像 id、或这本书没有这个对话是空串。请求头是外面来的，要拼进路径。"""
    if not re.fullmatch(ids.ID_PATTERN, header):
        return ""
    try:
        chat_sessions.get(root, novel_id, header)
    except (NotFound, InvalidInput, BookVersionError):
        return ""
    return header


def _record_action(root: Path, novel_id: str, session: str, **fields) -> None:
    try:
        try:
            novels.novel_dir(root, novel_id)
        except (NotFound, InvalidInput, BookVersionError):
            return  # 没有这本书（含刚删掉的），或不归现在的软件管：不往里记
        if session and not _NOT_IN_SESSION.fullmatch(fields["path"].split("?")[0]):
            transcript.note(root, novel_id, session, "page", _given(fields), {})
        else:
            _append(root, novel_id, state.PAGE_ACTIONS_FILE, "action", session=session, **fields)
    except Exception:
        _log.warning("记录页面操作失败", exc_info=True)


class ActionTrace:
    """ASGI 中间件，管某本书的写请求。
    AI 动手的请求（AI_ROUTES）算一件在跑的活；请求头认得出对话的，另在那个会话文件里记一行 action，写入记在它头上、能退回。
    流式的响应整段都包在里面。
    每个写请求另记一行排查记录（方法、路径、请求体、状态码、失败时的响应体）：只旁听收发的消息、原样转交。
    成功的在响应开头记，失败的等错误文字收齐再记；都在发给页面之前。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        found = None
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            found = _NOVEL_PATH.fullmatch(scope["path"])
        if not found or _AUTOMATIC.fullmatch(scope["path"]):
            return await self.app(scope, receive, send)

        root = scope["app"].state.service.root  # 每次现取：放书的文件夹能在设置里换
        novel_id = found[1]
        header = dict(scope["headers"]).get(b"x-chat-session", b"").decode("latin-1")
        session = await run_in_threadpool(_known_session, root, novel_id, header)
        if scope["method"] != "POST" or not _AI_PATH.fullmatch(scope["path"]):
            return await self._logged(scope, receive, send, root, novel_id, session)
        if not session:
            with activity.working(novel_id):
                return await self._logged(scope, receive, send, root, novel_id, session)
        turn_id = str(uuid.uuid4())
        with activity.working(novel_id), turns.during(session, turn_id):
            await run_in_threadpool(transcript.action, root, novel_id, session, turn_id, scope["method"], scope["path"])
            await self._logged(scope, receive, send, root, novel_id, session)

    async def _logged(self, scope, receive, send, root: Path, novel_id: str, session: str) -> None:
        if not enabled():
            return await self.app(scope, receive, send)

        asked, answered = bytearray(), bytearray()
        status, written = 0, False

        async def write(code: int, error: str) -> None:
            nonlocal written
            written = True
            query = scope.get("query_string", b"").decode("latin-1")
            await run_in_threadpool(  # 写文件要等锁，不能占着事件循环
                _record_action,
                root,
                novel_id,
                session,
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
        "session": metadata.get(SESSION_KEY, "") or current_session(),
        "block": metadata.get(_BLOCK_KEY, ""),
        "role": role_of(metadata),
    }


def _sent(message) -> dict:
    """一条发给模型的消息记下来给人看的样子。测试补充输入约定好不落盘（见 test_input.py），只留它的标记。"""
    content = message.content
    if isinstance(content, str) and test_input.MARK in content:
        content = content.split(test_input.MARK)[0] + test_input.MARK
    kept = {"type": message.type, "content": content}
    for name in ("tool_calls", "tool_call_id", "name"):
        if value := getattr(message, name, None):
            kept[name] = value
    return kept


def thinking_of(message) -> str:
    """回复里的思考摘要：Gemini 开 include_thoughts 后 content 是一串块，思考块 type 为 thinking；
    DeepSeek 的不在 content 里。"""
    content = getattr(message, "content", None)
    if not isinstance(content, list):
        return getattr(message, "additional_kwargs", {}).get("reasoning_content") or ""
    return "".join(b.get("thinking", "") for b in content if isinstance(b, dict) and b.get("type") == "thinking")


class TraceHandler(BaseCallbackHandler):
    run_inline = True  # 同 UsageHandler：返回之前写完

    def __init__(self, root: Path, novel_id: str, job: Job | None = None) -> None:
        self.root = Path(root)
        self.novel_id = novel_id
        self.job = job

    def on_chat_model_start(self, serialized, messages, *, run_id, tags=None, metadata=None, **kwargs) -> None:
        batch = messages[0]
        blobs: dict[str, str] = {}

        def keep(value) -> str:
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            digest = hashlib.sha256(text.encode()).hexdigest()
            blobs[digest] = text
            return digest

        _running[run_id] = {
            # 聊天工具里发起的调用上，继承来的对话回调（没有 job）和模型自带的都会走到这里，先后不定：有 job 的算数
            "job": self.job or _running.get(run_id, {}).get("job"),
            **_who(metadata),
            "id": str(run_id),
            "model": (metadata or {}).get("ls_model_name", ""),  # langchain 各家聊天模型都在这里报自己的型号
            "system": keep("\n\n".join(m.text for m in batch if isinstance(m, SystemMessage))),
            "messages": [keep(_sent(m)) for m in batch if not isinstance(m, SystemMessage)],
            "tools": keep((metadata or {}).get(TOOLS_KEY, [])),
            "blobs": blobs,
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
            "request",
            run_id,
            reply=message.text if message else response.generations[0][0].text,
            tool_calls=[{k: c[k] for k in ("id", "name", "args")} for c in getattr(message, "tool_calls", [])],
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
            tokens_cache=cache,
            tokens_think=think,
            thinking=thinking_of(message),
        )

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._finish("request", run_id, error=redact(repr(error)))

    def on_tool_start(self, serialized, input_str, *, run_id, tags=None, metadata=None, inputs=None, **kwargs) -> None:
        _running[run_id] = {
            **_who(metadata),
            "tool": (serialized or {}).get("name", ""),
            "args": {k: v for k, v in inputs.items() if k not in ("state", "tool_call_id")}  # 注入的参数不记
            if isinstance(inputs, dict)
            else input_str,
        }

    def on_tool_end(self, output, *, run_id, **kwargs) -> None:
        if isinstance(output, ToolMessage):
            self._finish("tool", run_id, tool_call_id=output.tool_call_id, result=output.text)
        else:
            self._finish("tool", run_id, result=str(output))

    def on_tool_error(self, error, *, run_id, **kwargs) -> None:
        self._finish("tool", run_id, error=redact(repr(error)))
