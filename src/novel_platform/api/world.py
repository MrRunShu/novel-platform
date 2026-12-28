"""世界观页的路由：种类、设定、人物、力量体系、变化记录、待确认的。数据的样子在 world_shapes。

每个写接口都算作者的一次改动，返回里都有 change_id，撤销靠它。
"""

from contextlib import suppress
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from novel_platform.api import world_shapes as shapes
from novel_platform.api.common import Body, NonBlank, Svc
from novel_platform.api.opening import read_blueprint
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    abilities,
    changelog,
    changes,
    characters,
    entries,
    happened,
    ids,
    kinds,
    lines,
    novels,
    page_edits,
    pending,
    setting_changes,
    setting_edit,
    setting_history,
    setting_text,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.changelog import ByHand
from novel_platform.storage.models import Character, EntryRule, PersonItem, SettingChange

router = APIRouter(prefix="/api/novels/{novel_id}/world")


class _Body(Body):
    def given(self) -> dict:
        return self.model_dump(exclude_unset=True)


class TagsIn(_Body):
    tags: list[str]  # 流派、力量的路数、基调


class KindIn(_Body):
    name: NonBlank
    lead: str = ""  # 装什么
    look: str = "thing"  # 卡面样子，建的时候定


class RuleIn(_Body):
    id: str | None = None
    text: NonBlank


class EntryIn(_Body):
    """没给的不动；rules 给了就是整组，rules_seen 是打开页面时见过的那几条的 id：给了就不删后来别处加的。"""

    kind_id: str | None = None  # 只有新建时给
    name: NonBlank | None = None
    one: str | None = None
    when: str | None = None
    tags: list[str] | None = None
    rules: list[NonBlank | RuleIn] | None = None
    rules_seen: list[str] | None = None
    relations: list[str] | None = None
    later: str | None = None


class SpareIn(_Body):
    spare: bool


class MoveIn(_Body):
    d: Literal[-1, 1]


class TextIn(_Body):
    key: Literal[tuple(shapes.TEXTS)]
    text: str


class ItemIn(BaseModel):  # 页面把读到的整样带回来，多出来的（变过几次之类）不看
    id: str | None = None
    column: Literal[tuple(shapes.COLUMNS.values())]
    name: NonBlank
    ref: str | None = None
    value: float | None = None
    unit: str | None = None
    good: bool | None = None
    status: Literal[tuple(shapes.STATUS_OF)] | None = None


class PersonIn(_Body):
    """没给的不动；items 给了就是能力、状态、资源整组，关系不在里面；items_seen 同 rules_seen。"""

    name: NonBlank | None = None
    tier: Literal[("", *shapes.TIER_OF)] | None = None
    one: str | None = None
    way: str | None = None
    later: str | None = None
    tags: list[str] | None = None
    main_affiliation: str | None = None
    other_affiliations: list[str] | None = None
    texts: list[TextIn] | None = None
    items: list[ItemIn] | None = None
    items_seen: list[str] | None = None


class RelationIn(_Body):
    person_id: str
    to: str
    now: NonBlank


class NowIn(_Body):
    now: NonBlank


class ChangeIn(_Body):
    """改的时候没给的不动。"""

    chapter_id: str
    to: str | None = None
    ended: bool | None = None
    good: bool | None = None
    status: Literal[tuple(shapes.STATUS_OF)] | None = None
    why: str = ""
    quote: str = ""
    start: int | None = None  # 原文在正文里的位置，正文页划句子时才有
    end: int | None = None


class NewChangeIn(ChangeIn):
    target: str  # person:… 或 entry:…
    track: str  # 见 world_shapes.read_track


class DecideIn(_Body):
    verb: Literal["accept", "reject"]
    refs: list[str] = Field(min_length=1)


def _edit(svc, novel_id: str, summary: str, by_hand: ByHand | None, target: str = ""):
    return changes.editing(svc.root, novel_id, by_author=True, summary=summary, target=target, by_hand=by_hand)


def _name(s: Session, ref: str) -> str:
    return fields.names(s, [ref]).get(ref, "")


# ---- 读 ----


