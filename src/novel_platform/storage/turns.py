"""按句记改动、退回还原：哪一句话让 AI 改了什么，现在有没有 AI 的活在跑，怎么退。

记：during 里面的改动，数据库行由临时触发器记进所在库的 turn_log（book.db、flow.db 各记各的），
章正文是文件，由 record_file 记进 book.db。during 外面（作者手改）什么都不记。
退：rewind 倒着还原；现在的值和当时 AI 写的不一样，就保留并写进“没退的”清单（名字由 turn_names 起）。
别的对话也有的句子不撤，它们改过、现在还在的东西同样写进清单。
"""

import json
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateTable

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids, turn_names
from novel_platform.storage.files import file_lock, read_text, write_text
from novel_platform.storage.models import TurnLog

LOG_DDL = str(CreateTable(TurnLog.__table__, if_not_exists=True).compile(dialect=sqlite.dialect()))

_NOT_RECORDED = (TurnLog.__tablename__, "schema_info", "chat_sessions", "jobs")  # jobs：干到第几步不跟着那句话退
# position 是同一父对象下连续的序号：还原完按组重排。值是分组的列，None 表示全书一组。
# 卷和故事卡不在这里：它们的号由 shelf 排（书下的卡和卷共用一套）
_POSITIONS = {
    "factions": None,
    "chapters": "card_id",
    "shifts": "card_id",
    "units": "card_id",
    "people": "faction_id",
    "entries": "kind_id",
    "entry_rules": "entry_id",
}
_SHELF_TABLES = ("volumes", "cards")
# 新建的行判断“改过内容没有”时不看：待确认／采纳一类的状态，和跟着别的东西自动变的格子
_NOT_CONTENT = {"position", "updated_at", "state", "pending", "entered", "snapshot", "ai_touched"}
# 这些格子退不回去时不写进清单：作者看不懂，也不是他的内容
_SILENT = {"position", "updated_at", "entered", "ai_touched", "marks"}
_COUNTERS = {("books", "line_serial")}  # 发号用的流水号只增不减
_VIEW_ONLY = {"seen_chapters", "jobs"}  # 只记“看过”、“干到哪了”，不算挂在章、卡下面的东西
# 章正文保留时，和正文一起写的格子也保留：章自己的，和开写、写完时顺带改的卡上的
_CHAPTER_WITH_BODY = ("status", "source", "bundle", "summary", "check", "update_error", "ai_touched")
_CARD_WITH_BODY = ("pending", "snapshot", "people")
_ROWS_WITH_BODY = ("line_records", "resource_changes", "setting_changes", "seeds", "knowings")  # 带 chapter_id 的整行

_CHANGED = "后来又改过"
_ATTACHED = "下面还挂着别的东西"
_BLOCKED = "放不回去（同名的已经有了，或上一级已经没了）"
_FLOW_MOVED = "这条固定步骤后来又往下走过，整条保留"
_SHARED = "另一个对话里也有这句"

_current: ContextVar[tuple[str, str] | None] = ContextVar("turn", default=None)
_running: Counter = Counter()  # 书 id -> 正在跑的 AI 的活有几件
_gate = threading.Lock()  # 退回期间拿着：新的活等退完再开始


@contextmanager
def working(novel_id: str) -> Iterator[None]:
    """里面算一件在跑的 AI 的活：这本书这期间不让退回。"""
    with _gate:
        _running[novel_id] += 1
    try:
        yield
    finally:
        with _gate:
            _running[novel_id] -= 1


@contextmanager
def during(novel_id: str, session_id: str, turn_id: str) -> Iterator[None]:
    """里面的改动算在 session_id 这个会话的 turn_id 这一句头上；同时算一件在跑的活。"""
    with working(novel_id):
        token = _current.set((session_id, turn_id))
        try:
            yield
        finally:
            _current.reset(token)


