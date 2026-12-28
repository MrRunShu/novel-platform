"""这本书加载过哪几个 Skill。只管这张表；装着没有、停用没有、哪一步带，在 userskills 包。"""

from pathlib import Path

from sqlalchemy import func, select

from novel_platform.storage import novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import BookSkill

AUTHOR, AUTO, AI = "author", "auto", "ai"  # 作者指定、加上的；软件按题材自动带的；AI 自己翻到的
SELF_MOST = 5  # 不是作者加的，一本书最多这么多个：每一个的全文每一步都带着


def rows(root: Path, novel_id: str) -> list[dict]:
    """先加载的在前 [{id, name, by, dropped, told}]，作者去掉的也在内。"""
    with novels.session(root, novel_id) as s:
        found = s.scalars(select(BookSkill).order_by(BookSkill.added, BookSkill.skill_id))
        return [
            {"id": x.skill_id, "name": x.name, "by": x.loaded_by, "dropped": x.dropped, "told": x.told} for x in found
        ]


def load(root: Path, novel_id: str, skill_id: str, name: str, by: str) -> bool:
    """记下加载了它，返回这本书现在有没有它。作者去掉过的，只有作者自己能加回来；作者点过名的，从此算他加的。
    不是作者加的满了 SELF_MOST 个就不再加。"""
    with novels.session(root, novel_id) as s:
        row = s.get(BookSkill, skill_id)
        if by != AUTHOR:
            if row is not None:
                return not row.dropped
            by_others = select(func.count()).where(BookSkill.loaded_by != AUTHOR, BookSkill.dropped.is_(False))
            if s.scalar(by_others) >= SELF_MOST:
                return False
        if row is None:
            s.add(BookSkill(skill_id=skill_id, name=name, loaded_by=by, added=stamp()))
            return True
        if row.dropped:
            row.dropped, row.told, row.added = False, "", stamp()
        row.loaded_by = by
        return True


def drop(root: Path, novel_id: str, skill_id: str) -> None:
    """作者去掉它：留着这一行，挡着别人再加回来。"""
    with novels.session(root, novel_id) as s:
        if row := s.get(BookSkill, skill_id):
            row.dropped = True


def forget(root: Path, novel_id: str, skill_ids: list[str]) -> None:
    """当没加载过。"""
    with novels.session(root, novel_id) as s:
        for skill_id in skill_ids:
            if row := s.get(BookSkill, skill_id):
                s.delete(row)


def set_told(root: Path, novel_id: str, told: dict[str, str]) -> None:
    """{skill_id: 告诉过他的原因，空是又能用了}。"""
    with novels.session(root, novel_id) as s:
        for skill_id, why in told.items():
            if row := s.get(BookSkill, skill_id):
                row.told = why


def follow(root: Path, novel_id: str, now: dict[str, tuple[str, str]]) -> None:
    """装着的那一份改了名、删了重装：{记着的 skill_id: (现在的 id, 现在的名字)}。"""
    with novels.session(root, novel_id) as s:
        for skill_id, (new_id, name) in now.items():
            if row := s.get(BookSkill, skill_id):
                row.skill_id, row.name = new_id, name
