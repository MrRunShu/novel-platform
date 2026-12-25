"""卷自己的格子：名字、卷纲、控制台里作者填的几格。建卷、删卷、卷排在哪由 shelf 管。
对外一律是字典，不把 ORM 对象交给上层。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, novels
from novel_platform.storage.models import Volume

NAME_MAX = 30


def check_volume_id(volume_id) -> None:
    """只查形状；卷在不在用 read_volume 查。"""
    ids.check_id(volume_id, "卷")


def volume_row(s: Session, volume_id: str) -> Volume:
    """返回 ORM 对象，只给要在同一个事务里接着用的 storage 兄弟模块，不交给 storage 以外。"""
    check_volume_id(volume_id)
    row = s.get(Volume, volume_id)
    if row is None:
        raise NotFound("找不到这一卷")
    return row


def _volume_dict(v: Volume) -> dict:
    return {"id": v.id, "name": v.name}


def list_volumes(root: Path, novel_id: str) -> list[dict]:
    """全书的卷 [{id, name}]，按故事的先后。"""
    with novels.session(root, novel_id) as s:
        return [_volume_dict(v) for v in s.scalars(select(Volume).order_by(Volume.position))]


def read_volume(root: Path, novel_id: str, volume_id: str) -> dict:
    """查卷在不在（形状不对 InvalidInput，不存在 NotFound），返回 {id, name}。"""
    with novels.session(root, novel_id) as s:
        return _volume_dict(volume_row(s, volume_id))


def set_volume_name(root: Path, novel_id: str, volume_id: str, name: str) -> None:
    """空串表示清除卷名。"""
    name = checks.check_name(name, "卷名", NAME_MAX)
    with novels.session(root, novel_id) as s:
        volume_row(s, volume_id).name = name


def read_outline(root: Path, novel_id: str, volume_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return volume_row(s, volume_id).outline


def write_outline(root: Path, novel_id: str, volume_id: str, text: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise InvalidInput("卷纲不能为空")
    with novels.session(root, novel_id) as s:
        volume_row(s, volume_id).outline = text


def delete_outline(root: Path, novel_id: str, volume_id: str) -> None:
    """只用来撤销"第一次创建的卷纲"；本来就没有不算错。"""
    with novels.session(root, novel_id) as s:
        volume_row(s, volume_id).outline = ""


def read_volume_console(root: Path, novel_id: str, volume_id: str) -> dict:
    """卷控制台里作者填的格子 {idea, tone, line_ids}（touched 是后台标记，不出库）。"""
    with novels.session(root, novel_id) as s:
        row = volume_row(s, volume_id)
        return {"idea": row.idea, "tone": row.tone, "line_ids": list(row.line_ids)}


def set_volume_console(root: Path, novel_id: str, volume_id: str, fields: dict) -> None:
    """卷的控制台：{idea, tone, line_ids} 里给了哪些就改哪些。一次全成功或全不改。"""
    unknown = set(fields) - {"idea", "tone", "line_ids"}
    if unknown:
        raise InvalidInput(f"卷的控制台没有这些格子：{', '.join(sorted(unknown))}")
    with novels.session(root, novel_id) as s:
        row = volume_row(s, volume_id)
        if "line_ids" in fields:
            row.line_ids = checks.check_line_ids(s, fields["line_ids"])
        if "tone" in fields:
            row.tone = checks.check_text(fields["tone"], "基调", checks.TEXT_MAX)
        if "idea" in fields:
            checks.put_idea(row, fields["idea"])
