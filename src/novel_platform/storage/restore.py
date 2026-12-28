"""把记下来的改动倒着还原：书里的行、章正文文件。撤一次改动（changes.undo）和退回整句话（turns.rewind）共用。

全程在调用方给的一个事务里。现在的值和当时写进去的不一样，说明后来又有人改过：overwrite 为假时保留现在的样子、写进清单；
为真时照样还原（作者看过清单、点了确定）。清单的每一项是
{table, key, column, reason, name, label}：column 为 None 指整行，name 是作者认得出的名字（change_names 起，认不出是空串），
还被别处指着的另带 by：指着它的是什么。label 是哪一类东西。
"""

import json
import sqlite3
from collections.abc import Callable
from pathlib import PurePosixPath

from novel_platform.storage import change_names, ids
from novel_platform.storage.changelog import row_json
from novel_platform.storage.filewrites import FileWrites

# position 是同一父对象下连续的序号：还原完按组重排。值是分组的列。
# 卷和故事卡不在这里：书下的卡和卷共用一套号，见 _renumber_shelf
_POSITIONS = {
    "chapters": "card_id",
    "entries": "kind_id",
    "entry_rules": "entry_id",
}
_SHELF_TABLES = ("volumes", "cards")
# 路线图、卷纲上程序自己用的格子：谁改过、登记过没有、和前面对不对得上
_BOOKKEEPING = {
    "touched", "unconfirmed", "describe_dirty", "registered", "follows", "seen", "based_on", "out_of_date", "story_synced",
    "lineup", "old_names", "noted", "wants",
}  # fmt: skip
# 新建的行判断“改过内容没有”时不看：待确认／采纳一类的状态，和跟着别的东西自动变的格子
_NOT_CONTENT = {"position", "updated_at", "state", "mine", "auto", "pending", *_BOOKKEEPING}
# 这些格子退不回去时不写进清单：作者看不懂，也不是他的内容
_SILENT = {
    "position", "updated_at", "mine", "auto", "marks", "lost_after", "lost_order", *_BOOKKEEPING,
}  # fmt: skip
_COUNTERS = {("books", "line_serial")}  # 发号用的流水号只增不减
# 只是附注，不算挂在章、卡、步下面的东西，跟着一起没：“干到哪了”、步对应哪几章、查出的问题、等作者定的建议、审过哪几章
_VIEW_ONLY = {"jobs", "deductions", "step_chapters", "issues", "drafts", "settled_drafts", "reviews", "newcomers"}
_LOGS = {"change_log", "changes"}
# 当时抄下来的样子、段落标记：里面提到一样东西不算"还在用它"，而且可能很大
_COPIES = {"bundle", "work", "marks", "world_clashes", "result"}  # result 是开书每一步的结果
# 章正文保留时，和正文一起写的格子也保留：章自己的，和开写、写完时顺带改的卡上的。从正文里记下的别的东西见 _without_body_products
_CHAPTER_WITH_BODY = ("status", "source", "title", "bundle", "summary", "work", "update_error", "people")
_CARD_WITH_BODY = ("pending", "people", "scenes")
_ROWS_WITH_BODY = ("setting_changes", "seeds")  # 带 chapter_id 的整行

# 阶段只是分界，撤掉以后里面的步归前一个；这张卡只剩它一个时不能撤，步会没有地方放
_ONLY_STAGE = """SELECT quote(steps.id) FROM stages AS it JOIN steps ON steps.card_id = it.card_id
    AND steps.draft_of IS it.draft_of WHERE it.id = {} AND NOT EXISTS (SELECT 1 FROM stages AS other
    WHERE other.card_id = it.card_id AND other.draft_of IS it.draft_of AND other.id <> it.id) LIMIT 1"""

