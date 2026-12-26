"""人物，和他的能力、状态、资源、关系：新建，和各项不变的部分。

一项现在是什么样、有多少、从哪一章起，都是变化，记在 setting_changes（"item:<id>" 的 NOW 一栏）。
改人物的格子、确认、拒绝、删除在 setting_edit；读在 setting_view。
"""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import abilities, checks, ids, route, setting_changes, setting_text
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Character, Entry, PersonItem, SettingChange
from novel_platform.storage.timeline import OPENING, Timeline, after_chapter


def create(
    s: Session,
    name: str,
    *,
    source: Literal["self", "ai"] = "self",
    from_step: str = "",
    born: str | None = None,
    pending: bool = False,
    **cells,
) -> str:
    """新建一个人物，返回 id。cells 是其余的格子，见 setting_fields.PersonCells，写的是故事开场时的样子。
    born 是从哪一章起才有这个人，不给就是开场就有。重名不拦。"""
    now = stamp()
    person = Character(
        id=ids.new_id(s),
        source=source,
        from_step=from_step,
        state=fields.PENDING if pending else "",
        mine=now if source == "self" else "",
        created=now,
        updated_at=now,
        **fields.check(s, Character, {"name": name, **cells}),
    )
    s.add(person)
    s.flush()
    if born:
        setting_changes.add(s, ids.make_ref(fields.PERSON, person.id), setting_changes.BORN, born)
    return person.id


# ---- 他的各项 ----


def add_item(
    s: Session,
    person_id: str,
    column: str,
    name: str,
    place: str,
    *,
    note: str = "",
    unit: str = "",
    link: str | list | None = None,
    from_step: str = "",
    pending: bool = False,
    **first,
) -> str:
    """给人物加一样能力、状态或资源，返回它的 id。place 是从哪里起有的（见 setting_changes），first 是那时候的样子
    （setting_changes.ItemContent），能带 why、quote、span；样子没写的话，资源是持有，别的名字就是全部（“会修车”）。"""
    if column not in (fields.ABILITY, fields.STATE, fields.RESOURCE):
        raise InvalidInput("只能加能力、状态、资源")
    if column == fields.RESOURCE:
        first = {"status": fields.HELD, **first}
    elif not first.get("value") and not first.get("power"):
        first["value"] = name
    item = PersonItem(column=column, from_step=from_step)
    return _add(s, person_id, item, place, first, pending, name=name, note=note, unit=unit, link=link)


def add_relation(
    s: Session,
    person_id: str,
    to_person_id: str,
    now: str,
    place: str,
    *,
    from_step: str = "",
    pending: bool = False,
    **why,
) -> str:
    """记这个人怎么看另一个人，返回 id。两边各记各的；同一个方向只有一条，变了就在它上面记变化。
    why 是 setting_changes.add 的 why、quote、span。"""
    other = fields.target(s, ids.make_ref(fields.PERSON, to_person_id))
    if other.id == person_id:
        raise InvalidInput("不能记和自己的关系")
    same = select(PersonItem.id).where(PersonItem.person_id == person_id, PersonItem.to_person_id == other.id)
    if s.scalar(same):
        raise InvalidInput(f"已经记过他和「{other.name}」的关系")
    item = PersonItem(column=fields.RELATION, to_person_id=other.id, from_step=from_step)
    return _add(s, person_id, item, place, {"value": now, **why}, pending)


def _add(s: Session, person_id: str, item: PersonItem, place: str, first: dict, pending: bool, **fixed) -> str:
    item.person_id = fields.target(s, ids.make_ref(fields.PERSON, person_id)).id
    item.id, item.created, item.state = ids.new_id(s), stamp(), fields.PENDING if pending else ""
    _set_fixed(s, item, fixed)
    s.add(item)
    s.flush()
    setting_changes.add(s, ids.make_ref(fields.ITEM, item.id), setting_changes.NOW, place, pending=pending, **first)
    return item.id


def edit_item(s: Session, item_id: str, changed: dict) -> None:
    """作者改一项不变的部分：name、note、unit、link。link 是一条设定的引用，或力量体系里的路径。"""
    item = fields.target(s, ids.make_ref(fields.ITEM, item_id))
    fields.settle(s, item)
    if item.column == fields.RELATION or changed.keys() - {"name", "note", "unit", "link"}:
        raise InvalidInput("这一项没有能这样改的格子")
    old = item.name
    _set_fixed(s, item, changed)
    if item.name != old:
        item.old_names = [*(x for x in item.old_names or [] if x != item.name), old]
        route.rename_hold(s, ids.make_ref(fields.PERSON, item.person_id), item.column, old, item.name)


def find_item(s: Session, person_id: str, column: str, name: str) -> PersonItem | None:
    """他的这一样；关系的 name 是对方的 id。"""
    same = PersonItem.to_person_id if column == fields.RELATION else PersonItem.name
    return s.scalar(
        select(PersonItem).where(PersonItem.person_id == person_id, PersonItem.column == column, same == name)
    )


def record(
    s: Session,
    person_id: str,
    column: str,
    name: str,
    place: str,
    *,
    unit: str = "",
    amount: float | None = None,
    pending: bool = False,
    **change,
) -> str:
    """他的这一样从 place 起变成什么，返回这次变化的 id；还没有这一样就先建（unit 只在这时用）。关系的 name 是对方的 id。
    amount 是变成一共有多少，换成增减再记；change 是 setting_changes.add 收的几格。"""
    item = find_item(s, person_id, column, name)
    if amount is not None:
        change["delta"] = delta_to(s, item, amount, place) if item else amount
    if item is None:
        if column == fields.RELATION:
            item_id = add_relation(s, person_id, name, change.pop("value", ""), place, pending=pending, **change)
        else:
            item_id = add_item(s, person_id, column, name, place, unit=unit, pending=pending, **change)
        return s.scalar(select(SettingChange.id).where(SettingChange.item_id == item_id))
    return setting_changes.add(s, fields.ref_of(item), setting_changes.NOW, place, pending=pending, **change)


