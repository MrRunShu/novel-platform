"""把"一次改动"改了哪些格子记进库：现在是谁在改（scope），和替它记账的触发器（arm）。

每个库连接装一套临时触发器：scope 里面的增删改自动记进所在库的 change_log，
scope 外面的什么都不记。一次改动可以跨很多个事务；它在 changes 表里那一行，随它的第一笔记录在同一个事务里写进去，
所以有记录就一定有这一行。已经撤销的改动不能再续记：触发器会让那次写入失败。

本模块只管记。开改动、撤、列在 changes，按聊天的句子退在 turns。
"""

import json
import sqlite3
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from novel_platform.storage.files import stamp
from novel_platform.storage.models import (
    BookSkill,
    ChangeLog,
    ChangeRecord,
    ChapterPlan,
    ChatSession,
    Deduction,
    Draft,
    FileToken,
    Job,
    Newcomers,
    PageEdit,
    Review,
    SchemaInfo,
    SettledDraft,
)

_LOG, _CHANGES = ChangeLog.__tablename__, ChangeRecord.__tablename__
# 不记的表：记账自己用的，和撤销时不该跟着变的（对话列表、后台活和推演进行到哪、分章的方案、等作者定的建议、审过哪几章、加载了哪几个 Skill）
_NOT_RECORDED = {
    t.__tablename__
    for t in (
        ChangeLog,
        ChangeRecord,
        FileToken,
        SchemaInfo,
        ChatSession,
        Job,
        Deduction,
        ChapterPlan,
        Draft,
        SettledDraft,
        Review,
        PageEdit,
        Newcomers,
        BookSkill,
    )
}
UNDONE = "这次改动已经撤销了，不能再接着改"

TURN = "turn"  # 聊天一句话里没有单独开改动的那些写入：只跟着整句退回，不单列出来
UNDO = "undo"  # 撤销本身


@dataclass
class ByHand:
    """作者在页面上直接动手的一次。kind 是 TOLD 要告诉 AI 的、DIRECT 改完就完了的、DECIDED 他定了 AI 摆出来的一批。
    about 是动的哪样东西，写法见 page_edits；新建的要建完才知道，在里面再填。"""

    kind: str
    about: str = ""


TOLD, DIRECT, DECIDED = "told", "direct", "decided"


@dataclass
class Change:
    """正在记的一次改动。summary、target 可以边做边填，changes.recording 结束时写回库。"""

    kind: str
    who: str
    summary: str = ""
    target: str = ""  # 改的主要是哪样东西，引用字符串（refs）；说不清就空着
    session_id: str = ""
    turn_id: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created: str = field(default_factory=stamp)
    by_hand: ByHand | None = None  # 不在 changes 表里，另记在 page_edits；None 是不算


_FIELDS = tuple(x for x in Change.__dataclass_fields__ if x != "by_hand")
_INSERT = (
    f"INSERT INTO {_CHANGES} ({', '.join(_FIELDS)}, undone_by) "
    f"SELECT {', '.join(f'''change_field('{name}')''' for name in _FIELDS)}, '' "
    f"WHERE NOT EXISTS (SELECT 1 FROM {_CHANGES} WHERE id = change_field('id'))"
)

_current: ContextVar[Change | None] = ContextVar("change", default=None)
_open: list[str] = []  # 正开着的改动 id，同一次在几处开着就有几个


@contextmanager
def scope(change: Change | None) -> Iterator[None]:
    """里面的写入都记在 change 头上；None 是什么都不记（撤销、退回自己用）。"""
    token = _current.set(change)
    if change is not None:
        _open.append(change.id)
    try:
        yield
    finally:
        _current.reset(token)
        if change is not None:
            _open.remove(change.id)


def current() -> Change | None:
    return _current.get()


def is_open(change_id: str) -> bool:
    """还在记：活没做完，这时不能撤。"""
    return change_id in _open


# ---- 触发器 ----


def _change_field(name: str) -> str | None:
    change = _current.get()
    return None if change is None else getattr(change, name)


def arm(conn: sqlite3.Connection) -> None:
    """给 book.db 的这个连接装临时触发器；记第一笔时顺带写 changes 里那一行。库里的表都得已经建好：之后建的表记不到。"""
    conn.create_function("change_field", 1, _change_field)
    conn.execute("PRAGMA recursive_triggers=ON")  # 否则 INSERT OR REPLACE 盖掉的旧行记不到
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if table in _NOT_RECORDED or table.startswith("sqlite_"):
            continue
        columns = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        names = [c[1] for c in columns]
        keys = [c[1] for c in columns if c[5]]
        # JSON 格子可能很大（写章组件快照一份几十 KB）：改一行时没变的不重复存
        heavy = [c[1] for c in columns if c[2].upper() == "JSON"]
        for op, event, row, old, new in (
            ("i", "INSERT", "NEW", "NULL", row_json(names, "NEW.")),
            ("u", "UPDATE", "OLD", _changed_json(names, heavy, "OLD."), _changed_json(names, heavy, "NEW.")),
            ("d", "DELETE", "OLD", row_json(names, "OLD."), "NULL"),
        ):
            conn.execute(
                f'CREATE TEMP TRIGGER IF NOT EXISTS "_change_{table}_{op}" AFTER {event} ON main."{table}" '
                "WHEN change_field('id') IS NOT NULL BEGIN "
                f"INSERT INTO {_LOG} (change_id, tbl, op, key, old, new) "
                f"VALUES (change_field('id'), '{table}', '{op}', {row_json(keys, row + '.')}, {old}, {new}); END"
            )
    conn.execute(
        f"CREATE TEMP TRIGGER IF NOT EXISTS _change_row BEFORE INSERT ON main.{_LOG} BEGIN "
        f"SELECT RAISE(ABORT, '{UNDONE}') WHERE EXISTS "
        f"(SELECT 1 FROM {_CHANGES} WHERE id = NEW.change_id AND undone_by <> ''); {_INSERT}; END"
    )


