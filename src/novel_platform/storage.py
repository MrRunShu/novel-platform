"""所有数据库访问都在这里：一本小说一个目录，目录里两个 SQLite 文件；书名、设定、主要人物、事实和章节的读写。别的模块不接触路径和 SQL。

  novel.db        书名、设定、主要人物、事实、章节
  checkpoints.db  LangGraph 的断点（生成流程暂停/崩溃后从这里恢复）

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
断点库为什么和 novel.db 分成两个文件？checkpointer 的 setup() 会把所在库切成 WAL，
还会在拿到的连接上自己 commit，不该碰故事数据。放在小说目录里，删一本小说 = 删一个目录。
"""

import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from novel_platform.errors import InvalidInput, NotFound

_SECTIONS = ("setting", "characters")  # 存在 meta 里的两段自由文本，名字也是 API 路径里的名字
_ID = re.compile(r"[0-9a-f]{32}")  # uuid4().hex 的形状：斜杠、点、盘符、大写都进不来

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- title、setting、characters、created_at
-- confirmed=0 是 Agent 提出的候选，人确认后才变 1；只有 confirmed=1 的进入后续章节的上下文
CREATE TABLE facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_no INTEGER NOT NULL,
    text TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0 CHECK (confirmed IN (0, 1))
);
CREATE TABLE chapters (no INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dir(root: Path, novel_id: str) -> Path:
    """根目录 + id -> 小说目录。id 必须是 32 位小写十六进制：这是唯一的输入校验，挡住 ../ 之类的路径。"""
    if not isinstance(novel_id, str) or not _ID.fullmatch(novel_id):
        raise InvalidInput(f"非法的 novel_id: {novel_id!r}")
    return root / novel_id


def _connect(path: Path, rows: bool) -> sqlite3.Connection:
    # check_same_thread=False：LangGraph 可能在别的线程里跑节点；同一时刻只有一个线程在用它。
    conn = sqlite3.connect(path, check_same_thread=False)
    if rows:
        conn.row_factory = sqlite3.Row  # 按列名取值
        conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create(root: Path, title: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    novel_id = uuid.uuid4().hex  # id 由我们生成，不收外部传入
    d = _dir(root, novel_id)
    d.mkdir()
    conn = _connect(d / "novel.db", rows=True)
    try:
        conn.executescript(_SCHEMA)
        with conn:
            conn.executemany(
                "INSERT INTO meta VALUES (?, ?)",
                [("title", title), ("setting", ""), ("characters", ""), ("created_at", _now())],
            )
    finally:
        conn.close()
    return novel_id


def _open(root: Path, novel_id: str, name: str, rows: bool) -> sqlite3.Connection:
    d = _dir(root, novel_id)
    # novel.db 必须已存在：sqlite3.connect 对不存在的文件会静默新建，打错 id 就会得到一本空小说。
    if not (d / "novel.db").is_file():
        raise NotFound(f"小说 {novel_id}")
    return _connect(d / name, rows)


@contextmanager
def novel(root: Path, novel_id: str):
    """打开这本小说的故事库（novel.db），用完关闭。"""
    conn = _open(root, novel_id, "novel.db", rows=True)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def checkpoints(root: Path, novel_id: str):
    """打开这本小说的断点库（checkpoints.db），给 LangGraph 的 SqliteSaver 用。"""
    conn = _open(root, novel_id, "checkpoints.db", rows=False)
    try:
        yield conn
    finally:
        conn.close()


def list_all(root: Path) -> list[dict]:
    out = []
    for entry in root.iterdir() if root.is_dir() else []:
        if not _ID.fullmatch(entry.name):
            continue
        try:
            with novel(root, entry.name) as db:
                meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
        except (NotFound, sqlite3.DatabaseError):  # 缺文件或损坏的库都跳过，不能让整个列表失败
            continue  # 一个有问题的目录不能让整个列表失败
        out.append({"novel_id": entry.name, "title": meta.get("title", ""), "created_at": meta.get("created_at", "")})
    return sorted(out, key=lambda n: n["created_at"])


# ---- 读写故事状态和章节（每个写函数一个事务：with db） ----


def snapshot(db) -> dict:
    meta = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM meta")}
    return {
        "title": meta.get("title", ""),
        "setting": meta.get("setting", ""),
        "characters": meta.get("characters", ""),
        "facts": [
            {**dict(r), "confirmed": bool(r["confirmed"])}
            for r in db.execute("SELECT id, chapter_no, text, confirmed FROM facts ORDER BY chapter_no, id")
        ],
    }


def set_section(db, name: str, body: str) -> None:
    if name not in _SECTIONS:  # 名字来自网络请求，不能让它写别的键（比如 title）
        raise InvalidInput(f"不认识的段落名: {name!r}")
    with db:
        db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (name, body))


def add_fact(db, chapter_no: int, text: str, confirmed: bool = False) -> dict:
    with db:
        cur = db.execute(
            "INSERT INTO facts (chapter_no, text, confirmed) VALUES (?, ?, ?)", (chapter_no, text, int(confirmed))
        )
    return {"id": cur.lastrowid, "chapter_no": chapter_no, "text": text, "confirmed": confirmed}


def confirm_facts(db, fact_ids: list[int]) -> None:
    with db:
        for fid in fact_ids:
            if db.execute("UPDATE facts SET confirmed = 1 WHERE id = ?", (fid,)).rowcount == 0:
                raise NotFound(f"事实 {fid}")


def delete_fact(db, fact_id: int) -> None:
    with db:
        if db.execute("DELETE FROM facts WHERE id = ?", (fact_id,)).rowcount == 0:
            raise NotFound(f"事实 {fact_id}")


def next_chapter_no(db) -> int:
    return db.execute("SELECT COALESCE(MAX(no), 0) + 1 FROM chapters").fetchone()[0]


def add_chapter_with_facts(db, title: str, body: str, facts: list) -> dict:
    """章节和它的新事实（[(文本, 是否已确认)]）放在同一个事务：不会留下"有章节没事实"的中间状态。"""
    created = _now()
    with db:
        # 章号在 INSERT 里用子查询算：取最大值 + 1 和插入是同一条语句
        no = db.execute(
            "INSERT INTO chapters (no, title, body, created_at) "
            "VALUES ((SELECT COALESCE(MAX(no), 0) + 1 FROM chapters), ?, ?, ?)",
            (title, body, created),
        ).lastrowid
        db.executemany(
            "INSERT INTO facts (chapter_no, text, confirmed) VALUES (?, ?, ?)", [(no, t, int(c)) for t, c in facts]
        )
    return {"no": no, "title": title, "body": body, "created_at": created}


def get_chapter(db, no: int) -> dict:
    row = db.execute("SELECT no, title, body, created_at FROM chapters WHERE no = ?", (no,)).fetchone()
    if row is None:
        raise NotFound(f"章节 {no}")
    return dict(row)


def last_chapter(db) -> Optional[dict]:
    row = db.execute("SELECT no, title, body, created_at FROM chapters ORDER BY no DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def list_chapters(db) -> list[dict]:
    return [dict(r) for r in db.execute("SELECT no, title, created_at FROM chapters ORDER BY no")]

