"""撤销、退回的清单里，每一项叫什么：作者认得出的章号和标题、卡名、设定名、线名等。

行还在库里就按现在的样子起名；已经不在了，按退回记录里最后记下的样子。
"""

import sqlite3
from collections.abc import Callable
from pathlib import PurePosixPath

from novel_platform.storage import mdsections
from novel_platform.storage.filewrites import FileWrites

_SNIPPET = 20
# 每张表给作者看的叫法；清单里每一项的 label
LABELS = {
    "books": "书的信息", "volumes": "卷", "cards": "故事卡", "chapters": "章", 
    "lines": "线", "seeds": "伏笔",
    "author_marks": "作者标记",
    "kinds": "设定的种类", "entries": "设定", "entry_rules": "设定里的规则", "characters": "人物",
    "person_items": "人物的能力、资源或关系", "setting_changes": "设定的变化",
    "stages": "阶段", "steps": "路线图上的", "step_chapters": "写在哪一章", "step_changes": "一件事带来的变化",
    "step_uses": "一件事用到的东西", "step_lines": "一件事碰上的线", "issues": "问题", "volume_cells": "卷纲", "volume_debts": "读者盼着的事",
    "forms": "正在问的事", "form_slots": "问的一格", "author_notes": "作者说过的话",
    "opening_steps": "开书走到哪一步", "reworks": "改好的正文",
}  # fmt: skip
# 自己带名字的表：表 -> 名字那一列
_NAME_COLUMNS = {
    "books": "title",
    "lines": "name",
    "seeds": "what",
    "kinds": "name",
    "entries": "name",
    "entry_rules": "text",
    "characters": "name",
    "form_slots": "title",
    "author_notes": "words",
    "stages": "name",
    "issues": "text",
    "volume_debts": "text",
}
# 名字要带上所属对象的表：表 -> [(指向对象的列, 对象的表)]，和自己这一列
_OWNED = {
    "person_items": ([("person_id", "characters"), ("to_person_id", "characters")], "name"),
    "setting_changes": (
        [("entry_id", "entries"), ("rule_id", "entry_rules"), ("person_id", "characters"), ("item_id", "person_items")],
        None,
    ),
    "step_chapters": ([("step_id", "steps"), ("chapter_id", "chapters")], None),
    "step_changes": ([("step_id", "steps")], "name"),
    "step_uses": ([("step_id", "steps")], None),
    "step_lines": ([("step_id", "steps"), ("line_id", "lines")], None),
    "volume_cells": ([("volume_id", "volumes")], None),
}
_REF_TABLES = {
    "entry": "entries",
    "person": "characters",
    "item": "person_items",
    "volume": "volumes",
    "stage": "stages",
    "step": "steps",
    "card": "cards",
    "chapter": "chapters",
    "line": "lines",
    "seed": "seeds",
}


def add_names(
    conn: sqlite3.Connection, files: FileWrites, kept: list[dict], entries: list[dict], number: Callable[[str], int]
) -> None:
    """给 kept 的每一项加上 label 和 name（认不出是空串），带 by 的换成"故事卡「夜奔」"这样的话。conn 是 book.db，entries 是这次看过的记录（新的在前），number 见 restore.named。"""
    names = _Names(conn, files, entries, number)
    for item in kept:
        item["label"], item["name"] = label(item["table"]), names.of(item["table"], item["key"])
        if item["table"] == "steps" and not item["name"]:
            item["label"] = "路线图上的一件事"
        if by := item.get("by"):
            name = names.of(by["table"], by["key"])
            item["by"] = f"{label(by['table'])}「{name}」" if name else label(by["table"])


def label(table: str) -> str:
    return LABELS.get(table, "书里的内容")


def row_of(ref: str) -> tuple[str, dict] | None:
    """引用指的是哪张表的哪一行；说不清是 None。"""
    kind, _, obj_id = ref.partition(":")
    return (_REF_TABLES[kind], {"id": obj_id}) if kind in _REF_TABLES else None


class _Names:
    def __init__(
        self, conn: sqlite3.Connection, files: FileWrites, entries: list[dict], number: Callable[[str], int]
    ) -> None:
        self.conn = conn
        self.number = number
        self.book_files = files
        self.rows: dict[tuple, dict] = {}  # 记录里的行，键是 (表, 主键值...)，值还是 SQL 字面量
        self.files: dict[str, str] = {}  # 章 id -> 记录里最后一份非空的章文件全文
        for e in entries:
            if e["op"] == "f":
                if text := e["new"] or e["old"]:
                    self.files.setdefault(PurePosixPath(e["key"]).stem, text)
            else:
                key = (e["tbl"], *(v.strip("'") for v in e["key"].values()))
                self.rows.setdefault(key, e["new"] or e["old"])

    def of(self, table: str, key: dict) -> str:
        if table == "author_marks":
            row = row_of(key["ref"])
            return self.of(*row) if row else ""
        row = self._row(table, key)
        if table == "chapters":
            return self._chapter(key["id"], row)
        if row is None:
            return ""
        if table == "cards":
            return _short(mdsections.card_title(row["body"] or ""))
        if table == "steps":
            return _short(row["event"] or row["choice"])
        if table == "volumes":
            return mdsections.volume_label(row["name"])
        if table in _NAME_COLUMNS:
            return _short(row[_NAME_COLUMNS[table]])
        if table in _OWNED:
            owners, column = _OWNED[table]
            parts = [self.of(other, {"id": row[ref]}) for ref, other in owners]
            parts.append(_short(row[column]) if column else "")
            return " · ".join(p for p in parts if p)
        return ""

    def _chapter(self, chapter_id: str, row: dict | None) -> str:
        if row is None:  # 章删了，这次改动又只动过它的正文：只剩正文里的标题
            return _short(mdsections.parse_chapter_text(self.files.get(chapter_id, ""))[0])
        title = _short(row["title"])
        card = self.of("cards", {"id": row["card_id"]})
        name = f"第 {self.number(chapter_id) or row['position']} 章" + (f" · {title}" if title else "")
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
