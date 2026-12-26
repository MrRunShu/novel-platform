import logging
import re
import shutil
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import BookVersionError, InvalidInput, NotFound
from novel_platform.storage import checks, db, filewrites, kinds
from novel_platform.storage.files import file_lock, now
from novel_platform.storage.models import Book

_log = logging.getLogger(__name__)
_DELETING = ".deleting-"  # 删除中的书目录前缀；不是 32 位十六进制，list_all 看不到它
_ID = re.compile(r"[0-9a-f]{32}")  # uuid4().hex 的形状：斜杠、点、盘符、大写都进不来


def _dir(root: Path, novel_id: str) -> Path:
    """根目录 + id -> 小说目录。id 必须是 32 位小写十六进制：这是唯一的输入校验，挡住 ../ 之类的路径。"""
    if not isinstance(novel_id, str) or not _ID.fullmatch(novel_id):
        raise InvalidInput("格式不对的小说")
    return root / novel_id


def any_dir(root: Path, novel_id: str) -> Path:
    """这本书的文件夹，打不开的书（太旧、坏了）也给；里面的东西不碰。"""
    d = _dir(root, novel_id)
    if not d.is_dir():
        raise NotFound("找不到这本小说")
    return d


def novel_dir(root: Path, novel_id: str) -> Path:
    """检查这本小说存在（目录里有 book.db）、现在的软件打得开，并返回目录。
    读写这个目录都要先过这一关：版本对不上的书报 BookVersionError，里面任何文件都不碰。"""
    d = _dir(root, novel_id)
    if not (d / db.DB_FILE).is_file():
        raise NotFound("找不到这本小说")
    db.engine_for(root, novel_id)
    return d


def get_book(s: Session, novel_id: str) -> Book:
    """库里的书对象。每本书的库里都有这一行，没有的在打开时就拒绝了（db）。"""
    return s.get_one(Book, novel_id)


def get_meta(root: Path, novel_id: str) -> dict:
    """tags 是流派、力量的路数、基调三格，没定的是空串。"""
    with session(root, novel_id) as s:
        book = get_book(s, novel_id)
        return {"title": book.title, "created_at": book.created, "tags": [book.tags.get(key, "") for key in TAGS]}


def create(root: Path, title: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    novel_id = uuid.uuid4().hex
    _dir(root, novel_id).mkdir()

    def first_rows(s: Session) -> None:
        s.add(Book(id=novel_id, title=title.strip(), created=now()))
        kinds.seed(s)

    db.create(root, novel_id, first_rows)
    return novel_id


def rename(s: Session, title: str) -> None:
    s.scalars(select(Book)).one().title = title.strip()


TAGS = ("genre", "power", "tone")  # 流派、力量的路数、基调


def set_tags(s: Session, tags: list[str]) -> None:
    """页头的三格，按 TAGS 的先后；空的给空串。"""
    if not isinstance(tags, list) or len(tags) != len(TAGS):
        raise InvalidInput("要给流派、力量的路数、基调三格")
    s.scalars(select(Book)).one().tags = {key: checks.check_name(x, "标签", 30) for key, x in zip(TAGS, tags)}


def delete(root: Path, novel_id: str, salvage: Callable[[Path], bool] | None = None) -> None:
    """salvage 拿到已经改了名、即将清掉的书目录，把要留下的搬走；返回 False 表示没搬成，这个目录就整个不清。
    删掉整本小说（设定、正文、规划、业务库）。删除不可恢复，所以路径只来自校验过的 novel_id
    （32 位十六进制，且目录里有 book.db），不会误删 root 下别的目录。"""
    d = novel_dir(root, novel_id)
    db.dispose(root, novel_id)  # Windows 上库连接还开着就删不掉 book.db
    # 先改名再删：改名是一步，要么成功要么书原样不动；直接 rmtree 中途失败会留下一本缺文件的半坏书
    doomed = d.with_name(f"{_DELETING}{uuid.uuid4().hex}")
    with file_lock:  # 见 state.append_trace
        d.rename(doomed)
    if salvage and not salvage(doomed):
        return
    shutil.rmtree(doomed, ignore_errors=True)  # 改名之后书已经不在了，清理不干净只是留下一个不被列出的目录


@contextmanager
def session(root: Path, novel_id: str) -> Iterator[Session]:
    """这本书的库会话（成功提交、异常回滚）；书不存在先报 NotFound。"""
    novel_dir(root, novel_id)
    with db.session(root, novel_id) as s:
        yield s


_files: ContextVar[filewrites.FileWrites | None] = ContextVar("files", default=None)  # 正开着的那一份


def files(root: Path, novel_id: str) -> filewrites.BookFiles:
    """读这本书目录里的文件。在 session_with_files 里面时，登记了要改的按改后的算。"""
    directory = novel_dir(root, novel_id)
    outer = _files.get()
    return outer if outer is not None and outer.directory == directory else filewrites.BookFiles(directory)


@contextmanager
def session_with_files(root: Path, novel_id: str) -> Iterator[tuple[Session, filewrites.FileWrites]]:
    """同 session，另给一份 FileWrites：里面登记的章文件改动和库一起成、一起退，断电也一样（见 filewrites.py）。

    里面再调别的存储函数（它们自己开 session、session_with_files），都并进这一个事务：要么全成，要么全不成。
    其中一个自己出错又被接住的，只退回它那一次。全程拿着 file_lock 和库的写锁，里面别做慢事、别调模型。"""
    outer = files(root, novel_id)
    if isinstance(outer, filewrites.FileWrites):
        with outer.part(), db.session(root, novel_id) as s:
            raw_connection(s)  # 保存点现在就开：登记文件时记的账也在里面
            yield s, outer
        return
    directory = outer.directory

    def settle() -> None:
        if filewrites.unfinished(directory):
            with db.session(root, novel_id) as s:
                filewrites.settle(directory, raw_connection(s))

    with file_lock:
        settle()  # 上一次出错后没能放回去的（文件一直被占用），动别的之前再试一次
        try:
            with db.transaction(root, novel_id) as conn:
                writes = filewrites.FileWrites(directory, conn.connection.driver_connection)
                token = _files.set(writes)
                try:
                    with db.session(root, novel_id) as s:
                        yield s, writes
                finally:
                    _files.reset(token)
                writes.apply()
        except BaseException:
            settle()
            raise
        filewrites.finish(directory)


def raw_connection(s: Session) -> sqlite3.Connection:
    """这个会话底下的 sqlite3 连接，和会话在同一个事务里。"""
    return s.connection().connection.driver_connection


def list_all(root: Path) -> list[dict]:
    """全部的书，按创建时间。版本对不上、打不开的书只有 {novel_id, title, created_at, problem}：
    problem 是给作者看的原因，title 读不到就是文件夹名，created_at 是空串。"""
    out = []
    for entry in root.iterdir() if root.is_dir() else []:
        if entry.name.startswith(_DELETING) or not _ID.fullmatch(entry.name):
            continue
        try:
            meta = get_meta(root, entry.name)
        except NotFound:  # 目录里没有库：不是一本书
            continue
        except BookVersionError as exc:
            title = db.peek_title(root, entry.name) or entry.name
            meta = {"title": title, "created_at": "", "problem": str(exc)}
        out.append({"novel_id": entry.name, **meta})
    return sorted(out, key=lambda n: n["created_at"])
