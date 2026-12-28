"""改条目和人物：作者直接改、AI 改了等点头、收下、拒绝、删除。条目和人物同一套做法，所以都给引用（"entry:…"、"person:…"）。

prev 的形状：改之前行上每一格的样子 {格子: 值}，和那时的 mine；条目另有 rules（那时的整组小规则）。
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import entries, ids, setting_changes, setting_text
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Character, Entry, EntryRule, PersonItem, SettingChange, Step, StepUse


def _target(s: Session, ref: str) -> Entry | Character:
    found = fields.target(s, ref)
    if not isinstance(found, (Entry, Character)):
        raise InvalidInput("小规则用 entries.edit_rule 改，人物的一项用 characters.edit_item 改")
    return found


def edit(s: Session, ref: str, changed: dict) -> None:
    """作者改条目或人物的格子：直接换掉现在的样子，不留记录（要记第几章变的，用 setting_changes.add）。
    后来变过的就改最近那一次变成的，没变过就改开场的。"""
    found = _target(s, ref)
    last = {c.field: c for c in setting_changes.confirmed(s, found)}
    now = {field: last[field].value if field in last else getattr(found, field) for field in _cells_of(found)}
    cells = fields.check(s, type(found), changed, now)
    if found.state == "" and all(
        now[field] == value for field, value in cells.items()
    ):  # 点了保存却什么都没改，不算改过
        return
    with _in_time(s, found):
        for field, value in cells.items():
            if field in last:
                last[field].value = value
            else:
                setattr(found, field, value)
        fields.settle(s, found, {field: value for field, value in cells.items() if field not in last})


@contextmanager
def _in_time(s: Session, found) -> Iterator[None]:
    """里面收下的改动要是换了「发生在」，历史里的这一条就照新的时间重新放。AI 提的、还没点头的不算换了。"""

    def agreed() -> str:
        return (found.prev or {}).get("happened", found.happened) if isinstance(found, Entry) else ""

    before = agreed()
    yield
    if agreed() != before:
        entries.put_in_time(s, found)


def _cells_of(found: Entry | Character) -> dict:
    return {field: getattr(found, field) for field in fields.CELLS[type(found)].model_fields}


def propose(s: Session, ref: str, changed: dict, *, rules: list[str] | None = None) -> None:
    """AI 改已有的条目或人物，等作者点头。rules 给了就是把条目的整组小规则换成这几句。
    改之前的样子存进 prev；作者还没点头又改一次，prev 仍是最早那份。"""
    found = _target(s, ref)
    if found.state == fields.REJECTED:
        raise InvalidInput("这一条作者已经拒绝了")
    if rules is not None and not isinstance(found, Entry):
        raise InvalidInput("人物没有小规则")
    cells = fields.check(s, type(found), changed, _cells_of(found))
    changed_later = cells.keys() & {c.field for c in setting_changes.confirmed(s, found)}
    old_rules = entries.rules_of(s, found.id) if rules is not None else []
    if changed_later or any(setting_changes.confirmed(s, rule) for rule in old_rules):
        raise InvalidInput("有的栏后来变过，改它要记成一次变化")
    if found.state == "":
        found.state, found.prev = fields.PENDING, _snapshot(s, found)
    with _in_time(s, found):  # AI 新写的一条还没点头又改了时间，没有「改之前」，当场就算
        for field, value in cells.items():
            setattr(found, field, value)
    if rules is not None:
        entries.replace_rules(s, found.id, rules)
    found.updated_at = stamp()


def _snapshot(s: Session, found: Entry | Character) -> dict:
    out = _cells_of(found) | {"mine": found.mine}
    return out | ({"rules": entries.rules_snapshot(s, found.id)} if isinstance(found, Entry) else {})


def delete(s: Session, ref: str) -> None:
    """删条目、人物或人物的一项，连同它的变化。删势力不删人：指着它的归属读出来就是未分配。"""
    s.delete(fields.target(s, ref))


def throw_away(s: Session, ref: str) -> None:
    """作者在页面上删一条。不是他自己写的条目和人物标成拒绝：看不到了，AI 也知道他不要，不会再写回来。别的直接删。"""
    found = fields.target(s, ref)
    if isinstance(found, (Entry, Character)) and found.source != "self":
        found.state, found.prev = fields.REJECTED, None
    else:
        s.delete(found)


# ---- 待确认 ----


def drop_unused(s: Session, gone: list[str] = ()) -> list[dict]:
    """清掉推演带出来、作者还没点头、现在没有一步用着的新条目和新人物。还没登记的步带出来的先不动；gone 是当作已经没有的步。
    作者往上加过东西的、被别的设定指着的不清，算作者收下了。返回清掉了哪些 [{ref, name}]。"""
    used = set(s.scalars(select(StepUse.target).where(StepUse.step_id.not_in(gone))))
    waiting = set(s.scalars(select(Step.id).where(Step.registered.is_(False), Step.id.not_in(gone))))
    doomed = {
        row.id: row
        for model in (Entry, Character)
        for row in s.scalars(select(model).where(model.state == fields.PENDING, model.from_step != ""))
        if row.prev is None and row.from_step not in waiting and fields.ref_of(row) not in used
    }
    if not doomed:
        return []
    others = [(row, _owner(row), repr(_cells(row))) for model in _HOLDERS for row in s.scalars(select(model))]
    while True:
        told = [text for row, owner, text in others if row.state == "" and owner not in doomed]
        if not (wanted := [obj_id for obj_id in doomed if any(obj_id in text for text in told)]):
            break
        for obj_id in wanted:
            fields.settle(s, doomed.pop(obj_id))
    for row in doomed.values():
        s.delete(row)
    return [{"ref": fields.ref_of(row), "name": row.name} for row in doomed.values()]


_HOLDERS = (Entry, EntryRule, Character, PersonItem, SettingChange)


def _cells(row) -> list:
    return [getattr(row, c.key) for c in row.__table__.columns]


def _owner(row) -> str:
    """这一行是跟着哪条设定、哪个人一起来的；作者另外加上去的各项、变化是空串。"""
    if isinstance(row, (Entry, Character)):
        return row.id
    if isinstance(row, EntryRule):  # 作者亲手加一条小规则，条目当场就收下了，留到这里的都是跟着来的
        return row.entry_id
    if isinstance(row, SettingChange) and row.field == setting_changes.BORN:
        return row.entry_id or row.person_id or ""
    return ""


def _pending(s: Session, obj_id: str):
    ids.check_id(obj_id, "待确认的项")
    found = next((r for m in (*fields.MODELS.values(), SettingChange) if (r := s.get(m, obj_id))), None)
    if found is None:
        raise NotFound("找不到这一项")
    if found.state != fields.PENDING:
        raise InvalidInput("这一项不是待确认的")
    return found


def waiting(s: Session) -> dict[str, str]:
    """全书设定里还等着点头的 {id: 说的是谁}。"""
    out = {r.id: r.name for m in (Entry, Character) for r in s.scalars(select(m).where(m.state == fields.PENDING))}
    out |= {r.id: r.text for r in s.scalars(select(EntryRule).where(EntryRule.state == fields.PENDING))}
    for change in s.scalars(select(SettingChange).where(SettingChange.state == fields.PENDING)):
        out[change.id] = "：".join(filter(None, setting_text.told(s, change)))
    return out


def accept(s: Session, *obj_ids: str, by_author: bool = True) -> None:
    """收下几样待确认的东西（条目、人物、小规则、人物的一项、一次变化），要么都收下，要么都不。人物的一项连它待确认的变化一起收下；
    收下一次变化时，它说的那一项、那条小规则要是还没收下，也一起收下。"""
    items = {}
    for found in [_pending(s, obj_id) for obj_id in obj_ids]:
        if found.state != fields.PENDING:  # 前一样已经带着它一起收下了
            continue
        if isinstance(found, EntryRule):  # 单条点头，条目上 AI 改的别处不跟着收下
            found.state = ""
            continue
        if isinstance(found, SettingChange):
            found.auto = not by_author
        by_hand = by_author and not isinstance(found, (PersonItem, SettingChange))  # 点头收下一项，不算亲手改过它
        with _in_time(s, found):
            fields.settle(s, found, by_author=by_hand)
        item = found if isinstance(found, PersonItem) else None
        if item:
            theirs = select(SettingChange).where(SettingChange.item_id == item.id)
            for change in s.scalars(theirs.where(SettingChange.state == fields.PENDING)):
                change.state, change.auto = "", not by_author
        elif isinstance(found, SettingChange) and found.item_id:
            item = s.get(PersonItem, found.item_id)
        if item:
            items[item.id] = item
    for item in items.values():  # 全部收下再查数量：先查到“用掉”、后查到“得到”会误报
        setting_changes.check_amount(s, item)


def reject(s: Session, *obj_ids: str) -> None:
    """拒绝。AI 改过的还原成改之前；AI 新写的条目和人物留着、标成拒绝（rejected 列得出来，好告诉 AI 别再提）；
    小规则、人物的一项、一次变化直接删。"""
    for found in [_pending(s, obj_id) for obj_id in obj_ids]:
        s.flush()
        kind, obj_id = type(found), inspect(found).identity[0]
        if s.scalar(select(kind.id).where(kind.id == obj_id)):  # 一项和它的变化，删了一样另一样会跟着没
            _reject(s, found)


def decide_cells(s: Session, obj_id: str, take: bool, chosen: set[str], offered: set[str]) -> None:
    """条目或人物上等点头的几格，只定 chosen 这几格；offered 是摆出来的全部几格（小规则整组算一格 rules）。
    没定的接着等他点头；全定完了，这一条就不再等。"""
    if chosen >= offered:
        (accept if take else reject)(s, obj_id)
        return
    found = _pending(s, obj_id)
    if found.prev is None:  # 新写的人：摆出来的几格当作还没有，才能只要一半
        found.prev = _snapshot(s, found) | {c: _blank(found, c) for c in offered}
    if take:
        now = {c: entries.rules_snapshot(s, found.id) if c == "rules" else getattr(found, c) for c in chosen}
        with _in_time(s, found):
            fields.settle(s, found, now)
        return
    for field in chosen:
        if field == "rules":
            entries.restore_rules(s, found.id, found.prev[field])
        else:
            setattr(found, field, found.prev[field])


def _blank(found: Entry | Character, field: str):
    return fields.CELLS[type(found)].model_fields[field].get_default(call_default_factory=True)


def _reject(s: Session, found) -> None:
    if isinstance(found, SettingChange):
        setting_changes.delete(s, found.id)
    elif isinstance(found, (EntryRule, PersonItem)):
        s.delete(found)
    elif found.prev is None:
        found.state = fields.REJECTED
    else:
        before = dict(found.prev)
        if isinstance(found, Entry):
            entries.restore_rules(s, found.id, before.pop("rules"))
        for field, value in before.items():
            setattr(found, field, value)
        fields.settle(s, found, by_author=False)


def rejected(s: Session) -> list[dict]:
    """作者拒绝过的新条目和新人物 [{name, intro}]，推演时告诉模型别再提。"""
    return [
        {"name": r.name, "intro": r.intro}
        for model in (Entry, Character)
        for r in s.scalars(select(model).where(model.state == fields.REJECTED).order_by(model.created))
    ]
