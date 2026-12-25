"""待确认的东西（模型提出、等作者确认）和"线引用"的清理，全部收 Session、只依赖 models 和 errors。
删章（chapterstore）、删卡（shelf）和重写、回到待写（resources）、删线（lines）都要清它们，放在这里它们才能在自己的事务里调，
不用反过来依赖 lines、resources。
"""

from sqlalchemy import Text, cast, delete, or_, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage.models import (
    Card,
    Chapter,
    Line,
    LineEntry,
    LineRecord,
    Person,
    Resource,
    ResourceChange,
    Seed,
    Unit,
    Volume,
)

PENDING = "pending"  # 线、记录、资源、资源变化共用：模型提出、等作者确认
PLANT_CLOSED = "这条记录埋下的伏笔已经被收了，先改收它的那个节点"

# 存着线 id 的 JSON 列：(表, 列, 列表项里放 id 的键；None 表示列表项本身就是 id)。删线时清引用只此一处
LINE_REFS = (
    (Chapter, "lines", "line_id"),
    (Unit, "lines", "line_id"),
    (Card, "attached_lines", None),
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


def split_plants(s: Session, record_ids: list[str]) -> tuple[list[Seed], list[Seed]]:
    """seeds.record_id 指着这些记录的伏笔分成两种：(节点自己埋下的, 规划里计划的)。
    节点自己埋下的是记录有了以后才建的（add_record / set_marks 的 plants、手动给记录记一笔、升级时伏笔记录转的行，created 不早于记录）；
    规划时建的计划伏笔早在章写出来之前就有，写完后更新确认「写出来了」时才指向记录（seeds.mark_planted），created 早于记录。
    区分只在这一处：删记录、删线、改埋下时，自己埋下的跟着走，计划伏笔只解除指向、留在作者的计划里。"""
    rows = s.execute(
        select(Seed, LineRecord.created)
        .join(LineRecord, LineRecord.id == Seed.record_id)
        .where(Seed.record_id.in_(record_ids))
    ).all()
    own = [seed for seed, record_created in rows if seed.created >= record_created]
    planned = [seed for seed, record_created in rows if seed.created < record_created]
    return own, planned


def closed_among(s: Session, seed_ids: list[str], *, besides: list[str] = ()) -> set[str]:
    """这些伏笔里被节点收了的（besides 里的记录收的不算：它们自己也要删了）。"""
    return set(
        s.scalars(
            select(LineEntry.closes_seed_id).where(
                LineEntry.closes_seed_id.in_(seed_ids), LineEntry.record_id.not_in(list(besides))
            )
        )
    )


def drop_plants(s: Session, record_ids: list[str], *, keep_closed: bool) -> None:
    """这些记录要删了：它们自己埋下的伏笔跟着走；计划伏笔（split_plants）只解除指向，留着。
    自己埋下的里有被别的节点收了的：keep_closed 时留着（伏笔仍是已埋、带位置快照），否则报 PLANT_CLOSED、什么都不删。"""
    own, planned = split_plants(s, record_ids)
    closed = closed_among(s, [p.id for p in own], besides=record_ids)
    if closed and not keep_closed:
        raise InvalidInput(PLANT_CLOSED)
    for seed in planned:
        seed.record_id = None
    s.flush()
    s.execute(delete(Seed).where(Seed.id.in_([p.id for p in own if p.id not in closed])))


def remove_line(s: Session, line: Line) -> None:
    """删线：只属于这条线的记录一起删；汇流在别的线上的记录留着。删掉的记录埋下的伏笔：没被收的一并删，
    被收了的留着（删线是更大的动作，不为它挡住；线删了它就成了不挂线的伏笔）。
    引用它的 JSON 在同一事务里清掉（并入时引用已先改指，这里无事可清）。"""
    in_line = set(s.scalars(select(LineEntry.record_id).where(LineEntry.line_id == line.id)))
    elsewhere = set(
        s.scalars(
            select(LineEntry.record_id).where(LineEntry.record_id.in_(list(in_line)), LineEntry.line_id != line.id)
        )
    )
    drop_plants(s, list(in_line - elsewhere), keep_closed=True)
    s.execute(delete(LineRecord).where(LineRecord.id.in_(list(in_line - elsewhere))))
    s.execute(delete(Line).where(Line.id == line.id))
    purge_refs(s, line.id)


def drop_for_chapters(s: Session, chapter_ids: list[str]) -> None:
    """这些待写章要被删或换掉：规划时计划埋的伏笔（planted 为假）跟着删；已经埋下的伏笔留着（章没了只是失去位置）；
    计划在这些章收的伏笔，把"计划在哪章收"置空。要在删章之前调：章一删外键就把 chapter_id 置空，按章就找不到了。"""
    if not chapter_ids:
        return
    s.execute(delete(Seed).where(Seed.chapter_id.in_(chapter_ids), Seed.planted.is_(False)))
    s.execute(update(Seed).where(Seed.close_chapter_id.in_(chapter_ids)).values(close_chapter_id=None))


REJECTED_LINES_MAX = 20  # 一张卡最多记这么多条被拒绝的新线，超出时丢最早的


def cards_using_line(s: Session, line_id: str) -> list[Card]:
    """引用了这条线的卡：卡上挂着它（候选线、挂的线）的，加它名下的记录所在的卡。"""
    pattern = f"%{line_id}%"
    by_ref = s.scalars(
        select(Card).where(
            or_(cast(Card.candidate_lines, Text).like(pattern), cast(Card.attached_lines, Text).like(pattern))
        )
    )
    by_record = s.scalars(
        select(Card)
        .join(LineRecord, LineRecord.card_id == Card.id)
        .join(LineEntry, LineEntry.record_id == LineRecord.id)
        .where(LineEntry.line_id == line_id)
    )
    found = {c.id: c for c in [*by_ref, *by_record]}
    return list(found.values())


def _remember(card: Card, line: Line) -> None:
    kept = [x for x in card.rejected_lines if x["name"] != line.name]
    card.rejected_lines = [*kept, {"name": line.name, "role": line.role}][-REJECTED_LINES_MAX:]


def remember_rejected_line(s: Session, line: Line) -> None:
    """作者拒绝一条待确认的新线之前，把它的名字和作用记进每张引用了它的卡（再规划时告诉模型别再提）。
    要在清引用（remove_line）之前、同一事务里调；同名的不重复记，记满了丢最早的。"""
    for card in cards_using_line(s, line.id):
        _remember(card, line)


def remember_rejected_record(s: Session, record: LineRecord) -> None:
    """作者拒绝一条记录时，它若在待确认的新线上，就把这条线记进记录所属的卡。
    先拒记录再拒线时，线那时已没有记录能指回哪张卡，所以只能在拒记录这一刻记。
    取舍：拒一条记录不一定是不要这条线，但没法分辨，宁可多告诉模型"别再提"，不推断"最后一条记录＝拒线"。
    要在删记录之前调。"""
    card = s.get(Card, record.card_id) if record.card_id else None
    if card is None:
        return
    pending_lines = s.scalars(
        select(Line)
        .join(LineEntry, LineEntry.line_id == Line.id)
        .where(LineEntry.record_id == record.id, Line.state == PENDING)
    )
    for line in pending_lines:
        _remember(card, line)


def union_rejected_lines(s: Session, volume_id: str) -> list[dict]:
    """这一卷里所有卡记下的被拒绝的新线，按卡的先后、同名只留一条（后记的覆盖前面的作用），上限 REJECTED_LINES_MAX、丢最早的。"""
    merged: dict[str, dict] = {}
    for card in s.scalars(select(Card).where(Card.volume_id == volume_id).order_by(Card.position)):
        for x in card.rejected_lines:
            merged.pop(x["name"], None)
            merged[x["name"]] = {"name": x["name"], "role": x["role"]}
    return list(merged.values())[-REJECTED_LINES_MAX:]


def attach_accepted_line(s: Session, line: Line, fingerprint) -> None:
    """作者采纳一条规划建的新线候选：把它挂到每张把它记作候选的卡上（候选线会被几张卡复用）。
    已挂着的不动。挂线会改变规划输入指纹，所以只对"指纹本来对得上"的卡一并重算 planned_inputs，免得页面误报"规划还没更新"；
    本来就对不上的不重算（别把作者的改动盖掉）。fingerprint 是 卡行 -> 指纹 的函数，由调用方提供（这里不能依赖 cardstore）。
    写完后更新提的线、聊天里提的线不进 candidate_lines，所以不挂。"""
    for card in s.scalars(select(Card).where(cast(Card.candidate_lines, Text).like(f"%{line.id}%"))):
        if line.id not in card.candidate_lines or line.id in card.attached_lines:
            continue
        current = card.planned_inputs and card.planned_inputs == fingerprint(card)
        card.attached_lines = [*card.attached_lines, line.id]
        if current:
            card.planned_inputs = fingerprint(card)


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
    清理（drop_proposals）、数条数（pending_counts）和列明细（pending_items）共用这一个选取条件，几处才不会对不上。"""
    rec_scope = LineRecord.chapter_id.in_(chapter_ids)
    change_scope = ResourceChange.chapter_id.in_(chapter_ids)
    if card_id is not None:
        rec_scope = or_(rec_scope, LineRecord.card_id == card_id)
        change_scope = or_(change_scope, ResourceChange.card_id == card_id)
    pending = list(s.scalars(select(LineRecord.id).where(rec_scope, LineRecord.state == PENDING)))
    touched = set(s.scalars(select(LineEntry.line_id).where(LineEntry.record_id.in_(pending)))) if pending else set()
    changes = list(s.scalars(select(ResourceChange).where(change_scope, ResourceChange.state == PENDING)))
    return pending, touched, changes


def pending_items(s: Session, chapter_ids: list[str], card_id: str | None = None) -> list[dict]:
    """_pending_in_scope 选出的东西，加上这张卡挂着或规划时建的待确认的线，列成给界面的明细（采纳、拒绝都只需要 id，走 /pending）：
    {id, kind: line | record | resource, name, tag, text, note}。
      line     新线候选：name 线名，tag 空串，attached 挂没挂在这张卡上，text 作用；
      record   线上的记录：name 所属线，tag 空串，text 原文，note 说明；
      resource 资源变化：name「人物 · 资源」，tag 变化种类，text 变化后的状态，note 说明；
               新资源还待确认时 id 是资源的 id（采纳、拒绝连带它的变化，单采纳变化会留下一条没有资源的变化），
               所以同一个新资源的几条变化 id 相同；change_id 永远是这一条变化自己的 id（改说明、当列表的 key 用它）。
    顺序：线、记录、资源。"""
    record_ids, touched, changes = _pending_in_scope(s, chapter_ids, card_id)
    attached: set[str] = set()
    line_ids = set(touched)
    if card_id is not None and (card := s.get(Card, card_id)) is not None:
        attached = set(card.attached_lines)
        line_ids |= set(card.candidate_lines) | attached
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
    for change in changes:
        resource = s.get(Resource, change.resource_id)
        person = s.get(Person, resource.person_id)
        fresh = resource.state == PENDING
        items.append(
            {
                "id": resource.id if fresh else change.id,
                "change_id": change.id,
                "kind": "resource",
                "name": f"{person.name} · {resource.name}",
                "tag": change.kind,
                "text": change.result,
                "note": change.note,
            }
        )
    return items


def pending_counts(s: Session, card_id: str) -> dict:
    """这张卡名下待作者确认的 {records, resources, lines}：线记录条数、资源变化条数、新线候选条数
    （规划时建的候选线、聊天里提的线、写完后提的新线，仍待确认的）。聊天里"等你确认"那一句从它现算，不靠聊天历史。"""
    kinds = [item["kind"] for item in pending_items(s, [], card_id)]
    return {"records": kinds.count("record"), "resources": kinds.count("resource"), "lines": kinds.count("line")}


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
