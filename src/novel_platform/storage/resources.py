"""人物的状态和资源。状态是长期跟着人的东西（等级、身份），换过的值留作旧值；资源是会消耗的东西，
它现在的状态不单存，从它已确认的变化里取最后一条（resource_state 只此一处）。待确认（pending）的资源和变化
不计入状态，只在 read_person_sheet 里带 state 标出来，等作者采纳或拒绝。
资源可以带数量（现金、金币）：同样不单存，是已确认变化的增减量（delta）按发生先后相加（_amount 只此一处）；
任何时候累计都不能小于 0，小于 0 是欠债，要记成线，不记负资源（_check_amount 只此一处，改动后调用）。
"""

import math
from collections.abc import Callable, Iterable
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, checks, docs, ids, lines, novels, proposals, timeline
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Chapter, Person, PersonState, Resource, ResourceChange
from novel_platform.storage.timeline import Place, Timeline

KINDS = ("获得", "使用", "消耗", "变化")
_HELD = "持有"
_USED_UP = "已用完"
STANCE = "立场"  # 人物状态里的这一项显示在派系列表的人物行上
# 变化后的状态词默认值；"变化"（损耗、升级、待卖）的词因事而异，调用方不给就当还持有
_DEFAULT_RESULT = {"获得": _HELD, "使用": _HELD, "消耗": _USED_UP, "变化": _HELD}
_SPENDING = ("使用", "消耗")  # 用数量记的资源，这两种要看还剩多少才知道是不是用完
NAME_MAX = 60
UNIT_MAX = 10
PENDING_MODELS = (Resource, ResourceChange, PersonState)  # 能是待确认的三张表；采纳、拒绝按 id 在这里找
_PERSON_REFS = ((Card, "people", None), (Card, "planned_resources", "person_id"))


def _person(s: Session, person_id) -> Person:
    ids.check_id(person_id, "人物")
    row = s.get(Person, person_id)
    if row is None:
        raise NotFound("找不到这个人物")
    return row


def _resource(s: Session, resource_id) -> Resource:
    ids.check_id(resource_id, "资源")
    row = s.get(Resource, resource_id)
    if row is None:
        raise NotFound("找不到这件资源")
    return row


def _check_ref(s: Session, novel_id: str, value):
    """等级引用（状态的 ref、资源的 grade_ref）指向能力与规则里的路径：None 是不指；否则对着这本书现在的力量体系校验，
    规矩只在 abilities.check_ref。只在写入时查，已存的旧引用读出不查。"""
    return None if value is None else abilities.check_ref(novels.get_book(s, novel_id).abilities, value)


def _check_chapter(s: Session, chapter_id) -> str | None:
    if chapter_id is not None and s.get(Chapter, ids.check_id(chapter_id, "章")) is None:
        raise NotFound("找不到这一章")
    return chapter_id


def _label(s: Session, chapter_id: str | None, label) -> str:
    """ "第 N 章"的文字：调用方给了就用，没给就按章算。"""
    label = checks.check_text(label, "章的标注", NAME_MAX)
    return label or (lines.chapter_label(s, chapter_id) if chapter_id else "")


# ---- 状态 ----


def set_state(
    root: Path,
    novel_id: str,
    person_id: str,
    item: str,
    value: str,
    *,
    ref=None,
    chapter_id: str | None = None,
    label: str = "",
    state: str = "",
) -> dict:
    """给人物的某一项状态记一个新值（旧值留着，不改）。seq 在这个人物内递增，当前值就是同一项里已确认的最大 seq 的那一行。
    state 为 pending 是模型提出、待作者确认的，确认之前不算当前值。"""
    if state not in ("", lines.PENDING):
        raise InvalidInput(f"状态的状态只能是空或 {lines.PENDING}")
    with novels.session(root, novel_id) as s:
        _person(s, person_id)
        item = checks.check_text(item, "状态项", NAME_MAX)
        value = checks.check_text(value, "状态的值", checks.TEXT_MAX)
        if not item or not value:
            raise InvalidInput("状态要有项名和值")
        top = s.scalar(select(func.coalesce(func.max(PersonState.seq), 0)).where(PersonState.person_id == person_id))
        row = PersonState(
            id=ids.new_id(s),
            person_id=person_id,
            item=item,
            value=value,
            ref=_check_ref(s, novel_id, ref),
            chapter_id=_check_chapter(s, chapter_id),
            label=_label(s, chapter_id, label),
            seq=top + 1,
            state=state,
        )
        s.add(row)
        s.flush()
        return _state_dict(row)


