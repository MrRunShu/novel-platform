"""进程内撤销仓库：存"改之前的内容"，随服务进程一起清空；"谁改了什么"的持久记录在改动记录.jsonl。

只是仓库，不依赖 changes 和 refs：撤销动作本身在 changes.undo_change。
"""

from collections import OrderedDict
from typing import NamedTuple

from novel_platform.storage.files import file_lock

MAX_ENTRIES = 200  # 每本书


class Entry(NamedTuple):
    ref: str
    old_text: str | None  # None：这次改动是新建
    new_text: str
    old_authors: list[dict] | None  # 改动前该 ref 的作者标记；None 表示当时没有记录
    old_partial: bool = False  # 改动前这一章是不是半成品（只有章会是 True）：撤销要连状态一起还原
    old_people: list[dict] | None = None  # 改动前派系的人物 [{id, name, marks}]：整份写入会删人，撤销要用回原 id


_store: dict[str, OrderedDict[str, Entry]] = {}


def add(
    novel_id: str,
    change_id: str,
    ref: str,
    old_text: str | None,
    new_text: str,
    old_authors: list[dict] | None,
    old_partial: bool = False,
    old_people: list[dict] | None = None,
) -> None:
    with file_lock:
        entries = _store.setdefault(novel_id, OrderedDict())
        entries[change_id] = Entry(ref, old_text, new_text, old_authors, old_partial, old_people)
        while len(entries) > MAX_ENTRIES:
            entries.popitem(last=False)


def get(novel_id: str, change_id: str) -> Entry | None:
    return _store.get(novel_id, {}).get(change_id)


def remove(novel_id: str, change_id: str) -> None:
    _store.get(novel_id, {}).pop(change_id, None)


def forget(novel_id: str, ref_prefix: str | None = None) -> None:
    """删这本书全部条目，或 ref 等于该前缀、或以"前缀:"开头的条目（删卡、删书时用；带不带结尾冒号都行）。"""
    with file_lock:
        if ref_prefix is None:
            _store.pop(novel_id, None)
            return
        head = ref_prefix if ref_prefix.endswith(":") else ref_prefix + ":"
        entries = _store.get(novel_id, {})
        for change_id in [k for k, e in entries.items() if e.ref == ref_prefix or e.ref.startswith(head)]:
            del entries[change_id]