@router.get("")
def get_world(novel_id: str, svc: Svc):
    """世界观页要的全部。proposals 是 AI 对力量体系提的、还没点头的改动。"""
    blueprint, requirements, clash = read_blueprint(svc, novel_id)
    with novels.session(svc.root, novel_id) as s:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        order = timeline.Timeline(s)
        written = [n for n, (_, c) in enumerate(order.chapters, 1) if order.chapter(c).at in order.written]
        lines_of = lines.by_person(s)
        meta = novels.get_book(s, novel_id)
        return {
            "title": meta.title,
            "tags": [meta.tags.get(key, "") for key in novels.TAGS],
            "blueprint": blueprint,
            "requirements": requirements,
            "has_written": bool(written),
            "last_chapter": max(written, default=0),
            "kinds": [{**shapes.kind(k), "out_of_order": _out_of_order(k, view.entries)} for k in kinds.list_kinds(s)],
            "entries": [{**shapes.entry(x), "clash": clash.get(x["ref"], "")} for x in view.entries],
            "people": [shapes.person(x, lines_of.get(x["id"], [])) for x in view.people],
            "systems": [shapes.system(x) for x in view.systems],
            "proposals": [
                {
                    "id": p["id"],
                    "summary": p["summary"],
                    "name": p["system"]["name"],
                    "text": setting_text.whole({"ref": "system:", **p["system"]}),
                }
                for p in abilities.proposals(s)
            ],
        }


def _out_of_order(kind: dict, listed: list[dict]) -> bool:
    """历史这样的一类，摆着的几条是不是没按时间排。"""
    mine = [x["happened"] for x in listed if x["kind_id"] == kind["id"] and not x["spare"]]
    return kind["card_style"] == kinds.TIMELINE and not happened.in_order(mine)


@router.get("/changes")
def get_changes(novel_id: str, target: str, svc: Svc):
    """一条设定、一个人物的变化记录，按登记的先后；开场的也在内。"""
    with novels.session(svc.root, novel_id) as s:
        rows = setting_history.history(s, target)
    return [shown for row in reversed(rows) if (shown := shapes.change(row, target))]


# ---- 页头、种类 ----


@router.put("/tags")
def put_tags(novel_id: str, body: TagsIn, svc: Svc):
    with _edit(svc, novel_id, "修改了流派和基调", page_edits.told("book:#tags")) as (s, change):
        novels.set_tags(s, body.tags)
    return {"change_id": change.id}


@router.post("/kinds")
def create_kind(novel_id: str, body: KindIn, svc: Svc):
    by_hand = page_edits.told()
    with _edit(svc, novel_id, f"新建了种类「{body.name}」", by_hand) as (s, change):
        kind_id = kinds.create(s, body.name, body.lead, body.look)
        by_hand.about = f"kind:{kind_id}"
    return {"id": kind_id, "change_id": change.id}


@router.put("/kinds/{kind_id}")
def put_kind(novel_id: str, kind_id: str, body: KindIn, svc: Svc):
    with _edit(svc, novel_id, f"修改了种类「{body.name}」", page_edits.told(f"kind:{kind_id}")) as (s, change):
        kinds.edit(s, kind_id, body.name, body.lead)
    return {"change_id": change.id}


@router.post("/kinds/{kind_id}/sort")
def sort_kind(novel_id: str, kind_id: str, svc: Svc):
    """历史照「发生在」从早到晚重排，认不出时间的放最后。"""
    with _edit(svc, novel_id, "把历史按时间排好了", None) as (s, change):
        found = kinds.row(s, kind_id)
        if found.card_style != kinds.TIMELINE:
            raise InvalidInput("这一类不按时间排")
        change.summary = f"把「{found.name}」按时间排好了"
        entries.sort_by_time(s, kind_id)
    return {"change_id": change.id}


@router.delete("/kinds/{kind_id}")
def delete_kind(novel_id: str, kind_id: str, svc: Svc):
    """连里面的设定一起删。"""
    with _edit(svc, novel_id, "删除了一个种类", page_edits.told(f"kind:{kind_id}")) as (s, change):
        change.summary = f"删除了种类「{kinds.row(s, kind_id).name}」"
        kinds.delete(s, kind_id, with_entries=True)
    return {"change_id": change.id}


# ---- 设定 ----


def _rules(body: EntryIn) -> list[dict] | None:
    if body.rules is None:
        return None
    return [{"id": None, "text": r} if isinstance(r, str) else r.model_dump() for r in body.rules]


