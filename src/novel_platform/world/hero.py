"""写主角，和作者开书时点名的别的人，都等作者点头；主角定了以后，想几个书名。"""

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.asking import Option
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import characters, ids, kinds, setting_changes, setting_edit, setting_fields, setting_text
from novel_platform.storage.models import Character, PersonItem
from novel_platform.storage.setting_fields import Name
from novel_platform.world.build import BLOCK
from novel_platform.world.sheet import Reply, Sheet

_LEAD = "主角"
OPEN = "（待定）"
_MAY_WAIT = ("tags", "manner", "identity", "stance", "secret")  # 作者没说到时，这几格先不替他定


class _Person(Reply):
    name: Name
    intro: str = Field(min_length=1)
    faction: str = ""


class _Ability(Reply):
    name: Name
    now: str = ""
    grade: list[str | float] = Field([])


class _Edge(Reply):
    name: Name
    limit: str = Field(min_length=1)
    entry: str = ""


class _Hero(_Person):
    tags: list[Name] = Field([])
    manner: str = ""
    identity: str = Field(min_length=1)
    stance: str = ""
    abilities: list[_Ability] = Field([])
    edges: list[_Edge] = Field([])
    secret: str = ""
    told: list[str] = Field([])


class _LastResort(Reply):
    does: str = Field(min_length=1)
    cost: str = Field(min_length=1)


class Cast(Reply):
    hero: _Hero
    last_resorts: list[_LastResort] = Field([])
    others: list[_Person] = Field([])


def write(model: BaseChatModel, background: str, now: Sheet, *, wish: str = "") -> Cast:
    """想好主角和点名的人；faction、entry 已经换成引用，grade 换成力量体系里的路径。wish 是作者看过以后说要改的。"""

    def parse(reply: str) -> Cast:
        cast = validate(Cast, extract_json(reply), "主角")
        for person in (cast.hero, *cast.others):
            if person.faction:
                faction = now.entries.get(person.faction)
                if faction is None or faction["kind_id"] != kinds.FACTION:
                    raise AgentOutputError(f"「{person.faction}」不是「势力与种族」里的编号，没有归属就留空")
                person.faction = faction["ref"]
        for ability in cast.hero.abilities:
            ability.grade = now.power(ability.grade)
        for edge in cast.hero.edges:
            if edge.entry and edge.entry not in now.entries:
                raise AgentOutputError(f"没有编号「{edge.entry}」，不是设定里的就留空")
            edge.entry = now.entries[edge.entry]["ref"] if edge.entry else ""
        return cast

    already = "\n".join(setting_text.whole({**p, "pending": False}) for p in now.people) or "没有"
    text = f"{background}\n\n## 世界设定\n{now.text()}\n\n## 已经有的人物，作者写过的照着来\n{already}"
    if wish:
        text += f"\n\n## 作者看过主角，说要改\n{wish}\n照他说的改，没说到的保持原样。"
    return ask(model, "hero", text, parse, format_retries=1, block=BLOCK)


