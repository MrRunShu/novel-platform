"""待确认的东西（模型提出、等作者确认）和"线引用"的清理，全部收 Session、只依赖 models 和 errors。
删章（chapterstore）、删卡（shelf）和重写（write_chapter）、删线（lines）都要清它们，放在这里它们才能在自己的事务里调，
不用反过来依赖 lines。
"""

from sqlalchemy import Text, cast, delete, or_, select, update
from sqlalchemy.orm import Session

from novel_platform.storage import setting_text
from novel_platform.storage.models import (
    Card,
    Chapter,
    Line,
    LineEntry,
    LineRecord,
    PersonItem,
    Seed,
    SettingChange,
    Volume,
)

PENDING = "pending"  # 线、记录、设定的变化共用：模型提出、等作者确认

# 存着一串线 id 的 JSON 列。删线时清引用只此一处
_LINE_REFS = (
    (Card, "attached_lines"),
    (Volume, "line_ids"),
)


def remap_refs(s: Session, old_id: str, new_id: str | None = None) -> None:
    """把 存着线 id 的 JSON 列里，old_id 换成 new_id（那一处本来就有 new_id 就只留一个）；new_id 为 None 就去掉。
    JSON 整个换新列表才会被 SQLAlchemy 发现；先用 LIKE 筛，免得把整本书的卡都读一遍。"""
    for model, column in _LINE_REFS:
        cell = getattr(model, column)
        for row in s.scalars(select(model).where(cast(cell, Text).like(f"%{old_id}%"))):
            renamed = (new_id if x == old_id else x for x in getattr(row, column))
            setattr(row, column, [x for x in dict.fromkeys(renamed) if x is not None])


def remove_line(s: Session, line: Line) -> None:
    """删线：只属于这条线的记录一起删，引用它的 JSON 在同一事务里清掉。步和伏笔由外键变成不归任何线。"""
    in_line = select(LineEntry.record_id).where(LineEntry.line_id == line.id)
    elsewhere = select(LineEntry.record_id).where(LineEntry.line_id != line.id)
    s.execute(delete(LineRecord).where(LineRecord.id.in_(in_line), LineRecord.id.not_in(elsewhere)))
    s.execute(delete(Line).where(Line.id == line.id))
    remap_refs(s, line.id)


def drop_for_chapters(s: Session, chapter_ids: list[str]) -> None:
    """这些章要被删掉：打算埋在这里、还没埋的伏笔（planted 为假）跟着删；已经埋下的留着（章没了只是失去位置）；
    计划在这些章收的伏笔，把"计划在哪章收"置空。要在删章之前调：章一删外键就把 chapter_id 置空，按章就找不到了。"""
    if not chapter_ids:
        return
    s.execute(delete(Seed).where(Seed.chapter_id.in_(chapter_ids), Seed.planted.is_(False)))
    s.execute(update(Seed).where(Seed.close_chapter_id.in_(chapter_ids)).values(close_chapter_id=None))


def _drop_unused_lines(s: Session, line_ids: set[str]) -> None:
    """这些线里还没点头、一条记录都没有了的，删掉。"""
    for line_id in line_ids:
        line = s.get(Line, line_id)
        used = s.scalar(select(LineEntry.line_id).where(LineEntry.line_id == line_id).limit(1))
        if line is not None and line.state == PENDING and used is None:
            remove_line(s, line)


def _pending_in_scope(s: Session, chapter_ids: list[str], card_id: str | None) -> tuple[list[str], set[str], list]:
    """这些章（和这张卡）名下待确认的东西：(线记录 id, 这些记录挂着的线 id, 设定的变化)。
    清理（drop_proposals）、数条数（pending_counts）和列明细（pending_items）共用这一个选取条件，几处才不会对不上。"""
    rec_scope, change_scope = LineRecord.chapter_id.in_(chapter_ids), SettingChange.chapter_id.in_(chapter_ids)
    if card_id is not None:
        rec_scope = or_(rec_scope, LineRecord.card_id == card_id)
        in_card = select(Chapter.id).where(Chapter.card_id == card_id)
        change_scope = or_(change_scope, SettingChange.chapter_id.in_(in_card))
    pending = list(s.scalars(select(LineRecord.id).where(rec_scope, LineRecord.state == PENDING)))
    touched = set(s.scalars(select(LineEntry.line_id).where(LineEntry.record_id.in_(pending)))) if pending else set()
    waiting = select(SettingChange).where(change_scope, SettingChange.state == PENDING)
    return pending, touched, list(s.scalars(waiting.order_by(SettingChange.created)))


