"""按 change_id 存的"改前值和写入后的值"撤销仓库：按批注改计划格子存一组 [{target, field, old, new}]，
AI 提议改能力与规则存整份 [{ref, old, new}]，聊天批量改节拍表存 [{volume, old, new, waiting}]（old 是改前整卷节拍的列和顺序，new 是改后已确认节拍的列，
waiting 是改后还待确认的节拍 id）
（怎么还原在 beats.undo_edit）。

和 undo 并行、同寿命（进程内，每本书最多 200 条），但不碰它：计划格子散在章记录、卡、转折点上，
没有 ref 可对，撤销时靠"当前值还等于 new"判断作者有没有在这之后手改过。只是仓库，怎么还原在 annotate。
"""

from collections import OrderedDict

from novel_platform.storage.files import file_lock

MAX_ENTRIES = 200  # 每本书

_store: dict[str, OrderedDict[str, list[dict]]] = {}


def add(novel_id: str, change_id: str, items: list[dict]) -> None:
    with file_lock:
        entries = _store.setdefault(novel_id, OrderedDict())
        entries[change_id] = items
        while len(entries) > MAX_ENTRIES:
            entries.popitem(last=False)


def get(novel_id: str, change_id: str) -> list[dict] | None:
    return _store.get(novel_id, {}).get(change_id)


def remove(novel_id: str, change_id: str) -> None:
    _store.get(novel_id, {}).pop(change_id, None)


def forget(novel_id: str) -> None:
    with file_lock:
        _store.pop(novel_id, None)