def save(s: Session, cast: Cast, *, leave_open: bool, again: bool = False) -> dict:
    """存成待确认的，返回 {hero: 引用, people: [名字], open: {格子: AI 想好的}}。作者已经建了的人只补空着的格子，他写过的一格不动。
    leave_open：作者没说到的几格先写「（待定）」，AI 想好的放在 open 里，他要了再用 fill_open 填上。
    again 是照他说的重写：上一次 AI 写的换掉。"""
    if again:
        for row in s.scalars(select(Character).where(~Character.mine, Character.state == setting_fields.PENDING)).all():
            s.delete(row)
        s.flush()
    here = {p.name: p for p in s.scalars(select(Character).where(Character.state != setting_fields.REJECTED))}
    lead = next((p for p in here.values() if p.tier == _LEAD), None) or here.get(cast.hero.name)
    cells = cast.hero.model_dump(exclude={"abilities", "edges", "faction", "told"}) | {
        "main": cast.hero.faction or None,
        "tier": _LEAD,
    }
    waiting = {c: cells[c] for c in _MAY_WAIT if leave_open and c not in cast.hero.told and cells[c]}
    if lead:
        waiting = {c: value for c, value in waiting.items() if not getattr(lead, c)}
        if again:  # 作者自己建的主角，他点了名要改的几格照改
            told = {c: cells[c] for c in cast.hero.told if cells.get(c) and cells[c] != getattr(lead, c)}
            if told:
                setting_edit.propose(s, ids.make_ref("person", lead.id), told)
        cells = {c: value for c, value in cells.items() if c not in waiting}
        ref = ids.make_ref("person", lead.id)
        blank = {cell: value for cell, value in cells.items() if value and not getattr(lead, cell)}
        if blank:
            setting_edit.propose(s, ref, blank)
    else:
        cells |= {c: [OPEN] if c == "tags" else OPEN for c in waiting}
        ref = ids.make_ref("person", characters.create(s, source="ai", pending=True, **cells))
    _, person_id = setting_fields.parse(ref)
    has = set(s.scalars(select(PersonItem.name).where(PersonItem.person_id == person_id)))
    first = {"place": setting_changes.OPENING, "pending": True}
    for x in cast.hero.abilities:
        if x.name not in has:
            grade = {"power": x.grade} if x.grade else {}
            characters.add_item(s, person_id, setting_fields.ABILITY, x.name, value=x.now or x.name, **grade, **first)
            has.add(x.name)
    for x in cast.hero.edges:  # 金手指记成资源：推演算他手里有什么，只看各项
        if x.name not in has:
            characters.add_item(
                s, person_id, setting_fields.RESOURCE, x.name, note=x.limit, link=x.entry or None, **first
            )
            has.add(x.name)
    others = list({p.name: p for p in cast.others if p.name not in here and p.name != cast.hero.name}.values())
    for p in others:
        characters.create(s, p.name, source="ai", pending=True, intro=p.intro, main=p.faction or None)
    return {"hero": ref, "people": [lead.name if lead else cast.hero.name, *(p.name for p in others)], "open": waiting}


def fill_open(s: Session, ref: str, waiting: dict) -> None:
    """「剩下的 AI 来写」：还待定的几格用 AI 想好的填上，等作者点头。他后来自己写了的不动。"""
    now = setting_fields.target(s, ref)
    still = {c: value for c, value in waiting.items() if getattr(now, c) in ("", [], OPEN, [OPEN])}
    if still:
        setting_edit.propose(s, ref, still)


def set_last_resort(s: Session, ref: str, text: str, offered: list[str]) -> None:
    """作者选了底牌，改选了就换掉。他自己另写过的不换。"""
    now = setting_fields.target(s, ref).last_resort
    if now != text and now in ("", *offered):
        setting_edit.propose(s, ref, {"last_resort": text})


class _Title(Reply):
    title: str = Field(min_length=2, max_length=20)
    why: str = ""


class _Titles(Reply):
    titles: list[_Title] = Field(min_length=1)


def titles(model: BaseChatModel, background: str, now: Sheet, refused: list[str] = ()) -> list[Option]:
    """想几个书名，推荐的在前。"""

    def parse(reply: str) -> list[Option]:
        found = validate(_Titles, extract_json(reply), "书名").titles
        named = {x.title.strip("《》 "): x.why for x in found}
        if again := [x for x in named if x in refused]:
            raise AgentOutputError(f"这几个他不要：{'、'.join(again)}")
        return [Option(title, why) for title, why in named.items()]

    people = "\n\n".join(setting_text.whole({**p, "pending": False}) for p in now.people)
    text = f"{background}\n\n## 世界\n{now.roster()}\n\n## 人物\n{people}"
    if refused:
        text += "\n\n## 他不要\n" + "\n".join(f"- {x}" for x in refused)
    return ask(model, "book_titles", text, parse, format_retries=1, block=BLOCK)
