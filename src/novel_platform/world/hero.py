"""写主角，和作者开书时点名的别的人，都等作者点头；主角定了以后，想几个书名。"""

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.asking import Option
from novel_platform.asking.quote import original
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import Reply, read_reply
from novel_platform.storage import characters, ids, kinds, setting_changes, setting_edit, setting_fields, setting_text
from novel_platform.storage.models import Character, PersonItem
from novel_platform.storage.setting_fields import Name
from novel_platform.userskills.offer import Offer
from novel_platform.world.build import BLOCK, create
from novel_platform.world.sheet import Sheet

_LEAD = setting_fields.TIERS[-1]
_NAMED = "次要人物"  # 作者开书时点了名的别的人
_BY_HAND = (
    "name",
    "intro",
    "tags",
    "manner",
    "identity",
    "stance",
    "secret",
)  # 归属会跟着势力换，底牌是问出来的，看这几格就知道他动没动过


class _Person(Reply):
    name: Name
    intro: str = Field(min_length=1)
    faction: str = ""


class _Mentioned(_Person):
    words: str = ""  # 作者提到他的那句原话


class _Ability(Reply):
    name: Name
    now: str = ""
    grade: list[str | float] = Field([])


class _Edge(Reply):
    name: Name
    limit: str = Field(min_length=1)
    entry: str = ""


class _Thing(Reply):
    name: Name
    note: str = ""


class _Hero(_Person):
    tags: list[Name] = Field([])
    manner: str = ""
    identity: str = Field(min_length=1)
    stance: str = ""
    abilities: list[_Ability] = Field([])
    edges: list[_Edge] = Field([])
    things: list[_Thing] = Field([])
    secret: str = ""
    told: list[str] = Field([])


class _LastResort(Reply):
    does: str = Field(min_length=1)
    cost: str = Field(min_length=1)


class Cast(Reply):
    hero: _Hero
    last_resorts: list[_LastResort] = Field([])
    others: list[_Mentioned] = Field([])


def write(
    model: BaseChatModel,
    background: str,
    now: Sheet,
    *,
    said: str = "",
    asked: str = "",
    usual: str = "",
    wish: str = "",
    offer: Offer,
) -> Cast:
    """想好主角和点名的人；faction、entry 已经换成引用，grade 换成力量体系里的路径。said 是作者说过的话，
    别的人要在里面找得到原话才算他提过，找不到的不收；asked 是问他想要什么样的主角时他答的；usual 是这类书的主角通常是谁；
    wish 是作者看过以后说要改的。"""

    def link(cast: Cast) -> list[str]:
        """把编号、等级换成引用。对不上的留空，返回哪里对不上。"""
        wrong = []
        for person in (cast.hero, *cast.others):
            if person.faction:
                faction = now.entries.get(person.faction)
                if faction is None or faction["kind_id"] != kinds.FACTION:
                    wrong.append(f"「{person.faction}」不是「势力与种族」里的编号，没有归属就留空")
                    faction = None
                person.faction = faction["ref"] if faction else ""
        for ability in cast.hero.abilities:
            try:
                ability.grade = now.power(ability.grade)
            except AgentOutputError as exc:
                wrong.append(f"{exc}，对不上就留空")
                ability.grade = []
        for edge in cast.hero.edges:
            if edge.entry and edge.entry not in now.entries:
                wrong.append(f"没有编号「{edge.entry}」，不是设定里的就留空")
                edge.entry = ""
            edge.entry = now.entries[edge.entry]["ref"] if edge.entry else ""
        return wrong

    told = False

    def parse(reply: str) -> Cast:
        """连到哪条设定、哪一级写错了，请它改一次；再错就空着，不为这个丢掉整个主角。"""
        nonlocal told
        cast = read_reply(Cast, reply, "主角")
        if (wrong := link(cast)) and not told:
            told = True
            raise AgentOutputError("；".join(wrong))
        return cast

    already = "\n".join(setting_text.whole({**p, "pending": False}) for p in now.people) or "没有"
    text = f"{background}\n\n## 世界设定\n{now.text()}\n\n## 已经有的人物，作者写过的照着来\n{already}"
    if asked:
        text += f"\n\n## 作者想要的主角，照着写\n{asked}"
    if usual:
        text += f"\n\n## 这类书的主角通常是谁\n{usual}"
    if wish:
        text += f"\n\n## 作者看过主角，说要改\n{wish}\n照他说的改，没说到的保持原样。"
    cast = create(model, "hero", text, parse, offer)
    cast.others = [p for p in cast.others if original(p.words, f"{said}\n{asked}\n{wish}")]
    return cast


