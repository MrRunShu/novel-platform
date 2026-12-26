"""设定的变化：什么东西的哪一栏，从全书哪一章起，变成什么。条目、小规则、人物、人物的一项共用一张表。

从哪里起（place）三选一，记的时候必须说清楚：OPENING 开场就有、章 id 从那一章起、UNSET 没填。没填的不算数，只列出来等作者补。
条目、小规则、人物开场时的样子在它们自己的行上，不在这里；人物的一项没有这样的格子，它开场就有的样子是 place 为 OPENING
的一次变化。

先后只问 timeline；同一章里几次变化按登记先后。
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import abilities, chapterstore, checks, ids
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, EntryRule, PersonItem, SettingChange
from novel_platform.storage.timeline import Timeline

OPENING, UNSET = "opening", "unset"
_IN_CHAPTER = "chapter"
NOW = "now"  # 小规则和人物的一项只有这一栏：现在怎么样
BORN = fields.BORN
OWNER_COLUMNS = {fields.ENTRY: "entry_id", fields.RULE: "rule_id", fields.PERSON: "person_id", fields.ITEM: "item_id"}


class ItemContent(BaseModel):
    """小规则、人物的一项变成了什么；没填的那几格沿用前一次的。"""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    value: fields.Sentence | None = Field(None, title="变成什么")
    power: list | None = Field(None, title="力量体系里的哪一项")
    delta: FiniteFloat | None = Field(None, title="增减的数量")
    status: Literal["", "持有", "待卖", "已升级", "已用完"] = Field("", title="资源的状态")
    good: StrictBool | None = Field(None, title="有利还是不利")
    ended: StrictBool = Field(False, title="已经结束")  # 从这里起就没有了


_CONTENT = {
    None: {"value", "ended"},  # 小规则
    fields.ABILITY: {"value", "power", "ended"},
    fields.STATE: {"value", "power", "good", "ended"},
    fields.RESOURCE: {"value", "delta", "status", "ended"},
    fields.RELATION: {"value", "ended"},
}


# ---- 位置 ----


def happened_at(order: Timeline, change: SettingChange) -> tuple[int, ...]:
    """这次变化在故事里的先后，和 timeline 的 at 比。没填位置的没有先后，别拿来问。"""
    return (0, -2) if change.place == OPENING else order.place_of(change).at


def in_order(order: Timeline, changes) -> list[SettingChange]:
    """按故事的先后排好；没填位置的不在里面。"""
    placed = [c for c in changes if c.place != UNSET]
    return sorted(placed, key=lambda c: (happened_at(order, c), c.created))


def _set_place(s: Session, change: SettingChange, place: str) -> None:
    if place == OPENING and (change.field != NOW or change.rule_id):
        raise InvalidInput("开场时的样子直接改设定，不记成变化")
    if place == UNSET and change.field == BORN:
        raise InvalidInput("要写明从哪一章起才有")
    change.lost_after, change.lost_order = None, 0
    if place in (OPENING, UNSET):
        change.place, change.chapter_id = place, None
        return
    chapter = s.get(Chapter, ids.check_id(place, "章"))
    if chapter is None:
        raise NotFound("找不到这一章")
    if change.field != BORN and chapter.status != chapterstore.DONE:
        raise InvalidInput("这一章还没写完，不能记变化")
    change.place, change.chapter_id = _IN_CHAPTER, chapter.id


# ---- 内容 ----


def check_item(s: Session, column: str | None, content: dict, before: dict | None = None) -> ItemContent:
    """小规则（column 为 None）、人物的一项变成了什么，合不合格；before 是改之前填着的几格。"""
    if extra := content.keys() - _CONTENT[column]:
        titles = [ItemContent.model_fields[x].title if x in ItemContent.model_fields else x for x in sorted(extra)]
        raise InvalidInput(f"「{column or '小规则'}」不能填：{'、'.join(titles)}")
    try:
        said = ItemContent.model_validate((before or {}) | content)
    except ValidationError as exc:
        raise fields.refusal(ItemContent, exc) from exc
    if not said.model_dump(exclude_defaults=True) or said.delta == 0:
        raise InvalidInput("要写明变成了什么")
    if said.power != (before or {}).get("power"):  # 本来指着的那一项后来删了，不能因此别的也改不了
        fields.check_power(s, said.power)
    return said


def _set_item(s: Session, change: SettingChange, owner: EntryRule | PersonItem, content: dict) -> None:
    """文字变了、没说指着力量体系里的哪一项：正好是同一层另一项的名字，就跟着换过去；不是，就不再指着原来的。"""
    said = content.get("value") if "power" not in content else None
    if said and (at := change.power or standing(confirmed(s, owner))["power"]):
        path = abilities.beside(s, at, said)
        content = content | {"power": path, "value": None if path else said}
    before = ItemContent.model_validate(change).model_dump()
    for cell, value in check_item(s, getattr(owner, "column", None), content, before):
        setattr(change, cell, value)


def _set_content(s: Session, change: SettingChange, owner, content: dict) -> None:
    if change.field == BORN:
        raise InvalidInput("这一条只能改从哪一章起")
    if isinstance(owner, (EntryRule, PersonItem)):
        _set_item(s, change, owner, content)
    elif content.keys() == {"value"}:
        cell = {change.field: content["value"]}
        change.value = fields.check(s, type(owner), cell, {change.field: change.value})[change.field]
    else:
        raise InvalidInput("要写明变成了什么，条目和人物的变化只写这一格")


def standing(changes: list, opening: str = "") -> dict:
    """人物的一项、一条小规则一路变下来是什么样。changes 每个有 ItemContent 的几格（推演里打算的变化也用它算）。
    一次没写的那几格沿用前一次的；文字和它指着的体系是一起变的。没有了以后又有，从头算起。
    数量从头一次记下的数算起；头一次没写有多少，就一直不知道（None），后来的增减算不出结果。"""
    fresh = {"value": "", "power": None, "status": "", "amount": None, "good": None, "ended": False}
    out, counted = {**fresh, "value": opening}, False  # counted：数量是从头记着的
    for n, c in enumerate(changes):
        first = n == 0 or out["ended"]
        if n and first:
            out = dict(fresh)
        if first:
            counted = bool(c.delta)
        out["ended"] = c.ended
        if c.value or c.power:
            out["value"], out["power"] = c.value or "", c.power
        if c.status:
            out["status"] = c.status
        if c.good is not None:
            out["good"] = c.good
        if c.delta and counted:
            total = round((out["amount"] or 0.0) + c.delta, 6)
            out["amount"] = int(total) if total.is_integer() else total
    return out


def check_amount(s: Session, item: PersonItem) -> None:
    """数量一路加下来不能小于 0：欠债要记成线，不记负资源。所在的章已经被删的那几步不单独查，
    否则删掉一章就可能让这件资源再也改不动；它们的增减仍算进后面。"""
    s.flush()
    changes = confirmed(s, item)
    counted = [n for n, c in enumerate(changes, 1) if c.delta]
    for n in counted:
        change, total = changes[n - 1], standing(changes[:n])["amount"]
        if (total or 0) < 0 and (change.place == OPENING or change.chapter_id or n == counted[-1]):
            raise InvalidInput(f"「{item.name}」的数量不能小于 0：会变成 {total}；欠下的要记成线")


# ---- 记、改、删 ----


def confirmed(s: Session, owner) -> list[SettingChange]:
    """一样东西已经点过头的变化，按故事的先后；没填位置的不在里面。"""
    column = getattr(SettingChange, OWNER_COLUMNS[fields.parse(fields.ref_of(owner))[0]])
    rows = s.scalars(select(SettingChange).where(column == owner.id, SettingChange.state == ""))
    return in_order(Timeline(s), rows)


def _row(s: Session, change_id) -> SettingChange:
    found = s.get(SettingChange, ids.check_id(change_id, "变化"))
    if found is None:
        raise NotFound("找不到这次变化")
    return found


def owner_ref(change: SettingChange) -> str:
    """这次变化说的是哪样东西。"""
    return next(ids.make_ref(kind, i) for kind, column in OWNER_COLUMNS.items() if (i := getattr(change, column)))


def owner_of(s: Session, change_id: str) -> str:
    return owner_ref(_row(s, change_id))


def add(
    s: Session,
    ref: str,
    field: str,
    place: str,
    *,
    why: str = "",
    quote: str = "",
    span: tuple[int, int] | None = None,
    pending: bool = False,
    **content,
) -> str:
    """记一次变化，返回它的 id。ref 是 "entry:…"、"rule:…"、"person:…" 或 "item:…"；field 是哪一栏，
    小规则和人物的一项填 NOW；place 是 OPENING（只有人物的一项能用）、UNSET 或章 id，那一章要已经写完。

    content 是变成什么：条目和人物是 value，另两种是 ItemContent 里的几格。field 填 BORN 时没有内容，
    意思是从这一章起才有这样东西，那一章可以还没写。"""
    kind, obj_id = fields.parse(ref)
    owner = fields.target(s, ref)
    allowed = {NOW} if kind in (fields.RULE, fields.ITEM) else fields.CHANGING[type(owner)]
    if field not in allowed and (field != BORN or kind == fields.ITEM):
        raise InvalidInput(f"「{field}」这一栏不记变化")
    change = SettingChange(
        id=ids.new_id(s),
        field=field,
        status="",
        ended=False,
        state=fields.PENDING if pending else "",
        created=stamp(),
        **{OWNER_COLUMNS[kind]: obj_id},
    )
    if field != BORN:
        _set_content(s, change, owner, content)
    _fill(s, change, owner, {"place": place, "why": why, "quote": quote, "span": span})
    if not pending and field != BORN:
        fields.settle(s, change)
    return change.id


def edit(s: Session, change_id: str, changed: dict) -> None:
    """作者改一次变化；能改的是 place、why、quote、span 和 add 的 content，没给的不动。待确认的改了就算收下。"""
    change = _row(s, change_id)
    change.auto = False
    owner = fields.target(s, owner_ref(change))
    if content := {k: v for k, v in changed.items() if k not in ("place", "why", "quote", "span")}:
        _set_content(s, change, owner, content)
    fields.settle(s, change)
    _fill(s, change, owner, changed)


def _fill(s: Session, change: SettingChange, owner, changed: dict) -> None:
    if "place" in changed:
        _set_place(s, change, changed["place"])
    if "why" in changed:
        change.why = checks.check_text(changed["why"], "为什么", 2000)
    if "quote" in changed:
        change.quote = checks.check_text(changed["quote"], "原文", 2000)
    if "span" in changed:
        change.start, change.end = changed["span"] or (None, None)
    s.add(change)
    if isinstance(owner, PersonItem):
        check_amount(s, owner)
    s.flush()


def in_same_chapter(s: Session, change_id: str) -> tuple[list[SettingChange], list[SettingChange]]:
    """同一样东西的同一栏，这一章还记过别的吗：(内容一模一样的, 已经点过头的那几次)。"""
    change = _row(s, change_id)
    owner = getattr(SettingChange, next(c for c in OWNER_COLUMNS.values() if getattr(change, c)))
    others = select(SettingChange).where(
        owner == getattr(change, owner.key),
        SettingChange.field == change.field,
        SettingChange.chapter_id == change.chapter_id,
        SettingChange.id != change.id,
    )
    rows = list(s.scalars(others.order_by(SettingChange.created)))
    mine = _content(change)
    return [x for x in rows if _content(x) == mine], [x for x in rows if not x.state]


def _content(change: SettingChange) -> list:
    return [getattr(change, cell) for cell in ItemContent.model_fields]


def note(s: Session, change_id: str, text: str) -> None:
    """在为什么后面补一句。"""
    change = _row(s, change_id)
    change.why = "；".join(filter(None, [change.why, text]))


def delete(s: Session, change_id: str) -> None:
    """删一次变化，前后自动接上。人物的一项删光了变化就等于不存在，连它一起删。"""
    change = _row(s, change_id)
    owner = fields.target(s, owner_ref(change))
    s.delete(change)
    s.flush()
    if not isinstance(owner, PersonItem):
        return
    if s.scalar(select(SettingChange.id).where(SettingChange.item_id == owner.id).limit(1)):
        check_amount(s, owner)
    else:
        s.delete(owner)


def describe(order: Timeline, change: SettingChange) -> dict:
    """一次变化给页面的样子：ItemContent 的几格，加它在哪、为什么。chapter_gone 为真时那一章已经删了，
    chapter_no 是它前面那一章的号。"""
    place = order.place_of(change)
    return {
        **{cell: getattr(change, cell) for cell in ItemContent.model_fields},
        "id": change.id,
        "field": change.field,
        "place": change.place,
        "chapter_id": change.chapter_id,
        "chapter_no": place.chapter_no if place else 0,
        "chapter_gone": bool(place and place.gone),
        "why": change.why,
        "quote": change.quote,
        "span": None if change.start is None else [change.start, change.end],
        "pending": change.state == fields.PENDING,
    }