def current() -> tuple[str, str] | None:
    """(会话 id, 句 id)；不在 during 里是 None。"""
    return _current.get()


def busy(novel_id: str) -> bool:
    return _running[novel_id] > 0


# ---- 记 ----


def arm(conn: sqlite3.Connection) -> None:
    """给这个连接装临时触发器。库里要记的表和 turn_log 都得已经建好：之后建的表记不到。"""
    conn.create_function("turn_id", 0, lambda: (current() or (None, None))[1])
    conn.create_function("turn_session", 0, lambda: (current() or (None, None))[0])
    conn.execute("PRAGMA recursive_triggers=ON")  # 否则 INSERT OR REPLACE 盖掉的旧行记不到
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if table in _NOT_RECORDED or table.startswith("sqlite_"):
            continue
        columns = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        names = [c[1] for c in columns]
        keys = [c[1] for c in columns if c[5]]
        for op, event, row, old, new in (
            ("i", "INSERT", "NEW", "NULL", _row_json(names, "NEW.")),
            ("u", "UPDATE", "OLD", _row_json(names, "OLD."), _row_json(names, "NEW.")),
            ("d", "DELETE", "OLD", _row_json(names, "OLD."), "NULL"),
        ):
            conn.execute(
                f'CREATE TEMP TRIGGER IF NOT EXISTS "_turn_{table}_{op}" AFTER {event} ON main."{table}" '
                "WHEN turn_id() IS NOT NULL BEGIN "
                f"INSERT INTO {TurnLog.__tablename__} (turn_id, session_id, tbl, op, key, old, new) "
                f"VALUES (turn_id(), turn_session(), '{table}', '{op}', {_row_json(keys, row + '.')}, {old}, {new}); END"
            )


def _row_json(columns: list[str], prefix: str = "") -> str:
    """SQL 表达式：{列名: 这一格的 SQL 字面量}。用 quote() 存，二进制列也放得进 JSON，还原时原样拼回语句。"""
    return "json_object(" + ", ".join(f"'{c}', quote({prefix}\"{c}\")" for c in columns) + ")"


def record_file(root: Path, novel_id: str, path: Path, text: str | None) -> None:
    """书目录里的文件即将被写成 text（None 是删掉），写之前调。"""
    turn = current()
    if turn is None:
        return
    # db 装触发器要用本模块，顶部导入会成环
    from novel_platform.storage import db, novels

    before = read_text(path) if path.is_file() else None
    after = None if text is None else text.replace("\r\n", "\n").replace("\r", "\n")  # 和读回来的一样
    if before == after:
        return
    relative = path.relative_to(novels.novel_dir(root, novel_id)).as_posix()
    with db.session(root, novel_id) as s:
        s.add(
            TurnLog(
                session_id=turn[0],
                turn_id=turn[1],
                tbl="chapters",
                op="f",
                key=json.dumps(relative),
                old=json.dumps(before, ensure_ascii=False),
                new=json.dumps(after, ensure_ascii=False),
            )
        )


# ---- 退 ----


def rewind(root: Path, novel_id: str, turn_ids: Iterable[str], shared: Iterable[str] = ()) -> list[dict]:
    """把这几句话里 AI 做的改动倒着还原，返回没退的 [{table, key, column, reason, name}]；
    column 为 None 指整行，name 是作者认得出的名字（认不出是空串）。
    shared 是别的对话也有、这次不撤的句子：它们的改动列进没退的清单。
    中途出错（章文件写不了、删不掉）时书和记录都是原样，可以整个重试。"""
    from novel_platform.storage import db, novels

    turn_ids, shared = set(turn_ids), set(shared)
    directory = novels.novel_dir(root, novel_id)
    with _gate:
        if busy(novel_id):
            raise InvalidInput("AI 还在干活，等它做完再退回")
        kept: list[dict] = []
        raw = db.engine_for(root, novel_id).raw_connection()
        try:
            entries = _rewind_book(raw.driver_connection, directory, turn_ids, shared, kept)
            if (directory / novels.FLOW_DB).is_file():
                with novels.checkpoints(root, novel_id, novels.FLOW_DB) as conn:
                    conn.isolation_level = None
                    _rewind_flow(conn, turn_ids, shared, kept)
            turn_names.add_names(raw.driver_connection, directory, kept, entries)
        finally:
            raw.close()
    return list({json.dumps(k, sort_keys=True): k for k in kept}.values())


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


