"""书的升级步：每一步把 book.db 的结构从上一版改到下一版，只在旧书第一次打开时跑一次。怎么跑（备份、事务、检查）在 db.py。

写一步的规矩。拿到的是关了外键、已经在事务里的 sqlite3 连接：
- 只用 conn.execute 手写 SQL，不引用模型类：模型以后还会变，旧的升级步要一直跑得出当年的结果。
- 不提交、不回滚，不用 executescript（它会先提交）：整次升级是一个事务，出错才能整个退回。写了会被拦下报错。
- 搬数据（INSERT … SELECT）两边都写明列名，不写 SELECT *：老书是一版版升上来的，列的先后和新库不一样。
- 建出来的表要和模型建的一致：新库不跑升级步，直接按模型建。
- 动了会记改动的表就清空 turn_log：里面存的是整行，列对不上就还原不了。
"""

import sqlite3
from bisect import bisect_left
from collections.abc import Callable

# ---- 27 → 28 ----

_BEAT_TEXTS = (
    ("who", "谁"),
    ("place", "地点"),
    ("conflict", "冲突"),
    ("outcome", "结果"),
    ("change", "主角变化"),
    ("plant", "埋下"),
    ("why", "理由"),
    ("note", "备注"),
)


def _item(number: int, text: str) -> str:
    """编号列表里的一项：文字里的换行保留，后面几行缩进，仍算这一项。"""
    mark = f"{number}. "
    return mark + text.replace("\n", "\n" + " " * len(mark))


def _beats_as_text(conn: sqlite3.Connection, volume_id: str) -> str:
    """这一卷的节拍写成编号列表，一个节拍一项；没有是空串。AI 提的、作者没采纳的（state 为 pending）不写。"""
    columns = ", ".join(f'beats."{column}"' for column, _ in _BEAT_TEXTS)
    beats = conn.execute(
        f"SELECT beats.goal, lines.name, seeds.what, cards.body, {columns} FROM beats"
        " LEFT JOIN lines ON lines.id = beats.line_id"
        " LEFT JOIN seeds ON seeds.id = beats.close_seed_id"
        " LEFT JOIN cards ON cards.id = beats.card_id"
        " WHERE beats.volume_id = ? AND beats.state = '' ORDER BY beats.position, beats.rowid",
        (volume_id,),
    ).fetchall()
    texts = []
    for goal, line, seed, card, *fields in beats:
        title = next((x.strip().lstrip("#") for x in (card or "").splitlines() if x.strip()), "")
        labels = [label for _, label in _BEAT_TEXTS]
        parts = [*zip(labels, fields), ("线", line), ("收伏笔", seed), ("故事卡", title)]
        shown = [goal.strip(), *(f"{label}：{value.strip()}" for label, value in parts if (value or "").strip())]
        texts.append("；".join(x for x in shown if x))
    return "\n".join(_item(n, text) for n, text in enumerate(filter(None, texts), 1))


_RETIRED_COLUMNS = {
    "books": ("review_on",),
    "volumes": ("outline_directions", "outline_proposal", "steps_done"),
    "cards": ("status", "was_merged", "directions", "released_beats"),
    "chat_sessions": ("deduce",),
}


def _drop_retired(conn: sqlite3.Connection) -> None:
    """去掉作废的功能留下的表和列。节拍表是作者写的内容，先接到那一卷卷纲的末尾再删表。"""
    for volume_id, outline in conn.execute("SELECT id, outline FROM volumes").fetchall():
        if text := _beats_as_text(conn, volume_id):
            joined = f"{outline.rstrip()}\n\n## 旧的节拍表\n\n{text}\n".lstrip()
            conn.execute("UPDATE volumes SET outline = ? WHERE id = ?", (joined, volume_id))
    conn.execute("DROP TABLE beats")
    for table, columns in _RETIRED_COLUMNS.items():
        for column in columns:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.execute("DELETE FROM turn_log")


# ---- 28 → 29 ----