# 定过目标的阶段是作者点过头的一张阶段卡：后面已经有东西接着它，撤掉就把那些章丢给了前一个阶段。拆分出来的没有目标，照旧能撤
_BUILT_ON = """SELECT 1 FROM stages AS it WHERE it.id = {} AND it.goal <> '' AND it.draft_of IS NULL AND (
    EXISTS (SELECT 1 FROM steps WHERE card_id = it.card_id AND draft_of IS NULL AND position > it.position)
    OR EXISTS (SELECT 1 FROM stages AS other WHERE other.card_id = it.card_id AND other.draft_of IS NULL
               AND other.position > it.position))"""

# 一步的变化、用到的东西是它自己的一部分，重新登记、改名都会换掉：步没了就跟着没，不拦也不单问。
# 它们提到的人和设定仍然算「还在别处用着」
_PARTS = {"step_changes": "step_id", "step_uses": "step_id", "step_lines": "step_id"}
_LOOSE = {("lines", "end_step_id")}  # 只是指着，不算挂在下面：步没了，这条线就又没完

_WHOLE = {"entries": "id", "entry_rules": "entry_id"}  # 一条设定连它的小规则算一样东西：哪一格说的是哪一条

BODY = "正文"  # 清单里章正文那一项的 column
CHANGED = "后来又改过"
GONE = "后来已经删掉了"
ATTACHED = "下面还挂着别的东西"
USED = "还在别处用着"
BUILT_ON = "后面已经定了章或下一个阶段"
BLOCKED = "放不回去（同名的已经有了，或上一级已经没了）"


def put_back(
    conn: sqlite3.Connection, files: FileWrites, entries: list[dict], *, overwrite: bool = False, again: bool = False
) -> list[dict]:
    """entries 是要还原的每一笔（changelog.entries，新的在前）。返回没还原的清单，name 还没起。
    again：在恢复撤销过的改动。那次改动本来就删掉了还被卡提到的人，撤了再恢复要能照样删掉。"""
    kept: list[dict] = []
    targets, changed = _file_targets(files, [e for e in entries if e["op"] == "f"], overwrite)
    chapter = {path: f"'{PurePosixPath(path).stem}'" for path in [*targets, *changed]}
    for path in changed:
        exists = read_row(conn, "chapters", {"id": chapter[path]})
        note(kept, "chapters", {"id": chapter[path]}, BODY, CHANGED if exists else GONE)
    rows = _without_body_products(conn, entries, changed)
    work = _Rows(conn, {chapter[p] for p in changed}, kept, overwrite, again)
    work.run(rows)
    for path in (f"chapters/{i[1:-1]}.md" for i in work.dropped_chapters):
        if path not in targets and files.read(path) is not None:  # 撤掉的是建章，正文是后来写的
            files.put(path, None)
    for path, text in targets.items():
        # 章的行留下来且不是待写，正文就不能删（章会从页面上消失）；行没放回来，正文也不用写
        row = read_row(conn, "chapters", {"id": chapter[path]})
        gone = text is None and (row is None or row["status"] == "'planned'")
        if gone or (text is not None and row is not None):
            files.put(path, text)
        else:
            note(kept, "chapters", {"id": chapter[path]}, BODY, CHANGED if row else GONE)
    return kept


def untouched_since(conn: sqlite3.Connection, entries: list[dict]) -> list[dict]:
    """从要还原的记录里去掉后来又动过的设定：有一处和这几次改动写成的不一样，整条连小规则都不还原。"""
    left: dict[tuple[str, str], dict | None] = {}  # 这几次改动写完时每一行的样子；删掉的是 None
    owner = {}
    for e in entries:  # 新的在前；没变的大格子不在新的那一笔里，往旧的里补
        if e["tbl"] not in _WHOLE:
            continue
        row = e["tbl"], e["key"]["id"]
        owner[row] = (e["new"] or e["old"])[_WHOLE[e["tbl"]]]
        if left.setdefault(row, e["new"] and {}) is not None:
            left[row] = {**(e["new"] or {}), **left[row]}
    touched = {owner[row] for row, was in left.items() if was and _differs(read_row(conn, row[0], {"id": row[1]}), was)}
    return [e for e in entries if owner.get((e["tbl"], e["key"].get("id") if e["op"] != "f" else "")) not in touched]


