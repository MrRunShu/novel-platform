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


def write_text(path: Path, text: str, *, durable: bool = False) -> None:
    write_bytes(path, text.encode("utf-8"), durable=durable)


def write_bytes(path: Path, data: bytes, *, durable: bool = True) -> None:
    """整文件替换。durable：等数据真的落盘才返回，断电也不会留下一个空文件。"""
    fmd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fmd, "wb") as f:
            f.write(data)
            if durable:
                f.flush()
                os.fsync(f.fileno())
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


def write_json(path: Path, data, *, durable: bool = False) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", durable=durable)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    """今天的日期，卷、卡、章的创建日期用。"""
    return now()[:10]


_last_stamp = datetime.min.replace(tzinfo=timezone.utc)
_stamp_lock = threading.Lock()


def stamp() -> str:
    """微秒精度：排"先后"用，秒级的 now() 会让同一秒里建的对象分不出顺序。
    进程内保证一个比一个大：Windows 的时钟十几毫秒才走一格，连着两次会拿到同一个值。"""
    global _last_stamp
    with _stamp_lock:
        _last_stamp = max(datetime.now(timezone.utc), _last_stamp + timedelta(microseconds=1))
        return _last_stamp.isoformat(timespec="microseconds")


# 整本书的 jsonl、章文件会被写章线程、聊天、用户手改同时访问；它们的"读—改—写"共用这一把锁。可重入。
# 又要它又要库的写事务时，先拿它、再开事务（novels.session_with_files 就是这个顺序）：反过来会互相等。
file_lock = threading.RLock()


def append_jsonl(path: Path, record: dict) -> None:
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with file_lock:
        if path.is_file() and path.stat().st_size:
            with open(path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # 上次只写了一半：另起一行，别粘上去一起坏掉
                    line = "\n" + line
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)


def read_jsonl(path: Path) -> list[dict]:
    """文件可能被手改：坏行、不是对象的行、坏编码都跳过。"""
    return read_jsonl_counting(path)[0]


def read_jsonl_counting(path: Path) -> tuple[list[dict], int]:
    """同 read_jsonl，另给跳过了几行（空行不算）。"""
    if not path.is_file():
        return [], 0
    out, bad = [], 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                record = None
            if isinstance(record, dict):
                out.append(record)
            else:
                bad += 1
    return out, bad


def append_with_blobs(path: Path, record: dict, blobs: dict[str, str], tag: str) -> None:
    """追加一行；它用指纹引用的长文字（blobs: {指纹: 原文}）这个文件里还没有的，先各写一行 {tag: "blob"}。"""
    with file_lock:
        if blobs:
            have = {x.get("sha256") for x in read_jsonl(path) if x.get(tag) == "blob"}
            for digest, text in blobs.items():
                if digest not in have:
                    append_jsonl(path, {tag: "blob", "sha256": digest, "text": text})
        append_jsonl(path, record)