# 新的 cards 表：volume_id 可以空、删卷不再连带删卡、没有 slot。列和模型一致
_CARDS_29 = """CREATE TABLE cards_new (
    id TEXT NOT NULL,
    volume_id TEXT,
    position INTEGER NOT NULL,
    source TEXT NOT NULL,
    created TEXT NOT NULL,
    body TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    endpoint TEXT DEFAULT '' NOT NULL,
    pending TEXT DEFAULT '' NOT NULL,
    entered BOOLEAN DEFAULT '0' NOT NULL,
    snapshot JSON,
    ai_touched BOOLEAN DEFAULT '0' NOT NULL,
    planned_resources JSON DEFAULT '[]' NOT NULL,
    idea TEXT DEFAULT '' NOT NULL,
    people JSON DEFAULT '[]' NOT NULL,
    attached_lines JSON DEFAULT '[]' NOT NULL,
    questions JSON DEFAULT '[]' NOT NULL,
    touched JSON DEFAULT '[]' NOT NULL,
    candidate_lines JSON DEFAULT '[]' NOT NULL,
    planned_at TEXT DEFAULT '' NOT NULL,
    rejected_lines JSON DEFAULT '[]' NOT NULL,
    planned_inputs TEXT DEFAULT '' NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(volume_id) REFERENCES volumes (id) ON DELETE RESTRICT
)"""
_CARD_COLUMNS = (
    "id, volume_id, position, source, created, body, updated_at, endpoint, pending, entered, snapshot, ai_touched,"
    " planned_resources, idea, people, attached_lines, questions, touched, candidate_lines, planned_at,"
    " rejected_lines, planned_inputs"
)


def _book_chapter_numbers(conn: sqlite3.Connection) -> list[tuple[int, int, int]]:
    """全书占章号的章原来的位置 (卷号, 卡号, 章号)，从小到大；下标加 1 就是全书第几章。
    被拒绝的卡、还没采纳的新建议卡里的章不占章号。"""
    return sorted(
        conn.execute(
            "SELECT volumes.position, cards.position, chapters.position FROM chapters"
            " JOIN cards ON cards.id = chapters.card_id JOIN volumes ON volumes.id = cards.volume_id"
            " WHERE cards.pending NOT IN ('new', 'rejected')"
        ).fetchall()
    )


def _one_chapter_number(conn: sqlite3.Connection, table: str, numbers: list[tuple[int, int, int]]) -> None:
    """线记录、伏笔上存的位置快照 (vol_no, card_no, chap_no) 换成一个数 book_chapter：那一章是全书第几章。
    没挂在章上的（chap_no 为 0）是 0。快照只在章被删以后用，章还在时位置一律现算。"""
    conn.execute(f"ALTER TABLE {table} ADD COLUMN book_chapter INTEGER DEFAULT '0' NOT NULL")
    rows = conn.execute(f"SELECT id, vol_no, card_no, chap_no FROM {table} WHERE chap_no > 0").fetchall()
    for row_id, *place in rows:
        number = bisect_left(numbers, tuple(place)) + 1
        conn.execute(f"UPDATE {table} SET book_chapter = ? WHERE id = ?", (number, row_id))
    for column in ("vol_no", "card_no", "chap_no"):
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")


def _cards_without_volume(conn: sqlite3.Connection) -> None:
    """故事卡可以不属于任何卷。SQLite 去不掉 NOT NULL，cards 表只能重建：建新表、搬数据、删旧表、新表改名
    （反过来先把旧表改名，chapters 等表的外键会跟着指到旧表名上）。卡原来在哪一卷、排第几都不变。
    顺带去掉没人读的 books.last_position。"""
    numbers = _book_chapter_numbers(conn)
    for table in ("line_records", "seeds"):
        _one_chapter_number(conn, table, numbers)
    conn.execute(_CARDS_29)
    conn.execute(f"INSERT INTO cards_new ({_CARD_COLUMNS}) SELECT {_CARD_COLUMNS} FROM cards")
    conn.execute("DROP TABLE cards")
    conn.execute("ALTER TABLE cards_new RENAME TO cards")
    conn.execute("CREATE INDEX ix_cards_volume_position ON cards (volume_id, position)")
    conn.execute("ALTER TABLE books DROP COLUMN last_position")  # 上次停在哪个页面：没有地方读它了
    conn.execute("DELETE FROM turn_log")


# STEPS[n] 从 27 + n 升到下一版；每加一条，新库的版本号随之变化，不需要别的登记
STEPS: list[Callable[[sqlite3.Connection], None]] = [_drop_retired, _cards_without_volume]
