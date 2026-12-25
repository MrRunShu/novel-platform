"""世界的底子：从模板铺，或者照作者的话现写；从别的模板换几类；替作者想那几件没想好的事。"""

from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.asking import Option
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import entries, ids, kinds, novels, setting_edit
from novel_platform.storage.models import Entry
from novel_platform.storage.setting_fields import PENDING
from novel_platform.world import library, sheet
from novel_platform.world.library import Template, TemplateEntry
from novel_platform.world.sheet import PowerSystem, Reply

BLOCK = "开书"  # 用量统计里算在这一块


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
        found = validate(_Match, extract_json(reply), "配模板的回复")
        if found.choice not in known:
            raise AgentOutputError(f"没有编号「{found.choice}」，照抄列出来的，或者留空")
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
    systems: list[dict] | None = None,
    pending: bool = False,
) -> list[str]:
    """把 parts 里的每一类铺成那一份里的（{种类的名字: 从哪一份拿，已经 choose 过}），返回新铺的条目的引用。选模板、换几类、融合、现写都走这里。

    这几类里原来铺的、没人动过的先拿走；作者写的、改过的、确认过的留着，新铺的和留着的同名就不铺。别的类一条不动。
    systems 给了就把力量体系也换成这几套。
    模板来的直接在用，pending 是等作者点头；AI 现写的（没有 id）总是等他点头。"""
    with novels.session_with_files(root, novel_id) as (s, _):
        sheet.refuse_if_written(s)
        kind_ids = _kind_ids(s, parts)
        gone = _clear(s, kind_ids.values())
        made = [x for name, t in parts.items() for x in _put_entries(s, t, name, kind_ids[name], pending)]
        here = sheet.refs_by_name(s)
        for ref, links, put in made:  # 都建好了再连：互相指着的两条都要先在
            put(s, ref, {"links": [here[name] for name in links if name in here]})
        _relink(s, {ref: here[name] for ref, name in gone.items() if name in here})
        if systems is not None:
            s.flush()
            sheet.put_systems(root, novel_id, systems, clear=True)
    return [ref for ref, _, _ in made]


def set_main(s: Session, novel_id: str, template: Template, tags: dict | None = None) -> None:
    """这本书的主模板就是这一份。tags 是作者自己说的流派、路数、基调，盖过模板的。"""
    book = novels.get_book(s, novel_id)
    book.world_template = template.id
    book.tags = {**template.tags, **{k: v for k, v in (tags or {}).items() if v}}


def mix(root: Path, novel_id: str, template_id: str, kind_ids: list[str]) -> list[str]:
    """这几类换成另一份模板的，返回新铺的条目的引用。换「力量与规则」时力量体系一起换。"""
    with novels.session(root, novel_id) as s:
        template = as_chosen(s, library.get(root, template_id))
        wanted = [k["name"] for k in kinds.list_kinds(s) if k["id"] in kind_ids and k["name"] in template.entries]
    if not wanted:
        raise InvalidInput(f"「{template.name}」里没有这几类")
    systems = template.systems if kinds.LAW in kind_ids else None
    return lay(root, novel_id, {name: template for name in wanted}, systems=systems)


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
    """拿走这几类里没人动过的，返回 {引用: 名字}。"""
    mine, gone = sheet.authors_own(s), {}
    for row in list(s.scalars(select(Entry).where(Entry.kind_id.in_(kind_ids)))):
        untouched = row.source == "template" and row.state == "" and not row.change_note
        if row.id not in mine and (untouched or row.state == PENDING):
            gone[ids.make_ref("entry", row.id)] = row.name
            s.delete(row)
    s.flush()
    return gone


def _relink(s: Session, moved: dict[str, str]) -> None:
    """换掉的条目又铺了同名的：别处指着旧的，改指新的。找不到同名的留给查打架去认。"""
    for row in s.scalars(select(Entry)) if moved else ():
        if moved.keys() & set(row.links):
            row.links = [moved.get(ref, ref) for ref in row.links]


