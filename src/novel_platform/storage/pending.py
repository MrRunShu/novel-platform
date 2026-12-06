"""待确认的东西（线、线记录、资源、资源变化、节拍）的采纳与拒绝：id 全书唯一，所以前端只给 id，
这里按"哪张表里有这个 id"分发给各自的模块。要加新一种待确认的东西，只在 _OWNERS 加一行。
"""

from pathlib import Path

from sqlalchemy import select

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import beats, ids, lines, novels, proposals, resources
from novel_platform.storage.models import Line, LineRecord

# 模块 -> 它管的表；模块要有 accept、reject 两个函数
_OWNERS = {lines: (Line, LineRecord), resources: resources.PENDING_MODELS, beats: beats.PENDING_MODELS}


def _owner(root: Path, novel_id: str, obj_id: str):
    ids.check_id(obj_id, "待确认的项")
    with novels.session(root, novel_id) as s:
        for module, models in _OWNERS.items():
            if any(s.scalar(select(m.id).where(m.id == obj_id)) for m in models):
                return module
    raise NotFound("找不到这一项")


def accept(root: Path, novel_id: str, obj_id: str, *, kind: str | None = None, line_id: str | None = None) -> None:
    """采纳。kind、line_id（改种类、移到别的线）只有线上的记录接受，别的收到就报错。"""
    owner = _owner(root, novel_id, obj_id)
    if owner is lines:
        lines.accept(root, novel_id, obj_id, kind=kind, line_id=line_id)
    elif kind is not None or line_id is not None:
        raise InvalidInput(lines.RETARGET_ONLY_RECORDS)
    else:
        owner.accept(root, novel_id, obj_id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝。拒绝待确认的新线（或它上面的记录）时，先把线记进卡的 rejected_lines：拒绝后引用就清掉了，再也查不到是哪些卡。
    只在这里记：写完后更新落库失败时回滚新线走的是 lines.reject，那不是作者的拒绝。"""
    owner = _owner(root, novel_id, obj_id)
    if owner is lines:
        with novels.session(root, novel_id) as s:
            row = s.get(Line, obj_id) or s.get(LineRecord, obj_id)
            if isinstance(row, Line) and row.state == proposals.PENDING:
                proposals.remember_rejected_line(s, row)
            elif isinstance(row, LineRecord) and row.state == proposals.PENDING:
                proposals.remember_rejected_record(s, row)
    owner.reject(root, novel_id, obj_id)