@router.post("/entries")
def create_entry(novel_id: str, body: EntryIn, svc: Svc):
    if not body.kind_id or not body.name:
        raise InvalidInput("要写明种类和名字")
    by_hand = page_edits.told()
    with _edit(svc, novel_id, f"新建了「{body.name}」", by_hand) as (s, change):
        cells = shapes.entry_cells(body.given())
        texts = [r["text"] for r in _rules(body) or []]
        entry_id = entries.create(s, body.kind_id, cells.pop("name"), rules=texts, **cells)
        change.target = by_hand.about = ids.make_ref(fields.ENTRY, entry_id)
    return {"id": entry_id, "change_id": change.id}


@router.put("/entries/{entry_id}")
def put_entry(novel_id: str, entry_id: str, body: EntryIn, svc: Svc):
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", page_edits.told(ref), ref) as (s, change):
        setting_edit.edit(s, ref, shapes.entry_cells(body.given()))
        if (rules := _rules(body)) is not None:
            entries.save_rules(s, entry_id, rules, body.rules_seen)
        change.summary = f"修改了「{_name(s, ref)}」"
    return {"change_id": change.id}


@router.delete("/entries/{entry_id}")
def delete_entry(novel_id: str, entry_id: str, svc: Svc):
    return _delete(svc, novel_id, ids.make_ref(fields.ENTRY, entry_id))


@router.put("/entries/{entry_id}/spare")
def put_spare(novel_id: str, entry_id: str, body: SpareIn, svc: Svc):
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", page_edits.told(ref), ref) as (s, change):
        setting_edit.edit(s, ref, {"spare": body.spare})
        change.summary = f"「{_name(s, ref)}」{'收进了备用' if body.spare else '放回了在用'}"
    return {"change_id": change.id}


@router.post("/entries/{entry_id}/move")
def move_entry(novel_id: str, entry_id: str, body: MoveIn, svc: Svc):
    """和同一类里前一条、后一条在用的换个先后。"""
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", page_edits.direct(f"{ref}#place"), ref) as (s, change):
        entries.step(s, entry_id, body.d)
        change.summary = f"挪动了「{_name(s, ref)}」"
    return {"change_id": change.id}


def _delete(svc, novel_id: str, ref: str) -> dict:
    with _edit(svc, novel_id, "", page_edits.told(ref), ref) as (s, change):
        change.summary = f"删除了「{_name(s, ref)}」"
        setting_edit.throw_away(s, ref)
    return {"change_id": change.id}


# ---- 人物 ----


@router.post("/people")
def create_person(novel_id: str, body: PersonIn, svc: Svc):
    if not body.name:
        raise InvalidInput("要写明名字")
    by_hand = page_edits.told()
    with _edit(svc, novel_id, f"新建了人物「{body.name}」", by_hand) as (s, change):
        cells = shapes.person_cells(body.given())
        person_id = characters.create(s, cells.pop("name"), **cells)
        characters.save_items(s, person_id, _items(body) or [])
        change.target = by_hand.about = ids.make_ref(fields.PERSON, person_id)
    return {"id": person_id, "change_id": change.id}


def _items(body: PersonIn) -> list[dict] | None:
    return None if body.items is None else [shapes.item_cells(i.model_dump()) for i in body.items]


@router.put("/people/{person_id}")
def put_person(novel_id: str, person_id: str, body: PersonIn, svc: Svc):
    ref = ids.make_ref(fields.PERSON, person_id)
    with _edit(svc, novel_id, "", page_edits.told(ref), ref) as (s, change):
        setting_edit.edit(s, ref, shapes.person_cells(body.given()))
        if (items := _items(body)) is not None:
            characters.save_items(s, person_id, items, body.items_seen)
        change.summary = f"修改了人物「{_name(s, ref)}」"
    return {"change_id": change.id}


@router.delete("/people/{person_id}")
def delete_person(novel_id: str, person_id: str, svc: Svc):
    return _delete(svc, novel_id, ids.make_ref(fields.PERSON, person_id))


@router.post("/relations")
def create_relation(novel_id: str, body: RelationIn, svc: Svc):
    ref = ids.make_ref(fields.PERSON, body.person_id)
    with _edit(svc, novel_id, "", page_edits.told(ref), ref) as (s, change):
        relation_id = characters.add_relation(s, body.person_id, body.to, body.now, setting_changes.OPENING)
        change.summary = f"加了「{_name(s, ref)}」的一条关系"
    return {"id": relation_id, "change_id": change.id}


