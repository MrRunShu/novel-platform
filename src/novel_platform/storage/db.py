"""每本书一个 SQLite 库（<书目录>/book.db），SQLAlchemy 2.0 ORM。storage 里只依赖 models、升级步，
给连接装触发器的 changelog 和收拾没写完的文件的 filewrites；书存不存在由 novels.session 先查。

写事务一开始就拿写锁（BEGIN IMMEDIATE）：先读后写的操作（取下一个序号、重排顺序）才不会和别的线程交叉。

库的结构有版本号。一本书在进程里第一次被打开时对一次版本：版本落后的先备份再升级；
版本对不上的（太旧、太新）、坏的、空的报 BookVersionError，不碰文件。新库只由 create 建。
"""

import logging
import shutil
import sqlite3
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from novel_platform.errors import BookVersionError
from novel_platform.storage import changelog, filewrites, upgrades
from novel_platform.storage.files import file_lock
from novel_platform.storage.models import Base, SchemaInfo

DB_FILE = "book.db"
_BUSY_SECONDS = 30  # 别的线程、别的进程在写时最多等这么久
BASE_VERSION = 32  # 低于它的是旧版软件的书，不搬过来，只在书架上列出来。之后的升级步在 upgrades.STEPS

_log = logging.getLogger(__name__)
_engines: dict[str, Engine] = {}
_lock = threading.Lock()
_open: ContextVar[Connection | None] = ContextVar("transaction", default=None)  # transaction 正开着的连接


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


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=_BUSY_SECONDS)


@contextmanager
def _peek(path: Path) -> Iterator[sqlite3.Connection]:
    """看一眼库里有什么，这个文件夹里什么都不动、也不多出文件：不归现在的软件管的书，一个字节都不能变。
    普通的只读打开会留下 -wal、-shm，所以用 immutable；它看不到还在 -wal 里的写入，有那样的写入就抄一份到别处再看。"""
    wal = path.with_name(f"{path.name}-wal")
    with tempfile.TemporaryDirectory() if wal.is_file() and wal.stat().st_size else nullcontext() as elsewhere:
        if elsewhere:
            shutil.copyfile(wal, Path(elsewhere) / wal.name)
            path = Path(shutil.copyfile(path, Path(elsewhere) / path.name))
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?{'mode=rw' if elsewhere else 'immutable=1'}", uri=True)
        try:
            yield conn
        finally:
            conn.close()


_BROKEN = "这本书的库坏了，打不开。书没有被改动。"


def _stored_version(path: Path) -> int:
    """库里记的版本。库坏了、是空的、缺了书或版本号的，都不能当新库建，也不知道照哪一版升级：拒绝打开。"""
    try:
        with _peek(path) as conn:
            tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            version = conn.execute("SELECT version FROM schema_info").fetchone() if "schema_info" in tables else None
            has_book = "books" in tables and conn.execute("SELECT 1 FROM books").fetchone()
    except sqlite3.DatabaseError as exc:
        raise BookVersionError(_BROKEN) from exc
    if version is None:
        raise BookVersionError("这本书的库是空的，或者没有记版本号，现在的软件不打开它。书没有被改动。")
    if not has_book and version[0] >= BASE_VERSION:
        raise BookVersionError("这本书的库里没有书的信息，打不开。书没有被改动。")
    return version[0]


def peek_title(root: Path, novel_id: str) -> str:
    """打不开的书叫什么；没起名、读不出来是空串。"""
    try:
        with _peek(_db_path(root, novel_id)) as conn:
            return conn.execute("SELECT title FROM books").fetchone()[0]
    except (sqlite3.Error, OSError, TypeError):  # TypeError：库里没有书那一行
        return ""


def create(root: Path, novel_id: str, first_rows: Callable[[Session], None]) -> None:
    """建一本新书的库：按当前模型一次建全，写上版本号，再由 first_rows 放进书那一行和开头就有的东西。只有 novels.create 用它，别处遇到没有库的一律不建。"""
    engine = _make_engine(_db_path(root, novel_id))
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as s, s.begin():
            s.add(SchemaInfo(version=BASE_VERSION + len(upgrades.STEPS)))
            first_rows(s)
    finally:
        engine.dispose()


