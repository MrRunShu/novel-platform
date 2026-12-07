"""运行记录：书对象上的进度（世界观补完、最近打开）、看过的章（都在 book.db），以及 用量.jsonl（token 用量）。

不是作品内容；缺了都按缺省处理，不影响写作。
"""

import os
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import delete, select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import novels
from novel_platform.storage.files import append_jsonl, file_lock, now, read_jsonl, stamp
from novel_platform.storage.models import Card, Chapter, SeenChapter
from novel_platform.storage.plan import check_card_id, check_chapter_id

_USAGE_FILE = "用量.jsonl"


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


PITCH_STEPS = ("", "point", "title")


def pitch_step(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return novels.get_book(s, novel_id).pitch_step


def set_pitch_step(root: Path, novel_id: str, step: str) -> None:
    if step not in PITCH_STEPS:
        raise InvalidInput(f"不认识的挑选步骤：{step!r}")
    with novels.session(root, novel_id) as s:
        novels.get_book(s, novel_id).pitch_step = step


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


def append_usage(root: Path, novel_id: str, block: str, model: str, tokens_in: int, tokens_out: int) -> None:
    for n in (tokens_in, tokens_out):
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise InvalidInput(f"非法的 token 数：{n!r}")
    # 本地时间：总览的"今日"按用户所在时区算，UTC 会在半夜前后错一天
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    record = {"time": stamp, "block": block, "model": model, "tokens_in": tokens_in, "tokens_out": tokens_out}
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


# ---- 轨迹.jsonl（只给排查用，见 llm/trace.py）----

_TRACE_FILE, _TRACE_OLD_FILE = "轨迹.jsonl", "轨迹.1.jsonl"
TRACE_MAX_BYTES = 50 * 1024 * 1024  # 超过就把当前文件改名成 轨迹.1.jsonl（盖掉更早的那份），重新开始


def append_trace(root: Path, novel_id: str, record: dict) -> None:
    folder = novels.novel_dir(root, novel_id)
    path = folder / _TRACE_FILE
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with file_lock:
        if path.is_file() and path.stat().st_size > TRACE_MAX_BYTES:
            os.replace(path, folder / _TRACE_OLD_FILE)
        append_jsonl(path, {"time": stamp, **record})