def _put_entries(
    s: Session, template: Template, kind: str, kind_id: str, pending: bool
) -> list[tuple[str, list[str], Callable]]:
    """铺一类，返回 [(引用, 要连到哪几条的名字, 用哪个函数写)]。"""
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
        put = setting_edit.propose if pending else setting_edit.edit
        made.append((ids.make_ref("entry", entry_id), entry.links, put))
    return made


# ---- 现写 ----


class _Base(Reply):
    tags: dict[str, str] = Field({})
    entries: dict[str, list[TemplateEntry]] = Field({})
    systems: list[PowerSystem] = Field([])


def write(
    model: BaseChatModel,
    background: str,
    wanted: str,
    kind_list: list[dict],
    *,
    known: list[str] = (),
    powers: bool | None = None,
) -> Template:
    """照 wanted（要写成什么样）写出这几类，和模板同一种形状，交给 lay 铺。
    known 是书里会有的别的条目，新写的可以连到它们。powers：力量体系要写、不写，None 是由模型看着办。"""
    names = [k["name"] for k in kind_list]

    def parse(reply: str) -> Template:
        base = validate(_Base, extract_json(reply), "世界的底子")
        if missing := [n for n in names if not base.entries.get(n)]:
            raise AgentOutputError(f"这几类一条都没有：{'、'.join(missing)}")
        if extra := base.entries.keys() - set(names):
            raise AgentOutputError(f"没有这几类：{'、'.join(extra)}")
        written = [e for rows in base.entries.values() for e in rows]
        titles = [e.name for e in written]
        if twice := {n for n in titles if titles.count(n) > 1}:
            raise AgentOutputError(f"有几条重名：{'、'.join(twice)}")
        if taken := set(titles) & set(known):
            raise AgentOutputError(f"书里已经有这几条，换个名字：{'、'.join(taken)}")
        if blank := [e.name for e in written if not e.name or not e.intro]:
            raise AgentOutputError(f"每条都要有 name 和 intro，这几条不全：{'、'.join(blank)}")
        if lost := {x for e in written for x in e.links if x} - {*titles, *known}:
            raise AgentOutputError(f"links 指着不存在的：{'、'.join(lost)}")
        if powers and not base.systems:
            raise AgentOutputError("这次要写 systems")
        systems = [] if powers is False else sheet.check_systems(base.systems)
        return Template(id="", name="", tags=base.tags, entries=base.entries, systems=systems)

    listed = "\n".join(f"- {k['name']}：{k['purpose']}" for k in kind_list) or "这次没有，entries 留空"
    power = {None: "有等级、职业、境界这类分层就写，没有就留空列表", True: "要写", False: "不写，留空列表"}[powers]
    text = f"{background}\n\n## 要写成的样子\n{wanted}\n\n## 类别\n{listed}\n\n## 力量体系\n{power}"
    return ask(model, "world_base", text, parse, format_retries=1, block=BLOCK)


# ---- 替作者想答案 ----


class _Answer(Reply):
    text: str = Field(min_length=1, max_length=200)
    effect: str = ""


class _Answers(Reply):
    options: dict[str, list[_Answer]]


def answers(model: BaseChatModel, background: str, material: str, need: list[dict]) -> dict[str, list[Option]]:
    """need 是表单要的那几格（asking 返回的 need），给每一格想两三个候选。"""

    def parse(reply: str) -> dict[str, list[Option]]:
        found = validate(_Answers, extract_json(reply), "候选").options
        if missing := [x["key"] for x in need if not found.get(x["key"])]:
            raise AgentOutputError(f"这几件没有给答案：{'、'.join(missing)}")
        for x in need:
            if any(a.text in x["refused"] for a in found[x["key"]]):
                raise AgentOutputError(f"{x['key']} 里有他不要过的，换一个方向")
        return {x["key"]: [Option(a.text, a.effect) for a in found[x["key"]]] for x in need}

    asked = []
    for x in need:
        asked.append(f"- {x['key']}：{x['title']}")
        asked += [f"  - 他只说了半句：{h}" for h in x["halves"]] + [f"  - 他不要：{r}" for r in x["refused"]]
    text = f"{background}\n\n## 现在的样子\n{material or '还没有'}\n\n## 要想的\n" + "\n".join(asked)
    return ask(model, "slot_options", text, parse, format_retries=1, block=BLOCK)
