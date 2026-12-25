"""聊天的一句话：during 里面的写入算在这句话头上，rewind 把几句话里 AI 改的东西一起退掉。

一句话里可以有好几次改动（每次"已改"一次，见 changes.recording），剩下没单独开的写入合成一次 kind 为 turn 的改动。
退回只认改动上记的句子：没有句子的改动（作者手改、推演）不动。
现在的值和当时 AI 写的不一样，就保留并写进“没退的”清单；别的对话也有的句子不撤，它们改过、现在还在的东西同样写进清单。
"""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import activity, changelog, novels, restore, route, timeline
from novel_platform.storage.changelog import Change
from novel_platform.storage.models import ChangeRecord

_FLOW_MOVED = "这条固定步骤后来又往下走过，整条保留"
_SHARED = "另一个对话里也有这句"


@contextmanager
def during(session_id: str, turn_id: str) -> Iterator[None]:
    """里面的写入算在 session_id 这个对话的 turn_id 这一句头上。只管记账；AI 在干活另用 activity.working 说。"""
    with changelog.scope(Change(kind=changelog.TURN, who="ai", session_id=session_id, turn_id=turn_id)):
        yield


def _changes_of(s: Session, turn_ids: set[str]) -> dict[str, str]:
    """{改动 id: 撤掉它的那次撤销，没撤过是空串}。"""
    wanted = select(ChangeRecord.id, ChangeRecord.undone_by).where(ChangeRecord.turn_id.in_(turn_ids - {""}))
    return dict(s.execute(wanted).all())


def rewind(root: Path, novel_id: str, turn_ids: Iterable[str], shared: Iterable[str] = ()) -> list[dict]:
    """把这几句话里 AI 做的改动倒着还原，返回没退的清单（形状见 restore）。单独撤过的改动已经退了，不再动它碰过的地方。
    shared 是别的对话也有、这次不撤的句子：它们的改动列进没退的清单。
    中途出错（章文件写不了、删不掉）时书、流程和记录都是原样，可以整个重试。"""
    with (
        activity.quiet(novel_id),
        changelog.scope(None),
        novels.session_with_files(root, novel_id) as (s, files),
    ):
        conn = novels.raw_connection(s)
        mine, theirs = _changes_of(s, set(turn_ids)), _changes_of(s, set(shared))
        entries = changelog.entries(conn, [c for c, undone_by in mine.items() if not undone_by])
        others = changelog.entries(conn, [c for c, undone_by in theirs.items() if not undone_by])
        tables = {e["tbl"] for e in entries}
        with timeline.anchored(s, tables), route.steady(s, tables) as notes:
            kept = restore.put_back(conn, files, entries)
        kept += notes
        kept += restore.still_there(conn, files, others, _SHARED)
        changelog.forget(conn, [*mine, *(u for u in mine.values() if u)])
        # 流程在 book.db 提交之前退：中间断电，最多是流程退了、书没退，那种断点启动流程时会被当成遗留的删掉
        if (novels.novel_dir(root, novel_id) / novels.FLOW_DB).is_file():
            with novels.checkpoints(root, novel_id, novels.FLOW_DB) as flow:
                flow.isolation_level = None
                kept += _rewind_flow(flow, set(mine), set(theirs))
        return restore.named(conn, files, kept, entries + others)


def _rewind_flow(conn: sqlite3.Connection, mine: set[str], theirs: set[str]) -> list[dict]:
    """一条流程（thread_id）整体退或整体不退：断点是互相接着的，逐格退会拼出没有过的状态。"""
    kept: list[dict] = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        for thread in {e["key"]["thread_id"] for e in changelog.entries(conn, theirs)}:
            restore.note(kept, "flow", {"thread_id": thread}, None, _SHARED)
        threads: dict[str, list[dict]] = {}
        for e in changelog.entries(conn, mine):
            threads.setdefault(e["key"]["thread_id"], []).append(e)
        for thread, own in threads.items():
            conn.execute("SAVEPOINT flow")
            later = conn.execute("SELECT change_id, key FROM change_log WHERE seq > ?", (own[-1]["seq"],))
            pushed = any(change not in mine and json.loads(key)["thread_id"] == thread for change, key in later)
            if pushed or not restore.undo_exactly(conn, own):
                conn.execute("ROLLBACK TO flow")
                restore.note(kept, "flow", {"thread_id": thread}, None, _FLOW_MOVED)
            conn.execute("RELEASE flow")
        changelog.forget(conn, mine, book=False)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return kept