@contextmanager
def _file_changes(directory: Path) -> Iterator[Callable[[str, str | None], None]]:
    """给出 put(相对路径, 全文；None 是删掉)；里面抛异常，改过的文件全部放回原样。"""
    before: list[tuple[Path, str | None]] = []

    def write(file: Path, text: str | None) -> None:
        if text is None:
            file.unlink(missing_ok=True)
        else:
            file.parent.mkdir(exist_ok=True)
            write_text(file, text)

    def put(path: str, text: str | None) -> None:
        file = directory / path
        old = read_text(file) if file.is_file() else None
        write(file, text)
        before.append((file, old))

    try:
        yield put
    except BaseException:
        for file, text in reversed(before):
            write(file, text)
        raise


def _log(conn: sqlite3.Connection) -> list[dict]:
    """整份记录，新的在前。"""
    cursor = conn.execute(f"SELECT seq, turn_id, tbl, op, key, old, new FROM {TurnLog.__tablename__} ORDER BY seq DESC")
    names = [d[0] for d in cursor.description]
    entries = [dict(zip(names, row)) for row in cursor.fetchall()]
    for e in entries:
        for field in ("key", "old", "new"):
            e[field] = None if e[field] is None else json.loads(e[field])
    return entries


def _forget(conn: sqlite3.Connection, entries: list[dict]) -> None:
    conn.executemany(f"DELETE FROM {TurnLog.__tablename__} WHERE seq = ?", [(e["seq"],) for e in entries])


def _where(key: dict) -> str:
    return " AND ".join(f'"{c}" IS {v}' for c, v in key.items())


