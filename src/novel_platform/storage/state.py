"""运行记录：书对象上的进度（世界观补完、最近打开）、看过的章（都在 book.db），以及 用量.jsonl（token 用量）。

不是作品内容；缺了都按缺省处理，不影响写作。
"""

import logging
import os
import re
from datetime import date, datetime
from itertools import count
from pathlib import Path

from sqlalchemy import delete, select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import novels
from novel_platform.storage.files import append_jsonl, append_with_blobs, file_lock, now, read_jsonl, stamp
from novel_platform.storage.models import Card, Chapter, SeenChapter
from novel_platform.storage.plan import check_card_id, check_chapter_id
from novel_platform.storage.transcript import DIRECTORY

_USAGE_FILE = "用量.jsonl"
_log = logging.getLogger(__name__)


# ---- 书对象上的进度 ----


def mark_world_done(root: Path, novel_id: str, step_id: str) -> None:
    if not isinstance(step_id, str) or not step_id:
        raise InvalidInput("不认识的步骤")
    with novels.session(root, novel_id) as s:
        book = novels.get_book(s, novel_id)
        if step_id not in book.world_done:
            book.world_done = [*book.world_done, step_id]  # JSON 列要整个换掉，原地 append 不会被发现


def world_done(root: Path, novel_id: str) -> list[str]:
    with novels.session(root, novel_id) as s:
        return list(novels.get_book(s, novel_id).world_done)


def set_last_position(root: Path, novel_id: str, route: str, label: str) -> None:
    if not (isinstance(route, str) and route and isinstance(label, str)):
        raise InvalidInput("上次位置需要路由和标签")
    with novels.session(root, novel_id) as s:
        novels.get_book(s, novel_id).last_position = {"route": route, "label": label, "time": now()}


def get_last_position(root: Path, novel_id: str) -> dict | None:
    with novels.session(root, novel_id) as s:
        return novels.get_book(s, novel_id).last_position


def mark_opened(root: Path, novel_id: str) -> None:
    """记下"刚进入过这本书"。微秒精度：连着进两本书也分得出先后。"""
    with novels.session(root, novel_id) as s:
        novels.get_book(s, novel_id).last_opened = stamp()


def get_last_opened(root: Path, novel_id: str) -> str | None:
    with novels.session(root, novel_id) as s:
        return novels.get_book(s, novel_id).last_opened


# ---- 看过的章：删卡、删章时由外键级联清掉，这里没有"忘记"的函数 ----


def set_seen(root: Path, novel_id: str, card_id: str, chapter_ids: list[str]) -> None:
    """这张卡看过的章整个换成给定的。已经不在这张卡里的章（刚被删）直接略过：看没看过对它们没有意义。"""
    check_card_id(card_id)
    if not isinstance(chapter_ids, (list, tuple, set, frozenset)):
        raise InvalidInput(f"看过的章要给章 id 的列表：{chapter_ids!r}")
    wanted = set(chapter_ids)
    for chapter_id in wanted:
        check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        if s.get(Card, card_id) is None:
            raise NotFound("找不到这张故事卡")
        present = set(s.scalars(select(Chapter.id).where(Chapter.card_id == card_id, Chapter.id.in_(wanted))))
        s.execute(delete(SeenChapter).where(SeenChapter.card_id == card_id))
        s.add_all(SeenChapter(card_id=card_id, chapter_id=i) for i in sorted(present))


def get_seen(root: Path, novel_id: str, card_id: str) -> set[str]:
    """作者看过的章 id；卡没记录过（或不存在）就是空集。"""
    check_card_id(card_id)
    with novels.session(root, novel_id) as s:
        return set(s.scalars(select(SeenChapter.chapter_id).where(SeenChapter.card_id == card_id)))


# ---- 用量.jsonl ----


def append_usage(
    root: Path,
    novel_id: str,
    block: str,
    model: str,
    tokens_in: int,
    tokens_out: int,
    tokens_cache: int = 0,
    tokens_think: int = 0,
) -> None:
    """tokens_cache（缓存命中）是 tokens_in 的一部分，tokens_think（思考）是 tokens_out 的一部分
    （langchain_google_genai 的 chat_models.py 就是这样算的），不要相加。"""
    for n in (tokens_in, tokens_out, tokens_cache, tokens_think):
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise InvalidInput(f"非法的 token 数：{n!r}")
    # 本地时间：总览的"今日"按用户所在时区算，UTC 会在半夜前后错一天
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    record = {
        "time": stamp,
        "block": block,
        "model": model,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_cache": tokens_cache,
        "tokens_think": tokens_think,
    }
    append_jsonl(novels.novel_dir(root, novel_id) / _USAGE_FILE, record)


def read_usage(root: Path, novel_id: str) -> list[dict]:
    return read_jsonl(novels.novel_dir(root, novel_id) / _USAGE_FILE)