def delta_to(s: Session, item: PersonItem, amount: float, place: str, *, besides: str | None = None) -> float | None:
    """这一样在 place 那时候变成一共 amount，是增减了多少；没有增减是 None。besides 是正在改的那次变化自己，不算在前面。"""
    order = Timeline(s)
    until = order.until(OPENING if place == setting_changes.OPENING else after_chapter(place))
    before = [
        c
        for c in setting_changes.confirmed(s, item)
        if c.id != besides and setting_changes.happened_at(order, c) < until
    ]
    return amount - (setting_changes.standing(before)["amount"] or 0) or None


def overwrite(s: Session, item: PersonItem, **now) -> None:
    """作者直接改这一样现在的样子，不留记录：改的是最近那一次变成的。now 有 value、power、status、good，amount 是改成有多少。"""
    changes = setting_changes.confirmed(s, item)
    old = setting_changes.standing(changes)
    old["value"] = old["value"] or None
    new = {cell: x for cell, x in now.items() if x != old[cell]}
    if "amount" in new:
        before = (changes[-1].delta if changes else 0) or 0
        new["delta"] = before + (new.pop("amount") or 0) - (old["amount"] or 0) or None
    if new and changes:
        setting_changes.edit(s, changes[-1].id, new)
    elif new:
        setting_changes.add(s, fields.ref_of(item), setting_changes.NOW, setting_changes.OPENING, **new)


def save_items(s: Session, person_id: str, wanted: list[dict], seen: list[str] | None = None) -> None:
    """作者在页面上存一个人物时，他的能力、状态、资源整组照 wanted 来，没列出来的删掉；页面上不在这一组里的
    （关系、待确认的、已经结束的）不动，seen 给了就只删他打开页面时见过的那几个 id。每样是 {id, column, name, link, unit}，
    加 overwrite 收的 power、status、good、amount；没有 id 的是新加的，开场就有。name 是页面上显示的那几个字（setting_text.item_name）。"""
    theirs = select(PersonItem).where(PersonItem.person_id == person_id, PersonItem.column != fields.RELATION)
    old = {item.id: item for item in s.scalars(theirs)}
    listed = {x["id"] for x in wanted if x.get("id")}
    if listed - old.keys():
        raise InvalidInput("有一样不是这个人的，或已经删掉了")
    for item_id in old.keys() - listed:
        item = old[item_id]
        if item.state or (seen is not None and item_id not in seen):
            continue
        if not setting_changes.standing(setting_changes.confirmed(s, item))["ended"]:
            s.delete(item)
    s.flush()
    systems = abilities.read(s)["systems"]
    for x in wanted:
        if x.get("id"):
            _save_item(s, old[x["id"]], x, systems)
            continue
        first = {cell: x[cell] for cell in ("link", "unit", "power", "status", "good") if x.get(cell) is not None}
        if x.get("amount"):
            first["delta"] = x["amount"]
        add_item(s, person_id, x["column"], x["name"], setting_changes.OPENING, **first)


def _save_item(s: Session, item: PersonItem, x: dict, systems: list[dict]) -> None:
    now = setting_changes.standing(setting_changes.confirmed(s, item))
    shown = setting_text.item_name(item.column, item.name, now["value"], setting_text.grade(systems, now["power"]))
    fixed = {cell: x[cell] for cell in ("link", "unit") if cell in x}
    if isinstance(item.link, list) and not fixed.get("link"):  # 指着力量体系的关联页面上不画，没带回来不是要去掉
        fixed.pop("link", None)
    said = {cell: x[cell] for cell in ("status", "good") if x.get(cell) is not None}
    power = x.get("power", now["power"])
    if item.column == fields.RESOURCE:
        fixed["name"], said["amount"] = x["name"], x.get("amount")
    elif power != now["power"]:  # 换了指着的那一项，或不指着了：只剩显示的字
        said |= {"power": power, "value": None if power and x["name"] == shown else x["name"]}
    elif x["name"] != shown:
        said["value"] = x["name"]
        if shown == item.name:
            fixed["name"] = x["name"]
    if fixed := {cell: value for cell, value in fixed.items() if getattr(item, cell) != value}:
        edit_item(s, item.id, fixed)  # 没动过的不进来：待确认的一样，不能算他收下了
    overwrite(s, item, **said)


def _set_fixed(s: Session, item: PersonItem, changed: dict) -> None:
    if "name" in changed:
        item.name = _free_name(s, item, changed["name"])
    if "note" in changed:
        item.note = checks.check_text(changed["note"], "说明", 5000)
    if "unit" in changed:
        item.unit = checks.check_name(changed["unit"], "单位", 10)
    if "link" in changed:
        link = changed["link"]
        if isinstance(link, str) and not isinstance(fields.target(s, link), Entry):
            raise InvalidInput("只能指着一条设定")
        item.link = link if isinstance(link, str) else fields.check_power(s, link)


def _free_name(s: Session, item: PersonItem, name) -> str:
    """同一个人的同一栏里不重名：同名的两样资源，AI 说“油用掉 6 升”就不知道记在哪一样上。"""
    name = checks.check_name(name, "名字", 60)
    if not name:
        raise InvalidInput("名字不能为空")
    same = select(PersonItem.id).where(
        PersonItem.person_id == item.person_id,
        PersonItem.column == item.column,
        PersonItem.name == name,
        PersonItem.id != item.id,
    )
    if s.scalar(same):
        raise InvalidInput(f"他已经有一项叫「{name}」的{item.column}")
    return name
