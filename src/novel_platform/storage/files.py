import json
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from novel_platform.errors import InvalidInput


def read_text(path: Path) -> str:
    try:
        with file_lock:  # write_text 是整文件替换；Windows 上读到正被替换的文件会 PermissionError
            return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidInput(f"文件不是 UTF-8 编码：{path.name}，请另存为 UTF-8") from exc


def write_text(path: Path, text: str, exclusive: bool = False) -> None:
    if exclusive:  # 排他创建：目标已存在就抛 FileExistsError，不覆盖
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return
    fmd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fmd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        with file_lock:  # 与 read_text 互斥；调用方已持锁时可重入
            os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def read_json(path: Path):
    """结构记录文件可能被手改：缺失、坏编码、坏 JSON 都当没有（返回 None），调用方按缺省处理。"""
    try:
        with file_lock:
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def write_json(path: Path, data) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_last_stamp = datetime.min.replace(tzinfo=timezone.utc)
_stamp_lock = threading.Lock()


def stamp() -> str:
    """微秒精度：排"先后"用，秒级的 now() 会让同一秒里建的对象分不出顺序。
    进程内保证一个比一个大：Windows 的时钟十几毫秒才走一格，连着两次会拿到同一个值。"""
    global _last_stamp
    with _stamp_lock:
        _last_stamp = max(datetime.now(timezone.utc), _last_stamp + timedelta(microseconds=1))
        return _last_stamp.isoformat(timespec="microseconds")


# 整本书的 jsonl、撤销仓库会被写章线程、聊天、流程、用户手改同时访问；
# 它们的"读—改—写"共用这一把锁。可重入：apply_write 持锁时还会调 record_change、撤销仓库。
file_lock = threading.RLock()


def append_jsonl(path: Path, record: dict) -> None:
    with file_lock, open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    """文件可能被手改：坏行、不是对象的行、坏编码都跳过。"""
    if not path.is_file():
        return []
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                out.append(record)
    return out