Here = tuple[Timeline, Place]  # 截到哪一章：(全书此刻的先后, 那一章的位置)


def _before(card_id: str | None, chapter_id: str | None, here: Here | None) -> bool:
    """发生在这张卡、这一章的事算不算在 here 之前；here 为 None 不截断。归属已删、位置不明的当旧事算在前
    （和 _ordered_changes 排在最前一致）。"之前"的口径本身在 timeline.precedes。"""
    if here is None:
        return True
    order, place_here = here
    place = order.place(card_id, chapter_id)
    return place is None or timeline.precedes(place, place_here)


def _here(s: Session, chapter_id: str | None) -> Here | None:
    if chapter_id is None:
        return None
    order = Timeline(s)
    place = order.chapter(ids.check_id(chapter_id, "章"))
    if place is None:
        raise NotFound("找不到这一章")
    return order, place


def _states_by_item(s: Session, person_id: str, here: Here | None = None) -> list[list[PersonState]]:
    """每一项状态的全部已确认取值，旧的在前、当前值在最后；待确认的不算。here 给了就只要在它之前的。"""
    by_item: dict[str, list[PersonState]] = {}
    for row in s.scalars(
        select(PersonState).where(PersonState.person_id == person_id, PersonState.state == "").order_by(PersonState.seq)
    ):
        if _before(None, row.chapter_id, here):
            by_item.setdefault(row.item, []).append(row)
    return list(by_item.values())


def current_states(root: Path, novel_id: str, person_id: str, *, before_chapter: str | None = None) -> list[dict]:
    """人物现在的各项状态 [{item, value, label}]（label 是哪一章变的）；写章把它并进这个人物的设定。
    before_chapter 给了就只取在这一章之前发生的：重写前面的章时不能混进后面章才发生的事。"""
    with novels.session(root, novel_id) as s:
        _person(s, person_id)
        return [
            {"item": rows[-1].item, "value": rows[-1].value, "label": rows[-1].label}
            for rows in _states_by_item(s, person_id, _here(s, before_chapter))
        ]


def _state_dict(row: PersonState) -> dict:
    return {
        "id": row.id,
        "item": row.item,
        "value": row.value,
        "ref": row.ref,
        "chapter_id": row.chapter_id,
        "label": row.label,
        "state": row.state,
    }


# ---- 资源 ----