def _discard(file: Path) -> None:
    """删掉一份用不上的备份。删不掉只记一笔：调用方正在报别的错，不能被这里的错盖住。"""
    try:
        file.unlink(missing_ok=True)
    except OSError:
        _log.warning("没用的备份删不掉：%s", file, exc_info=True)


def _backup(path: Path, version: int) -> Path:
    """在书旁边存一份 book.v<版本>.db，返回它的路径。已有同名的就往后排号（book.v30.2.db），旧备份一份不丢。
    用 SQLite 的 backup 接口：库是 WAL 模式，直接复制文件会漏掉还在 -wal 里的写入。"""
    target = path.with_name(f"{path.stem}.v{version}.db")
    number = 1
    while target.exists():
        number += 1
        target = path.with_name(f"{path.stem}.v{version}.{number}.db")
    partial = target.with_name(f"{target.name}.part")  # 先写到别的名字：存到一半断掉，不会留下一份看着像备份的残件
    try:
        partial.unlink(missing_ok=True)
        source, copy = _read_only(path), sqlite3.connect(partial)
        try:
            source.backup(copy)
        finally:
            source.close()
            copy.close()
        partial.rename(target)
    except BaseException:
        _discard(partial)
        raise
    return target


def _dangling(conn: sqlite3.Connection) -> Counter:
    """悬空外键的行数，按 (子表, 父表) 计：这些行指向的父对象不存在。"""
    return Counter((child, parent) for child, _rowid, parent, _fk in conn.execute("PRAGMA foreign_key_check"))


def _no_transaction_control(action: int, *_details) -> int:
    """升级步跑着的时候装在连接上：BEGIN、COMMIT、ROLLBACK 一律不许（executescript 也会先提交），别的放行。"""
    return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_TRANSACTION else sqlite3.SQLITE_OK


def _anything(*_details) -> int:
    return sqlite3.SQLITE_OK