def pending_items(s: Session, chapter_ids: list[str], card_id: str | None = None) -> list[dict]:
    """_pending_in_scope 选出的东西，加上这张卡挂着的待确认的线，列成给界面的明细（采纳、拒绝都只需要 id，走 /pending）：
    {id, kind: line | record | setting, name, tag, text, note}。
      line     新线候选：name 线名，tag 空串，attached 挂没挂在这张卡上，text 作用；
      record   线上的记录：name 所属线，tag 空串，text 原文，note 说明；
      setting  设定的变化：name「人物 · 哪一样」，tag 哪一栏，text 变成什么，note 为什么。
    顺序：线、记录、设定。"""
    record_ids, touched, changes = _pending_in_scope(s, chapter_ids, card_id)
    attached: set[str] = set()
    line_ids = set(touched)
    if card_id is not None and (card := s.get(Card, card_id)) is not None:
        attached = set(card.attached_lines)
        line_ids |= attached
    new_lines = s.scalars(select(Line).where(Line.id.in_(list(line_ids)), Line.state == PENDING).order_by(Line.serial))
    items = [
        {
            "id": x.id,
            "kind": "line",
            "name": x.name,
            "tag": "",
            "attached": x.id in attached,
            "text": x.role,
            "note": "",
        }
        for x in new_lines
    ]
    records = s.execute(
        select(LineRecord, Line.name)
        .join(LineEntry, LineEntry.record_id == LineRecord.id)
        .join(Line, Line.id == LineEntry.line_id)
        .where(LineRecord.id.in_(record_ids))
        .order_by(LineRecord.created, LineRecord.id, Line.serial)
    )
    first_entry = {}  # 汇流在几条线上的记录只列一次，算它在第一条线上
    for r, line in records:
        first_entry.setdefault(
            r.id, {"id": r.id, "kind": "record", "name": line, "tag": "", "text": r.text, "note": r.note}
        )
    items += first_entry.values()
    items += [
        {"id": c.id, "kind": "setting", **dict(zip(("name", "tag", "text"), setting_text.told(s, c))), "note": c.why}
        for c in changes
    ]
    return items


def pending_counts(s: Session, card_id: str) -> dict:
    """这张卡名下待作者确认的 {records, settings, lines}：线记录、设定的变化、新线候选各几条
    （聊天里提的线、写完后提的新线，仍待确认的）。聊天里"等你确认"那一句从它现算，不靠聊天历史。"""
    kinds = [item["kind"] for item in pending_items(s, [], card_id)]
    return {"records": kinds.count("record"), "settings": kinds.count("setting"), "lines": kinds.count("line")}


def drop_proposals(
    s: Session, chapter_ids: list[str], card_id: str | None = None, *, clear_positions: bool = False
) -> None:
    """这些章（和这张卡）要重写、回到待写或被删：模型对它们提出的待确认东西清掉——待确认的线记录和因此没人用的新线候选、
    待确认的设定变化和因此一次变化都没有了的那一项；clear_positions（重写、回到待写）时已确认的线记录、变化的原文位置清空，
    只对旧正文有意义，记录本身留着，章被删则位置照留。只动这些章、这张卡涉及的，
    全书别处的待确认项不碰。调用时章、卡还在库里（删之前调）。"""
    pending, touched, changes = _pending_in_scope(s, chapter_ids, card_id)
    s.execute(delete(LineRecord).where(LineRecord.id.in_(pending)))
    if clear_positions:
        for model in (LineRecord, SettingChange):
            s.execute(update(model).where(model.chapter_id.in_(chapter_ids)).values(start=None, end=None))
    _drop_unused_lines(s, touched)
    item_ids = [c.item_id for c in changes if c.item_id]
    for change in changes:
        s.delete(change)
    s.flush()
    with_change = select(SettingChange.item_id).where(SettingChange.item_id.is_not(None))
    s.execute(delete(PersonItem).where(PersonItem.id.in_(item_ids), PersonItem.id.not_in(with_change)))