def _check_delta(value) -> float | None:
    """增减量：数字（正为增、负为减）或 None（这次变化不记数量）。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidInput("增减量必须是数字")
    try:
        number = float(value)  # 太大的整数（10**400）在这里抛 OverflowError
    except OverflowError:
        raise InvalidInput("增减量必须是有限的数字") from None
    if not math.isfinite(number):
        raise InvalidInput("增减量必须是有限的数字")
    if number == 0:
        raise InvalidInput("增减量不能是 0；不记数量就不要填")
    return number


def _default_result(s: Session, resource_id: str, kind: str, delta: float | None, skip_id: str | None = None) -> str:
    """没给状态词时的默认。用数量记的资源（这次带了增减量，或之前已有数量），使用、消耗之后还剩数量就仍是持有，
    只有归零才是已用完——否则消耗一笔就把还有一千多的整件资源显示成已用完。skip_id 是正在改的那条自己。"""
    if kind not in _SPENDING:
        return _DEFAULT_RESULT[kind]
    before = _amount([c for c in _ordered_changes(s, resource_id) if c.id != skip_id])
    if before is None and delta is None:
        return _DEFAULT_RESULT[kind]
    return _HELD if round((before or 0) + (delta or 0), 6) > 0 else _USED_UP


def add_resource(
    root: Path,
    novel_id: str,
    person_id: str,
    name: str,
    note: str = "",
    *,
    grade_ref=None,
    state: str = "",
    unit: str = "",
) -> dict:
    """给人物加一件资源（同一个人物内不重名）。state 为 pending 是模型提出、待作者确认的。"""
    if state not in ("", lines.PENDING):
        raise InvalidInput(f"资源的状态只能是空或 {lines.PENDING}")
    with novels.session(root, novel_id) as s:
        _person(s, person_id)
        name = checks.check_text(name, "资源名", NAME_MAX)
        if not name:
            raise InvalidInput("资源名不能为空")
        if s.scalar(select(Resource.id).where(Resource.person_id == person_id, Resource.name == name)):
            raise InvalidInput(f"这个人物已经有资源「{name}」")
        row = Resource(
            id=ids.new_id(s),
            person_id=person_id,
            name=name,
            note=checks.check_text(note, "资源说明", checks.TEXT_MAX),
            state=state,
            grade_ref=_check_ref(s, novel_id, grade_ref),
            unit=checks.check_text(unit, "资源的单位", UNIT_MAX),
            created=stamp(),
        )
        s.add(row)
        s.flush()
        return _resource_dict(row, [], "")


def edit_resource(root: Path, novel_id: str, resource_id: str, fields: dict) -> dict:
    """改资源的名字、说明、单位、等级引用；fields 里没有的键不动，grade_ref 给 None 就是清掉。"""
    with novels.session(root, novel_id) as s:
        row = _resource(s, resource_id)
        if "name" in fields:
            name = checks.check_text(fields["name"], "资源名", NAME_MAX)
            if not name:
                raise InvalidInput("资源名不能为空")
            if s.scalar(
                select(Resource.id).where(
                    Resource.person_id == row.person_id, Resource.name == name, Resource.id != row.id
                )
            ):
                raise InvalidInput(f"这个人物已经有资源「{name}」")
            row.name = name
        if "note" in fields:
            row.note = checks.check_text(fields["note"], "资源说明", checks.TEXT_MAX)
        if "unit" in fields:
            row.unit = checks.check_text(fields["unit"], "资源的单位", UNIT_MAX)
        if "grade_ref" in fields:
            row.grade_ref = _check_ref(s, novel_id, fields["grade_ref"])
        s.flush()
        return _resource_dict(row, _ordered_changes(s, row.id), resource_state(s, row.id))


def ensure_resource(root: Path, novel_id: str, person_id: str, name: str, note: str = "") -> str:
    """人物这件资源的 id：已经有（不管是否待确认）就用它，没有就新建成待确认的。写完后更新提出资源变化时用。"""
    with novels.session(root, novel_id) as s:
        _person(s, person_id)
        found = s.scalar(select(Resource.id).where(Resource.person_id == person_id, Resource.name == name.strip()))
    return found or add_resource(root, novel_id, person_id, name, note, state=lines.PENDING)["id"]


def propose_held(root: Path, novel_id: str, person_id: str, name: str, note: str = "") -> None:
    """提出人物持有的一件资源（金手指之类）：资源待确认，再补一条待确认的"获得"，作者采纳一次就两样都进来；
    这件资源已经有变化记录的不重复补。"""
    resource_id = ensure_resource(root, novel_id, person_id, name, note)
    with novels.session(root, novel_id) as s:
        has_change = s.scalar(select(ResourceChange.id).where(ResourceChange.resource_id == resource_id).limit(1))
    if has_change is None:
        add_change(root, novel_id, resource_id, KINDS[0], state=lines.PENDING)


def propose_holdings(
    root: Path, novel_id: str, categories: dict[str, str], held: list[dict], states: list[dict]
) -> tuple[list[str], list[str]]:
    """模型按人名提出的资源 [{人物, 名称, 说明}] 和状态 [{人物, 项, 值}]，都存成待确认。一条不行不连累别的：
    返回 (存下的, 跳过的及原因)。"""
    people: dict[str, str] = {}
    for entry in docs.list_docs(root, novel_id, categories):
        for person in entry.get("people", []):
            people.setdefault(person["name"], person["id"])
    stored, skipped = [], []
    for kind, key, items in (("资源", "名称", held), ("状态", "项", states)):
        for item in items:
            who, what = str(item.get("人物") or ""), str(item.get(key) or "")
            label = f"{who}的{kind}「{what}」"
            if who not in people:
                skipped.append(f"{label}：设定里没有这个人物")
                continue
            try:
                if kind == "资源":
                    propose_held(root, novel_id, people[who], what, str(item.get("说明") or ""))
                else:
                    set_state(root, novel_id, people[who], what, str(item.get("值") or ""), state=lines.PENDING)
            except InvalidInput as exc:
                skipped.append(f"{label}：{exc}")
                continue
            stored.append(label)
    return stored, skipped


def add_change(
    root: Path,
    novel_id: str,
    resource_id: str,
    kind: str,
    *,
    result: str = "",
    card_id: str | None = None,
    chapter_id: str | None = None,
    label: str = "",
    note: str = "",
    state: str = "",
    delta: float | None = None,
) -> dict:
    """记一次资源变化。result 是变化后的状态词，不给就按种类取默认（见 _default_result）。
    delta 是数量的增减量，不给就是这次不记数量；会让累计数量小于 0 的拒绝。"""
    if kind not in KINDS:
        raise InvalidInput(f"资源变化的种类只能是 {' / '.join(KINDS)}：{kind!r}")
    if state not in ("", lines.PENDING):
        raise InvalidInput(f"资源变化的状态只能是空或 {lines.PENDING}")
    delta = _check_delta(delta)
    with novels.session(root, novel_id) as s:
        _resource(s, resource_id)
        if card_id is not None and s.get(Card, ids.check_id(card_id, "故事卡")) is None:
            raise NotFound("找不到这张故事卡")
        row = ResourceChange(
            id=ids.new_id(s),
            resource_id=resource_id,
            kind=kind,
            result=checks.check_text(result, "变化后的状态", NAME_MAX) or _default_result(s, resource_id, kind, delta),
            card_id=card_id,
            chapter_id=_check_chapter(s, chapter_id),
            label=_label(s, chapter_id, label),
            note=checks.check_text(note, "变化说明", checks.TEXT_MAX),
            delta=delta,
            state=state,
            created=stamp(),
        )
        s.add(row)
        _check_amount(s, resource_id)
        return _change_dict(row)


def edit_change(root: Path, novel_id: str, change_id: str, fields: dict) -> dict:
    """改一条资源变化（待确认的、已确认的都行）的说明、变化后的状态和增减量；fields 里没有的键不动，说明可以清空，
    delta 给 None 就是清掉。规则同 add_change：result 给空串回到该种类的默认；改后累计数量小于 0 的拒绝。"""
    with novels.session(root, novel_id) as s:
        row = s.get(ResourceChange, ids.check_id(change_id, "资源变化"))
        if row is None:
            raise NotFound("找不到这条资源变化")
        if "note" in fields:
            row.note = checks.check_text(fields["note"], "变化说明", checks.TEXT_MAX)
        if "delta" in fields:
            row.delta = _check_delta(fields["delta"])
            _check_amount(s, row.resource_id)
        if "result" in fields:
            row.result = checks.check_text(fields["result"], "变化后的状态", NAME_MAX) or _default_result(
                s, row.resource_id, row.kind, row.delta, row.id
            )
        s.flush()
        return _change_dict(row)


def _change_dict(row: ResourceChange) -> dict:
    out = {
        "id": row.id,
        "kind": row.kind,
        "result": row.result,
        "card_id": row.card_id,
        "chapter_id": row.chapter_id,
        "label": row.label,
        "note": row.note,
        "state": row.state,
    }
    if row.delta is not None:
        out["delta"] = _tidy(row.delta)
    return out


def _ordered_changes(s: Session, resource_id: str, here: Here | None = None) -> list[ResourceChange]:
    """按发生的先后：故事里的位置，再按创建时间。归属被删的变化没有位置，排在最前（当旧事）。here 给了就只要在它之前的。"""
    order = here[0] if here else Timeline(s)

    def key(change: ResourceChange) -> tuple:
        place = order.place(change.card_id, change.chapter_id)
        return (place.at if place else (0, 0), change.created)

    changes = s.scalars(select(ResourceChange).where(ResourceChange.resource_id == resource_id))
    return sorted((c for c in changes if _before(c.card_id, c.chapter_id, here)), key=key)


def _confirmed(changes: list[ResourceChange]) -> list[ResourceChange]:
    return [c for c in changes if c.state != lines.PENDING]


def _status(changes: list[ResourceChange]) -> str:
    """资源现在的状态：最后一条已确认变化的结果；还没有已确认变化，资源既然在册就算持有。"""
    confirmed = _confirmed(changes)
    return confirmed[-1].result if confirmed else _HELD


def resource_state(s: Session, resource_id: str, here: Here | None = None) -> str:
    return _status(_ordered_changes(s, resource_id, here))


def _tidy(number: float) -> int | float:
    """浮点相加会带出尾巴；去掉，整数不带小数点（2909.0 -> 2909）。"""
    number = round(number, 6)
    return int(number) if number.is_integer() else number


def _deltas(changes: list[ResourceChange]) -> list[float]:
    return [c.delta for c in _confirmed(changes) if c.delta is not None]


def _amount(changes: list[ResourceChange]) -> int | float | None:
    """资源现在的数量：已确认变化的增减量之和；没有任何一条带增减量就是 None（这件资源不记数量）。"""
    deltas = _deltas(changes)
    return _tidy(sum(deltas)) if deltas else None


def amount_of(s: Session, resource_id: str, here: Here | None = None) -> int | float | None:
    return _amount(_ordered_changes(s, resource_id, here))


def _check_amount(s: Session, resource_id: str) -> None:
    """改动之后调用，否则抛 InvalidInput、事务回滚。小于 0 就是欠债，要记成线，不记负资源。
    新增、改增减量、采纳、删除、往更早的章里插入都经过这里。规则：
    1. 最终总数不能小于 0；
    2. 在有位置（还指着活着的卡或章）的变化处，按先后累计的数量也不能小于 0。
    没有位置的变化（手写时没填章，或它的章后来被删了，外键把 chapter_id 清成空）排在最前、不查中间步：
    它们已经没有时间线可言，若也查中间步，删掉一章就可能让这件资源永远改不动（累计被排到最前的负数拖成负）。
    它们的增减量仍计入后面所有位置的累计和最终总数。"""
    s.flush()
    changes = [c for c in _ordered_changes(s, resource_id) if c.state != lines.PENDING and c.delta is not None]
    total = 0.0
    first_low = None  # (位置文字, 累计)：有位置的变化处，累计第一次小于 0 的地方
    order = Timeline(s)
    for c in changes:
        total += c.delta
        if first_low is None and round(total, 6) < 0 and order.place(c.card_id, c.chapter_id) is not None:
            first_low = (c.label or "这一步", total)
    if first_low is not None or round(total, 6) < 0:
        name = s.scalar(select(Resource.name).where(Resource.id == resource_id))
        where, shown = first_low if first_low else ("", total)
        at = f"记到「{where}」时" if where else "最后"
        raise InvalidInput(
            f"资源「{name}」的数量不能小于 0：{at}累计数量会变成 {_tidy(shown)}；欠下的要记成线，不记负资源"
        )


def _resource_dict(row: Resource, changes: list[ResourceChange], status: str) -> dict:
    out = {
        "id": row.id,
        "name": row.name,
        "note": row.note,
        "state": row.state,
        "grade_ref": row.grade_ref,
        "status": status,
        "changes": [_change_dict(c) for c in changes],
    }
    if row.unit:
        out["unit"] = row.unit
    amount = _amount(changes)
    if amount is not None:
        out["amount"] = amount
    return out


# ---- 人物页 ----


def read_person_sheet(root: Path, novel_id: str, person_id: str) -> dict:
    """人物页要的全部：{states, resources, lines}。
    states 每项是当前值（同一项里最新的已确认的一行）加 history（更早的旧值，新的在前）；待确认的状态单列在 pending_states；
    resources 带 status 和全部变化（含待确认的，看各自的 state）；lines 是相关的已确认的线。"""
    with novels.session(root, novel_id) as s:
        _person(s, person_id)
        states = [
            {**_state_dict(rows[-1]), "history": [_state_dict(r) for r in reversed(rows[:-1])]}
            for rows in _states_by_item(s, person_id)
        ]
        resources = []
        for res in s.scalars(select(Resource).where(Resource.person_id == person_id).order_by(Resource.created)):
            changes = _ordered_changes(s, res.id)
            resources.append(_resource_dict(res, changes, _status(changes)))
        pending_states = [
            _state_dict(r)
            for r in s.scalars(
                select(PersonState)
                .where(PersonState.person_id == person_id, PersonState.state == lines.PENDING)
                .order_by(PersonState.seq)
            )
        ]
        return {
            "states": states,
            "pending_states": pending_states,
            "resources": resources,
            "lines": lines.lines_of_person(s, person_id),
        }


# ---- 待确认、清理 ----


def accept(root: Path, novel_id: str, obj_id: str) -> None:
    """采纳待确认的资源、资源变化或状态。采纳资源时它名下仍待确认的变化一起采纳（propose_held 说的"采纳一次两样都进来"）。
    采纳后累计数量会小于 0 的拒绝。"""
    with novels.session(root, novel_id) as s:
        row = lines.pending_row(s, obj_id, PENDING_MODELS)
        row.state = ""
        if isinstance(row, Resource):
            for change in s.scalars(
                select(ResourceChange).where(
                    ResourceChange.resource_id == row.id, ResourceChange.state == lines.PENDING
                )
            ):
                change.state = ""
            _check_amount(s, row.id)
        elif isinstance(row, ResourceChange):
            _check_amount(s, row.resource_id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝：删掉（资源连它的变化一起，由外键级联）。"""
    with novels.session(root, novel_id) as s:
        row = lines.pending_row(s, obj_id, PENDING_MODELS)
        s.execute(delete(type(row)).where(type(row).id == obj_id))


