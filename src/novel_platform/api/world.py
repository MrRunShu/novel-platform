"""世界观页的路由：种类、设定、人物、力量体系、变化记录、待确认的。数据的样子在 world_shapes。

每个写接口都算作者的一次改动，返回里都有 change_id，撤销靠它。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from novel_platform.api import world_shapes as shapes
from novel_platform.api.common import NonBlank, Svc
from novel_platform.errors import InvalidInput
from novel_platform.storage import (
    abilities,
    changelog,
    changes,
    characters,
    entries,
    ids,
    kinds,
    lines,
    novels,
    pending,
    setting_changes,
    setting_edit,
    setting_history,
    setting_text,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.changelog import Change
from novel_platform.storage.models import Character, SettingChange

router = APIRouter(prefix="/api/novels/{novel_id}/world")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
    """没给的不动；rules 给了就是整组。"""

    kind_id: str | None = None  # 只有新建时给
    name: NonBlank | None = None
    one: str | None = None
    when: str | None = None
    tags: list[str] | None = None
    rules: list[NonBlank | RuleIn] | None = None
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
    status: str | None = None


class PersonIn(_Body):
    """没给的不动；items 给了就是能力、状态、资源整组，关系不在里面。"""

    name: NonBlank | None = None
    tier: str | None = None
    one: str | None = None
    way: str | None = None
    later: str | None = None
    tags: list[str] | None = None
    main_affiliation: str | None = None
    other_affiliations: list[str] | None = None
    texts: list[TextIn] | None = None
    items: list[ItemIn] | None = None


class RelationIn(_Body):
    person_id: str
    to: str
    now: NonBlank


class NowIn(_Body):
    now: NonBlank


class ChangeIn(_Body):
    chapter_id: str
    to: str = ""
    ended: bool = False
    good: bool | None = None
    status: str | None = None
    why: str = ""
    quote: str = ""
    start: int | None = None  # 原文在正文里的位置，正文页划句子时才有
    end: int | None = None


class NewChangeIn(ChangeIn):
    target: str  # person:… 或 entry:…
    track: str  # item:id、relation:id、text:identity、one；还没有的写 new:ability、with:人物id


class DecideIn(_Body):
    verb: Literal["accept", "reject"]
    refs: list[str]


@contextmanager
def _edit(svc, novel_id: str, summary: str, target: str = "") -> Iterator[tuple[Session, Change]]:
    with (
        changes.recording(svc.root, novel_id, who="user", summary=summary, target=target) as change,
        novels.session(svc.root, novel_id) as s,
    ):
        changelog.ensure_row(novels.raw_connection(s))  # 写的和原来一样时也留一行：返回的 change_id 总要找得到
        yield s, change


def _name(s: Session, ref: str) -> str:
    return fields.names(s, [ref]).get(ref, "")


# ---- 读 ----


@router.get("")
def get_world(novel_id: str, svc: Svc):
    """世界观页要的全部。proposals 是 AI 对力量体系提的、还没点头的改动。"""
    with novels.session(svc.root, novel_id) as s:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        order = timeline.Timeline(s)
        written = [n for n, (_, c) in enumerate(order.chapters, 1) if order.chapter(c).at in order.written]
        lines_of = lines.lines_by_person(s)
        meta = novels.get_book(s, novel_id)
        return {
            "title": meta.title,
            "tags": [meta.tags.get(key, "") for key in novels.TAGS],
            "has_written": bool(written),
            "last_chapter": max(written, default=0),
            "kinds": [shapes.kind(k) for k in kinds.list_kinds(s)],
            "entries": [shapes.entry(x) for x in view.entries],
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


@router.get("/changes")
def get_changes(novel_id: str, target: str, svc: Svc):
    """一条设定、一个人物的变化记录，按登记的先后；开场的也在内。"""
    with novels.session(svc.root, novel_id) as s:
        rows = setting_history.history(s, target)
    return [shown for row in reversed(rows) if (shown := shapes.change(row, target))]


# ---- 页头、种类 ----


@router.put("/tags")
def put_tags(novel_id: str, body: TagsIn, svc: Svc):
    with _edit(svc, novel_id, "修改了流派和基调") as (s, change):
        novels.set_tags(s, body.tags)
    return {"change_id": change.id}


@router.post("/kinds")
def create_kind(novel_id: str, body: KindIn, svc: Svc):
    with _edit(svc, novel_id, f"新建了种类「{body.name}」") as (s, change):
        kind_id = kinds.create(s, body.name, body.lead, body.look)
    return {"id": kind_id, "change_id": change.id}


@router.put("/kinds/{kind_id}")
def put_kind(novel_id: str, kind_id: str, body: KindIn, svc: Svc):
    with _edit(svc, novel_id, f"修改了种类「{body.name}」") as (s, change):
        kinds.edit(s, kind_id, body.name, body.lead)
    return {"change_id": change.id}


@router.delete("/kinds/{kind_id}")
def delete_kind(novel_id: str, kind_id: str, svc: Svc):
    """连里面的设定一起删。"""
    with _edit(svc, novel_id, "删除了一个种类") as (s, change):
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
    with _edit(svc, novel_id, f"新建了「{body.name}」") as (s, change):
        cells = shapes.entry_cells(body.given())
        texts = [r["text"] for r in _rules(body) or []]
        entry_id = entries.create(s, body.kind_id, cells.pop("name"), rules=texts, **cells)
        change.target = ids.make_ref(fields.ENTRY, entry_id)
    return {"id": entry_id, "change_id": change.id}


@router.put("/entries/{entry_id}")
def put_entry(novel_id: str, entry_id: str, body: EntryIn, svc: Svc):
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", ref) as (s, change):
        setting_edit.edit(s, ref, shapes.entry_cells(body.given()))
        if (rules := _rules(body)) is not None:
            entries.save_rules(s, entry_id, rules)
        change.summary = f"修改了「{_name(s, ref)}」"
    return {"change_id": change.id}


@router.delete("/entries/{entry_id}")
def delete_entry(novel_id: str, entry_id: str, svc: Svc):
    return _delete(svc, novel_id, ids.make_ref(fields.ENTRY, entry_id))


@router.put("/entries/{entry_id}/spare")
def put_spare(novel_id: str, entry_id: str, body: SpareIn, svc: Svc):
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", ref) as (s, change):
        setting_edit.edit(s, ref, {"spare": body.spare})
        change.summary = f"「{_name(s, ref)}」{'收进了备用' if body.spare else '放回了在用'}"
    return {"change_id": change.id}


@router.post("/entries/{entry_id}/move")
def move_entry(novel_id: str, entry_id: str, body: MoveIn, svc: Svc):
    """和同一类里前一条、后一条在用的换个先后。"""
    ref = ids.make_ref(fields.ENTRY, entry_id)
    with _edit(svc, novel_id, "", ref) as (s, change):
        entries.step(s, entry_id, body.d)
        change.summary = f"挪动了「{_name(s, ref)}」"
    return {"change_id": change.id}


def _delete(svc, novel_id: str, ref: str) -> dict:
    with _edit(svc, novel_id, "", ref) as (s, change):
        change.summary = f"删除了「{_name(s, ref)}」"
        setting_edit.delete(s, ref)
    return {"change_id": change.id}


# ---- 人物 ----


@router.post("/people")
def create_person(novel_id: str, body: PersonIn, svc: Svc):
    if not body.name:
        raise InvalidInput("要写明名字")
    with _edit(svc, novel_id, f"新建了人物「{body.name}」") as (s, change):
        cells = shapes.person_cells(body.given())
        person_id = characters.create(s, cells.pop("name"), **cells)
        characters.save_items(s, person_id, _items(body) or [])
        change.target = ids.make_ref(fields.PERSON, person_id)
    return {"id": person_id, "change_id": change.id}


def _items(body: PersonIn) -> list[dict] | None:
    return None if body.items is None else [shapes.item_cells(i.model_dump()) for i in body.items]


@router.put("/people/{person_id}")
def put_person(novel_id: str, person_id: str, body: PersonIn, svc: Svc):
    ref = ids.make_ref(fields.PERSON, person_id)
    with _edit(svc, novel_id, "", ref) as (s, change):
        setting_edit.edit(s, ref, shapes.person_cells(body.given()))
        if (items := _items(body)) is not None:
            characters.save_items(s, person_id, items)
        change.summary = f"修改了人物「{_name(s, ref)}」"
    return {"change_id": change.id}


@router.delete("/people/{person_id}")
def delete_person(novel_id: str, person_id: str, svc: Svc):
    return _delete(svc, novel_id, ids.make_ref(fields.PERSON, person_id))


@router.post("/relations")
def create_relation(novel_id: str, body: RelationIn, svc: Svc):
    ref = ids.make_ref(fields.PERSON, body.person_id)
    with _edit(svc, novel_id, "", ref) as (s, change):
        relation_id = characters.add_relation(s, body.person_id, body.to, body.now, setting_changes.OPENING)
        change.summary = f"加了「{_name(s, ref)}」的一条关系"
    return {"id": relation_id, "change_id": change.id}


@router.put("/relations/{relation_id}")
def put_relation(novel_id: str, relation_id: str, body: NowIn, svc: Svc):
    with _edit(svc, novel_id, "修改了一条关系", ids.make_ref(fields.ITEM, relation_id)) as (s, change):
        item = fields.target(s, ids.make_ref(fields.ITEM, relation_id))
        characters.overwrite(s, item, value=body.now)
    return {"change_id": change.id}


@router.delete("/relations/{relation_id}")
def delete_relation(novel_id: str, relation_id: str, svc: Svc):
    ref = ids.make_ref(fields.ITEM, relation_id)
    with _edit(svc, novel_id, "删除了一条关系", ref) as (s, change):
        setting_edit.delete(s, ref)
    return {"change_id": change.id}


# ---- 变化 ----


def _said(body: ChangeIn) -> dict:
    span = None if body.start is None or body.end is None else (body.start, body.end)
    return {"why": body.why, "quote": body.quote, "span": span}


def _became(column: str, body: ChangeIn) -> dict:
    """一样能力、状态、资源、关系变成了什么。资源的 to 是数字时是一共有多少，其余是文字。"""
    out = {"value": body.to or None, "ended": body.ended, "good": body.good}
    if column == fields.RESOURCE:
        out |= {"status": shapes.STATUS_OF.get(body.status, ""), "value": None}
        out |= _amount(body.to)
    return {cell: x for cell, x in out.items() if x not in (None, "")}


def _amount(text: str) -> dict:
    try:
        return {"amount": float(text)}
    except ValueError:
        return {"value": text}


@router.post("/changes")
def create_change(novel_id: str, body: NewChangeIn, svc: Svc):
    """记一次变化。返回里的 track 是真的那一样：写 new:、with: 的，这里先把它建出来。"""
    with _edit(svc, novel_id, "", body.target) as (s, change):
        what, _, rest = body.track.partition(":")
        if what in ("item", "relation", "new", "with"):
            change_id, track = _record_item(s, body, what, rest)
        else:
            track, field = body.track, {"one": "intro", "text": rest}.get(what, what)
            said = {"value": body.to, **_said(body)}
            change_id = setting_changes.add(s, body.target, field, body.chapter_id, **said)
        change.summary = f"记了「{_name(s, body.target)}」的一次变化"
    return {"id": change_id, "track": track, "change_id": change.id}


def _column(shown: str) -> str:
    if shown not in shapes.COLUMN_OF:
        raise InvalidInput("只能新加能力、状态、资源")
    return shapes.COLUMN_OF[shown]


def _record_item(s: Session, body: NewChangeIn, what: str, rest: str) -> tuple[str, str]:
    person = fields.target(s, body.target)
    if not isinstance(person, Character):
        raise InvalidInput("只有人物才有能力、状态、资源和关系")
    if what in ("item", "relation"):
        item = fields.target(s, ids.make_ref(fields.ITEM, rest))
        column, name = item.column, item.name or item.to_person_id
    elif what == "with":
        column, name = fields.RELATION, rest
    else:
        column, name = _column(rest), body.to
    became = {} if what == "new" and column == fields.RESOURCE else _became(column, body)
    change_id = characters.record(s, person.id, column, name, body.chapter_id, **became, **_said(body))
    item_id = s.get(SettingChange, change_id).item_id
    return change_id, ids.make_ref("relation" if column == fields.RELATION else "item", item_id)


@router.put("/changes/{change_id}")
def put_change(novel_id: str, change_id: str, body: ChangeIn, svc: Svc):
    with _edit(svc, novel_id, "修改了一次变化") as (s, change):
        ref = setting_changes.owner_of(s, change_id)
        kind, _, owner_id = ref.partition(":")
        became = {"value": body.to}
        if kind == fields.ITEM:
            item = fields.target(s, ref)
            became = _became(item.column, body)
            if "amount" in became:
                became["delta"] = characters.delta_to(s, item, became.pop("amount"), body.chapter_id, besides=change_id)
        setting_changes.edit(s, change_id, {"place": body.chapter_id, **became, **_said(body)})
        change.target = ref
    return {"change_id": change.id}


@router.delete("/changes/{change_id}")
def delete_change(novel_id: str, change_id: str, svc: Svc):
    with _edit(svc, novel_id, "删除了一次变化") as (s, change):
        change.target = setting_changes.owner_of(s, change_id)
        setting_changes.delete(s, change_id)
    return {"change_id": change.id}


# ---- 待确认、力量体系 ----


@router.post("/decide")
def decide(novel_id: str, body: DecideIn, svc: Svc):
    """收下或忽略 AI 写的，能一次好几样；refs 是 entry:、person:、rule:、change:、item:，力量体系的改动是 proposal:。"""
    summary = f"{'确认' if body.verb == 'accept' else '忽略'}了 AI 写的 {len(body.refs)} 处"
    act = pending.accept if body.verb == "accept" else pending.reject
    with changes.recording(svc.root, novel_id, who="user", summary=summary) as change:
        with novels.session_with_files(svc.root, novel_id):  # 要么都算，要么都不算
            for ref in body.refs:
                act(svc.root, novel_id, ids.id_of(ref))
    return {"change_id": change.id}


@router.put("/systems")
def put_system(novel_id: str, body: dict, svc: Svc):
    """存一套力量体系，没有 id 就是新建；返回补好 id 的这一套。"""
    with _edit(svc, novel_id, f"修改了力量体系「{body.get('name', '')}」") as (s, change):
        stored = next((x for x in abilities.read(s)["systems"] if x["id"] == body.get("id")), None)
        try:
            system = shapes.system_cells(body, stored)
        except (KeyError, TypeError, IndexError) as exc:
            raise InvalidInput("力量体系的格式不对") from exc
        saved = abilities.put_system(s, system)
    return {**shapes.system(saved), "change_id": change.id}


@router.delete("/systems/{system_id}")
def delete_system(novel_id: str, system_id: str, svc: Svc):
    with _edit(svc, novel_id, "删除了一套力量体系") as (s, change):
        abilities.delete_system(s, system_id)
    return {"change_id": change.id}