def _upgrade(path: Path, latest: int) -> None:
    """把库升到 latest。先备份；所有升级步在一个事务里，没有多出悬空外键才提交；提交之前出错整个退回，书不变。

    用自己的连接，不用引擎的：重建表（SQLite 去不掉 NOT NULL，只能建新表、搬数据、删旧表）时外键必须关着，
    否则删旧表会把子表的行级联删光；而外键只能在事务开始之前关，引擎的连接一连上就开了。"""
    conn = sqlite3.connect(path, timeout=_BUSY_SECONDS, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")  # 写锁：另一个进程同时打开这本书，会等在这一句
        version = conn.execute("SELECT version FROM schema_info").fetchone()[0]
        if version >= latest:  # 等锁的时候，别的进程已经升完了
            return
        what = f"这本书从第 {version} 版升级到第 {latest} 版"
        backup, doing = None, "存备份"
        try:
            backup = _backup(path, version)
            doing = "改库的结构"
            before = _dangling(conn)  # 升级前就悬空的不算这次的错，否则这本书永远升不上去
            conn.set_authorizer(_no_transaction_control)
            try:
                for step in upgrades.STEPS[version - BASE_VERSION :]:
                    step(conn)
            finally:
                conn.set_authorizer(_anything)  # Python 3.10 不能传 None 来撤掉
            doing = "检查外键"
            worse = {pair: n for pair, n in _dangling(conn).items() if n > before[pair]}
            if worse:
                found = "、".join(f"{child} 指向 {parent} 的 {n} 行" for (child, parent), n in sorted(worse.items()))
                raise RuntimeError(f"升级后多出指向不存在对象的行：{found}")
            conn.execute("UPDATE schema_info SET version = ?", (latest,))
        except Exception as exc:
            # 还没提交：退回后书和升级前一样。磁盘写满之类的错 SQLite 会自己把事务退掉，那时已经不在事务里
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            if backup is not None:
                _discard(backup)  # 这份备份没有用；留着的话每打开一次就多一份
            raise BookVersionError(f"{what}，{doing}时出错：{exc}。书没有被改动。") from exc
        try:
            conn.execute("COMMIT")
        except sqlite3.Error as exc:  # 提交到一半出错，说不准落没落盘：备份留着
            raise BookVersionError(
                f"{what}，最后保存时出错：{exc}。升级前的样子存在书目录里的 {backup.name}。"
            ) from exc
    finally:
        conn.close()


def _bring_up_to_date(path: Path) -> None:
    latest = BASE_VERSION + len(upgrades.STEPS)
    version = _stored_version(path)
    if version < BASE_VERSION:
        raise BookVersionError("这是旧版的书，请用旧版软件打开")
    if version > latest:
        raise BookVersionError(
            f"这本书是更新的软件存的（第 {version} 版），现在的软件只认到第 {latest} 版。"
            "请用新版软件打开。书没有被改动。"
        )
    if version < latest:
        _upgrade(path, latest)


def engine_for(root: Path, novel_id: str) -> Engine:
    """这本书的引擎，进程内只建一个；版本落后就先升级，不建库。
    库坏了、版本对不上、升级失败抛 BookVersionError，不留引擎。"""
    path = _db_path(root, novel_id)
    key = str(path)
    if engine := _engines.get(key):
        return engine
    # 两个线程同时第一次打开同一本书，后到的等前一个收拾完。收拾文件要用 file_lock，
    # 而拿着 file_lock 的线程也会来开书：所以先拿它再拿 _lock，反过来会互相等死
    with file_lock, _lock:
        engine = _engines.get(key)
        if engine is None:
            _bring_up_to_date(path)
            engine = _make_engine(path)
            with engine.begin() as conn:  # 上次写到一半断了：别的代码读到这本书之前先收拾好
                filewrites.settle(path.parent, conn.connection.driver_connection)
            engine.dispose()  # 这个连接还没装触发器，不能留在池里
            # 触发器只能给已有的表装，所以排在建表、升级之后
            event.listen(engine, "connect", lambda dbapi_conn, _record: changelog.arm(dbapi_conn))
            _engines[key] = engine
        return engine


@contextmanager
def session(root: Path, novel_id: str) -> Iterator[Session]:
    """一次调用一个 Session：成功提交，抛异常回滚。用到一半才发现库坏了，也报 BookVersionError。
    在 transaction 里面时并进那个事务，出错只退回自己这一次。"""
    engine = engine_for(root, novel_id)
    outer = _open.get()
    bind = outer if outer is not None and outer.engine is engine else engine
    make = sessionmaker(bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    try:
        with make.begin() as s:
            yield s
    except DatabaseError as exc:
        if "malformed" in str(exc.orig) or "not a database" in str(exc.orig):
            raise BookVersionError(_BROKEN) from exc
        raise


@contextmanager
def transaction(root: Path, novel_id: str) -> Iterator[Connection]:
    """里面对这本书的每一次 session 都落在这一个事务里。只给 novels.session_with_files 用。"""
    with engine_for(root, novel_id).begin() as conn:
        token = _open.set(conn)
        try:
            yield conn
        finally:
            _open.reset(token)


def copy_to(source: Path, target: Path) -> None:
    """把一个库抄成另一个新文件并核对：页数一样、查得出没坏，不对就抛 sqlite3 的错。
    用 SQLite 的 backup 接口：库是 WAL 模式，直接复制文件会漏掉还在 -wal 里的写入。"""
    old, new = sqlite3.connect(source, timeout=_BUSY_SECONDS), sqlite3.connect(target)
    try:
        old.backup(new)
        pages, copied = (c.execute("PRAGMA page_count").fetchone()[0] for c in (old, new))
        if pages != copied or new.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError(f"抄出来的库和原来的不一样：{target}")
    finally:
        old.close()
        new.close()


def dispose_all(root: Path) -> None:
    """放掉这个文件夹里所有书的连接。"""
    for key in list(_engines):
        if Path(key).parent.parent == Path(root):
            dispose(root, Path(key).parent.name)


def dispose(root: Path, novel_id: str) -> None:
    """放掉这本书的连接。Windows 上连接还开着，库文件删不掉。"""
    with _lock:
        engine = _engines.pop(str(_db_path(root, novel_id)), None)
    if engine is not None:
        engine.dispose()