def people_summary(root: Path, novel_id: str) -> dict[str, dict]:
    """人物 id -> {line_ids, resource_count, stance}：派系列表的人物行要的三样。
    line_ids 是相关的已确认的线；resource_count 是已确认且没用完的资源数；stance 是"立场"一项的当前值（没有是空串）。
    没有这三样任何一样的人物也都在里面（全是空值），调用方不必判断缺不缺。"""
    with novels.session(root, novel_id) as s:
        out = {pid: {"line_ids": [], "resource_count": 0, "stance": ""} for pid in s.scalars(select(Person.id))}
        for pid, line_ids in lines.line_ids_by_person(s).items():
            if pid in out:
                out[pid]["line_ids"] = line_ids
        for res in s.scalars(select(Resource).where(Resource.state == "")):
            if resource_state(s, res.id) != _USED_UP:
                out[res.person_id]["resource_count"] += 1
        rows = s.execute(
            select(PersonState.person_id, PersonState.value)
            .where(PersonState.item == STANCE, PersonState.state == "")
            .order_by(PersonState.seq)
        )
        for pid, value in rows:  # 同一个人按 seq 从旧到新，后面的盖前面的
            out[pid]["stance"] = value
        return out


def _delete_confirmed(
    root: Path, novel_id: str, obj_id: str, model, label: str, after: Callable[[Session, object], None] | None = None
) -> None:
    """after(s, 被删的行) 在删除之后、提交之前调用，抛异常就整个回滚。"""
    with novels.session(root, novel_id) as s:
        ids.check_id(obj_id, label)
        row = s.get(model, obj_id)
        if row is None:
            raise NotFound(f"找不到这{label}")
        if row.state == lines.PENDING:
            raise InvalidInput(f"待确认的{label}请用拒绝，不是删除")
        s.delete(row)
        if after:
            after(s, row)


