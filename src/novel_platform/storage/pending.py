"""待确认的东西的采纳与拒绝：id 全书唯一，所以页面只给 id，这里按哪张表里有这个 id 交给管它的模块。"""

from pathlib import Path
from typing import Literal

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import abilities, ids, lines, novels, proposals, setting_edit
from novel_platform.storage.models import Line, LineRecord


def accept(root: Path, novel_id: str, obj_id: str, *, line_id: str | None = None) -> None:
    """采纳。line_id（移到别的线）只有线上的记录接受，别的收到就报错。"""
    with novels.session(root, novel_id) as s:
        if _on_line(s, obj_id) is None:
            if line_id is not None:
                raise InvalidInput(lines.RETARGET_ONLY_RECORDS)
            _settings(s, obj_id).accept(s, obj_id)
            return
    lines.accept(root, novel_id, obj_id, line_id=line_id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝。拒绝待确认的新线（或它上面的记录）时，先把线记进卡的 rejected_lines：拒绝后引用就清掉了，再也查不到是哪些卡。
    只在这里记：写完后更新落库失败时回滚新线走的是 lines.reject，那不是作者的拒绝。"""
    with novels.session(root, novel_id) as s:
        row = _on_line(s, obj_id)
        if row is None:
            _settings(s, obj_id).reject(s, obj_id)
            return
        if row.state == proposals.PENDING:
            remember = proposals.remember_rejected_line if isinstance(row, Line) else proposals.remember_rejected_record
            remember(s, row)
    lines.reject(root, novel_id, obj_id)


def decide(root: Path, novel_id: str, verb: Literal["accept", "reject"], obj_ids: list[str]) -> None:
    """设定这边的几样一次收下或忽略：要么都算，要么都不算；一样东西和它的变化一起给也行。"""
    with novels.session(root, novel_id) as s:
        systems = {p["id"] for p in abilities.proposals(s)}
        for obj_id in obj_ids:
            if obj_id in systems:
                getattr(abilities, verb)(s, obj_id)
        getattr(setting_edit, verb)(s, *(obj_id for obj_id in obj_ids if obj_id not in systems))


def _on_line(s: Session, obj_id: str) -> Line | LineRecord | None:
    ids.check_id(obj_id, "待确认的项")
    return s.get(Line, obj_id) or s.get(LineRecord, obj_id)


def _settings(s: Session, obj_id: str):
    """设定这边的：力量体系的提议存在一格里，其余的在各自的表里。"""
    return abilities if any(p["id"] == obj_id for p in abilities.proposals(s)) else setting_edit
