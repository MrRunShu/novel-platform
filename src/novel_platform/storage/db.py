"""每本书一个 SQLite 库（<书目录>/book.db），SQLAlchemy 2.0 ORM。storage 里只依赖 models、files 和给连接装触发器的 turns；
书存不存在由 novels.session 先查。

写事务一开始就拿写锁（BEGIN IMMEDIATE）：先读后写的操作（取下一个序号、重排顺序）才不会和别的线程交叉。

库的结构有版本号。一本书在进程里第一次被打开时对一次版本：新库按当前模型建全；版本落后的先备份再升级；
版本对不上的（太旧、太新）报 BookVersionError，不碰文件。
"""

import logging
import sqlite3
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from novel_platform.errors import BookVersionError
from novel_platform.storage import turns, upgrades
from novel_platform.storage.files import file_lock
from novel_platform.storage.models import Base, SchemaInfo

DB_FILE = "book.db"
_BUSY_SECONDS = 30  # 别的线程、别的进程在写时最多等这么久
_BASE_VERSION = 27  # 更早的升级步已经删了：低于它的书要先用旧版软件打开一次。之后的升级步在 upgrades.STEPS

_log = logging.getLogger(__name__)
_engines: dict[str, Engine] = {}
_lock = threading.Lock()
_shared: ContextVar[Connection | None] = ContextVar("transaction", default=None)  # transaction 正开着的连接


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


def _stored_version(path: Path) -> int | None:
    """库里记的版本；没有库文件、库里还没有书（没有 books 表）是 None，按新库建。
    有 books 表却读不到版本号：不知道是哪一版，不能当新库，也不能照某一版升级，拒绝打开。
    只读打开：版本对不上的书不能被这一眼改动。"""
    if not path.is_file():
        return None
    conn = _read_only(path)
    try:
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        row = conn.execute("SELECT version FROM schema_info").fetchone() if "schema_info" in tables else None
    finally:
        conn.close()
    if row is None and "books" in tables:
        raise BookVersionError("这本书的库里没有记版本号，不知道是哪一版，现在的软件不打开它。书没有被改动。")
    return row[0] if row else None


def _create(path: Path, latest: int) -> None:
    """新库按当前模型一次建全，写上当前版本号。"""
    engine = _make_engine(path)
    try:
        with engine.begin() as conn:
            # 进到这里是因为刚才没读到版本号。拿到写锁后再读一次：另一个进程可能刚好建完同一个库，
            # 那就不再建，也不再写第二行版本号
            if inspect(conn).has_table(SchemaInfo.__tablename__) and conn.scalar(select(SchemaInfo.version)):
                return
            Base.metadata.create_all(conn)
            conn.execute(SchemaInfo.__table__.insert().values(version=latest))
    finally:
        engine.dispose()


def _discard(file: Path) -> None:
    """删掉一份用不上的备份。删不掉只记一笔：调用方正在报别的错，不能被这里的错盖住。"""
    try:
        file.unlink(missing_ok=True)
    except OSError:
        _log.warning("没用的备份删不掉：%s", file, exc_info=True)


def _backup(path: Path, version: int) -> Path:
    """在书旁边存一份 book.v<版本>.db，返回它的路径。已有同名的就往后排号（book.v27.2.db），旧备份一份不丢。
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
                for step in upgrades.STEPS[version - _BASE_VERSION :]:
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
    latest = _BASE_VERSION + len(upgrades.STEPS)
    version = _stored_version(path)
    if version is None:
        _create(path, latest)
    elif version < _BASE_VERSION:
        raise BookVersionError(
            f"这本书的版本太旧（第 {version} 版），现在的软件打不开。"
            f"要先用旧版软件打开一次，让它升到第 {_BASE_VERSION} 版。书没有被改动。"
        )
    elif version > latest:
        raise BookVersionError(
            f"这本书是更新的软件存的（第 {version} 版），现在的软件只认到第 {latest} 版。"
            "请用新版软件打开。书没有被改动。"
        )
    elif version < latest:
        _upgrade(path, latest)


def engine_for(root: Path, novel_id: str) -> Engine:
    """这本书的引擎，进程内只建一个；库文件不存在就建出空库，版本落后就先升级。
    版本对不上或升级失败抛 BookVersionError，不留引擎。"""
    path = _db_path(root, novel_id)
    key = str(path)
    with _lock:  # 两个线程同时第一次打开同一本书，后到的等前一个对完版本
        engine = _engines.get(key)
        if engine is None:
            _bring_up_to_date(path)
            engine = _make_engine(path)
            # 触发器只能给已有的表装，所以排在建表、升级之后
            event.listen(engine, "connect", lambda dbapi_conn, _record: turns.arm(dbapi_conn))
            _engines[key] = engine
        return engine


@contextmanager
def session(root: Path, novel_id: str) -> Iterator[Session]:
    """一次调用一个 Session：成功提交，抛异常回滚。在 transaction 里面时并进那个事务，回滚只退自己这一次。"""
    engine = engine_for(root, novel_id)
    shared = _shared.get()
    bind = shared if shared is not None and shared.engine is engine else engine
    make = sessionmaker(bind, expire_on_commit=False, join_transaction_mode="create_savepoint")
    with make.begin() as s:
        yield s


@contextmanager
def transaction(root: Path, novel_id: str) -> Iterator[None]:
    """里面对这本书的每一次 session 都落在同一个事务里：一起提交，异常抛出去就一起退回（章正文是文件，退不回）。
    全程占着库的写锁，里面不要调模型。"""
    # file_lock 先拿：别处都是拿着它再开库，反过来拿会互相等
    with file_lock, engine_for(root, novel_id).begin() as conn:
        token = _shared.set(conn)
        try:
            yield
        finally:
            _shared.reset(token)


def dispose(root: Path, novel_id: str) -> None:
    """放掉这本书的连接。Windows 上连接还开着，库文件删不掉。"""
    with _lock:
        engine = _engines.pop(str(_db_path(root, novel_id)), None)
    if engine is not None:
        engine.dispose()