def delete_resource(root: Path, novel_id: str, resource_id: str) -> None:
    """删资源（连它的变化，由外键级联）。待确认的走 reject。"""
    _delete_confirmed(root, novel_id, resource_id, Resource, "资源")


def delete_change(root: Path, novel_id: str, change_id: str) -> None:
    """删一条资源变化。待确认的走 reject。删掉后累计数量会小于 0（后面有变化花掉了它给的数量）的拒绝。"""
    _delete_confirmed(
        root, novel_id, change_id, ResourceChange, "资源变化", lambda s, row: _check_amount(s, row.resource_id)
    )


def chapter_resources(root: Path, novel_id: str, planned: list[dict]) -> list[dict]:
    """规划出的资源变化（这一章的）-> [{person, resource, status, kind, note}]。person 是人物名，已被删的人物跳过；
    status 是已确认的资源在这一章之前的状态（只算本章之前的变化，重写前面的章不混入后面的），库里还没有这件资源
    （计划里才获得）或它还没被确认就是 None。资源记了数量时多两项 amount、unit（数量同样只算本章之前的）。"""
    out = []
    with novels.session(root, novel_id) as s:
        for item in planned:
            person = s.get(Person, item["person_id"])
            if person is None:
                continue
            res = s.scalar(select(Resource).where(Resource.person_id == person.id, Resource.name == item["resource"]))
            known = res is not None and res.state == ""
            here = _here(s, item.get("chapter_id")) if known else None
            entry = {
                "person": person.name,
                "resource": item["resource"],
                "status": resource_state(s, res.id, here) if known else None,
                "kind": item["kind"],
                "note": item.get("note", ""),
            }
            amount = amount_of(s, res.id, here) if known else None
            if amount is not None:
                entry |= {"amount": amount, "unit": res.unit}
            out.append(entry)
    return out


def clear_chapter_proposals(root: Path, novel_id: str, chapter_id: str, *, also_resources: Iterable[str] = ()) -> None:
    """这一章要重写、回到待写，或写完后更新中途失败：它提出的待确认的东西（线记录、新线候选、资源变化、新资源）一并清掉，
    已确认记录的位置清空（范围见 proposals.drop_proposals）。also_resources 是调用方这次新建、可能还没挂上变化的资源 id，
    没有变化的待确认资源一并删。一个事务。"""
    with novels.session(root, novel_id) as s:
        proposals.drop_proposals(s, [chapter_id], clear_positions=True)
        proposals.drop_idle_resources(s, also_resources)


def purge_people(root: Path, novel_id: str, person_ids: list[str]) -> None:
    """这些人物已被删：清掉卡上还指着他们的引用。"""
    with novels.session(root, novel_id) as s:
        for person_id in person_ids:
            purge_person_refs(s, person_id)


def purge_person_refs(s: Session, person_id: str) -> None:
    """人物被删之后，清掉卡上"对应的人物"和规划出的资源变化里指着他的项。读取时仍会过滤不存在的 id。"""
    proposals.drop_refs(s, _PERSON_REFS, person_id)
