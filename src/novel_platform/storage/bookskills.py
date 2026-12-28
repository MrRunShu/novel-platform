"""这本书加载过哪几个 Skill。只管这张表；装着没有、停用没有、哪一步带，在 userskills 包。"""

from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import BookSkill

AUTHOR, AUTO, AI = "author", "auto", "ai"  # 作者指定、加上的；软件按题材自动带的；AI 自己翻到的


def rows(root: Path, novel_id: str) -> list[dict]:
    """先加载的在前 [{id, name, by, dropped, told}]，作者去掉的也在内。"""
    with novels.session(root, novel_id) as s:
        found = s.scalars(select(BookSkill).order_by(BookSkill.added, BookSkill.skill_id))
        return [
            {"id": x.skill_id, "name": x.name, "by": x.loaded_by, "dropped": x.dropped, "told": x.told} for x in found
        ]


def load(root: Path, novel_id: str, skill_id: str, name: str, by: str) -> None:
    """记下加载了它。作者去掉过的，只有作者自己能加回来，别的谁来都不动。"""
    with novels.session(root, novel_id) as s:
        row = s.get(BookSkill, skill_id)
        if row is None:
            s.add(BookSkill(skill_id=skill_id, name=name, loaded_by=by, added=stamp()))
        elif row.dropped and by == AUTHOR:
            row.dropped, row.loaded_by, row.told, row.added = False, by, "", stamp()


def drop(root: Path, novel_id: str, skill_id: str) -> bool:
    """作者去掉它。没加载过的返回 False。"""
    with novels.session(root, novel_id) as s:
        row = s.get(BookSkill, skill_id)
        if row is None or row.dropped:
            return False
        row.dropped = True
        return True


def set_told(root: Path, novel_id: str, told: dict[str, str]) -> None:
    """{skill_id: 告诉过他的原因，空是又能用了}。"""
    with novels.session(root, novel_id) as s:
        for skill_id, why in told.items():
            if row := s.get(BookSkill, skill_id):
                row.told = why
