"""每本书一个 SQLite 库（<书目录>/book.db），SQLAlchemy 2.0 ORM。不依赖 storage 里别的模块；
书存不存在由 novels.session 先查。

写事务一开始就拿写锁（BEGIN IMMEDIATE）：先读后写的操作（取下一个序号、重排顺序）才不会和别的线程交叉。
"""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from novel_platform.storage.models import AuthorMarks, Base, Book, Doc, Faction, Person, SchemaInfo, SeenChapter, Shift

DB_FILE = "book.db"
_BUSY_SECONDS = 30  # 别的线程在写时最多等这么久


def _add_doc_tables(conn: Connection) -> None:
    """1 -> 2：设定、派系、人物进库。"""
    Base.metadata.create_all(conn, tables=[Doc.__table__, Faction.__table__, Person.__table__])


def _add_book_state_tables(conn: Connection) -> None:
    """2 -> 3：书本身、作者标记、看过的章进库。"""
    Base.metadata.create_all(conn, tables=[Book.__table__, AuthorMarks.__table__, SeenChapter.__table__])


def _add_last_opened(conn: Connection) -> None:
    """3 -> 4：书架按最近打开排。旧书的初值取记过的"上次位置"时间，没有就用创建时间。
    2 -> 3 用的是当前模型建表，新建出来的 books 表已经带这一列，所以先看有没有。"""
    columns = {c["name"] for c in inspect(conn).get_columns(Book.__tablename__)}
    if "last_opened" not in columns:
        conn.exec_driver_sql("ALTER TABLE books ADD COLUMN last_opened TEXT")
    conn.exec_driver_sql(
        "UPDATE books SET last_opened = COALESCE(json_extract(last_position, '$.time'), NULLIF(created, '')) "
        "WHERE last_opened IS NULL"
    )


# 4 -> 5 新增的列：(表, 列, 定义)。定义里的默认值保证旧行读出来是 ''／'[]'，不是 None
_CHAPTER_PLAN_COLUMNS = (
    ("cards", "endpoint", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "task", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "end_state", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "needs", "JSON NOT NULL DEFAULT '[]'"),
    ("chapters", "withheld", "JSON NOT NULL DEFAULT '[]'"),
    ("chapters", "summary", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "check", "JSON"),
    ("chapters", "bundle", "JSON"),
)


def _add_chapter_plan(conn: Connection) -> None:
    """4 -> 5：卡的终点、章的计划字段、变化表。先看列在不在，和别的升级一样容忍"表是按当前模型建的"。"""
    inspector = inspect(conn)
    for table, column, definition in _CHAPTER_PLAN_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')
    Base.metadata.create_all(conn, tables=[Shift.__table__])


# _UPGRADES[n] 把结构从版本 n+1 升到 n+2；每加一条，新库的版本号随之变化，不需要别的登记
_UPGRADES: list[Callable[[Connection], None]] = [
    _add_doc_tables,
    _add_book_state_tables,
    _add_last_opened,
    _add_chapter_plan,
]

_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def _db_path(root: Path, novel_id: str) -> Path:
    return Path(root) / novel_id / DB_FILE


def _make_engine(path: Path) -> Engine:
    engine = create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False, "timeout": _BUSY_SECONDS}
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):
        dbapi_conn.isolation_level = None  # 事务由下面的 begin 事件自己开，驱动不要偷偷开
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def ensure_schema(engine: Engine) -> None:
    """新库一次建全并写当前版本号；旧库按 _UPGRADES 逐版升级，升级函数自己建新表。"""
    latest = len(_UPGRADES) + 1
    with engine.begin() as conn:
        version = conn.scalar(select(SchemaInfo.version)) if inspect(conn).has_table(SchemaInfo.__tablename__) else None
        if version is None:
            Base.metadata.create_all(conn)
            conn.execute(SchemaInfo.__table__.insert().values(version=latest))
            return
        for upgrade in _UPGRADES[version - 1 :]:
            upgrade(conn)
        if version < latest:
            conn.execute(SchemaInfo.__table__.update().values(version=latest))


def engine_for(root: Path, novel_id: str) -> Engine:
    """这本书的引擎，进程内只建一个；库文件不存在就建出空库。"""
    path = _db_path(root, novel_id)
    key = str(path)
    with _lock:
        engine = _engines.get(key)
        if engine is None:
            engine = _make_engine(path)
            try:
                ensure_schema(engine)
            except BaseException:
                engine.dispose()  # 不是库文件（或升级失败）：别留着连接占住文件
                raise
            _engines[key] = engine
        return engine


@contextmanager
def session(root: Path, novel_id: str) -> Iterator[Session]:
    """一次调用一个 Session：成功提交，抛异常回滚。"""
    with sessionmaker(engine_for(root, novel_id), expire_on_commit=False).begin() as s:
        yield s


def dispose(root: Path, novel_id: str) -> None:
    """放掉这本书的连接。Windows 上连接还开着，库文件删不掉。"""
    with _lock:
        engine = _engines.pop(str(_db_path(root, novel_id)), None)
    if engine is not None:
        engine.dispose()