def row_json(columns: list[str], prefix: str = "") -> str:
    """SQL 表达式：{列名: 这一格的 SQL 字面量}。用 quote() 存，二进制列也放得进 JSON，还原时原样拼回语句。"""
    return "json_object(" + ", ".join(f"'{c}', quote({prefix}\"{c}\")" for c in columns) + ")"


def _changed_json(columns: list[str], heavy: list[str], prefix: str) -> str:
    """同 row_json，heavy 里前后没变的格子去掉。"""
    if not heavy:
        return row_json(columns, prefix)
    paths = ", ".join(f"CASE WHEN OLD.\"{c}\" IS NEW.\"{c}\" THEN '$.{c}' ELSE '$.-' END" for c in heavy)
    return f"json_remove({row_json(columns, prefix)}, {paths})"


def ensure_row(conn: sqlite3.Connection) -> None:
    """现在这次改动在 changes 里有一行，哪怕它还什么都没改。要在 scope 里调。"""
    conn.execute(_INSERT)


def record_file(conn: sqlite3.Connection, path: str, before: str | None, after: str | None) -> None:
    """记一笔书目录里文件的改动；path 是相对路径，None 是没有这个文件。同一次改动反复写同一个文件只留一笔：
    写章时每两秒存一次整章，逐次记会是正文的几十倍。中间被别的改动写过就另起一笔，免得把别人的也算进来。"""
    change = _current.get()
    if change is None or before == after:
        return
    key, old, new = (json.dumps(x, ensure_ascii=False) for x in (path, before, after))
    last = conn.execute(
        f"SELECT seq, new FROM {_LOG} WHERE change_id = ? AND op = 'f' AND key = ? ORDER BY seq DESC LIMIT 1",
        (change.id, key),
    ).fetchone()
    if last is not None and last[1] == old:
        conn.execute(f"UPDATE {_LOG} SET new = ? WHERE seq = ?", (new, last[0]))
        return
    conn.execute(
        f"INSERT INTO {_LOG} (change_id, tbl, op, key, old, new) VALUES (?, 'chapters', 'f', ?, ?, ?)",
        (change.id, key, old, new),
    )


# ---- 读、清 ----

_GIVEN = "IN (SELECT value FROM json_each(?))"  # 参数是一串 id 的 JSON


def entries(conn: sqlite3.Connection, change_ids: Iterable[str]) -> list[dict]:
    """这几次改动的每一笔 {seq, change_id, tbl, op, key, old, new}，新的在前。按改动的索引取，不扫整张表。"""
    rows = conn.execute(
        f"SELECT seq, change_id, tbl, op, key, old, new FROM {_LOG} WHERE change_id {_GIVEN} ORDER BY seq DESC",
        (json.dumps(list(change_ids)),),
    )
    return [
        dict(
            seq=seq,
            change_id=change_id,
            tbl=table,
            op=op,
            key=json.loads(key),
            old=json.loads(old or "null"),
            new=json.loads(new or "null"),
        )
        for seq, change_id, table, op, key, old, new in rows
    ]


def out_of_turn(conn: sqlite3.Connection, change_id: str, *, back: bool) -> str:
    """撤（back 为真是恢复）这一次之前，得先撤（恢复）哪一次，返回它的说明；不用就是空串。
    这次加的步后来被别的改动拿掉了，先撤这次、再撤那次，那些步会凭空回来；恢复时两次对调。"""
    mine, other = ("d", "i") if back else ("i", "d")
    row = conn.execute(
        f"SELECT summary FROM {_CHANGES} WHERE id <> ? AND kind NOT IN ('{TURN}', '{UNDO}') "
        f"AND (undone_by <> '') = ? AND id IN (SELECT change_id FROM {_LOG} WHERE tbl = 'steps' AND op = ? AND key IN "
        f"(SELECT key FROM {_LOG} WHERE change_id = ? AND tbl = 'steps' AND op = ?)) ORDER BY created DESC LIMIT 1",
        (change_id, back, other, change_id, mine),
    ).fetchone()
    return "" if row is None else row[0] or "没有说明的一次改动"


def forget(conn: sqlite3.Connection, change_ids: Iterable[str]) -> None:
    """这几次改动的记录整个删掉。"""
    given = (json.dumps(list(change_ids)),)
    conn.execute(f"DELETE FROM {_LOG} WHERE change_id {_GIVEN}", given)
    conn.execute(f"DELETE FROM {_CHANGES} WHERE id {_GIVEN}", given)
    conn.execute(f"DELETE FROM {PageEdit.__tablename__} WHERE change_id {_GIVEN}", given)
