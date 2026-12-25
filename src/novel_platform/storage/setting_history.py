"""一样东西的变化记录：从什么变成什么，给世界观页看。

"从什么变来"不存，由前一次推出来：中间改一条、删一条，前后自己接上。
"""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import abilities
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character, Entry, EntryRule, PersonItem, SettingChange
from novel_platform.storage.setting_changes import (
    BORN,
    OPENING,
    OWNER_COLUMNS,
    UNSET,
    describe,
    happened_at,
    in_order,
    owner_ref,
    standing,
)
from novel_platform.storage.setting_text import grade
from novel_platform.storage.timeline import Timeline


def history(s: Session, ref: str) -> list[dict]:
    """一样东西的变化记录，新的在前；没填位置的排在最前面，开场那几行在最后。条目的带上它的小规则，人物的带上他的各项。

    每行是 describe 的几格，加 ref、name（是哪条小规则、哪一项；自己的格子是空串）、was（之前是什么样，没有之前是 None）、
    now（变成什么样）；这两样自己的格子是 {value}，小规则和各项是 standing 的几格。text 是 now 写成的几个字，column 是各项的哪一栏。
    行上存着开场样子的，补一行 id 为 None 的开场，不能改也不能删。"""
    owner = fields.target(s, ref)
    owners = {fields.ref_of(x): x for x in [owner, *_parts(s, owner)]}
    order = Timeline(s)
    lanes = defaultdict(list)  # (说的是谁, 哪一栏) -> 它的变化
    for column in OWNER_COLUMNS.values():
        mine = getattr(SettingChange, column).in_([x.id for x in owners.values()])
        for change in s.scalars(select(SettingChange).where(mine)):
            lanes[owner_ref(change), change.field].append(change)
    rows = []  # (排序的键, 那一行)
    for (whose, field), changes in lanes.items():
        rows += _lane(order, owners[whose], field, changes, _item_name(s, owners[whose], owner))
    shown = [row for _, row in sorted(rows, key=lambda x: x[0], reverse=True)]
    known = fields.names(s, [ref for row in shown if row["field"] in ("main", "others") for ref in _listed(row["now"])])
    systems = abilities.read(s)["systems"]
    for row in shown:
        row["text"] = _words(row, systems, known)
    return shown


def _listed(now: dict) -> list:
    return now["value"] if isinstance(now["value"], list) else [now["value"]] if now["value"] else []


def _words(row: dict, systems: list[dict], known: dict[str, str]) -> str:
    now = row["now"]
    if row["field"] == BORN:
        return "从这一章起才有"
    if now.get("amount") is not None:
        return str(now["amount"])
    if (power := now.get("power")) and not isinstance(power[-1], str):
        return f"{power[-1]:g}"
    said = "、".join(known.get(x, x) for x in _listed(now))
    return said or grade(systems, now.get("power")).split(" › ")[-1]


def _parts(s: Session, owner) -> list:
    if isinstance(owner, Entry):
        return list(s.scalars(select(EntryRule).where(EntryRule.entry_id == owner.id)))
    if isinstance(owner, Character):
        return list(s.scalars(select(PersonItem).where(PersonItem.person_id == owner.id)))
    return []


def _item_name(s: Session, part, owner) -> str:
    if part is owner:
        return ""
    if isinstance(part, EntryRule):
        return part.text
    return part.name or s.get(Character, part.to_person_id).name


def _lane(order: Timeline, owner, field: str, changes: list[SettingChange], name: str) -> list[tuple[tuple, dict]]:
    """一样东西的一栏，从开场到最后。待确认的、没填位置的不算进后一次的“之前”。"""
    item = isinstance(owner, (EntryRule, PersonItem))
    base = "" if isinstance(owner, PersonItem) or field == BORN else owner.text if item else getattr(owner, field)

    def after(done: list[SettingChange]) -> dict:
        if item:
            return standing(done, base)
        return {"value": done[-1].value if done else base}

    who = {"ref": fields.ref_of(owner), "name": name, "column": getattr(owner, "column", "")}
    rows, done = [], []
    if field != BORN and not isinstance(owner, PersonItem):
        opening = SettingChange(id=None, field=field, place=OPENING, value=base, status="", ended=False, state="")
        opening.why = opening.quote = ""
        rows.append(((0, (0, -3), ""), {**describe(order, opening), **who, "was": None, "now": after([])}))
    placed = in_order(order, changes)
    for change in [*placed, *(c for c in changes if c.place == UNSET)]:
        was = after(done) if rows else None
        shown = {**describe(order, change), **who, "was": was, "now": after([*done, change])}
        rows.append((_newest(order, change), shown))
        if not change.state and change.place != UNSET:
            done.append(change)
    return rows


def _newest(order: Timeline, change: SettingChange) -> tuple:
    if change.place == UNSET:
        return (1, (), change.created)
    return (0, happened_at(order, change), change.created)