def save(s: Session, cast: Cast, *, before: dict | None = None, wish: str = "") -> dict:
    """存成待确认的，返回这一步的结果 {hero: 引用, people: [名字], wrote: {格子: AI 写成的}}。
    书里已经有主角的，只写空着的、和上一次 AI 写了没人动过的格子；作者加的、改过的各项留着。人一个也不删。
    写了的都摆出来等他点头，不留着不说。
    before 是上一次写主角的结果。wish 是作者看过以后说要改的：他点了名的几格，自己写过的也照改，等他点头。"""
    here = {p.name: p for p in s.scalars(select(Character).where(Character.state != setting_fields.REJECTED))}
    lead = find(s, before) or next((p for p in here.values() if p.tier == _LEAD), None) or here.get(cast.hero.name)
    wrote = before["wrote"] if before and find(s, before) else {}
    cells = cast.hero.model_dump(exclude={"abilities", "edges", "things", "faction", "told"}) | {
        "main": cast.hero.faction or None,
        "tier": _LEAD,
    }
    if lead:
        named = set(cast.hero.told) if wish else set()
        cells = {c: value for c, value in cells.items() if _free(getattr(lead, c), wrote.get(c)) or c in named}
    if lead:
        ref = ids.make_ref("person", lead.id)
        if wrote and lead.last_resort in before["last_resorts"]:
            cells["last_resort"] = ""  # 是照上一版的主角选的，重新问他
        changed = {c: value for c, value in cells.items() if value != getattr(lead, c) and (value or wrote)}
        if changed:
            setting_edit.propose(s, ref, changed)
    else:
        ref = ids.make_ref("person", characters.create(s, source="ai", pending=True, **cells))
    _write_items(s, setting_fields.parse(ref)[1], cast.hero)
    others = list({p.name: p for p in cast.others if p.name not in here and p.name != cast.hero.name}.values())
    for p in others:
        about = {"intro": p.intro, "main": p.faction or None, "tier": _NAMED}
        characters.create(s, p.name, source="ai", pending=True, **about)
    name = setting_fields.target(s, ref).name
    people = list(dict.fromkeys([name, *(before["people"][1:] if wrote else ()), *(p.name for p in others)]))
    return {"hero": ref, "people": people, "wrote": {**wrote, **cells}}


def _write_items(s: Session, person_id: str, hero: _Hero) -> None:
    """能力、金手指和随身的东西。上一次 AI 写的换掉，作者加的、改过的留着。"""
    for item in s.scalars(select(PersonItem).where(PersonItem.person_id == person_id, PersonItem.mine == "")).all():
        if item.column in (setting_fields.ABILITY, setting_fields.RESOURCE):
            s.delete(item)
    s.flush()
    has = set(s.scalars(select(PersonItem.name).where(PersonItem.person_id == person_id)))
    first = {"place": setting_changes.OPENING, "pending": True}
    for x in hero.abilities:
        if x.name not in has:
            grade = {"power": x.grade} if x.grade else {}
            characters.add_item(s, person_id, setting_fields.ABILITY, x.name, value=x.now or x.name, **grade, **first)
            has.add(x.name)
    for x in hero.edges:  # 金手指记成资源：推演算他手里有什么，只看各项
        if x.name not in has:
            characters.add_item(
                s, person_id, setting_fields.RESOURCE, x.name, note=x.limit, link=x.entry or None, **first
            )
            has.add(x.name)
    for x in hero.things:
        if x.name not in has:
            characters.add_item(s, person_id, setting_fields.RESOURCE, x.name, note=x.note, **first)
            has.add(x.name)


def find(s: Session, written: dict | None) -> Character | None:
    """上一次写的主角还在不在：撤掉了、作者忽略了的都算没了。"""
    person = s.get(Character, setting_fields.parse(written["hero"])[1]) if written else None
    return person if person and person.state != setting_fields.REJECTED else None


def touched(s: Session, written: dict) -> bool:
    """作者亲手动过上一次写的主角没有。只点头收下的不算。"""
    person = find(s, written)
    items = select(PersonItem.id).where(PersonItem.person_id == person.id, PersonItem.mine != "")
    by_hand = any(getattr(person, c) != value for c, value in written["wrote"].items() if c in _BY_HAND)
    return by_hand or s.scalar(items.limit(1)) is not None


def _free(value, wrote) -> bool:
    """这一格能不能由 AI 写：空着，或者还是它上一次写的样子。"""
    return value in ("", None, []) or value == wrote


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


def titles(model: BaseChatModel, background: str, now: Sheet, offer: Offer, refused: list[str] = ()) -> list[Option]:
    """想几个书名，推荐的在前。混进来的他不要过的，由 asking.offer 去掉。"""

    def parse(reply: str) -> list[Option]:
        found = read_reply(_Titles, reply, "书名").titles
        named = {x.title.strip("《》 "): x.why for x in found}
        return [Option(title, why) for title, why in named.items()]

    people = "\n\n".join(setting_text.whole({**p, "pending": False}) for p in now.people)
    text = f"{background}\n\n## 世界\n{now.roster()}\n\n## 人物\n{people}"
    if refused:
        text += "\n\n## 他不要\n" + "\n".join(f"- {x}" for x in refused)
    return ask(model, "book_titles", text, parse, format_retries=1, block=BLOCK, offer=offer)
