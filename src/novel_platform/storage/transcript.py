"""会话文件：聊天记录唯一的来源。一个会话一个文件（会话/<会话id>.jsonl），一行一条，只追加不改。

树：user、assistant、tool_result（message 是 langchain 的 message_to_dict 原样）、system（压缩边界）、rewind
这几种行带 uuid 和 parentUuid；文件里最后一条树上的行是当前这一支的末端。退回不删行，只追加一条
parentUuid 指到那句话之前的 rewind 行。action 是作者在页面上让 AI 干活的一次请求。
record 是程序放进对话的一行（做完的活的交代、答过的卡）：页面看得到，不算谁说的话。
树外的行：derived-from（分叉自哪里）、request（一次模型调用）、tool（一次工具执行）、subtask（指向另一个文件里的一次活）、
stop 等排查记录（见 llm/trace.py）、blob（request 里的长文字，按内容指纹存一次）。
文件可能被手改或只写了一半：读不出的行跳过（history 会提示有几行），父行没了的接到它前面可用的那一行。
删对话不删文件；不受 NOVEL_TRACE 控制。
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, TypeVar

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    ToolMessage,
    message_to_dict,
    messages_from_dict,
)

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids, novels
from novel_platform.storage.files import (
    append_jsonl,
    append_with_blobs,
    file_lock,
    now,
    read_jsonl,
    read_jsonl_counting,
)

DIRECTORY = "会话"  # 在这本书的目录里
_KINDS = ((HumanMessage, "user"), (AIMessage, "assistant"), (ToolMessage, "tool_result"))
_MESSAGE_KINDS = tuple(kind for _, kind in _KINDS)
_TREE_KINDS = (*_MESSAGE_KINDS, "system", "action", "record", "rewind")
# AI 改书可能记在这几种行的 id 头上：作者的话、对问题卡的回答、页面上让 AI 干活的按钮
_TURN_KINDS = ("user", "tool_result", "action")
_BOUNDARY = "compact_boundary"
_LINE_FIELDS = ("type", "subtype", "uuid", "parentUuid", "time")
_T = TypeVar("_T")


@dataclass(frozen=True)
class Branch:
    """当前这一支。messages 按先后，id 就是行的 uuid；compaction 是最后一条压缩边界记下的内容，没有是 None。
    records 是程序放进来的行 {前面那条消息的 id，没有是空串: [{uuid, event, data}]}。
    unreadable 是整个文件里读不出、跳过了的行数。"""

    messages: list[BaseMessage]
    compaction: Optional[dict]
    records: dict[str, list[dict]]
    unreadable: int


def shown_text(message: BaseMessage) -> str:
    """作者在页面上看到的这条消息里的话；工具返回没有。"""
    if isinstance(message, HumanMessage):
        return message.additional_kwargs["chat"]["text"]
    if not isinstance(message, AIMessage):
        return ""
    extra = message.additional_kwargs
    stopped = extra.get("stopped")
    return message.text if stopped is None else stopped


def notice_of(message: BaseMessage) -> dict | None:
    """不是作者说的话、是程序为他刚做的事请 AI 回一次的那一行：页面上写的 {why, count, text, review_id}。别的是 None。"""
    return message.additional_kwargs.get("chat", {}).get("notice") if isinstance(message, HumanMessage) else None


def path(root: Path, novel_id: str, session_id: str) -> Path:
    """这个对话的会话文件。"""
    ids.check_id(session_id, "对话")
    return novels.novel_dir(root, novel_id) / DIRECTORY / f"{session_id}.jsonl"


def _write(path: Path, line: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    append_jsonl(path, line)


def _readable(line: dict) -> bool:
    """树上的行缺没缺读它要用的东西。"""
    if not isinstance(line.get("uuid"), str) or not isinstance(line.get("parentUuid"), (str, type(None))):
        return False
    if line["type"] == "record":
        return isinstance(line.get("event"), str) and isinstance(line.get("data"), dict)
    if line["type"] not in _MESSAGE_KINDS:
        return True
    try:
        [message] = messages_from_dict([line["message"]])
        if line["type"] == "user":
            shown_text(message).casefold()
    except Exception:  # 手改成什么样都有可能
        return False
    return True


def _tree(lines: list[dict]) -> tuple[dict[str, dict], int]:
    """({uuid: 读得出的树上行}, 读不出的行数)。父行没了的，改接到第一个指着它的行前面那条可用行上。"""
    found: dict[str, dict] = {}
    stand_in: dict[str, Optional[str]] = {}
    previous, bad = None, 0
    for line in lines:
        kind = line.get("type")
        if not isinstance(kind, str) or (kind in _TREE_KINDS and not _readable(line)):
            bad += 1
        elif kind in _TREE_KINDS:
            parent = line.get("parentUuid")
            if parent is not None and parent not in found:
                parent = stand_in.setdefault(parent, previous)
            previous = line["uuid"]
            found[previous] = {**line, "parentUuid": parent}
    return found, bad


def _branch_of(lines: list[dict]) -> list[dict]:
    """沿 parentUuid 从末端往回走到头，按先后返回。"""
    by_id = _tree(lines)[0]
    branch = []
    at = next(reversed(by_id), None)
    while at in by_id:
        line = by_id.pop(at)  # 弹出来：手改出环也走得完
        branch.append(line)
        at = line["parentUuid"]
    return branch[::-1]


def _messages(lines: list[dict]) -> list[BaseMessage]:
    kept = [x for x in lines if x["type"] in _MESSAGE_KINDS]
    messages = messages_from_dict([x["message"] for x in kept])
    for message, line in zip(messages, kept):
        message.id = line["uuid"]
    called = {c["id"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    return [m for m in messages if not isinstance(m, ToolMessage) or m.tool_call_id in called]


def _node(kind: str, node_id: str, parent: Optional[str], **fields) -> dict:
    return {"type": kind, "uuid": node_id, "parentUuid": parent, "time": now(), **fields}


def message_line(message: BaseMessage, parent: Optional[str]) -> dict:
    """一条消息记进文件的样子（message.id 有就用它，没有就补上）。"""
    kind = next(kind for cls, kind in _KINDS if isinstance(message, cls))
    message.id = message.id or str(uuid.uuid4())
    return _node(kind, message.id, parent, message=message_to_dict(message))


def boundary_line(compaction: dict, parent: Optional[str]) -> dict:
    return _node("system", str(uuid.uuid4()), parent, subtype=_BOUNDARY, **compaction)


def _append_node(file: Path, line: Callable[[Optional[str]], dict]) -> None:
    """line(父行 uuid) 给出要记的行，接在当前这一支后面。"""
    with file_lock:
        branch = _branch_of(read_jsonl(file))
        _write(file, line(branch[-1]["uuid"] if branch else None))


def append(root: Path, novel_id: str, session_id: str, message: BaseMessage) -> str:
    """接在当前这一支后面记一条消息，返回它的 uuid。"""
    _append_node(path(root, novel_id, session_id), lambda parent: message_line(message, parent))
    return message.id


def compacted(root: Path, novel_id: str, session_id: str, compaction: dict) -> None:
    """记一条压缩边界。"""
    _append_node(path(root, novel_id, session_id), lambda parent: boundary_line(compaction, parent))


def action(root: Path, novel_id: str, session_id: str, turn_id: str, method: str, url: str) -> None:
    """作者在页面上让 AI 干活的一次请求，接在当前这一支后面。这次请求里 AI 改的东西记在 turn_id 头上。"""
    line = lambda parent: _node("action", turn_id, parent, method=method, path=url)  # noqa: E731
    _append_node(path(root, novel_id, session_id), line)


def record(root: Path, novel_id: str, session_id: str, row: dict) -> None:
    """程序放进对话的一行 {uuid, event, data}，接在当前这一支后面。"""
    line = lambda parent: _node("record", row["uuid"], parent, event=row["event"], data=row["data"])  # noqa: E731
    _append_node(path(root, novel_id, session_id), line)


def note(root: Path, novel_id: str, session_id: str, kind: str, fields: dict, blobs: dict[str, str]) -> None:
    """记一条树外的行；blobs 是它引用的长文字 {指纹: 原文}，这个文件里还没有的先写进去。"""
    file = path(root, novel_id, session_id)
    file.parent.mkdir(exist_ok=True)
    append_with_blobs(file, {"type": kind, "time": now(), **fields}, blobs, "type")


def rows(root: Path, novel_id: str, session_id: str) -> list[dict]:
    """这个对话文件里的全部行。"""
    return read_jsonl(path(root, novel_id, session_id))


def raw_text(root: Path, novel_id: str, session_id: str) -> str:
    """这个对话文件的原文，查某个编号还在不在里面用；没有文件是空串。"""
    file = path(root, novel_id, session_id)
    with file_lock:
        return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""


def session_ids(root: Path, novel_id: str) -> list[str]:
    """有会话文件的对话，含已经从列表里删掉的。"""
    return sorted(p.stem for p in (novels.novel_dir(root, novel_id) / DIRECTORY).glob("*.jsonl"))


def branch(root: Path, novel_id: str, session_id: str) -> Branch:
    with file_lock:
        found, bad = read_jsonl_counting(path(root, novel_id, session_id))
    lines = _branch_of(found)
    boundary = next((x for x in reversed(lines) if x.get("subtype") == _BOUNDARY), None)
    compaction = {k: v for k, v in boundary.items() if k not in _LINE_FIELDS} if boundary else None
    return Branch(_messages(lines), compaction, _records(lines), bad + _tree(found)[1])


def _records(lines: list[dict]) -> dict[str, list[dict]]:
    out, after = {}, ""
    for line in lines:
        if line["type"] in _MESSAGE_KINDS:
            after = line["uuid"]
        elif line["type"] == "record":
            out.setdefault(after, []).append({k: line[k] for k in ("uuid", "event", "data")})
    return out


def _user_line(lines: list[dict], turn_id: str) -> int:
    for index, line in enumerate(lines):
        if line["type"] == "user" and line["uuid"] == turn_id:
            return index
    raise InvalidInput("对话里没有这一句（可能已经退回掉了）")


def rewind(
    root: Path,
    novel_id: str,
    session_id: str,
    turn_id: str,
    *,
    shared_with: Iterable[str],
    undo: Callable[[set[str], set[str]], _T],
) -> _T:
    """退到 turn_id 这句话之前。先调 undo(要撤的句子 id, 不撤的共有句子 id)（它抛异常就什么都不记），返回它的返回值。
    shared_with 是别的对话：分叉抄过去的句子两边 id 相同，对方当前这一支里还有的，改动不撤。"""
    file = path(root, novel_id, session_id)
    with file_lock:
        lines = _branch_of(read_jsonl(file))
        at = _user_line(lines, turn_id)
        removed = {x["uuid"] for x in lines[at:] if x["type"] in _TURN_KINDS}
        shared = set()
        for other in shared_with:
            theirs = _branch_of(read_jsonl(path(root, novel_id, other)))
            shared |= removed & {x["uuid"] for x in theirs if x["type"] in _TURN_KINDS}
    result = undo(removed - shared, shared)  # 不拿着 file_lock 调：它有自己的锁，拿的顺序反过来
    with file_lock:
        _write(file, _node("rewind", str(uuid.uuid4()), lines[at]["parentUuid"]))
    return result


def fork(root: Path, novel_id: str, session_id: str, turn_id: str, new_session_id: str) -> None:
    """把 turn_id 这句话之前的当前这一支抄进新对话的文件（不含这一句），原文件不动。"""
    target = path(root, novel_id, new_session_id)
    with file_lock:
        lines = read_jsonl(path(root, novel_id, session_id))
        current = _branch_of(lines)
        kept = current[: _user_line(current, turn_id)]
        origin = {"type": "derived-from", "session": session_id, "uuid": turn_id, "time": now()}
        turns_kept = {x["uuid"] for x in kept if x["type"] in _TURN_KINDS}
        # 抄过去的回复也要能打开看当时发给模型的内容
        seen = [x for x in lines if x.get("type") == "blob" or x.get("turn") in turns_kept]
        for line in [origin, *seen, *kept]:
            _write(target, line)


def search(root: Path, novel_id: str, query: str, session_ids: Iterable[str]) -> list[dict]:
    """这些对话当前这一支里说过 query 的每一句 [{session_id, uuid, role, text}]，不分大小写。"""
    wanted = query.strip().casefold()
    if not wanted:
        return []
    return [
        {
            "session_id": session_id,
            "uuid": message.id,
            "role": "user" if isinstance(message, HumanMessage) else "assistant",
            "text": shown_text(message),
        }
        for session_id in session_ids
        for message in branch(root, novel_id, session_id).messages
        if not notice_of(message) and wanted in shown_text(message).casefold()
    ]