@router.put("/relations/{relation_id}")
def put_relation(novel_id: str, relation_id: str, body: NowIn, svc: Svc):
    by_hand = page_edits.told()
    with _edit(svc, novel_id, "修改了一条关系", by_hand, ids.make_ref(fields.ITEM, relation_id)) as (s, change):
        item = fields.target(s, ids.make_ref(fields.ITEM, relation_id))
        by_hand.about = ids.make_ref(fields.PERSON, item.person_id)
        characters.overwrite(s, item, value=body.now)
    return {"change_id": change.id}


@router.delete("/relations/{relation_id}")
def delete_relation(novel_id: str, relation_id: str, svc: Svc):
    ref = ids.make_ref(fields.ITEM, relation_id)
    by_hand = page_edits.told()
    with _edit(svc, novel_id, "删除了一条关系", by_hand, ref) as (s, change):
        by_hand.about = ids.make_ref(fields.PERSON, fields.target(s, ref).person_id)
        setting_edit.delete(s, ref)
    return {"change_id": change.id}


# ---- 变化 ----


def _said(body: ChangeIn) -> dict:
    given = body.given()
    said = {cell: given[cell] for cell in ("why", "quote") if cell in given}
    if "start" in given:
        said["span"] = None if body.start is None or body.end is None else (body.start, body.end)
    return said


@router.post("/changes")
def create_change(novel_id: str, body: NewChangeIn, svc: Svc):
    """记一次变化。返回里的 track 是真的那一样：写 new:、with: 的，这里先把它建出来。"""
    what, rest = shapes.read_track(body.track)
    with _edit(svc, novel_id, "", page_edits.told(body.target), body.target) as (s, change):
        if what == "cell":
            change_id = setting_changes.add(s, body.target, rest, body.chapter_id, value=body.to or "", **_said(body))
        elif what == "rule":
            ref = _part_of(s, body.target, ids.make_ref(fields.RULE, rest))
            became = shapes.became("", body.given())
            change_id = setting_changes.add(s, ref, setting_changes.NOW, body.chapter_id, **became, **_said(body))
        else:
            change_id = _record_item(s, body, what, rest)
        change.summary = f"记了「{_name(s, body.target)}」的一次变化"
        ref, column = setting_changes.owner_of(s, change_id), ""
        if what not in ("cell", "rule"):
            column = fields.target(s, ref).column
        track = shapes.track(ref, column, rest)
    return {"id": change_id, "track": track, "change_id": change.id}


def _part_of(s: Session, target: str, ref: str) -> str:
    """这条小规则、这一样是不是 target 的：别把别人的记到他身上。"""
    part, owner = fields.target(s, ref), fields.parse(target)[1]
    if owner != getattr(part, "entry_id" if isinstance(part, EntryRule) else "person_id"):
        raise InvalidInput("说的不是它的东西")
    return ref


def _record_item(s: Session, body: NewChangeIn, what: str, rest: str) -> str:
    person = fields.target(s, body.target)
    if not isinstance(person, Character):
        raise InvalidInput("只有人物才有能力、状态、资源和关系")
    if what == "item":
        item = fields.target(s, _part_of(s, body.target, ids.make_ref(fields.ITEM, rest)))
        column, name = item.column, item.name or item.to_person_id
    else:
        column, name = (fields.RELATION, rest) if what == "with" else (rest, body.to or "")
    became = {} if what == "new" and column == fields.RESOURCE else shapes.became(column, body.given())
    return characters.record(s, person.id, column, name, body.chapter_id, **became, **_said(body))


@router.put("/changes/{change_id}")
def put_change(novel_id: str, change_id: str, body: ChangeIn, svc: Svc):
    by_hand = page_edits.told()
    with _edit(svc, novel_id, "修改了一次变化", by_hand) as (s, change):
        change.target = ref = setting_changes.owner_of(s, change_id)
        by_hand.about = _whose(s, ref)
        kind = fields.parse(ref)[0]
        became = {}
        if kind == fields.RULE:
            became = shapes.became("", body.given())
        elif kind == fields.ITEM:
            item = fields.target(s, ref)
            became = shapes.became(item.column, body.given())
            if "amount" in became:
                became["delta"] = characters.delta_to(s, item, became.pop("amount"), body.chapter_id, besides=change_id)
        elif body.to is not None and shapes.rewritten(s.get(SettingChange, change_id).field):
            became = {"value": body.to}
        setting_changes.edit(s, change_id, {"place": body.chapter_id, **became, **_said(body)})
    return {"change_id": change.id}