def _read(conn: sqlite3.Connection, table: str, key: dict) -> dict | None:
    """这一行现在每一格的字面量；没有这一行是 None。"""
    columns = [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")')]
    row = conn.execute(f'SELECT {_row_json(columns)} FROM "{table}" WHERE {_where(key)}').fetchone()
    return None if row is None else json.loads(row[0])


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> None:
    columns = ", ".join(f'"{c}"' for c in row)
    conn.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({", ".join(row.values())})')


def _referenced(conn: sqlite3.Connection, table: str, obj_id: str) -> bool:
    """还有没有别的行指着它：外键，或藏在 JSON 格子里的 id（含 "类型:id"）。obj_id 是带引号的字面量。"""
    bare = obj_id.strip("'")
    for (other,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if other == TurnLog.__tablename__ or other in _VIEW_ONLY:
            continue
        tests = [
            f'"{fk[3]}" = {obj_id}' for fk in conn.execute(f'PRAGMA foreign_key_list("{other}")') if fk[2] == table
        ]
        columns = conn.execute(f'PRAGMA table_info("{other}")').fetchall()
        for c in columns:
            if c[2].upper() == "JSON":
                tests += [f'"{c[1]}" LIKE \'%"{bare}"%\'', f'"{c[1]}" LIKE \'%:{bare}"%\'']
        if not tests:
            continue
        itself = f' AND "id" IS NOT {obj_id}' if other == table else ""
        if conn.execute(f'SELECT 1 FROM "{other}" WHERE ({" OR ".join(tests)}){itself} LIMIT 1').fetchone():
            return True
    return False


def _note(kept: list[dict], table: str, key: dict, column: str | None, reason: str) -> None:
    plain = {c: v.strip("'") for c, v in key.items()}
    kept.append({"table": table, "key": plain, "column": column, "reason": reason})


def _restored_files(directory: Path, entries: list[dict]) -> tuple[dict[str, str | None], set[str]]:
    """只算不写：({相对路径: 该变回的全文，None 是删掉}, 后来又改过、要原样留着的路径)。"""
    now: dict[str, str | None] = {}
    target: dict[str, str | None] = {}
    changed: set[str] = set()
    for e in entries:  # 新的在前
        path = e["key"]
        if path not in now:
            file = directory / path
            now[path] = target[path] = read_text(file) if file.is_file() else None
        if target[path] == e["old"]:
            continue
        if path not in changed and target[path] == e["new"]:
            target[path] = e["old"]
        else:
            changed.add(path)
    return {p: t for p, t in target.items() if p not in changed and t != now[p]}, changed


def _without_body_products(conn: sqlite3.Connection, entries: list[dict], bodies: set[str]) -> list[dict]:
    """bodies 是正文要保留的章文件。写过其中某章正文的那一句里，和正文一起产生的改动从要还原的记录里去掉。"""
    wrote = {(e["turn_id"], f"'{Path(e['key']).stem}'") for e in entries if e["op"] == "f" and e["key"] in bodies}
    marks, cards = set(), set()
    for turn, chapter in wrote:
        marks.add((turn, f"'{ids.make_ref('chapter', chapter[1:-1])}'"))
        if row := _read(conn, "chapters", {"id": chapter}):
            cards.add((turn, row["card_id"]))

    rows = [e for e in entries if e["op"] != "f"]
    products, hanging = [], set()  # hanging: 这些行挂着的线、资源、记录，跟着它们一起留
    for e in rows:
        row = e["new"] or e["old"]
        if e["tbl"] in _ROWS_WITH_BODY and (e["turn_id"], row["chapter_id"]) in wrote:
            products.append(e)
            hanging.add((e["turn_id"], e["key"]["id"]))
            hanging.add((e["turn_id"], row.get("resource_id")))
    for e in rows:
        if e["tbl"] == "line_entries" and (e["turn_id"], e["key"]["record_id"]) in hanging:
            products.append(e)
            hanging.add((e["turn_id"], e["key"]["line_id"]))

    skipped = {id(e) for e in products}
    out = []
    for e in rows:
        table, turn, key = e["tbl"], e["turn_id"], e["key"]
        if id(e) in skipped:
            continue
        if table in ("lines", "resources") and e["op"] != "u" and (turn, key["id"]) in hanging:
            continue
        if table == "author_marks" and (turn, key["ref"]) in marks:
            continue
        columns = ()
        if table == "chapters" and (turn, key["id"]) in wrote:
            columns = _CHAPTER_WITH_BODY
        elif table == "cards" and (turn, key["id"]) in cards:
            columns = _CARD_WITH_BODY
        if columns and e["op"] == "u":
            e = {**e, "new": {**e["new"], **{c: e["old"][c] for c in columns}}}
        out.append(e)
    return out


class _BookRewind:
    """一次退回里 book.db 这一侧。entries 按新的在前逐条还原。"""

    def __init__(self, conn: sqlite3.Connection, edited: set[str], kept: list[dict]) -> None:
        self.conn = conn
        self.kept = kept
        self.edited = edited  # 正文被作者改过的章 id（字面量）：行不删
        self.born: set[tuple] = set()  # 这几句里新建过的行
        self.held: set[tuple] = set()  # 已经保留下来的格子：更早的改动也不再退它
        self.restored: set[tuple] = set()  # 插回来的行，重排时同号排前面
        self.groups: set[tuple[str, str | None]] = set()
        self.shelf_touched = False  # 动过卷或故事卡的行

    def run(self, entries: list[dict]) -> None:
        self.born = {(e["tbl"], *e["key"].values()) for e in entries if e["op"] == "i"}
        for e in entries:
            table = e["tbl"]
            self.shelf_touched |= table in _SHELF_TABLES
            if table in _POSITIONS:
                column = _POSITIONS[table]
                self.groups |= {(table, row[column] if column else None) for row in (e["old"], e["new"]) if row}
            {"i": self._created, "u": self._updated, "d": self._deleted}[e["op"]](table, e)
        self._renumber()

    def _updated(self, table: str, e: dict) -> None:
        key, old, new = e["key"], e["old"], e["new"]
        row = _read(self.conn, table, key)
        cells = [c for c in new if old[c] != new[c] and (table, c) not in _COUNTERS]
        if row is None:
            if cells and (table, *key.values()) not in self.born:
                _note(self.kept, table, key, None, _CHANGED)
            return
        for column in cells:
            cell = (table, *key.values(), column)
            if row[column] == old[column]:
                continue
            if row[column] != new[column] or cell in self.held:
                self.held.add(cell)
                if column not in _SILENT:
                    _note(self.kept, table, key, column, _CHANGED)
                continue
            try:
                self.conn.execute(f'UPDATE "{table}" SET "{column}" = {old[column]} WHERE {_where(key)}')
            except sqlite3.IntegrityError:
                _note(self.kept, table, key, column, _BLOCKED)

    def _created(self, table: str, e: dict) -> None:
        key, new = e["key"], e["new"]
        row = _read(self.conn, table, key)
        if row is None:
            return
        obj_id = key.get("id")
        content = [c for c in new if c not in _NOT_CONTENT and (table, c) not in _COUNTERS]
        changed = {c for c in content if row[c] != new[c]}
        if (table == "chapters" and obj_id in self.edited) or changed:
            if not changed or changed - _SILENT:  # 只有作者看不懂的格子变了（作者标记）：留着，不进清单
                _note(self.kept, table, key, None, _CHANGED)
        elif obj_id and _referenced(self.conn, table, obj_id):
            _note(self.kept, table, key, None, _ATTACHED)
        else:
            self.conn.execute(f'DELETE FROM "{table}" WHERE {_where(key)}')

    def _deleted(self, table: str, e: dict) -> None:
        key, old = e["key"], e["old"]
        row = _read(self.conn, table, key)
        if row is not None:
            if any(row[c] != old[c] for c in old if c not in _SILENT):
                _note(self.kept, table, key, None, _CHANGED)
            return
        try:
            _insert(self.conn, table, old)
        except sqlite3.IntegrityError:
            _note(self.kept, table, key, None, _BLOCKED)
            return
        self.restored.add((table, key.get("id")))

    def _renumber(self) -> None:
        if self.shelf_touched:
            # shelf 经 novels、db 依赖本模块，顶部导入会成环
            from novel_platform.storage import shelf

            shelf.renumber_after_rewind(
                self.conn, {obj_id[1:-1] for table, obj_id in self.restored if table in _SHELF_TABLES and obj_id}
            )
        for table, group in self.groups:
            column = _POSITIONS[table]
            where = f'WHERE "{column}" IS {group}' if column else ""
            rows = self.conn.execute(
                f'SELECT quote(id), position FROM "{table}" {where} ORDER BY position, rowid'
            ).fetchall()
            rows.sort(key=lambda r: (r[1], (table, r[0]) not in self.restored))
            for position, (obj_id, old) in enumerate(rows, 1):
                if old != position:
                    self.conn.execute(f'UPDATE "{table}" SET position = {position} WHERE id = {obj_id}')


def _note_shared(conn: sqlite3.Connection, directory: Path, entries: list[dict], kept: list[dict]) -> None:
    """entries 是不撤的记录：它们改过、现在还看得到的，写进没退的清单。"""
    created = {(e["tbl"], *e["key"].values()) for e in entries if e["op"] == "i"}
    for e in entries:
        table, op, key, old = e["tbl"], e["op"], e["key"], e["old"]
        if op == "f":
            file = directory / key
            if (read_text(file) if file.is_file() else None) != old:
                _note(kept, table, {"id": f"'{Path(key).stem}'"}, "正文", _SHARED)
            continue
        if table == "author_marks":  # 跟着别的改动自动记的，单列出来作者看不懂
            continue
        row = _read(conn, table, key)
        if op != "u":
            if (row is None) == (op == "d"):
                _note(kept, table, key, None, _SHARED)
        elif row is not None and (table, *key.values()) not in created:
            for column in e["new"]:
                if column in _SILENT or (table, column) in _COUNTERS:
                    continue
                if old[column] != e["new"][column] and row[column] != old[column]:
                    _note(kept, table, key, column, _SHARED)


def _rewind_book(
    conn: sqlite3.Connection, directory: Path, turn_ids: set[str], shared: set[str], kept: list[dict]
) -> list[dict]:
    """返回这次看过的记录（起名字时，已经不在库里的行要靠它认）。
    章文件在提交之前写：哪一步失败，库回滚、文件放回原样。"""
    with file_lock, _file_changes(directory) as put, _transaction(conn):
        log = _log(conn)
        entries = [e for e in log if e["turn_id"] in turn_ids]
        files, changed = _restored_files(directory, [e for e in entries if e["op"] == "f"])
        chapter = {p: f"'{Path(p).stem}'" for p in [*files, *changed]}
        for path in changed:
            _note(kept, "chapters", {"id": chapter[path]}, "正文", _CHANGED)
        edited = {chapter[p] for p in changed}
        _BookRewind(conn, edited, kept).run(_without_body_products(conn, entries, changed))
        _forget(conn, entries)
        for path, text in files.items():
            # 章的行留下来且不是待写，正文就不能删（章会从页面上消失）；行没放回来，正文也不用写
            row = _read(conn, "chapters", {"id": chapter[path]})
            gone = text is None and (row is None or row["status"] == "'planned'")
            if gone or (text is not None and row is not None):
                put(path, text)
            else:
                _note(kept, "chapters", {"id": chapter[path]}, "正文", _CHANGED if row else _BLOCKED)
        theirs = [e for e in log if e["turn_id"] in shared]
        _note_shared(conn, directory, theirs, kept)
    return entries + theirs


def _rewind_flow(conn: sqlite3.Connection, turn_ids: set[str], shared: set[str], kept: list[dict]) -> None:
    """一条流程（thread_id）整体退或整体不退：断点是互相接着的，逐格退会拼出没有过的状态。"""
    with _transaction(conn):
        threads: dict[str, list[dict]] = {}
        for e in _log(conn):
            threads.setdefault(e["key"]["thread_id"], []).append(e)
        for thread, entries in threads.items():
            if any(e["turn_id"] in shared for e in entries):
                _note(kept, "flow", {"thread_id": thread}, None, _SHARED)
            mine = [e for e in entries if e["turn_id"] in turn_ids]
            if not mine:
                continue
            first = mine[-1]["seq"]
            conn.execute("SAVEPOINT flow")
            if any(e["turn_id"] not in turn_ids for e in entries if e["seq"] > first) or not _undo_exactly(conn, mine):
                conn.execute("ROLLBACK TO flow")
                _note(kept, "flow", {"thread_id": thread}, None, _FLOW_MOVED)
            conn.execute("RELEASE flow")
            _forget(conn, mine)


def _undo_exactly(conn: sqlite3.Connection, entries: list[dict]) -> bool:
    """逐条倒回去；有一行和当时写的对不上就返回 False。"""
    for e in entries:
        table, key = e["tbl"], e["key"]
        if _read(conn, table, key) != e["new"]:
            return False
        if e["op"] != "d":
            conn.execute(f'DELETE FROM "{table}" WHERE {_where(key)}')
        if e["op"] != "i":
            _insert(conn, table, e["old"])
    return True
