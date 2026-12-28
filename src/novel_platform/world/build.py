"""世界的底子：从模板铺，或者照作者的话现写；从别的模板换几类；替作者想那几件没想好的事。"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.asking import Option
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import joined
from novel_platform.llm.parsing import Reply, read_reply
from novel_platform.storage import abilities, entries, ids, kinds, novels, setting_edit, setting_fields
from novel_platform.storage.book_style import Style
from novel_platform.storage.models import Character, Entry
from novel_platform.storage.setting_fields import PENDING, REJECTED
from novel_platform.userskills.offer import Offer
from novel_platform.world import library, sheet
from novel_platform.world.library import Template, TemplateEntry
from novel_platform.world.plain import english_in
from novel_platform.world.sheet import PowerItem, PowerSystem

BLOCK = "开书"  # 用量统计里算在这一块
POWERS = "力量体系"  # 和九类并排的那一行叫什么


def create(
    model: BaseChatModel,
    role: str,
    text: str,
    parse: Callable[[str], Any],
    offer: Offer | None = None,
    lenient: Callable[[str], Any] | None = None,
) -> Any:
    """开书里往书里写东西的那几次提问：带上作者装的 Skill（不给 offer 就不带），不合格的重问一次，lenient 同 ask。
    中文里夹了英文单词的也请它改一次；没改好、改坏了，都用合格的那一份，不为这个卡住。"""
    asked_again, usable = False, []

    def read(reply: str) -> Any:
        nonlocal asked_again
        last, asked_again = asked_again, True
        try:
            made = (lenient or parse)(reply) if last else parse(reply)
        except AgentOutputError:
            if usable:
                return usable[0]
            raise
        if not last and (odd := english_in(reply, text)):
            usable.append(made)
            raise AgentOutputError(f"中文里夹了英文单词：{'、'.join(odd)}。都换成中文")
        return made

    skills = {"tools": offer.tools(), "looked": offer.again} if offer else {}
    sent = joined(offer.section(), text) if offer else text
    return ask(model, role, sent, read, format_retries=1, block=BLOCK, **skills)


class _Match(Reply):
    choice: str = ""
    genre: str = ""
    power: str = ""
    tone: str = ""
    why: str = ""


def match(model: BaseChatModel, shelf: list[dict], said: str, *, he_left_it: bool) -> dict:
    """作者的话说的是哪一份模板。choice 是 "t:<模板>"、"g:<大类>"，或空（没有这种模板）；另有 genre、power、tone、why。"""
    lines, known = [], {""}
    for group in shelf:
        lines.append(f"- 大类 g:{group['id']}：{group['name']}")
        known.add(f"g:{group['id']}")
        for t in group["templates"]:
            lines.append(f"  - 模板 t:{t.id}：{t.name}。{t.one}{t.about.differs}")
            known.add(f"t:{t.id}")

    def parse(reply: str) -> dict:
        found = read_reply(_Match, reply, "配模板的回复")
        if found.choice not in known:
            raise AgentOutputError(f"没有编号「{found.choice}」，照抄列出来的，或者留空")
        names = {f"t:{t.id}": f"「{t.name}」" for group in shelf for t in group["templates"]}
        names |= {f"g:{group['id']}": f"「{group['name']}」" for group in shelf}
        for no, name in names.items():  # 这一句是写给作者看的
            found.why = found.why.replace(no, name)
        return found.model_dump()

    how = "他没指定，由你来挑，一定要挑一份。" if he_left_it else "只挑他要的。"
    text = f"## 作者的话\n{said}\n\n## 怎么挑\n{how}\n\n## 世界模板\n" + "\n".join(lines)
    return ask(model, "world_match", text, parse, format_retries=1, block=BLOCK)


# ---- 铺进书 ----


def lay(
    root: Path,
    novel_id: str,
    parts: dict[str, Template],
    *,
    systems: Template | None = None,
    pending: bool = False,
) -> list[str]:
    """把 parts 里的每一类铺成那一份里的（{种类的名字: 从哪一份拿，已经 choose 过}），返回新铺的条目的引用。选模板、换几类、融合、现写都走这里。

    这几类里原来铺的、没人动过的先拿走；作者写的、改过的、确认过的留着，新铺的和留着的同名就不铺。别的类一条不动。
    systems 给了就把力量体系也换成这一份的。
    模板来的直接在用，pending 是等作者点头；AI 现写的（没有 id）总是等他点头。"""
    with novels.session_with_files(root, novel_id) as (s, _):
        sheet.refuse_if_written(s)
        kind_ids = _kind_ids(s, parts)
        gone = _clear(s, kind_ids.values())
        made = [x for name, t in parts.items() for x in _put_entries(s, t, name, kind_ids[name], pending)]
        if systems is not None:
            novels.get_book(s, novel_id).systems_template = systems.id
            s.flush()
            sheet.put_systems(root, novel_id, systems.systems, clear=True)
        here = sheet.linkable(s)
        for ref, links in made:  # 都建好了再连：互相指着的两条都要先在
            entries.link(s, setting_fields.parse(ref)[1], [here[name] for name in links if name in here])
        _relink(s, {ref: here[name] for ref, name in gone.items() if name in here})
    return [ref for ref, _ in made]


def set_main(s: Session, novel_id: str, template: Template, tags: dict | None = None) -> None:
    """这本书的主模板就是这一份。tags 是作者自己说的流派、路数、基调，盖过模板的。"""
    book = novels.get_book(s, novel_id)
    book.world_template = template.id
    book.tags = {**template.tags, **{k: v for k, v in (tags or {}).items() if v}}


def mix(root: Path, novel_id: str, template_id: str, kind_ids: list[str]) -> list[str]:
    """这几类换成另一份模板的，返回新铺的条目的引用。kind_ids 里的 POWERS 是力量体系。"""
    with novels.session(root, novel_id) as s:
        template = as_chosen(s, library.get(root, template_id))
        wanted = [k["name"] for k in kinds.list_kinds(s) if k["id"] in kind_ids and k["name"] in template.entries]
    systems = template if POWERS in kind_ids and template.systems else None
    if not wanted and not systems:
        raise InvalidInput(f"「{template.name}」里没有这几类")
    return lay(root, novel_id, {name: template for name in wanted}, systems=systems)


def with_picks(s: Session, template: Template, picks: dict[str, Template]) -> tuple[dict[str, Template], Template]:
    """整份铺 template，picks 里的几类 {种类 id 或 POWERS: 模板} 换成别的：(每一类从哪一份拿, 力量体系从哪一份拿)，交给 lay。"""
    names = {k["id"]: k["name"] for k in kinds.list_kinds(s)}
    parts, systems = dict.fromkeys(template.entries, template), template
    for part, other in picks.items():
        if part == POWERS:
            systems = other
        else:
            parts[names[part]] = other.choose()
    return parts, systems


def mixed(s: Session, novel_id: str) -> dict[str, str]:
    """内置的九类和 POWERS 里，不是来自主模板的那几类 {种类 id 或 POWERS: 模板 id}；AI 写的是空串。"""
    book = novels.get_book(s, novel_id)
    by_ai = set(s.scalars(select(Entry.kind_id).where(Entry.source == "ai", Entry.state != REJECTED)))
    if any(not x["mine"] for x in abilities.read(s)["systems"]):
        by_ai.add(POWERS)
    origins = {k["id"]: k["template_id"] for k in kinds.list_kinds(s) if k["builtin"]} | {POWERS: book.systems_template}
    return {
        part: origin for part, origin in origins.items() if origin != book.world_template and (origin or part in by_ai)
    }


def count_kept(s: Session) -> int:
    """作者写的、改过的、确认过的有几条：换模板、融合都会留下它们。"""
    return s.scalar(select(func.count()).select_from(Entry).where(Entry.mine != "", Entry.state != REJECTED))


def replace_all(root: Path, novel_id: str, template_id: str) -> None:
    """整份换成另一份模板，主模板跟着变。留下什么同 lay；那份模板自带的问题用推荐的。"""
    with novels.session_with_files(root, novel_id) as (s, _):
        template = as_chosen(s, library.get(root, template_id))
        lay(root, novel_id, _every_kind(s, template), systems=template)
        set_main(s, novel_id, template)


def would_replace(root: Path, novel_id: str, template_id: str) -> dict:
    """整份换之前告诉作者的：{goes: [{kind, name}] 会拿走的, stays: [{kind, name}] 会留下的}，力量体系也在里面。什么都不动。"""
    template = library.get(root, template_id)
    with novels.session(root, novel_id) as s:
        names = {k["id"]: k["name"] for k in kinds.list_kinds(s)}
        rows = s.scalars(select(Entry).where(Entry.state != REJECTED).order_by(Entry.position)).all()
        listed = [(not row.mine, {"kind": names[row.kind_id], "name": row.name}) for row in rows]
    systems = abilities.get_abilities(root, novel_id)["systems"]
    kept = sheet.systems_kept(systems, template.systems, clear=True)
    listed += [(x not in kept, {"kind": POWERS, "name": x["name"]}) for x in systems]
    return {"goes": [x for gone, x in listed if gone], "stays": [x for gone, x in listed if not gone]}


def _every_kind(s: Session, template: Template) -> dict[str, Template]:
    """书里的每一类都换成这一份的；它没有的那几类，就只拿走不铺。"""
    names = [*template.entries, *(k["name"] for k in kinds.list_kinds(s))]
    full = template.model_copy(update={"entries": {name: template.entries.get(name, []) for name in names}})
    return dict.fromkeys(names, full)


def as_chosen(s: Session, template: Template) -> Template:
    """这份模板在这本书里的样子：以前铺过它，就照那时候选的来。"""
    laid = s.scalars(select(Entry.template_text).where(Entry.template_id == template.id))
    return template.choose({option for text in laid if text for option in text["only"]})


def _kind_ids(s: Session, parts: dict[str, Template]) -> dict[str, str]:
    """每一类对应这本书的哪一类；作者自己建的、这本书没有的就建上。"""
    here = {k["name"]: k["id"] for k in kinds.list_kinds(s)}
    for template in parts.values():
        for kind in template.kinds:
            if kind.name in parts and kind.name not in here:
                here[kind.name] = kinds.create(s, **kind.model_dump())
    return {name: here[name] for name in parts}


def _clear(s: Session, kind_ids) -> dict[str, str]:
    """拿走这几类里不是作者的（见 Entry.mine），返回 {引用: 名字}。作者的那几条，AI 又提了改动还没点头的，退回他的那一版。
    他不要过的留着，好记得别再提。"""
    gone = {}
    for row in list(s.scalars(select(Entry).where(Entry.kind_id.in_(kind_ids), Entry.state != REJECTED))):
        if not row.mine:
            gone[ids.make_ref("entry", row.id)] = row.name
            s.delete(row)
        elif row.state == PENDING and (row.prev or {}).get("mine") == row.mine:
            setting_edit.reject(s, row.id)
        elif row.state == PENDING:  # 他是在 AI 的改动上接着改的（后来撤过点头，才又成了待确认）：留他现在的样子
            setting_fields.settle(s, row, by_author=False)
    s.flush()
    return gone


def _relink(s: Session, moved: dict[str, str]) -> None:
    """换掉的条目又铺了同名的：别处指着旧的，改指新的。找不到同名的，关联留给查打架去认，人物就是未分配。"""
    for person in s.scalars(select(Character)) if moved else ():
        person.main = moved.get(person.main, person.main)
        if moved.keys() & set(person.others):
            person.others = [moved.get(ref, ref) for ref in person.others]
    for row in s.scalars(select(Entry)) if moved else ():
        if moved.keys() & set(row.links):
            row.links = [moved.get(ref, ref) for ref in row.links]


def _put_entries(s: Session, template: Template, kind: str, kind_id: str, pending: bool) -> list[tuple[str, list[str]]]:
    """铺一类，返回 [(引用, 要连到哪几条的名字)]。"""
    from_template = bool(template.id)
    pending = pending or not from_template
    here, made = sheet.refs_by_name(s), []
    kinds.row(s, kind_id).template_id = template.id
    for entry in template.entries[kind]:
        if entry.name in here:
            continue
        entry_id = entries.create(
            s,
            kind_id,
            entry.name,
            rules=entry.rules,
            intro=entry.intro,
            happened=entry.happened,
            spare=entry.spare,
            source="template" if from_template else "ai",
            template=(template.id, entry.model_dump()) if from_template else None,
            pending=pending,
        )
        made.append((ids.make_ref("entry", entry_id), entry.links))
    return made


# ---- 现写 ----


class _Base(Reply):
    tags: dict[str, str] = Field({})
    entries: dict[str, list[TemplateEntry]] = Field({})
    systems: list[PowerSystem] = Field([])
    style: Style | None = None


def write(
    model: BaseChatModel,
    background: str,
    wanted: str,
    kind_list: list[dict],
    *,
    known: list[str] = (),
    powers: bool | None = None,
    with_style: bool = False,
    agreed: dict[str, list[str]] | None = None,
    ladder: list[str] = (),
    offer: Offer | None = None,
) -> Template:
    """照 wanted（要写成什么样）写出这几类，和模板同一种形状，交给 lay 铺。
    known 是书里会有的别的条目，新写的可以连到它们。powers：力量体系要写、不写，None 是由模型看着办。
    with_style：顺带猜这本书的写法。agreed、ladder 是作者点过头的：某一类就写这几条，力量体系里要有这几级。"""
    names = [k["name"] for k in kind_list]

    def parse(reply: str) -> Template:
        base = read_reply(_Base, reply, "世界的底子")
        if missing := [n for n in names if not base.entries.get(n)]:
            raise AgentOutputError(f"这几类一条都没有：{'、'.join(missing)}")
        if extra := base.entries.keys() - set(names):
            raise AgentOutputError(f"没有这几类：{'、'.join(extra)}")
        written = [e for rows in base.entries.values() for e in rows]
        titles = [e.name for e in written]
        if twice := {n for n in titles if titles.count(n) > 1}:
            raise AgentOutputError(f"有几条重名：{'、'.join(twice)}")
        for kind, wanted_names in (agreed or {}).items():
            if {e.name for e in base.entries.get(kind, [])} != set(wanted_names):
                raise AgentOutputError(f"「{kind}」就写这几条，名字照抄：{'、'.join(wanted_names)}")
        if ladder and not any(_climbs(ladder, x.items) for x in base.systems):
            raise AgentOutputError(f"systems 里要有这一路，从低到高、名字照抄：{'、'.join(ladder)}")
        if taken := set(titles) & set(known):
            raise AgentOutputError(f"书里已经有这几条，换个名字：{'、'.join(taken)}")
        if blank := [e.name for e in written if not e.name or not e.intro]:
            raise AgentOutputError(f"每条都要有 name 和 intro，这几条不全：{'、'.join(blank)}")
        there = {*titles, *known, *(x.name for x in base.systems)}
        if lost := {x for e in written for x in e.links if x} - there:
            raise AgentOutputError(f"links 指着不存在的：{'、'.join(lost)}")
        if powers and not base.systems:
            raise AgentOutputError("这次要写 systems")
        need_style(base.style, wanted=with_style)
        systems = [] if powers is False else sheet.check_systems(base.systems)
        return Template(id="", name="", tags=base.tags, entries=base.entries, systems=systems, style=base.style)

    listed = "\n".join(f"- {k['name']}：{k['purpose']}" for k in kind_list) or "这次没有，entries 留空"
    power = {None: "有等级、职业、境界这类分层就写，没有就留空列表", True: "要写", False: "不写，留空列表"}[powers]
    text = f"{background}\n\n## 要写成的样子\n{wanted}\n\n## 类别\n{listed}\n\n## 力量体系\n{power}"
    if with_style:
        text += "\n\n" + load_prompt("book_style")
    return create(model, "world_base", text, parse, offer)


def _climbs(ladder: list[str], items: list[PowerItem]) -> bool:
    """这几级是不是照样排在同一层里。"""
    names = [x.name for x in items]
    return [n for n in names if n in ladder] == list(ladder) or any(_climbs(ladder, x.children) for x in items)


def need_style(style: Style | None, *, wanted: bool) -> None:
    if wanted and style is None:
        raise AgentOutputError("还要写 style")


# ---- 替作者想答案 ----


class _Answer(Reply):
    text: str = Field(min_length=1, max_length=200)
    effect: str = ""


class _Answers(Reply):
    options: dict[str, list[_Answer]]


def answers(model: BaseChatModel, background: str, material: str, need: list[dict]) -> dict[str, list[Option]]:
    """need 是表单要的那几格（asking 返回的 need），给每一格想两三个候选。混进来的他不要过的，由 asking.offer 去掉。"""

    def parse(reply: str) -> dict[str, list[Option]]:
        found = read_reply(_Answers, reply, "候选").options
        if missing := [x["key"] for x in need if not found.get(x["key"])]:
            raise AgentOutputError(f"这几件没有给答案：{'、'.join(missing)}")
        return {x["key"]: [Option(a.text, a.effect) for a in found[x["key"]]] for x in need}

    asked = []
    for x in need:
        asked.append(f"- {x['key']}：{x['title']}")
        asked += [f"  - 他只说了半句：{h}" for h in x["halves"]] + [f"  - 他不要：{r}" for r in x["refused"]]
    text = f"{background}\n\n## 现在的样子\n{material or '还没有'}\n\n## 要想的\n" + "\n".join(asked)
    return ask(model, "slot_options", text, parse, format_retries=1, block=BLOCK)