def _whose(s: Session, ref: str) -> str:
    """小规则、人物的一项，说的是哪条设定、哪个人。"""
    row = fields.target(s, ref)
    if isinstance(row, EntryRule):
        return ids.make_ref(fields.ENTRY, row.entry_id)
    return ids.make_ref(fields.PERSON, row.person_id) if isinstance(row, PersonItem) else ref


@router.delete("/changes/{change_id}")
def delete_change(novel_id: str, change_id: str, svc: Svc):
    by_hand = page_edits.told()
    with _edit(svc, novel_id, "删除了一次变化", by_hand) as (s, change):
        change.target = setting_changes.owner_of(s, change_id)
        by_hand.about = _whose(s, change.target)
        setting_changes.delete(s, change_id)
    return {"change_id": change.id}


# ---- 待确认、力量体系 ----


@router.post("/decide")
def decide(novel_id: str, body: DecideIn, svc: Svc):
    """收下或忽略 AI 写的，能一次好几样；refs 是 entry:、person:、rule:、change:、item:，力量体系的改动是 proposal:。
    忽略几样是几次改动（change_ids），能一样一样撤；这时 change_id 是空的。"""
    obj_ids = [ids.id_of(ref) for ref in body.refs]
    if body.verb == "reject":
        made = _refuse_each(svc, novel_id, obj_ids)
        return {"change_id": made[0] if len(made) == 1 else "", "change_ids": made}
    by_hand, summary = page_edits.decided(page_edits.SETTINGS), f"确认了 AI 写的 {len(obj_ids)} 处"
    with changes.recording(svc.root, novel_id, who="user", summary=summary, by_hand=by_hand) as change:
        pending.decide(svc.root, novel_id, body.verb, obj_ids)
    return {"change_id": change.id, "change_ids": [change.id]}


def _refuse_each(svc, novel_id: str, obj_ids: list[str]) -> list[str]:
    """一样算一次改动，才能只恢复其中一样；同一个人、同一条上的几格算一样。要么都不要，要么一样也不动。"""
    things: dict[str, list[str]] = {}
    for obj_id in obj_ids:
        things.setdefault(obj_id.partition(".")[0], []).append(obj_id)
    made = []
    with novels.session_with_files(svc.root, novel_id):
        with suppress(_JustLooking), changelog.scope(None), novels.session_with_files(svc.root, novel_id):
            pending.decide(svc.root, novel_id, "reject", obj_ids)  # 有一样不对，当场报错
            raise _JustLooking
        for whole, mine in things.items():
            by_hand = page_edits.told(ids.make_ref(page_edits.REFUSED, whole))
            summary = "忽略了 AI 写的 1 处"
            with suppress(NotFound, InvalidInput):  # 跟着前面的一样已经没了
                with changes.recording(svc.root, novel_id, who="user", summary=summary, by_hand=by_hand) as change:
                    pending.decide(svc.root, novel_id, "reject", mine)
                made.append(change.id)
    return made


class _JustLooking(Exception):
    """只是试一遍，整个退回。"""


@router.put("/systems")
def put_system(novel_id: str, body: dict, svc: Svc):
    """存一套力量体系，没有 id 就是新建；返回补好 id 的这一套。"""
    by_hand = page_edits.told()
    with _edit(svc, novel_id, f"修改了力量体系「{body.get('name', '')}」", by_hand) as (s, change):
        stored = next((x for x in abilities.read(s)["systems"] if x["id"] == body.get("id")), None)
        try:
            system = shapes.system_cells(body, stored)
        except (KeyError, TypeError, IndexError) as exc:
            raise InvalidInput("力量体系的格式不对") from exc
        saved = abilities.put_system(s, system)
        by_hand.about = ids.make_ref(fields.SYSTEM, saved["id"])
    return {**shapes.system(saved), "change_id": change.id}


@router.delete("/systems/{system_id}")
def delete_system(novel_id: str, system_id: str, svc: Svc):
    with _edit(svc, novel_id, "删除了一套力量体系", page_edits.told(f"system:{system_id}")) as (s, change):
        abilities.delete_system(s, system_id)
    return {"change_id": change.id}
