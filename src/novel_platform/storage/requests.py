"""看发给模型的内容：从会话文件和单独的活的轨迹文件里读出每一次模型调用（写入见 llm/trace.py）。

清单一项：{id, time, session, turn, job, chapter, role, block, model, usage, error}。session 是哪个对话（认不出对话的是
空串）；turn 是记在哪一句（或页面请求）头上；job 是单独的活的名字，聊天回复本身是空串。聊天回复那次调用的 id 就是那条
回复的行 id。
详情在清单一项上再加：system、messages [{type, content, tool_calls?, tool_call_id?, name?}]、tools（工具定义）、
reply {text, tool_calls, thinking}、tool_results [{tool_call_id, tool, result, error}]。
"""

import json
from collections.abc import Iterator
from pathlib import Path

from novel_platform.errors import NotFound
from novel_platform.storage import state, transcript

_USAGE = ("tokens_in", "tokens_out", "tokens_cache", "tokens_think")


def _kind(row: dict) -> str:
    return row.get("type") or row.get("kind", "")  # 会话文件用 type，轨迹文件用 kind


def _head(rows: list[dict]) -> dict:
    return next((x for x in rows if _kind(x) == "task"), {})


def _files(root: Path, novel_id: str, session_id: str) -> Iterator[tuple[list[dict], str, dict]]:
    """(文件的全部行, 对话 id, 那次活的首行——会话文件是空字典)。给了 session_id 只走那个对话和它指过去的活。"""
    pointed = set()
    for sid in [session_id] if session_id else transcript.session_ids(root, novel_id):
        rows = transcript.rows(root, novel_id, sid)
        yield rows, sid, {}
        for row in rows:
            if _kind(row) == "subtask" and row["file"] not in pointed:
                pointed.add(row["file"])
                task = state.read_trace(root, novel_id, row["file"])
                yield task, sid, _head(task)
    if not session_id:
        for file in state.task_trace_files(root, novel_id):
            if file not in pointed:
                task = state.read_trace(root, novel_id, file)
                yield task, _head(task).get("from_session", ""), _head(task)


def _summary(row: dict, session_id: str, head: dict) -> dict:
    return {
        "id": row["id"],
        "time": row["time"],
        "session": session_id,
        "turn": row.get("turn", ""),
        "job": head.get("what", ""),
        "chapter": head.get("chapter", ""),
        "role": row.get("role", ""),
        "block": row.get("block", ""),
        "model": row.get("model", ""),
        "usage": {k: row[k] for k in _USAGE if k in row},
        "error": row.get("error", ""),
    }


def listing(root: Path, novel_id: str, session_id: str = "", chapter: str = "") -> list[dict]:
    """按时间先后。分叉抄过去的调用两个对话里都有，列全书时只列一次。"""
    found: dict[str, dict] = {}
    for rows, sid, head in _files(root, novel_id, session_id):
        if chapter and head.get("chapter") != chapter:
            continue
        for row in rows:
            if _kind(row) == "request":
                found.setdefault(row["id"], _summary(row, sid, head))
    return sorted(found.values(), key=lambda x: x["time"])


def detail(root: Path, novel_id: str, request_id: str) -> dict:
    for rows, sid, head in _files(root, novel_id, ""):
        at = next((i for i, x in enumerate(rows) if _kind(x) == "request" and x["id"] == request_id), None)
        if at is None:
            continue
        row = rows[at]
        texts = {x["sha256"]: x["text"] for x in rows if _kind(x) == "blob"}
        calls = row.get("tool_calls", [])
        waiting = {c["id"] for c in calls}
        results = []
        for later in rows[at + 1 :]:
            if _kind(later) == "tool" and later.get("tool_call_id") in waiting:
                waiting.discard(later["tool_call_id"])
                results.append({k: later.get(k, "") for k in ("tool_call_id", "tool", "result", "error")})
        return {
            **_summary(row, sid, head),
            "system": texts[row["system"]],
            "messages": [json.loads(texts[d]) for d in row.get("messages", [])],
            "tools": json.loads(texts[row["tools"]]),
            "reply": {"text": row.get("reply", ""), "tool_calls": calls, "thinking": row.get("thinking", "")},
            "tool_results": results,
        }
    raise NotFound("找不到这次调用的记录")
