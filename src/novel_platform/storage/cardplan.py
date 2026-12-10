"""一张卡的"规划"这一层的存取：终点（在 Card 上，plan.set_card_endpoint 改）、章计划（在 Chapter 上，
plan.update_chapter 改）和转折点、人物状态变化（Shift，这里管）。plan.py 管卷、卡、章单个对象，这里管把它们合起来看和整体落笔。
"""

from pathlib import Path

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, ids, ledger, lines, novels, plan, planview, proposals, seeds, units
from novel_platform.storage.files import now, stamp
from novel_platform.storage.models import (
    Beat,
    Card,
    Chapter,
    Fact,
    Knowing,
    Line,
    LineEntry,
    LineRecord,
    Person,
    Shift,
    Unit,
)

PLOT, PERSON = "plot", "person"  # 情节转折 / 人物状态变化
KINDS = (PLOT, PERSON)
TAGS = ("", "铺垫")

_SHIFT_TEXTS = {"content": "转折内容", "before": "变化前", "after": "变化后"}


def _shift_dict(sh: Shift) -> dict:
    return {
        "id": sh.id,
        "position": sh.position,
        "chapter_id": sh.chapter_id,
        "kind": sh.kind,
        "content": sh.content,
        "person_id": sh.person_id,
        "before": sh.before,
        "after": sh.after,
        "tag": sh.tag,
    }


def _missing_needs(s: Session, needs: list[str]) -> list[str]:
    """needs 里库里已经没有的 ref（设定、派系、人物被删了，或设定里的那一项被删了）。"""
    out = []
    for ref in needs:
        kind, obj_id, item = docs.parse_need(ref)
        row = s.get(plan.NEED_MODELS[kind], obj_id)
        if row is None or (item is not None and not docs.item_exists(row.content, item)):
            out.append(ref)
    return out


def expand_needs(root: Path, novel_id: str, needs: list[str]) -> list[dict]:
    """章需要的设定 ref -> [{ref, name}]，给界面显示名字（设定里的一项显示项名）；已经被删掉的跳过（计划警告里会提）。"""
    out = []
    for ref in needs:
        _, obj_id, item = docs.parse_need(ref)
        try:
            _, entry = docs.find_object(root, novel_id, obj_id)
        except NotFound:
            continue
        if item is not None and not docs.item_exists(entry["text"], item):
            continue
        out.append({"ref": ref, "name": item or entry["name"]})
    return out


def _stale_by(s: Session, card: Card, needs: list[str]) -> list[dict]:
    """规划之后改过的设定 [{name, kind}]：这张卡的章计划里点名要的设定、派系、人物，加卡上对应的人物，
    其 updated_at 晚于规划落库的时间。设定按整篇算（#项名只当整篇看，Doc 只有整篇的修改时间）；
    人物的状态、资源改动不动 updated_at，不算。老卡没有 planned_at，不提示。"""
    if not card.planned_at:
        return []
    refs_ = dict.fromkeys([*(docs.parse_need(n)[:2] for n in needs), *((docs.PERSON, p) for p in card.people)])
    out = []
    for kind, obj_id in refs_:
        row = s.get(plan.NEED_MODELS[kind], obj_id)
        if row is not None and row.updated_at > card.planned_at:
            out.append({"name": row.name, "kind": kind})
    return out


