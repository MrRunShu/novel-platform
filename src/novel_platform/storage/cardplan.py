"""一张卡的"规划"这一层的存取：终点（在 Card 上，plan.set_card_endpoint 改）、章计划（在 Chapter 上，
plan.update_chapter 改）和转折点、人物状态变化（Shift，这里管）。plan.py 管卷、卡、章单个对象，这里管把它们合起来看和整体落笔。
"""

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, ids, novels, plan, planview
from novel_platform.storage.files import now
from novel_platform.storage.models import Chapter, Person, Shift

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
    """needs 里库里已经没有的 ref（设定、派系、人物被删了）。"""
    out = []
    for ref in needs:
        kind, _, obj_id = ref.partition(":")
        if s.get(plan.NEED_MODELS[kind], obj_id) is None:
            out.append(ref)
    return out


def expand_needs(root: Path, novel_id: str, needs: list[str]) -> list[dict]:
    """章需要的设定 ref -> [{ref, name}]，给界面显示名字；已经被删掉的跳过（计划警告里会提）。"""
    out = []
    for ref in needs:
        try:
            _, entry = docs.find_object(root, novel_id, ref.partition(":")[2])
        except NotFound:
            continue
        out.append({"ref": ref, "name": entry["name"]})
    return out


def read_plan(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    """{endpoint, chapters, shifts, warnings}。chapters 含待写章，每项是章的计划字段（不含正文）加 missing_needs；
    shifts 按 position。"""
    endpoint = plan.read_card(root, novel_id, card_id, volume=volume)["endpoint"]
    rows = plan.read_card_chapters(root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    with novels.session(root, novel_id) as s:
        chapters = [
            {
                **{k: c[k] for k in ("id", "position", "status", "task", "end_state", "needs", "withheld", "summary")},
                "check": c["check"],
                "missing_needs": _missing_needs(s, c["needs"]),
            }
            for c in rows
        ]
        shifts = [
            _shift_dict(sh) for sh in s.scalars(select(Shift).where(Shift.card_id == card_id).order_by(Shift.position))
        ]
    card_plan = {"endpoint": endpoint, "chapters": chapters, "shifts": shifts}
    return {**card_plan, "warnings": planview.plan_warnings(card_plan)}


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


def replace_plan(root: Path, novel_id: str, card_id: str, card_plan: dict, *, volume: str) -> None:
    """AI 规划落笔：一个事务写终点、章（都是待写章）、变化。只在这张卡还没有任何章记录时能调，
    免得盖掉作者已经改过的计划。card_plan 是 {endpoint, chapters: [{task, end_state, needs, withheld}],
    shifts: [{kind, chapter_no(第几章，1 起), content, person_id, before, after, tag}]}；章数在 plan.MIN/MAX_CHAPTERS 之间。"""
    chapters = card_plan["chapters"]
    plan.check_chapter_count(len(chapters))
    with novels.session(root, novel_id) as s:
        card = plan.card_row(s, card_id, volume)
        if s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id)):
            raise InvalidInput("这张卡已经有章了，不能整体换掉章计划")
        card.endpoint = plan.check_text(card_plan.get("endpoint", ""), "终点", plan.TEXT_MAX)
        rows = []
        for position, fields in enumerate(chapters, 1):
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
        s.flush()  # 变化按章 id 校验这张卡的章，章得先落库
        for shift in card_plan.get("shifts", []):
            number = shift.get("chapter_no")
            if not isinstance(number, int) or not 1 <= number <= len(rows):
                raise InvalidInput(f"变化指向的第 {number!r} 章不在这张卡的章里")
            _new_shift(
                s, card_id, {**{k: v for k, v in shift.items() if k != "chapter_no"}, "chapter_id": rows[number - 1].id}
            )
