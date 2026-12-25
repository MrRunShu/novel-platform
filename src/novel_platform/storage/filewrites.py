"""书目录里的文件和 book.db 一起改：要么都是新的，要么都是旧的，写到一半断电也一样。

做法和 SQLite 自己的回滚日志相同：动文件之前先把旧样子存进 .writing.json，再写文件，最后提交库。
库里同一个事务写进一个记号（file_token）。下次打开书时 .writing.json 还在：记号对得上就是库已经提交，留新的；
对不上就是没提交，按它把文件放回去。入口是 novels.session_with_files。
"""

import base64
import logging
import sqlite3
import uuid
from contextlib import suppress
from pathlib import Path

from novel_platform.storage import changelog
from novel_platform.storage.files import read_json, read_text, write_bytes, write_json, write_text

_log = logging.getLogger(__name__)
_JOURNAL = ".writing.json"


class FileWrites:
    """一个事务里要改的文件。put、drop 只登记（并记进当前这次改动），apply 才动磁盘。"""

    def __init__(self, directory: Path, conn: sqlite3.Connection) -> None:
        self._directory = directory
        self._conn = conn
        self._new: dict[str, str | None] = {}
        self._may_stay: set[str] = set()

    def read(self, path: str) -> str | None:
        """这个文件现在的全文，登记了要改的按改后的算；没有是 None。"""
        if path in self._new:
            return self._new[path]
        file = self._directory / path
        return read_text(file) if file.is_file() else None

    def put(self, path: str, text: str | None) -> None:
        """path 是相对书目录的路径；text 为 None 是删掉。写不成、删不掉时整个事务退回。"""
        if text is not None:
            text = text.replace("\r\n", "\n").replace("\r", "\n")  # 和读回来的一样
        if changelog.current() is not None:
            changelog.record_file(self._conn, path, self.read(path), text)
        self._new[path] = text
        self._may_stay.discard(path)

    def drop(self, path: str) -> None:
        """删掉；删不掉（文件被占用）只记一笔日志，不拦着库里的删除：行没了，剩下的文件谁也读不到。"""
        self.put(path, None)
        self._may_stay.add(path)

    def apply(self) -> None:
        """动磁盘。要在库提交之前、同一个事务里调。"""
        if not self._new:
            return
        token = uuid.uuid4().hex
        before = {}
        for path in self._new:
            file = self._directory / path
            before[path] = base64.b64encode(file.read_bytes()).decode("ascii") if file.is_file() else None
        write_json(self._directory / _JOURNAL, {"token": token, "before": before}, durable=True)
        self._conn.execute("DELETE FROM file_token")
        self._conn.execute("INSERT INTO file_token (token) VALUES (?)", (token,))
        for path, text in self._new.items():
            file = self._directory / path
            if text is not None:
                file.parent.mkdir(exist_ok=True)
                write_text(file, text, durable=True)
                continue
            try:
                file.unlink(missing_ok=True)
            except OSError:
                if path not in self._may_stay:
                    raise
                _log.warning("章文件没删掉，留作孤儿文件：%s", file, exc_info=True)


def unfinished(directory: Path) -> bool:
    return (directory / _JOURNAL).is_file()


def settle(directory: Path, conn: sqlite3.Connection) -> None:
    """收拾上一次没走完的写入：写到一半的临时文件删掉，库没提交就把文件放回去。"""
    for leftover in (*directory.glob("*.tmp"), *directory.glob("*/*.tmp")):
        with suppress(OSError):
            leftover.unlink()
    journal = directory / _JOURNAL
    record = read_json(journal)
    if record is None:
        return
    if conn.execute("SELECT 1 FROM file_token WHERE token = ?", (record["token"],)).fetchone() is None:
        for path, text in record["before"].items():
            file = directory / path
            if text is None:
                file.unlink(missing_ok=True)
            else:
                write_bytes(file, base64.b64decode(text))
    finish(directory)


def finish(directory: Path) -> None:
    """库已经提交，旧样子用不着了。删不掉没关系：下次打开时记号对得上，只会再删一次。"""
    with suppress(OSError):
        (directory / _JOURNAL).unlink(missing_ok=True)