def _differs(now: dict | None, was: dict) -> bool:
    return now is None or any(now[c] != v for c, v in was.items() if c not in ("position", "updated_at"))


def still_there(conn: sqlite3.Connection, files: FileWrites, entries: list[dict], reason: str) -> list[dict]:
    """entries 是不还原的改动：它们改过、现在还看得到的，列成清单。"""
    kept: list[dict] = []
    created = {(e["tbl"], *e["key"].values()) for e in entries if e["op"] == "i"}
    for e in entries:
        table, op, key, old = e["tbl"], e["op"], e["key"], e["old"]
        if op == "f":
            if files.read(key) != old:
                note(kept, table, {"id": f"'{PurePosixPath(key).stem}'"}, BODY, reason)
            continue
        if table == "author_marks":  # 跟着别的改动自动记的，单列出来作者看不懂
            continue
        row = read_row(conn, table, key)
        if op != "u":
            if (row is None) == (op == "d"):
                note(kept, table, key, None, reason)
        elif row is not None and (table, *key.values()) not in created:
            for column in e["new"]:
                if column in _SILENT or (table, column) in _COUNTERS:
                    continue
                if old[column] != e["new"][column] and row[column] != old[column]:
                    note(kept, table, key, column, reason)
    return kept


def named(
    conn: sqlite3.Connection, files: FileWrites, kept: list[dict], entries: list[dict], number: Callable[[str], int]
) -> list[dict]:
    """去掉重复的，给每一项起名字。entries 是这次看过的记录：已经不在库里的行靠它认。number 是一章在动手以前是全书第几章，说不出是 0。"""
    unique = list({repr(sorted(k.items(), key=lambda x: x[0])): k for k in kept}.values())
    change_names.add_names(conn, files, unique, entries, number)
    return unique


def note(kept: list[dict], table: str, key: dict, column: str | None, reason: str, by: tuple | None = None) -> None:
    item = {"table": table, "key": _plain(key), "column": column, "reason": reason}
    kept.append(item if by is None else {**item, "by": {"table": by[0], "key": _plain(by[1])}})


# ---- 一行 ----


def _plain(key: dict) -> dict:
    return {c: v.strip("'") for c, v in key.items()}


def _where(key: dict) -> str:
    return " AND ".join(f'"{c}" IS {v}' for c, v in key.items())