def read_plan(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    """{endpoint, chapters, shifts, warnings, planned_resources, stale_by, inputs_changed}。chapters 含待写章，每项是章的计划字段（不含正文）加 missing_needs；
    shifts 按 position；stale_by 见 _stale_by；inputs_changed：规划之后作者改过规划的输入（老卡没记指纹，恒为假）。"""
    card = plan.read_card(root, novel_id, card_id, volume=volume)
    endpoint = card["endpoint"]
    rows = plan.read_card_chapters(root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    with novels.session(root, novel_id) as s:
        chapters = [
            {
                **{
                    k: c[k]
                    for k in (
                        "id",
                        "position",
                        "status",
                        "task",
                        "end_state",
                        "needs",
                        "withheld",
                        "summary",
                        "switches",
                        "tension",
                    )
                },
                "check": c["check"],
                "missing_needs": _missing_needs(s, c["needs"]),
            }
            for c in rows
        ]
        shifts = [
            _shift_dict(sh) for sh in s.scalars(select(Shift).where(Shift.card_id == card_id).order_by(Shift.position))
        ]
        planned = _display_planned_resources(s, card_id, volume, {c["id"]: c["position"] for c in rows})
        stale = _stale_by(s, plan.card_row(s, card_id, volume), [n for c in rows for n in c["needs"]])
    card_plan = {"endpoint": endpoint, "chapters": chapters, "shifts": shifts}
    return {
        **card_plan,
        "planned_resources": planned,
        "stale_by": stale,
        "inputs_changed": bool(card["planned_inputs"]) and card["planned_inputs"] != plan.card_fingerprint(card),
        "warnings": planview.plan_warnings(card_plan),
    }


def _display_planned_resources(s: Session, card_id: str, volume: str, position: dict[str, int]) -> list[dict]:
    """卡上存的规划资源变化（person_id / chapter_id）-> 能直接显示的 [{person, resource, kind, chapter_id, position, note}]；
    人物或章已经没了的跳过。ID 换名字、章换序号只在这一处做。"""
    out = []
    for r in plan.card_row(s, card_id, volume).planned_resources:
        person = s.get(Person, r["person_id"])
        if person is None or r["chapter_id"] not in position:
            continue
        out.append(
            {
                "person": person.name,
                "resource": r["resource"],
                "kind": r["kind"],
                "chapter_id": r["chapter_id"],
                "position": position[r["chapter_id"]],
                "note": r.get("note", ""),
            }
        )
    return out


def planned_resources_of(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> list[dict]:
    """规划出的、发生在这一章的资源变化 [{person_id, resource, kind, chapter_id, note}]（尚未发生，只供写章和写完后对照）。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        return [dict(r) for r in card.planned_resources if r["chapter_id"] == chapter_id]


def pending_candidate_lines(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[dict]:
    """这张卡规划时建的候选线里仍待确认的 [{id, name, role}]；已被作者批准或拒绝的不在内。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        rows = s.scalars(select(Line).where(Line.id.in_(card.candidate_lines), Line.state == lines.PENDING))
        return [{"id": r.id, "name": r.name, "role": r.role} for r in rows]


def pending_proposals(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    """这张卡名下待确认的 {records, resources, lines} 条数（口径见 proposals.pending_counts），加明细 items（见 proposals.pending_items）。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        return {**proposals.pending_counts(s, card.id), "items": proposals.pending_items(s, [], card.id)}


def card_records(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[dict]:
    """这张卡写出来的线记录（已确认和待确认的），按创建先后：[{chapter_id, line, text, pending}]。
    同一条记录在几条线上只列一次，line 取颜色序号最小的那条线的名字。并入正文前的冲突检查用。"""
    with novels.session(root, novel_id) as s:
        plan.card_row(s, card_id, volume)
        rows = s.execute(
            select(LineRecord, Line.name)
            .join(LineEntry, LineEntry.record_id == LineRecord.id)
            .join(Line, Line.id == LineEntry.line_id)
            .where(LineRecord.card_id == card_id)
            .order_by(LineRecord.created, LineRecord.id, Line.serial)
        )
        out: dict[str, dict] = {}
        for rec, line in rows:
            out.setdefault(
                rec.id,
                {
                    "chapter_id": rec.chapter_id,
                    "line": line,
                    "text": rec.text,
                    "pending": rec.state == proposals.PENDING,
                },
            )
        return list(out.values())


def pending_lines(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[dict]:
    """这张卡上待作者确认的线 [{id, name, role, attached}]：聊天里提的、规划时建的候选、写完后提的新线；
    attached 是它挂没挂在这张卡上。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        return [
            {"id": i["id"], "name": i["name"], "role": i["text"], "attached": i["attached"]}
            for i in proposals.pending_items(s, [], card.id)
            if i["kind"] == "line"
        ]


def chapter_pending_items(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> list[dict]:
    """这一章名下待确认的东西（线记录、因此提出的新线、资源变化），形状见 proposals.pending_items。"""
    with novels.session(root, novel_id) as s:
        plan.card_row(s, card_id, volume)
        plan.chapter_row(s, card_id, chapter_id)
        return proposals.pending_items(s, [chapter_id])


def _attach_target(s: Session, ref) -> Line:
    """attach 里的线：线名，或线目录里的 ref（line:线id）；只认已确认的线。"""
    if not isinstance(ref, str) or not ref.strip():
        raise InvalidInput("attach 的每一项是线名，或线目录里的 ref")
    ref = ref.strip()
    line = s.get(Line, ref.removeprefix("line:")) if ref.startswith("line:") else None
    line = line or s.scalar(select(Line).where(Line.name == ref))
    if line is None or line.state != "":
        raise InvalidInput(f"线库里没有已确认的线「{ref}」；新线用 new_lines 提，待确认的线要等作者处理")
    return line


def propose_lines(root: Path, novel_id: str, card_id: str, new_lines: list, attach: list, *, volume: str) -> dict:
    """聊天里给一张卡提线，一个事务，哪条不合格整个不做。
    new_lines [{name, role}]：建成待确认的新线（名字全书唯一，含待确认的），并挂到这张卡。
    它们不进 candidate_lines：那是"这一次规划建的"，重新规划会清掉没处理的，聊天里提的线不该被清。
    attach [线名或线目录里的 ref]：把已确认的线挂到这张卡。已确认线的挂载是卡上随时可摘的设置，直接生效。
    返回 {created: [线名], attached: [线名], kept: [线名], replannable}：kept 是本来就挂着的；
    replannable 是卡上没有写好或写到一半的章（重新规划才用得上这些线）。"""
    if not isinstance(new_lines, list) or not isinstance(attach, list):
        raise InvalidInput("new_lines 和 attach 都必须是列表")
    if not new_lines and not attach:
        raise InvalidInput("new_lines 和 attach 至少要给一条")
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        order = list(card.attached_lines)
        result: dict = {"created": [], "attached": [], "kept": []}

        def mount(line: Line) -> None:
            if line.id in order:
                result["kept"].append(line.name)
                return
            order.append(line.id)
            result["attached"].append(line.name)

        for spec in new_lines:
            if not isinstance(spec, dict):
                raise InvalidInput("new_lines 的每一项要有 name 和 role")
            name = spec.get("name")
            if isinstance(name, str) and s.scalar(select(Line.id).where(Line.name == name.strip())):
                raise InvalidInput(
                    f"已有一条叫「{name.strip()}」的线（可能还在等作者确认）：已确认的请放进 attach，不要重复提"
                )
            line = lines.new_line(s, novel_id, name, spec.get("role", ""), state=lines.PENDING)
            result["created"].append(line.name)
            mount(line)
        for item in attach:
            mount(_attach_target(s, item))
        card.attached_lines = order
        result["replannable"] = not s.scalar(
            select(Chapter.id).where(Chapter.card_id == card_id, Chapter.status != plan.PLANNED).limit(1)
        )
        return result


# ---- 转折点、人物状态变化 ----


def _check_chapter(s: Session, card_id: str, value) -> str | None:
    if value is None:
        return None
    plan.chapter_row(s, card_id, value)  # 不是本卡的章报 NotFound
    return value


def _check_person(s: Session, value) -> str | None:
    if value is None:
        return None
    ids.check_id(value, "人物")
    if s.get(Person, value) is None:
        raise NotFound("找不到这个人物")
    return value


def _checked_shift(s: Session, card_id: str, fields: dict, kind: str) -> dict:
    """变化各字段的入口校验，返回规整后的值；kind 是这条变化的类型（新建时由 fields 给出，修改时沿用）。"""
    allowed = {"chapter_id", "person_id", "tag", *_SHIFT_TEXTS}
    unknown = set(fields) - allowed
    if unknown:
        raise InvalidInput(f"变化没有这些字段可改：{', '.join(sorted(unknown))}")
    out = {
        name: plan.check_text(fields[name], label, plan.TEXT_MAX)
        for name, label in _SHIFT_TEXTS.items()
        if name in fields
    }
    if "tag" in fields:
        if fields["tag"] not in TAGS:
            raise InvalidInput(f"标记只能是空或「{TAGS[1]}」：{fields['tag']!r}")
        out["tag"] = fields["tag"]
    if "chapter_id" in fields:
        out["chapter_id"] = _check_chapter(s, card_id, fields["chapter_id"])
    if "person_id" in fields:
        if kind == PLOT and fields["person_id"] is not None:
            raise InvalidInput("情节转折不带人物")
        out["person_id"] = _check_person(s, fields["person_id"])
    return out


def _new_shift(s: Session, card_id: str, fields: dict) -> Shift:
    """校验并建一条变化（排在这张卡的变化末尾，已加进 s）。加一条和整体规划落笔共用。"""
    kind = fields.get("kind")
    if kind not in KINDS:
        raise InvalidInput(f"变化的类型必须是 {' / '.join(KINDS)}：{kind!r}")
    values = _checked_shift(s, card_id, {k: v for k, v in fields.items() if k != "kind"}, kind)
    if kind == PERSON and not values.get("person_id"):
        raise InvalidInput("人物状态变化要指明是哪个人物")
    last = s.scalar(select(func.coalesce(func.max(Shift.position), 0)).where(Shift.card_id == card_id))
    row = Shift(id=ids.new_id(s), card_id=card_id, position=last + 1, kind=kind, **values)
    s.add(row)
    s.flush()
    return row


def _shift_row(s: Session, card_id: str, shift_id: str) -> Shift:
    ids.check_id(shift_id, "变化")
    row = s.get(Shift, shift_id)
    if row is None or row.card_id != card_id:
        raise NotFound("找不到这一条变化")
    return row


def add_shift(root: Path, novel_id: str, card_id: str, fields: dict, *, volume: str) -> dict:
    """加一条变化。fields 要有 kind（plot / person），人物状态变化还要有 person_id；chapter_id 可空（没有对应章）。"""
    with novels.session(root, novel_id) as s:
        plan.card_row(s, card_id, volume)
        return _shift_dict(_new_shift(s, card_id, fields))


def write_shift(root: Path, novel_id: str, card_id: str, shift_id: str, fields: dict, *, volume: str) -> None:
    """改一条变化的内容、章、人物、标记；类型建了就不能改。"""
    with novels.session(root, novel_id) as s:
        plan.card_row(s, card_id, volume)
        row = _shift_row(s, card_id, shift_id)
        for name, value in _checked_shift(s, card_id, fields, row.kind).items():
            setattr(row, name, value)
        if row.kind == PERSON and not row.person_id:
            raise InvalidInput("人物状态变化要指明是哪个人物")


def delete_shift(root: Path, novel_id: str, card_id: str, shift_id: str, *, volume: str) -> None:
    with novels.session(root, novel_id) as s:
        plan.card_row(s, card_id, volume)
        s.delete(_shift_row(s, card_id, shift_id))


# ---- 整体规划落笔，以及建议卡的拒绝（恢复规划前的样子）----

HAS_WRITTEN = "这张卡已经有写好或写到一半的章了，不能重新规划。想重来，先把这些章删掉（删除这一章在章的“…”菜单里）。"
NOT_PENDING = "这张卡已经认可或开始写了，不能再拒绝"
NOT_REJECTED = "这张卡没有被拒绝，不需要撤销"

_CHAPTER_COLS = (
    "position",
    "source",
    "created",
    "task",
    "end_state",
    "needs",
    "withheld",
    "summary",
    "unit_id",
    "lines",
    "switches",
    "tension",
)
_UNIT_COLS = ("position", "name", "phase", "functions", "secondary", "lines")
_SHIFT_COLS = ("position", "chapter_id", "kind", "content", "person_id", "before", "after", "tag")


def _ledger_snapshot(s: Session, chapter_ids: list[str]) -> dict:
    """这些章名下的知情条目和它们的事实（章被换掉后条目随章级联删除，拒绝规划时要加回来）。"""
    knowings = list(s.scalars(select(Knowing).where(Knowing.chapter_id.in_(chapter_ids))))
    facts = s.scalars(select(Fact).where(Fact.id.in_({k.fact_id for k in knowings})))
    return {
        "knowings": [
            {"id": k.id, "fact_id": k.fact_id, "who": k.who, "chapter_id": k.chapter_id, "done": k.done}
            for k in knowings
        ],
        "facts": [{"id": f.id, "text": f.text, "created": f.created} for f in facts],
    }


def _restore_ledger(s: Session, snap: dict) -> None:
    """还原快照里的知情条目：事实已被清掉的按原 id 加回（同文字的事实还在就用它）；
    这个人对这件事现在已经有条目的（别的章登记的）不再加，章没了的跳过。要在快照里的章已经还原之后调。"""
    facts = {f.text: f for f in s.scalars(select(Fact))}
    for d in snap["facts"]:
        if d["text"] not in facts:
            facts[d["text"]] = Fact(**d)
            s.add(facts[d["text"]])
    s.flush()
    by_old_id = {d["id"]: facts[d["text"]].id for d in snap["facts"]}
    known = set(s.execute(select(Knowing.fact_id, Knowing.who)).all())
    for d in snap["knowings"]:
        fact_id = by_old_id[d["fact_id"]]
        if s.get(Chapter, d["chapter_id"]) is not None and (fact_id, d["who"]) not in known:
            known.add((fact_id, d["who"]))
            s.add(Knowing(**{**d, "fact_id": fact_id}))
    s.flush()


def _snapshot(
    card: Card,
    chapters: list[Chapter],
    shifts: list[Shift],
    unit_rows: list[Unit],
    seed_snapshot: dict,
    ledger_snapshot: dict,
) -> dict:
    """规划前的样子：卡纲正文（重新规划会更新"故事介绍"）、终点、单元、待写章、转折点（含不会被清的情节转折点，只为接回它们指向的章）、规划出的资源变化、候选线、计划中的伏笔。保留各行的 id，章和转折点的指向才还原得回去。"""
    return {
        "seeds": seed_snapshot,
        "ledger": ledger_snapshot,
        "body": card.body,
        "planned_at": card.planned_at,
        "planned_inputs": card.planned_inputs,
        "endpoint": card.endpoint,
        "planned_resources": card.planned_resources,
        "candidate_lines": card.candidate_lines,
        "units": [{"id": u.id, **{k: getattr(u, k) for k in _UNIT_COLS}} for u in unit_rows],
        "chapters": [{"id": c.id, **{k: getattr(c, k) for k in _CHAPTER_COLS}} for c in chapters],
        "shifts": [{"id": sh.id, **{k: getattr(sh, k) for k in _SHIFT_COLS}} for sh in shifts],
    }


def _clear_plan(s: Session, card_id: str, keep: set[str] = frozenset()) -> None:
    """删掉这张卡的待写章（keep 里的章 id 留着：被沿用、或还原时要原地接回的章）、它们名下计划中的伏笔、人物状态变化和单元。
    情节转折点是作者手加的，留着（它指向的待写章被删后只失去归属）；人物状态变化是规划产出的，要显式删，
    但 keep 里的章挂着的不删：章没换 id，变化行原样留着（重建会被拒：人物删了之后 person_id 是空的）。"""
    s.execute(
        delete(Shift).where(
            Shift.card_id == card_id,
            Shift.kind == PERSON,
            or_(Shift.chapter_id.is_(None), Shift.chapter_id.not_in(list(keep))),
        )
    )
    doomed = Chapter.card_id == card_id, Chapter.status == plan.PLANNED, Chapter.id.not_in(list(keep))
    proposals.drop_for_chapters(s, list(s.scalars(select(Chapter.id).where(*doomed))))  # 要在删章之前：删了就找不到
    s.execute(delete(Chapter).where(*doomed))
    s.execute(delete(Unit).where(Unit.card_id == card_id))
    s.flush()


def _drop_candidates(s: Session, card: Card) -> None:
    """规划被换掉或拒绝：这一次规划建的候选线里没人动过的删掉，引用跟着清（含卡自己的 candidate_lines）。"""
    proposals.drop_candidates(s, list(card.candidate_lines), owner_card_id=card.id)
    card.candidate_lines = []


def _live_lines(s: Session, items: list[dict]) -> list[dict]:
    """涉及的线里指着已经不存在的线的项去掉：还原旧规划时，旧规划的候选线可能已被新规划那次清掉了。"""
    wanted = {i["line_id"] for i in items}
    alive = set(s.scalars(select(Line.id).where(Line.id.in_(wanted)))) if wanted else set()
    return [i for i in items if i["line_id"] in alive]


def _restore_snapshot(s: Session, card: Card) -> None:
    snap = card.snapshot
    # 规划前就有、现在还在的章不删，原地改回去：id 和挂在它上面的东西不动
    _clear_plan(s, card.id, {c["id"] for c in snap["chapters"]})
    _drop_candidates(s, card)  # 被拒绝的是现在这份规划，它的候选线先清
    card.endpoint = snap["endpoint"]
    if "body" in snap:  # 旧快照没有这一项
        card.body = snap["body"]
    card.planned_at = snap.get("planned_at", "")
    card.planned_inputs = snap.get("planned_inputs", "")
    card.planned_resources = snap.get("planned_resources", [])  # 旧快照没有这几项
    card.candidate_lines = list(
        s.scalars(select(Line.id).where(Line.id.in_(snap.get("candidate_lines", [])), Line.state == lines.PENDING))
    )
    for u in snap.get("units", []):
        s.add(Unit(card_id=card.id, **{**u, "lines": _live_lines(s, u["lines"])}))
    s.flush()  # 章指向单元（外键开着），单元先落库
    for c in snap["chapters"]:
        fields = {**c, "lines": _live_lines(s, c["lines"])}
        if (row := s.get(Chapter, c["id"])) is None:
            s.add(Chapter(card_id=card.id, status=plan.PLANNED, **fields))
        else:
            for name, value in fields.items():
                setattr(row, name, value)
    s.flush()  # 转折点指向章，章先落库
    if "seeds" in snap:  # 旧快照没有这一项
        seeds.restore(s, snap["seeds"])
    if "ledger" in snap:  # 旧快照没有这一项
        _restore_ledger(s, snap["ledger"])
        ledger.drop_orphan_facts(s)
    for sh in snap["shifts"]:
        if s.scalar(select(Shift.id).where(Shift.id == sh["id"])) is not None:  # 情节转折点没被清，只把指向的章接回去
            s.execute(update(Shift).where(Shift.id == sh["id"]).values(chapter_id=sh["chapter_id"]))
            continue
        if sh["person_id"] is not None and s.get(Person, sh["person_id"]) is None:
            if sh["kind"] == PERSON:  # 人物状态变化没了人物就没有意义
                continue
            sh = {**sh, "person_id": None}
        s.add(Shift(card_id=card.id, **sh))


CANDIDATE_MARKS = ("is_main", "is_long", "main_impact", "planned_clash", "people_note")


def candidate_marks(spec: dict) -> dict:
    """新线候选字典里的类别标记和三段文字（给了的才带）：候选线待确认时就存着，作者采纳时一起生效
    （采纳时全书已有别的主线，lines.accept 会丢掉它的 is_main）。"""
    return {k: spec[k] for k in CANDIDATE_MARKS if k in spec}


def _candidate_lines(s: Session, novel_id: str, specs: list[dict]) -> dict[str, str]:
    """新线候选 -> {线名: 线 id}：建成待确认的线（带候选的主线、长线建议和三段文字，见 candidate_marks）；
    全书里已有同名的待确认线（别的卡建的）就复用它。"""
    out = {}
    for spec in specs:
        existing = s.scalar(select(Line).where(Line.name == spec["name"]))
        if existing is not None and existing.state != lines.PENDING:
            raise InvalidInput(f"新线候选「{spec['name']}」和线库里已确认的线重名")
        out[spec["name"]] = (
            existing
            or lines.new_line(s, novel_id, spec["name"], spec["role"], state=lines.PENDING, **candidate_marks(spec))
        ).id
    return out


def _seed_specs_with_line_ids(s: Session, spec: dict | None, candidates: dict[str, str]) -> dict | None:
    """一章的伏笔规划里 plant 项按线名写的 line（可空），换成 apply_plan_seeds 要的 line_id（候选线、库里的线都认）。"""
    if not spec:
        return spec
    plant = []
    for item in spec.get("plant", []):
        item = dict(item)
        if name := item.pop("line", None):
            item["line_id"] = candidates.get(name) or s.scalar(select(Line.id).where(Line.name == name))
            if item["line_id"] is None:
                raise InvalidInput(f"规划里伏笔挂的线「{name}」不在线库里")
        plant.append(item)
    return {**spec, "plant": plant}


def _resolve_lines(s: Session, uses: list[dict], candidates: dict[str, str]) -> list[dict]:
    """规划里按线名写的涉及的线 [{name, note, closes_line}] -> 库里的 [{line_id, note, closes_line}]；同一条线只留先写的一处。"""
    out: dict[str, dict] = {}
    for use in uses:
        line_id = candidates.get(use["name"]) or s.scalar(select(Line.id).where(Line.name == use["name"]))
        if line_id is None:
            raise InvalidInput(f"规划里的线「{use['name']}」不在线库里")
        out.setdefault(line_id, {"line_id": line_id, "note": use["note"], "closes_line": use["closes_line"]})
    return list(out.values())


def _add_questions(card: Card, questions: list[str]) -> None:
    """缺信息的问题追加进卡（答案空＝待回答）；已经问过的不重复。"""
    asked = {q["q"] for q in card.questions}
    fresh = [{"q": q, "a": ""} for q in dict.fromkeys(questions) if q not in asked]
    if fresh:
        card.questions = [*card.questions, *fresh]


CHANGED_WHILE_PLANNING = "规划期间章表变了，请重新规划"


def replace_plan(
    root: Path,
    novel_id: str,
    card_id: str,
    card_plan: dict,
    *,
    volume: str,
    update_story: bool = False,
    expected_chapters: dict[int, str] | None = None,
) -> None:
    """AI 规划落笔：一个事务写终点、单元、章（都是待写章）、变化、规划出的资源变化、新线候选。卡上有写好或写到一半的章就拒绝，
    免得盖掉作者写的；只有待写章时，旧的待写章、单元、人物状态变化和上次的候选线先删再写（作者手加的情节转折点留着）。普通卡（pending 为空）被规划时，
    规划前的样子存进 snapshot、pending 变成 replan，等作者采纳或拒绝；新建的待采纳卡和已在待采纳的卡不动 pending
    （snapshot 保持最早那份）。作者改过的终点（card.touched）不覆盖。update_story：用规划的"故事"更新卡纲的"故事介绍"节
    （重新规划已有的卡才要；新建卡的正文本来就是起草出来的）；作者改过的不覆盖，拒绝时随 snapshot 还原。
    card_plan 是 {endpoint,
    units: [{name, phase, functions, secondary, lines: [{name, kind, note}]}],
    chapters: [{task, end_state, needs, withheld, switches, tension, unit(第几个单元，1 起), lines: [{name, kind, note}],
    seeds: {plant, close}（可缺，格式见 seeds.apply_plan_seeds）, knowings: [{fact, who}]（可缺，格式见 ledger.apply_plan_ledger）}],
    shifts: [{kind, chapter_no(第几章，1 起), content, person_id, before, after, tag}],
    planned_resources: [{person_id, resource, kind, chapter_no, note}],
    new_lines: [{name, role}], questions: [文字], planned_inputs: 这次规划看到的输入指纹（见 plan.planning_fingerprint，可缺）}；线按名字写，名字是库里已确认的线或 new_lines 里的候选；
    章数在 plan.MIN/MAX_CHAPTERS 之间。
    重新规划时 chapters 里的一项可以是 {reuse: 现有第几章, unit}：沿用这一章，保留原来的记录（id、状态、来源、创建日期、
    作者的标记、挂在上面的东西都不动），内容取库里的、不取调用方给的，只换位置和所属单元；其余各项是新内容，可带 replaces（取代现有第几章，
    只用于概述，这里不用）。现有第几章按先后从 1 数。没被沿用的现有待写章照旧删掉。
    沿用的章挂着的人物状态变化和属于它的规划资源变化原样保留（章没换 id，显示的章号随新位置变）；规划给的、指向沿用章的变化不采用
    （模型只为改写和新增的章写）。
    expected_chapters 是规划开始时现有章表的 {位置号: 章 id}，重新规划才给：沿用、改写是按位置号说的，模型调用期间作者加章、删章、挪章会让
    位置号错位，悄悄沿用到别的章；有沿用或改写时，现在的章表必须和它完全一样（含作者期间加的章：不然它会被当作"没沿用"静悄悄删掉），
    不一样就整体拒绝、什么都不改。一章都不沿用也不改写（整个重排）不依赖旧章，不核对。"""
    chapters = card_plan["chapters"]
    plan.check_chapter_count(len(chapters))
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        old = list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position)))
        if any(c.status != plan.PLANNED for c in old):
            raise InvalidInput(HAS_WRITTEN)
        by_number = dict(enumerate(old, 1))
        depends_on_old = any("reuse" in f or "replaces" in f for f in chapters)
        if (
            expected_chapters is not None
            and depends_on_old
            and {n: c.id for n, c in by_number.items()} != expected_chapters
        ):
            raise InvalidInput(CHANGED_WHILE_PLANNING)
        kept_numbers = [f["reuse"] for f in chapters if "reuse" in f]
        if len(set(kept_numbers)) != len(kept_numbers) or not set(kept_numbers) <= set(by_number):
            raise InvalidInput("沿用的章号必须是现有章表里的、且各只能用一次")
        kept_ids = {by_number[n].id for n in kept_numbers}
        kept_resources = [r for r in card.planned_resources if r["chapter_id"] in kept_ids]
        if card.pending == plan.NO_PENDING:
            old_shifts = list(s.scalars(select(Shift).where(Shift.card_id == card_id).order_by(Shift.position)))
            replaced = [c.id for c in old if c.id not in kept_ids]
            card.snapshot = _snapshot(
                card,
                old,
                old_shifts,
                units.card_units(s, card_id),
                seeds.snapshot(s, [c.id for c in old]),
                _ledger_snapshot(s, replaced),
            )
            card.pending = plan.PENDING_REPLAN
        _clear_plan(s, card_id, kept_ids)
        _drop_candidates(s, card)
        card.planned_at = stamp()
        card.planned_inputs = card_plan.get("planned_inputs", "")
        card.status = plan.WORKING  # 有了没写的章：已并入正文的卡自动回到施工中
        if "endpoint" not in card.touched:
            card.endpoint = plan.check_text(card_plan.get("endpoint", ""), "终点", plan.TEXT_MAX)
        if update_story and card_plan.get("story") and "story" not in card.touched:
            card.body = plan.with_section(card.body, plan.STORY_SECTION, card_plan["story"])
        candidates = _candidate_lines(s, novel_id, card_plan.get("new_lines", []))
        card.candidate_lines = list(candidates.values())
        unit_rows = units.replace_units(
            s,
            card_id,
            [{**u, "lines": _resolve_lines(s, u.get("lines", []), candidates)} for u in card_plan.get("units", [])],
        )
        rows, seed_specs, knowing_specs = [], [], []
        for position, fields in enumerate(chapters, 1):
            fields = {**fields}
            reuse = fields.pop("reuse", None)
            fields.pop("replaces", None)
            seed_spec = fields.pop("seeds", None)  # 伏笔不是章的列，章建好后交给 seeds
            knowing_spec = fields.pop("knowings", None)  # 谁知道同理，交给 ledger
            if (number := fields.pop("unit", None)) is not None:
                if not isinstance(number, int) or not 1 <= number <= len(unit_rows):
                    raise InvalidInput(f"第 {position} 章指向的第 {number!r} 个单元不存在")
                fields["unit_id"] = unit_rows[number - 1].id
            if reuse is not None:
                row = by_number[reuse]
                row.position, row.unit_id = position, fields.get("unit_id")
                rows.append(row)
                seed_specs.append(None)  # 沿用的章名下的伏笔原样保留
                knowing_specs.append(None)  # 知情条目同理，它们挂在章 id 上、章没换
                continue
            fields["lines"] = _resolve_lines(s, fields.get("lines", []), candidates)
            row = Chapter(
                id=ids.new_id(s),
                card_id=card_id,
                position=position,
                status=plan.PLANNED,
                source="ai",
                created=now()[:10],
                **plan.checked_chapter_fields(s, fields),
            )
            s.add(row)
            rows.append(row)
            seed_specs.append(seed_spec)
            knowing_specs.append(knowing_spec)
        s.flush()  # 变化按章 id 校验这张卡的章，章得先落库
        seeds.apply_plan_seeds(s, rows, [_seed_specs_with_line_ids(s, x, candidates) for x in seed_specs])
        ledger.apply_plan_ledger(s, rows, knowing_specs)

        def chapter_of(item: dict) -> Chapter:
            number = item.get("chapter_no")
            if not isinstance(number, int) or not 1 <= number <= len(rows):
                raise InvalidInput(f"变化指向的第 {number!r} 章不在这张卡的章里")
            return rows[number - 1]

        for shift in card_plan.get("shifts", []):
            if chapter_of(shift).id not in kept_ids:
                _new_shift(
                    s,
                    card_id,
                    {**{k: v for k, v in shift.items() if k != "chapter_no"}, "chapter_id": chapter_of(shift).id},
                )
        card.planned_resources = kept_resources + [
            {
                "person_id": r["person_id"],
                "resource": r["resource"],
                "kind": r["kind"],
                "chapter_id": chapter_of(r).id,
                "note": r.get("note", ""),
            }
            for r in card_plan.get("planned_resources", [])
            if chapter_of(r).id not in kept_ids
        ]
        _add_questions(card, card_plan.get("questions", []))


def _release_beats(s: Session, card: Card) -> None:
    """拒绝建议卡：它合成的节拍放回"没合成"，id 记在卡上，撤销拒绝时挂回。
    直接用 Beat 模型而不 import beats：beats 已经 import 这个文件。"""
    beats = list(s.scalars(select(Beat).where(Beat.card_id == card.id)))
    card.released_beats = [b.id for b in beats]
    for beat in beats:
        beat.card_id = None


def _retake_beats(s: Session, card: Card) -> None:
    """撤销拒绝：把放回去的节拍挂回这张卡；已经被删的跳过，只挂回还在的；有被别的卡占了的、或挂回去后这张卡的节拍
    不挨在一起的（拒绝之后节拍被挪过），一个都不挂并拒绝撤销。连续校验和认领共用 beats.check_together。"""
    from novel_platform.storage import beats  # beats 引用 cardplan，放在顶部会成环

    alive = [b for b in (s.get(Beat, beat_id) for beat_id in card.released_beats) if b is not None]
    for beat in alive:
        if beat.card_id is not None:
            other = s.get(Card, beat.card_id)
            raise InvalidInput(f"节拍「{beat.goal[:10]}」已经合进卡「{plan.card_title(other.body)}」")
    beats.check_together(s, card.volume_id, [b.id for b in alive], card.id)
    for beat in alive:
        beat.card_id = card.id
    card.released_beats = []


def reject_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> None:
    """拒绝建议卡，只有待采纳（new / replan）的卡能拒绝，在这一处校验：认可之后卡可能已经写了章，不能再让旧建议卡把它丢掉。
    new：软删除，章、转折点、终点原样留着，撤销就是改回去；replan：一个事务还原规划前的终点、待写章、转折点。
    两种都清掉这份规划建的候选线里没人动过的。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        if card.pending == plan.PENDING_NEW:
            _drop_candidates(s, card)
            card.pending = plan.PENDING_REJECTED
            _release_beats(s, card)
        elif card.pending == plan.PENDING_REPLAN and card.snapshot is not None:
            _restore_snapshot(s, card)
            card.pending, card.snapshot = plan.NO_PENDING, None
        else:
            raise InvalidInput(NOT_PENDING)


def restore_rejected(root: Path, novel_id: str, card_id: str, *, volume: str) -> None:
    """撤销拒绝：被拒绝的卡变回待采纳。"""
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        if card.pending != plan.PENDING_REJECTED:
            raise InvalidInput(NOT_REJECTED)
        _retake_beats(s, card)
        card.pending = plan.PENDING_NEW
