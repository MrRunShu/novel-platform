"""人物，和他的能力、状态、资源、关系：新建，和各项不变的部分。

一项现在是什么样、有多少、从哪一章起，都是变化，记在 setting_changes（"item:<id>" 的 NOW 一栏）。
改人物的格子、确认、拒绝、删除在 setting_edit；读在 setting_view。
"""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import checks, ids, route, setting_changes
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Character, Entry, PersonItem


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
    （setting_changes.ItemContent）；没写的话，资源是持有，别的名字就是全部（“会修车”）。"""
    if column not in (fields.ABILITY, fields.STATE, fields.RESOURCE):
        raise InvalidInput("只能加能力、状态、资源")
    if column == fields.RESOURCE:
        first = {"status": fields.HELD, **first}
    item = PersonItem(column=column, from_step=from_step)
    return _add(
        s, person_id, item, place, first or {"value": name}, pending, name=name, note=note, unit=unit, link=link
    )


def add_relation(
    s: Session, person_id: str, to_person_id: str, now: str, place: str, *, from_step: str = "", pending: bool = False
) -> str:
    """记这个人怎么看另一个人，返回 id。两边各记各的；同一个方向只有一条，变了就在它上面记变化。"""
    other = fields.target(s, ids.make_ref(fields.PERSON, to_person_id))
    if other.id == person_id:
        raise InvalidInput("不能记和自己的关系")
    same = select(PersonItem.id).where(PersonItem.person_id == person_id, PersonItem.to_person_id == other.id)
    if s.scalar(same):
        raise InvalidInput(f"已经记过他和「{other.name}」的关系")
    item = PersonItem(column=fields.RELATION, to_person_id=other.id, from_step=from_step)
    return _add(s, person_id, item, place, {"value": now}, pending)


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
