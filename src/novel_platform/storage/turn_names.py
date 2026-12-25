"""退回后“没退的”清单里，每一项叫什么：作者认得出的章号和标题、卡名、设定名、线名等。

行还在库里就按现在的样子起名；已经不在了，按退回记录里最后记下的样子。
"""

import sqlite3
from pathlib import Path

_SNIPPET = 20
# 自己带名字的表：表 -> 名字那一列
_NAME_COLUMNS = {
    "docs": "name",
    "factions": "name",
    "people": "name",
    "lines": "name",
    "units": "name",
    "seeds": "what",
    "facts": "text",
    "shifts": "content",
    "kinds": "name",
    "entries": "name",
    "entry_rules": "text",
    "characters": "name",
}
# 名字要带上所属对象的表：表 -> [(指向对象的列, 对象的表)]，和自己这一列
_OWNED = {
    "resources": ([("person_id", "people")], "name"),
    "person_states": ([("person_id", "people")], "item"),
    "resource_changes": ([("resource_id", "resources")], "result"),
    "person_items": ([("person_id", "characters"), ("to_person_id", "characters")], "name"),
    "setting_changes": (
        [("entry_id", "entries"), ("rule_id", "entry_rules"), ("person_id", "characters"), ("item_id", "person_items")],
        None,
    ),
    "line_entries": ([("line_id", "lines"), ("record_id", "line_records")], None),
    "line_records": ([], "text"),
    "knowings": ([("fact_id", "facts")], "who"),
}
_REF_TABLES = {
    "doc": "docs",
    "faction": "factions",
    "person": "people",
    "outline": "volumes",
    "card": "cards",
    "chapter": "chapters",
}


def add_names(conn: sqlite3.Connection, directory: Path, kept: list[dict], entries: list[dict]) -> None:
    """给 kept 的每一项加上 name（认不出是空串）。conn 是 book.db，entries 是这次退回处理掉的记录（新的在前）。"""
    names = _Names(conn, directory, entries)
    for item in kept:
        item["name"] = names.of(item["table"], item["key"])


class _Names:
    def __init__(self, conn: sqlite3.Connection, directory: Path, entries: list[dict]) -> None:
        self.conn = conn
        self.directory = directory
        self.rows: dict[tuple, dict] = {}  # 记录里的行，键是 (表, 主键值...)，值还是 SQL 字面量
        self.files: dict[str, str] = {}  # 章 id -> 记录里最后一份非空的章文件全文
        for e in entries:
            if e["op"] == "f":
                if text := e["new"] or e["old"]:
                    self.files.setdefault(Path(e["key"]).stem, text)
            else:
                key = (e["tbl"], *(v.strip("'") for v in e["key"].values()))
                self.rows.setdefault(key, e["new"] or e["old"])

    def of(self, table: str, key: dict) -> str:
        if table == "flow":
            kind, _, volume = key["thread_id"].partition(":")[2].partition(":")
            return self.of("volumes", {"id": volume}) if kind == "volume" else "世界观"
        if table == "author_marks":
            kind, _, obj_id = key["ref"].partition(":")
            return self.of(_REF_TABLES[kind], {"id": obj_id}) if kind in _REF_TABLES else ""
        row = self._row(table, key)
        if row is None:
            return ""
        if table == "chapters":
            return self._chapter(key["id"], row)
        if table == "cards":
            from novel_platform.storage.mdsections import card_title

            return _short(card_title(row["body"] or ""))
        if table == "volumes":
            # timeline 经 novels、db 依赖 turns，顶部导入会成环
            from novel_platform.storage.timeline import volume_label

            return volume_label(row["name"])
        if table in _NAME_COLUMNS:
            return _short(row[_NAME_COLUMNS[table]])
        if table in _OWNED:
            owners, column = _OWNED[table]
            parts = [self.of(other, {"id": row[ref]}) for ref, other in owners]
            parts.append(_short(row[column]) if column else "")
            return " · ".join(p for p in parts if p)
        return ""

    def _chapter(self, chapter_id: str, row: dict) -> str:
        # chapterstore 经 novels、db 依赖 turns，顶部导入会成环
        from novel_platform.storage.chapterstore import parse_chapter_text

        path = self.directory / "chapters" / f"{chapter_id}.md"
        text = path.read_text(encoding="utf-8") if path.is_file() else self.files.get(chapter_id, "")
        title = parse_chapter_text(text)[0]
        card = self.of("cards", {"id": row["card_id"]})
        name = f"第 {row['position']} 章" + (f" · {title}" if title else "")
        return f"{name}（{card}）" if card else name

    def _row(self, table: str, key: dict) -> dict | None:
        where = " AND ".join(f'"{c}" = ?' for c in key)
        cursor = self.conn.execute(f'SELECT * FROM "{table}" WHERE {where}', list(key.values()))
        if found := cursor.fetchone():
            return dict(zip((d[0] for d in cursor.description), found))
        logged = self.rows.get((table, *key.values()))
        if logged is None:
            return None
        return {c: self.conn.execute(f"SELECT {v}").fetchone()[0] for c, v in logged.items()}


def _short(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= _SNIPPET else text[:_SNIPPET] + "…"
