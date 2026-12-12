"""一次性脚本：把旧的聊天库 chat.db 转成会话文件。先停掉软件，先整目录备份数据，再跑：

    python -m novel_platform.storage.convert_chat [数据目录]

不给数据目录就用配置里的 DATA_DIR（默认 data/novels）。chat.db 只读不删；可以重复跑，转过的不再写。
转换前已经用新版聊过的对话：旧内容插在新内容前面，连成一支。
有任何一个对话转不了，什么都不写，报错退出。转完并确认后，连同 chat.db 一起删掉本文件。
旧对话当时没记 AI 改了什么，转过来的句子只能分叉、不能退回。旧的 轨迹/<对话id>.jsonl 不转。
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage, message_to_dict
from langgraph.checkpoint.sqlite import SqliteSaver

from novel_platform.chat import memory
from novel_platform.config import load_settings
from novel_platform.storage import novels, transcript
from novel_platform.storage.files import write_text

CHAT_DB = "chat.db"
_MESSAGE_ROWS = ("user", "assistant", "tool_result")


class CannotConvert(Exception):
    pass


def _in_memory(path: Path) -> sqlite3.Connection:
    """整库抄进内存再读：SqliteSaver 一打开就要建表、改日志模式，不能让它碰原文件。"""
    source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        copy = sqlite3.connect(":memory:", check_same_thread=False)
        source.backup(copy)
        return copy
    finally:
        source.close()


def _messages_of(found) -> list[BaseMessage]:
    """一个对话最后的存档点里的消息，加上存档点之外的两样：做完了但整一步还没提交的工具结果；
    没停在问题卡上、却没有返回的提问补上“被中断”（不然新记法会把它当成还在等作者）。"""
    messages = list(found.checkpoint["channel_values"].get("messages", []))
    saved, waiting = {}, False
    for _, channel, value in found.pending_writes or []:
        if channel == "__interrupt__":
            waiting = True
        elif channel == "messages":
            for message in value if isinstance(value, list) else [value]:
                if isinstance(message, ToolMessage):
                    saved[message.tool_call_id] = message
    last = next((m for m in reversed(messages) if getattr(m, "tool_calls", None)), None)
    if last is not None:
        answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
        for call in last.tool_calls:
            if call["id"] in saved and call["id"] not in answered:
                result = saved[call["id"]]
                result.id = result.id or f"{last.id}:{call['id']}"  # 重跑时要认得出是同一条
                messages.append(result)
    unanswered = memory.interrupts_of(messages)
    if unanswered and not waiting:
        asked = next(m for m in messages if m.id == unanswered[0])
        results = [m for m in messages if isinstance(m, ToolMessage)]
        messages += memory.closing_results(asked, results, memory.INTERRUPTED)
    return messages


def _check(messages: list[BaseMessage]) -> None:
    for message in messages:
        if not isinstance(message, (HumanMessage, AIMessage, ToolMessage)) or not message.id:
            raise CannotConvert(f"认不出的消息：{type(message).__name__}")
        if isinstance(message, HumanMessage) and "chat" not in message.additional_kwargs:
            raise CannotConvert("作者的话缺少原文记录（additional_kwargs['chat']）")
        json.dumps(message_to_dict(message), ensure_ascii=False)


def _missing(root: Path, novel_id: str, session_id: str, messages: list[BaseMessage], summary) -> tuple[list, dict]:
    """会话文件里还缺的 (消息, 压缩摘要)。
    文件里已有的旧记录必须是旧消息开头的一段、且排在别的内容前面，否则报错，不覆盖、不混着接。"""
    want = [m.id for m in messages]
    tree = [x for x in transcript.rows(root, novel_id, session_id) if x.get("uuid")]
    at = [i for i, x in enumerate(tree) if x.get("type") in _MESSAGE_ROWS and x["uuid"] in set(want)]
    done = len(at)
    if at != list(range(done)) or [x["uuid"] for x in tree[:done]] != want[:done]:
        raise CannotConvert("已经有会话文件，内容和 chat.db 对不上")
    noted = any(x.get("subtype") == "compact_boundary" for x in tree)
    used_since = done == len(want) and len(tree) > done  # 旧消息齐了、后面已经接着聊过：摘要插不进去了
    return messages[done:], None if noted or used_since else summary


def _row_of(line: str) -> dict:
    try:
        row = json.loads(line)
    except ValueError:
        return {}
    return row if isinstance(row, dict) else {}


def _splice(path: Path, after: str | None, messages: list[BaseMessage], summary) -> None:
    """把旧消息（和摘要）插到 after 那一行后面（None：插在最前面）；原来接在开头或 after 上的行改接到插入的末尾。
    整个文件一次换掉：中途停下，原文件不动。"""
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n") if path.is_file() else []
    lines = [x for x in lines if x.strip()]
    cut = next(i for i, x in enumerate(lines) if _row_of(x).get("uuid") == after) + 1 if after else 0
    end, inserted = after, []
    for message in messages:
        inserted.append(transcript.message_line(message, end, unrecorded=True))
        end = message.id
    if summary:
        inserted.append(transcript.boundary_line(summary, end))
        end = inserted[-1]["uuid"]
    later = []
    for line in lines[cut:]:
        row = _row_of(line)
        if "parentUuid" in row and row["parentUuid"] in (None, after):
            line = json.dumps({**row, "parentUuid": end}, ensure_ascii=False)
        later.append(line)
    path.parent.mkdir(exist_ok=True)
    new = [json.dumps(x, ensure_ascii=False) for x in inserted]
    write_text(path, "".join(f"{x}\n" for x in [*lines[:cut], *new, *later]))


def _read(root: Path, path: Path) -> list[tuple]:
    """一本书要写的东西 [(书 id, 对话 id, 插在哪条旧消息后面, 还缺的消息, 还缺的摘要)]。"""
    novel_id = path.parent.name
    found = []
    thread = ""
    try:
        novels.novel_dir(root, novel_id)
        conn = _in_memory(path)
        try:
            saver = SqliteSaver(conn)
            saver.setup()
            for (thread,) in conn.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id").fetchall():
                book, _, session_id = thread.partition(":chat:")
                if book != novel_id:
                    raise CannotConvert("认不出的对话编号")
                saved = saver.get_tuple({"configurable": {"thread_id": thread}})
                messages = _messages_of(saved)
                _check(messages)
                summary = saved.checkpoint["channel_values"].get("summary")
                missing, summary = _missing(root, novel_id, session_id, messages, summary)
                if missing or summary:
                    done = messages[: len(messages) - len(missing)]
                    after = done[-1].id if done else None
                    found.append((novel_id, session_id, after, missing, summary))
        finally:
            conn.close()
    except Exception as exc:
        raise CannotConvert(f"{path} {thread}：{exc}") from exc
    return found


def convert(root: Path) -> list[tuple[str, str]]:
    """转数据目录里所有书，返回这次写了的 [(书 id, 对话 id)]。全部读得出来才开始写。"""
    paths = [p for p in sorted(root.glob(f"*/{CHAT_DB}")) if not p.parent.name.startswith(".deleting-")]
    work = [item for path in paths for item in _read(root, path)]
    for novel_id, session_id, after, messages, summary in work:
        _splice(transcript.path(root, novel_id, session_id), after, messages, summary)
    return [(novel_id, session_id) for novel_id, session_id, *_ in work]


def main() -> None:
    parser = argparse.ArgumentParser(description="把 chat.db 转成会话文件")
    parser.add_argument("data_dir", nargs="?", type=Path, help="数据目录，默认用配置里的 DATA_DIR")
    root = parser.parse_args().data_dir or load_settings().data_dir
    if not root.is_dir():
        sys.exit(f"没有这个数据目录：{root.resolve()}")
    try:
        written = convert(root)
    except CannotConvert as exc:
        sys.exit(f"转不了，什么都没写：{exc}")
    for novel_id, session_id in written:
        print(f"转了 {novel_id} 的对话 {session_id}")
    print(f"共写了 {len(written)} 个对话（数据目录 {root.resolve()}）")


if __name__ == "__main__":
    main()
