"""待确认的东西（模型提出、等作者确认）和"线引用"的清理，全部收 Session、只依赖 models。
删章、删卡（plan）和重写、回到待写（resources）、删线（lines）都要清它们，放在这里 plan 才能在自己的事务里调，
不用反过来依赖 lines、resources。
"""

from sqlalchemy import Text, cast, delete, func, or_, select, update
from sqlalchemy.orm import Session

from novel_platform.storage.models import (
    Card,
    Chapter,
    Line,
    LineEntry,
    LineRecord,
    Resource,
    ResourceChange,
    Unit,
    Volume,
)

PENDING = "pending"  # 线、记录、资源、资源变化共用：模型提出、等作者确认

# 存着线 id 的 JSON 列：(表, 列, 列表项里放 id 的键；None 表示列表项本身就是 id)。删线时清引用只此一处
LINE_REFS = (
    (Chapter, "lines", "line_id"),
    (Unit, "lines", "line_id"),
    (Card, "attached_lines", "line_id"),
    (Card, "candidate_lines", None),
    (Volume, "line_ids", None),
)


def remap_refs(s: Session, specs, old_id: str, new_id: str | None = None) -> None:
    """把 JSON 列里指着 old_id 的项改指 new_id（那一处本来就有指着 new_id 的项，就只留它，不重复）；new_id 为 None 就直接删掉。
    线（删、并入）和人物（resources.purge_person_refs）共用这一份。
    JSON 整个换新列表才会被 SQLAlchemy 发现；先用 LIKE 筛，免得把整本书的卡和章都读一遍。"""

    def ident(item, key):
        return item.get(key) if key and isinstance(item, dict) else item

    for model, column, key in specs:
        pattern = f"%{old_id}%"
        for row in s.scalars(select(model).where(cast(getattr(model, column), Text).like(pattern))):
            items = getattr(row, column)
            has_new = new_id is not None and any(ident(i, key) == new_id for i in items)
            kept = []
            for item in items:
                if ident(item, key) != old_id:
                    kept.append(item)
                elif new_id is not None and not has_new:
                    kept.append(new_id if not key or not isinstance(item, dict) else {**item, key: new_id})
                    has_new = True
            if kept != items:
                setattr(row, column, kept)


def drop_refs(s: Session, specs, obj_id: str) -> None:
    remap_refs(s, specs, obj_id)


def purge_refs(s: Session, line_id: str) -> None:
    """删线、拒绝候选线时清掉所有存着这条线 id 的地方。"""
    drop_refs(s, LINE_REFS, line_id)


def remove_line(s: Session, line: Line) -> None:
    """删线：只属于这条线的记录一起删；汇流在别的线上的记录留着。引用它的 JSON 在同一事务里清掉（并入时引用已先改指，这里无事可清）。"""
    in_line = set(s.scalars(select(LineEntry.record_id).where(LineEntry.line_id == line.id)))
    elsewhere = set(
        s.scalars(
            select(LineEntry.record_id).where(LineEntry.record_id.in_(list(in_line)), LineEntry.line_id != line.id)
        )
    )
    s.execute(delete(LineRecord).where(LineRecord.id.in_(list(in_line - elsewhere))))
    s.execute(delete(Line).where(Line.id == line.id))
    purge_refs(s, line.id)


def drop_candidates(s: Session, line_ids: list[str], *, owner_card_id: str) -> None:
    """清掉一张卡本次规划建的候选线：只删仍是待确认、没有任何记录、也没被别的卡当候选用着的线（同名候选线会被几张卡复用）；
    被作者采纳过或已经有记录的留下。删掉的线的引用一并清。"""
    for line_id in line_ids:
        line = s.get(Line, line_id)
        if line is None or line.state != PENDING:
            continue
        used = s.scalar(select(LineEntry.line_id).where(LineEntry.line_id == line_id).limit(1))
        shared = s.scalar(
            select(Card.id)
            .where(Card.id != owner_card_id, cast(Card.candidate_lines, Text).like(f"%{line_id}%"))
            .limit(1)
        )
        if used is None and shared is None:
            remove_line(s, line)


def drop_idle_resources(s: Session, resource_ids) -> None:
    """这些资源里待确认、又没有任何变化的删掉：待确认的新资源是为它的变化才提出来的，没了变化就没有存在的理由。"""
    has_change = select(ResourceChange.resource_id)
    s.execute(
        delete(Resource).where(
            Resource.id.in_(list(resource_ids)), Resource.state == PENDING, Resource.id.not_in(has_change)
        )
    )


def _pending_in_scope(s: Session, chapter_ids: list[str], card_id: str | None) -> tuple[list[str], set[str], list]:
    """这些章（和这张卡）名下待确认的东西：(线记录 id, 这些记录挂着的线 id, 资源变化)。
    清理（drop_proposals）和给聊天数条数（pending_counts）共用这一个选取条件，两边才不会对不上。"""
    rec_scope = LineRecord.chapter_id.in_(chapter_ids)
    change_scope = ResourceChange.chapter_id.in_(chapter_ids)
    if card_id is not None:
        rec_scope = or_(rec_scope, LineRecord.card_id == card_id)
        change_scope = or_(change_scope, ResourceChange.card_id == card_id)
    pending = list(s.scalars(select(LineRecord.id).where(rec_scope, LineRecord.state == PENDING)))
    touched = set(s.scalars(select(LineEntry.line_id).where(LineEntry.record_id.in_(pending)))) if pending else set()
    changes = list(s.scalars(select(ResourceChange).where(change_scope, ResourceChange.state == PENDING)))
    return pending, touched, changes


def pending_counts(s: Session, card_id: str) -> dict:
    """这张卡名下待作者确认的 {records, resources, lines}：线记录条数、资源变化条数、新线候选条数
    （规划时建的候选线加写完后提的新线，仍待确认的）。聊天里"等你确认"那一句从它现算，不靠聊天历史。"""
    records, touched, changes = _pending_in_scope(s, [], card_id)
    card = s.get(Card, card_id)
    candidates = touched | set(card.candidate_lines if card else [])
    lines = s.scalar(select(func.count()).select_from(Line).where(Line.id.in_(list(candidates)), Line.state == PENDING))
    return {"records": len(records), "resources": len(changes), "lines": lines or 0}


def drop_proposals(
    s: Session, chapter_ids: list[str], card_id: str | None = None, *, clear_positions: bool = False
) -> None:
    """这些章（和这张卡）要重写、回到待写或被删：模型对它们提出的待确认东西清掉——待确认的线记录和因此没人用的新线候选、
    待确认的资源变化和因此没了变化的新资源；clear_positions（重写、回到待写）时已确认记录的原文位置清空，只对旧正文有意义，
    记录本身留着，章被删则位置照留。只动这些章、这张卡涉及的，
    全书别处的待确认项不碰。调用时章、卡还在库里（删之前调）。"""
    pending, touched, changes = _pending_in_scope(s, chapter_ids, card_id)
    s.execute(delete(LineRecord).where(LineRecord.id.in_(pending)))
    if clear_positions:
        s.execute(update(LineRecord).where(LineRecord.chapter_id.in_(chapter_ids)).values(start=None, end=None))
    drop_candidates(s, list(touched), owner_card_id="")
    resource_ids = {c.resource_id for c in changes}
    for change in changes:
        s.delete(change)
    s.flush()
    drop_idle_resources(s, resource_ids)