def usage_summary(root: Path, novel_id: str, today: date) -> dict:
    """token 数＝输入＋输出；"今日"按记录里本地时间的日期部分比较。"""
    total, today_total, by_block = 0, 0, {}
    for r in read_usage(root, novel_id):
        tin, tout = r.get("tokens_in"), r.get("tokens_out")
        if not (isinstance(tin, int) and isinstance(tout, int)):
            continue
        n = tin + tout
        total += n
        if str(r.get("time", ""))[:10] == today.isoformat():
            today_total += n
        block = str(r.get("block", ""))
        by_block[block] = by_block.get(block, 0) + n
    return {"today": today_total, "total": total, "by_block": by_block}


# ---- 轨迹/（见 llm/trace.py）----
# 轨迹/<对话id>/ 下是这个对话让 AI 去干的活，轨迹/页面任务/ 下是认不出对话的活，一次活一个文件；对话本身记在 会话/ 里。
# 轨迹/页面操作.jsonl 是不记进会话文件的页面操作。删书时整个 轨迹/ 搬到 <数据目录>/轨迹归档/<书名>_<书id>/，
# 聊天记录 会话/（见 transcript.py）搬到它下面的 会话/。
# 下面几个函数里的 file 都是 轨迹/ 下的相对路径（用 / 分隔），路径只在这里拼。

_TRACE_DIR, _PAGE_TASKS = "轨迹", "页面任务"
_TRACE_ARCHIVE = "轨迹归档"  # 不是 32 位十六进制，书架看不到它
_TITLE_IN_DIR_NAME = 40  # 书名没有长度上限，太长的目录名建不出来
PAGE_ACTIONS_FILE = "页面操作.jsonl"
_NOT_IN_FILE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # Windows 文件名里不能有的字符（卡名是作者随便起的）
TRACE_MAX_BYTES = 50 * 1024 * 1024  # 超过就把当前文件改名成 <名>.1.jsonl（盖掉更早的那份），重新开始


def new_task_trace_file(root: Path, novel_id: str, session_id: str, what: str) -> str:
    """给一次活占一个新文件（空文件），返回它的 file。session_id 空串是页面发起的。"""
    folder = session_id or _PAGE_TASKS
    base = novels.novel_dir(root, novel_id) / _TRACE_DIR / folder
    name = f"{datetime.now():%Y%m%d-%H%M%S}_{_NOT_IN_FILE_NAME.sub('', what).rstrip(' .')}"
    base.mkdir(parents=True, exist_ok=True)
    for n in count(1):  # 同一秒里同名的加序号
        file = f"{name}.jsonl" if n == 1 else f"{name}_{n}.jsonl"
        try:
            (base / file).touch(exist_ok=False)
        except FileExistsError:
            continue
        return f"{folder}/{file}"


def append_trace(root: Path, novel_id: str, file: str, record: dict, blobs: dict[str, str] | None = None) -> None:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with file_lock:  # 删书改目录名也拿这把锁：查到书还在和建目录之间书不会没掉
        path = novels.novel_dir(root, novel_id) / _TRACE_DIR / file
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > TRACE_MAX_BYTES:
            os.replace(path, path.with_suffix(".1.jsonl"))
        append_with_blobs(path, {"time": stamp, **record}, blobs or {}, "kind")


def read_trace(root: Path, novel_id: str, file: str) -> list[dict]:
    """一个轨迹文件里的全部行，含超长后改名的那一份。"""
    path = novels.novel_dir(root, novel_id) / _TRACE_DIR / file
    return [*read_jsonl(path.with_suffix(".1.jsonl")), *read_jsonl(path)]


def task_trace_files(root: Path, novel_id: str) -> list[str]:
    """所有单独的活的轨迹文件。"""
    base = novels.novel_dir(root, novel_id) / _TRACE_DIR
    return sorted(p.relative_to(base).as_posix() for p in base.glob("*/*.jsonl") if not p.name.endswith(".1.jsonl"))


def archive_trace(root: Path, book_dir: Path, novel_id: str, title: str) -> bool:
    """删书时把这本书的记录（轨迹/ 和 会话/）搬出来。book_dir 是正要删掉的书目录。
    搬不动只记日志、返回 False（没搬走的还在 book_dir 里），不挡删书。"""
    try:
        name = _NOT_IN_FILE_NAME.sub("_", title)[:_TITLE_IN_DIR_NAME] or "未命名"
        target = Path(root) / _TRACE_ARCHIVE / f"{name}_{novel_id}"
        for source, moved in ((book_dir / _TRACE_DIR, target), (book_dir / DIRECTORY, target / DIRECTORY)):
            if source.is_dir():
                moved.parent.mkdir(parents=True, exist_ok=True)
                source.rename(moved)
        return True
    except Exception:
        _log.warning("归档记录失败，留在 %s", book_dir, exc_info=True)
        return False
