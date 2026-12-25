"""故事单元的存取，以及章增删时单元的自动调整。单元只是规划的内部结构（写章不读、前端不显示），
所以这里只依赖 models 和 ids，函数都收一个 Session：调用方（规划落笔、增删章）在自己的事务里调，
单元和章的变化同成同败，也不会和 chapterstore 互相引用。
"""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids
from novel_platform.storage.models import Chapter, Unit

PHASES = ("", "起", "承", "转", "合")  # 空：功能性的单元，不按起承转合分


def card_units(s: Session, card_id: str) -> list[Unit]:
    return list(s.scalars(select(Unit).where(Unit.card_id == card_id).order_by(Unit.position)))


def _checked(spec: dict) -> dict:
    """单元各字段的入口校验；功能、次要目标是文字列表，涉及的线由线库的校验在章上做，这里只存。"""
    if not isinstance(spec, dict):
        raise InvalidInput("单元必须是字典")
    phase = spec.get("phase", "")
    if phase not in PHASES:
        raise InvalidInput(f"单元的起承转合只能是 {'／'.join(p for p in PHASES if p)} 或空：{phase!r}")
    name = spec.get("name", "")
    if not isinstance(name, str):
        raise InvalidInput("单元名字必须是文字")
    out = {"name": name, "phase": phase}
    for field in ("functions", "secondary"):
        value = spec.get(field, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise InvalidInput(f"单元的{field}必须是文字列表")
        out[field] = value
    lines = spec.get("lines", [])
    if not isinstance(lines, list) or not all(isinstance(v, dict) for v in lines):
        raise InvalidInput("单元涉及的线必须是列表")
    out["lines"] = lines
    return out


def replace_units(s: Session, card_id: str, specs: list[dict]) -> list[Unit]:
    """这张卡的单元整体换成 specs，按顺序排 1.. 号，返回新单元（已 flush，有 id）。
    旧单元被删时，章上的 unit_id 由外键置空，所以调用方要在换完单元之后再给章指单元。"""
    rows = [Unit(card_id=card_id, position=n, **_checked(spec)) for n, spec in enumerate(specs, 1)]
    s.execute(delete(Unit).where(Unit.card_id == card_id))
    for row in rows:
        row.id = ids.new_id(s)  # 逐个取：new_id 会 flush，先加进 s 才不会重复发同一个 id
        s.add(row)
    s.flush()
    return rows


def unit_for_new_chapter(s: Session, card_id: str) -> str | None:
    """卡末尾新增一章时它该并入的单元：前一章的单元，前一章没有单元（或还没有章）就取第一个单元。
    卡没有单元（老卡、手建卡）时是 None：不替它们造单元。"""
    first = s.scalar(select(Unit.id).where(Unit.card_id == card_id).order_by(Unit.position).limit(1))
    if first is None:
        return None
    previous = s.scalar(
        select(Chapter.unit_id).where(Chapter.card_id == card_id).order_by(Chapter.position.desc()).limit(1)
    )
    return previous or first


def drop_empty_units(s: Session, card_id: str) -> None:
    """删章之后：没有章的单元一并删掉，剩下的单元号接上。每个单元至少一章是单元的不变式。"""
    s.flush()
    used = select(Chapter.unit_id).where(Chapter.card_id == card_id, Chapter.unit_id.is_not(None))
    s.execute(delete(Unit).where(Unit.card_id == card_id, Unit.id.not_in(used)))
    s.flush()
    for position, unit in enumerate(card_units(s, card_id), 1):
        unit.position = position