def read_row(conn: sqlite3.Connection, table: str, key: dict) -> dict | None:
    """这一行现在每一格的字面量；没有这一行是 None。"""
    columns = [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")')]
    row = conn.execute(f'SELECT {row_json(columns)} FROM "{table}" WHERE {_where(key)}').fetchone()
    return None if row is None else json.loads(row[0])


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> None:
    columns = ", ".join(f'"{c}"' for c in row)
    conn.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({", ".join(row.values())})')


def _user_of(conn: sqlite3.Connection, table: str, obj_id: str, mentions: bool) -> tuple[str, tuple[str, dict]] | None:
    """还有哪一行指着它：(说法, (表, 主键))。先看外键（挂在它下面的），mentions 为真再看 JSON 格子里提到的 id（含 "类型:id"）。
    obj_id 是带引号的字面量。"""
    if table == "stages" and (left := conn.execute(_ONLY_STAGE.format(obj_id)).fetchone()):
        return ATTACHED, ("steps", {"id": left[0]})
    bare = obj_id.strip("'")
    by_key, by_mention = [], []
    for (other,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if other in _LOGS or other in _VIEW_ONLY:
            continue
        columns = conn.execute(f'PRAGMA table_info("{other}")').fetchall()
        key = row_json([c[1] for c in columns if c[5]])
        itself = f' AND "id" IS NOT {obj_id}' if other == table else ""
        keys = conn.execute(f'PRAGMA foreign_key_list("{other}")').fetchall()
        links = [
            f'"{k[3]}" = {obj_id}'
            for k in keys
            if k[2] == table and _PARTS.get(other) != k[3] and (other, k[3]) not in _LOOSE
        ]
        lists = [c[1] for c in columns if c[2].upper() == "JSON" and c[1] not in _COPIES]
        texts = [f'"{c}" LIKE \'%{before}{bare}"%\'' for c in lists for before in ('"', ":")]
        for tests, queries in ((links, by_key), (texts, by_mention)):
            if tests:
                queries.append((other, f'SELECT {key} FROM "{other}" WHERE ({" OR ".join(tests)}){itself} LIMIT 1'))
    for reason, queries in ((ATTACHED, by_key), (USED, by_mention if mentions else [])):
        for other, query in queries:
            if found := conn.execute(query).fetchone():
                return reason, (other, json.loads(found[0]))
    return None


# ---- 章正文 ----


def _file_targets(files: FileWrites, entries: list[dict], overwrite: bool) -> tuple[dict[str, str | None], set[str]]:
    """只算不写：({相对路径: 该变回的全文，None 是删掉}, 后来又改过、要原样留着的路径)。"""
    now: dict[str, str | None] = {}
    target: dict[str, str | None] = {}
    changed: set[str] = set()
    original = {e["key"]: e["old"] for e in entries}  # 新的在前，留下的是最早的
    for e in entries:
        path = e["key"]
        if path not in now:
            now[path] = target[path] = files.read(path)
        if target[path] == original[path]:
            continue
        if overwrite or (path not in changed and target[path] == e["new"]):
            target[path] = e["old"]
        else:
            changed.add(path)
    return {p: t for p, t in target.items() if p not in changed and t != now[p]}, changed


def _without_body_products(conn: sqlite3.Connection, entries: list[dict], bodies: set[str]) -> list[dict]:
    """bodies 是正文要保留的章文件。写过其中某章正文的那一次改动里，和正文一起产生的改动从要还原的记录里去掉。"""
    wrote = {
        (e["change_id"], f"'{PurePosixPath(e['key']).stem}'") for e in entries if e["op"] == "f" and e["key"] in bodies
    }
    marks, cards = set(), set()
    for change, chapter in wrote:
        marks.add((change, f"'{ids.make_ref('chapter', chapter[1:-1])}'"))
        if row := read_row(conn, "chapters", {"id": chapter}):
            cards.add((change, row["card_id"]))

    rows = [e for e in entries if e["op"] != "f"]
    products, hanging = [], set()  # hanging: 这些行挂着的人物的一项，跟着它们一起留
    for e in rows:
        row = e["new"] or e["old"]
        if e["tbl"] in _ROWS_WITH_BODY and (e["change_id"], row["chapter_id"]) in wrote:
            products.append(e)
            hanging.add((e["change_id"], e["key"]["id"]))
            hanging.add((e["change_id"], row.get("item_id")))

    # 从正文里记下的插曲
    links = [
        e
        for e in rows
        if e["tbl"] == "step_chapters" and (e["change_id"], (e["new"] or e["old"])["chapter_id"]) in wrote
    ]
    asides = {(e["change_id"], (e["new"] or e["old"])["step_id"]) for e in links}
    products += links + [e for e in rows if e["tbl"] == "steps" and (e["change_id"], e["key"]["id"]) in asides]

    skipped = {id(e) for e in products}
    out = []
    for e in rows:
        table, change, key = e["tbl"], e["change_id"], e["key"]
        if id(e) in skipped:
            continue
        if table == "person_items" and e["op"] != "u" and (change, key["id"]) in hanging:
            continue
        if table == "author_marks" and (change, key["ref"]) in marks:
            continue
        columns = ()
        if table == "chapters" and (change, key["id"]) in wrote:
            columns = _CHAPTER_WITH_BODY
        elif table == "cards" and (change, key["id"]) in cards:
            columns = _CARD_WITH_BODY
        elif table == "characters" and _wanted_in(e) & {chapter for who, chapter in wrote if who == change}:
            columns = ("wants",)
        elif table == "steps" and any(who == change for who, _ in wrote):
            columns = ("result",)
        elif table == "stages" and any(who == change for who, _ in wrote):
            columns = ("ended",)
        elif table == "seeds" and e["op"] == "u" and _closed_in(e) & {c for who, c in wrote if who == change}:
            continue
        if columns and e["op"] == "u":
            e = {**e, "new": {**e["new"], **{c: e["old"][c] for c in columns if c in e["old"]}}}
        out.append(e)
    return out


def _wanted_in(e: dict) -> set[str]:
    """这一笔改了哪几章写的「他想要什么」（字面量）。"""
    before, after = (
        {(x["chapter_id"], x["text"]) for x in json.loads((row or {}).get("wants", "'[]'")[1:-1].replace("''", "'"))}
        for row in (e["old"], e["new"])
    )
    return {f"'{chapter_id}'" for chapter_id, _ in before ^ after}


def _closed_in(e: dict) -> set[str]:
    """这一笔里，这个伏笔收在哪几章（字面量）。"""
    return {row["closed_chapter_id"] for row in (e["old"], e["new"])}


# ---- 行 ----


class _Rows:
    """一次还原里 book.db 的行，按新的在前逐条来。"""

    def __init__(
        self, conn: sqlite3.Connection, edited: set[str], kept: list[dict], overwrite: bool, again: bool
    ) -> None:
        self.conn = conn
        self.kept = kept
        self.overwrite = overwrite
        self.again = again
        self.original: dict[tuple, str] = {}  # 每一格在这几次改动之前的值
        self.dropped_chapters: list[str] = []  # 删掉的章的 id（字面量）
        self.edited = edited  # 正文要保留的章 id（字面量）：行不删
        self.born: set[tuple] = set()  # 这几次改动里新建过的行
        self.held: set[tuple] = set()  # 已经保留下来的格子：更早的改动也不再退它
        self.restored: set[tuple] = set()  # 插回来的行，重排时同号排前面
        self.groups: set[tuple[str, str]] = set()
        self.shelf_touched = False  # 动过卷或故事卡的行

    def run(self, entries: list[dict]) -> None:
        self.born = {(e["tbl"], *e["key"].values()) for e in entries if e["op"] == "i"}
        for e in entries:
            if e["op"] == "u":  # 新的在前，留下的是最早的
                self.original |= {(e["tbl"], *e["key"].values(), c): v for c, v in e["old"].items() if v != e["new"][c]}
        for e in entries:
            table = e["tbl"]
            self.shelf_touched |= table in _SHELF_TABLES
            if table in _POSITIONS:
                column = _POSITIONS[table]
                self.groups |= {(table, row[column]) for row in (e["old"], e["new"]) if row}
            {"i": self._created, "u": self._updated, "d": self._deleted}[e["op"]](table, e)
        self.kept[:] = [k for k in self.kept if not self._went_along(k)]
        self._renumber()

    def _went_along(self, item: dict) -> bool:
        owner = _PARTS.get(item["table"])
        return bool(owner) and read_row(self.conn, "steps", {"id": f"'{item['key'][owner]}'"}) is None

    def _set(self, table: str, key: dict, column: str, literal: str) -> None:
        try:
            self.conn.execute(f'UPDATE "{table}" SET "{column}" = {literal} WHERE {_where(key)}')
        except sqlite3.IntegrityError:
            note(self.kept, table, key, column, BLOCKED)

    def _updated(self, table: str, e: dict) -> None:
        key, old, new = e["key"], e["old"], e["new"]
        row = read_row(self.conn, table, key)
        cells = [c for c in new if old[c] != new[c] and (table, c) not in _COUNTERS]
        if row is None:
            if set(cells) - _SILENT and (table, *key.values()) not in self.born:
                note(self.kept, table, key, None, GONE)
            return
        for column in cells:
            cell = (table, *key.values(), column)
            if row[column] == self.original[cell]:
                continue
            # 作者标记不进清单，但正文盖回去时得跟着回去
            forced = self.overwrite and (column not in _SILENT or column == "marks")
            if not forced and (row[column] != new[column] or cell in self.held):
                self.held.add(cell)
                if column not in _SILENT:
                    note(self.kept, table, key, column, CHANGED)
                continue
            self._set(table, key, column, old[column])

    def _created(self, table: str, e: dict) -> None:
        key, new = e["key"], e["new"]
        row = read_row(self.conn, table, key)
        if row is None:
            return
        obj_id = key.get("id")
        content = [c for c in new if c not in _NOT_CONTENT and (table, c) not in _COUNTERS]
        changed = {c for c in content if row[c] != new[c]}
        if table == "stages" and self.conn.execute(_BUILT_ON.format(obj_id)).fetchone():
            note(self.kept, table, key, None, BUILT_ON)
        elif not self.overwrite and ((table == "chapters" and obj_id in self.edited) or changed):
            if not changed or changed - _SILENT:  # 只有作者看不懂的格子变了（作者标记）：留着，不进清单
                note(self.kept, table, key, None, CHANGED)
        elif obj_id and (user := _user_of(self.conn, table, obj_id, mentions=not self.again)):
            note(self.kept, table, key, None, user[0], by=user[1])
        else:
            if table == "chapters":
                self.dropped_chapters.append(obj_id)
            self.conn.execute(f'DELETE FROM "{table}" WHERE {_where(key)}')

    def _deleted(self, table: str, e: dict) -> None:
        key, old = e["key"], e["old"]
        row = read_row(self.conn, table, key)
        if row is not None:
            differ = [c for c in old if row[c] != old[c] and c not in _SILENT]
            if differ and not self.overwrite:
                note(self.kept, table, key, None, CHANGED)
            else:
                for column in differ:
                    self._set(table, key, column, old[column])
            return
        try:
            _insert(self.conn, table, old)
        except sqlite3.IntegrityError:
            note(self.kept, table, key, None, BLOCKED)
            return
        self.restored.add((table, key.get("id")))

    def _renumber(self) -> None:
        if self.shelf_touched:
            _renumber_shelf(self.conn, {i[1:-1] for table, i in self.restored if table in _SHELF_TABLES and i})
        for table, group in self.groups:
            column = _POSITIONS[table]
            rows = self.conn.execute(
                f'SELECT quote(id), position FROM "{table}" WHERE "{column}" IS {group} ORDER BY position, rowid'
            ).fetchall()
            rows.sort(key=lambda r: (r[1], (table, r[0]) not in self.restored))
            for position, (obj_id, old) in enumerate(rows, 1):
                if old != position:
                    self.conn.execute(f'UPDATE "{table}" SET position = {position} WHERE id = {obj_id}')


def _renumber_shelf(conn: sqlite3.Connection, restored: set[str]) -> None:
    """删掉的行插回来、新建的行删掉以后，号会重、会断：把书下那一列和每一卷里的卡各自重排成 1..n（两套号的规矩见 shelf）。
    原来的先后不变；同号时 restored 里的（刚插回来的行的 id）排前面，它本来就在那个位置，其余按建的先后（rowid）。"""
    top = [
        *conn.execute("SELECT 'volumes', id, position, rowid FROM volumes"),
        *conn.execute("SELECT 'cards', id, position, rowid FROM cards WHERE volume_id IS NULL"),
    ]
    columns = [top]
    for (volume_id,) in conn.execute("SELECT id FROM volumes").fetchall():
        inside = "SELECT 'cards', id, position, rowid FROM cards WHERE volume_id = ?"
        columns.append(conn.execute(inside, (volume_id,)).fetchall())
    for rows in columns:
        rows.sort(key=lambda r: (r[2], r[1] not in restored, r[0], r[3]))
        for position, (table, row_id, old, _rowid) in enumerate(rows, 1):
            if old != position:
                conn.execute(f"UPDATE {table} SET position = ? WHERE id = ?", (position, row_id))
