"""这本书的整套设定：写成给模型看的文字，和把模型的改动写回书里。凡是让模型改设定的都走这里。

给模型看时每条编一个短号（e1、e2……），不让它抄随机的 id；resolve 把编号对回引用并查一遍，apply 落库。
"""

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput, describe_errors
from novel_platform.storage import (
    abilities,
    author_notes,
    changes,
    chapterstore,
    entries,
    ids,
    kinds,
    novels,
    setting_edit,
    setting_text,
    setting_view,
    timeline,
)
from novel_platform.storage.models import Chapter, Character, Entry, EntryRule, PersonItem
from novel_platform.storage.setting_fields import PENDING, REJECTED, Name
from novel_platform.world import library


class Reply(BaseModel):
    """模型回复里的一块。写成 null 的格子当没写。"""

    @model_validator(mode="before")
    @classmethod
    def _null_is_missing(cls, data: Any) -> Any:
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data


class Op(Reply):
    """对设定的一处改动。edit 里没写的格子不变。"""

    op: Literal["edit", "add", "off"]
    id: str = ""
    kind: str = ""
    name: Name | Literal[""] = ""
    intro: str = ""
    rules: list[str] | None = None
    links: list[str] | None = None
    note: str = Field(min_length=1)


class PowerItem(Reply):
    name: str = Field(min_length=1)
    text: str = ""
    children: list["PowerItem"] = []


class PowerSystem(Reply):
    name: str = Field(min_length=1)
    applies_to: str = ""
    text: str = ""
    layers: list[str] = Field(min_length=1)
    items: list[PowerItem] = []

    def stored(self) -> dict:
        return {**self.model_dump(), "layers": [{"name": name} for name in self.layers]}


class Sheet:
    def __init__(self, s: Session) -> None:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        mine = authors_own(s)
        self.entries = {f"e{n}": {**x, "mine": x["id"] in mine} for n, x in enumerate(view.entries, 1)}
        self.systems = view.systems
        self.people = view.people
        self.kinds = {k["name"]: k for k in kinds.list_kinds(s)}

    def number_of(self, ref: str) -> str:
        return next((no for no, x in self.entries.items() if x["ref"] == ref), "")

    def text(self) -> str:
        """全部设定，每条带编号。"""
        return "\n\n".join([*map(self._entry, self.entries), *map(setting_text.whole, self.systems)])

    def _entry(self, no: str) -> str:
        x = self.entries[no]
        marks = "".join(f" · {mark}" for mark, on in (("备用", x["spare"]), ("作者写的", x["mine"])) if on)
        return f"[{no}{marks}] " + setting_text.whole({**x, "pending": False, "later": ""})

    def roster(self) -> str:
        """只有名字和一句话的名单。"""
        return "\n".join(f"- {x['name']}（{x['kind']}）：{setting_text.brief(x)}" for x in self.entries.values())

    def power(self, names: list[str | float]) -> list:
        """力量体系里的一项，从体系的名字一层层写到底（末尾可以是数字）-> 存得进书的路径。"""
        if not names:
            return []
        system = next((x for x in self.systems if x["name"] == names[0]), None)
        if system is None:
            raise AgentOutputError(f"没有叫「{names[0]}」的力量体系")
        path, items = [system["id"]], system["items"]
        for depth, part in enumerate(names[1:], 1):
            if not isinstance(part, str):
                path.append(part)
                continue
            node = next((x for x in items if x["name"] == part), None)
            if node is None:
                raise AgentOutputError(f"「{names[0]}」的这一层没有「{part}」")
            path.append(node["id"])
            below = system["layers"][depth] if depth < len(system["layers"]) else {}
            items = below["shared_items"] if below.get("shared") else node["children"]
        try:
            return abilities.check_ref({"systems": self.systems}, path)
        except InvalidInput as exc:
            raise AgentOutputError(f"grade 不对：{exc}") from exc

    def resolve(self, ops: list[Op]) -> list[dict]:
        """查一遍并把编号换成引用，得到 apply 收的改动；能存起来，等作者选了再用。"""
        names = {x["name"] for x in self.entries.values()}
        known = names | {op.name for op in ops if op.name}
        problems, seen, out = [], set(), []
        for op in ops:
            what = op.id or op.name
            target = self.entries.get(op.id)
            if op.op == "add":
                if op.kind not in self.kinds or not op.name or not op.intro:
                    problems.append(f"新加的「{op.name}」要写 kind（{'、'.join(self.kinds)} 之一）、name 和 intro")
            elif target is None:
                problems.append(f"没有编号「{op.id}」")
            if what in seen:
                problems.append(f"「{what}」改了两次，合成一次")
            seen.add(what)
            if op.name in names and (target is None or op.name != target["name"]):
                problems.append(f"已经有一条叫「{op.name}」，要改它就用 edit")
            if lost := [x for x in op.links or [] if x and x not in self.entries and x not in known]:
                problems.append(f"「{what}」的 links 指着不存在的：{'、'.join(lost)}")
            links = [self.entries[x]["ref"] if x in self.entries else x for x in op.links or [] if x]
            kind = self.kinds.get(op.kind, {}).get("id", "")
            rules = [r for r in op.rules or [] if r]
            ref = target["ref"] if target else ""
            out.append({**op.model_dump(), "ref": ref, "kind": kind, "links": links, "rules": rules})
        if problems:
            raise AgentOutputError("；".join(problems))
        return out


def background(s: Session, novel_id: str) -> str:
    """每次调用都带的：作者说过的话，和已经定下的流派、路数、基调。"""
    said = author_words(s)
    said += [f"不要：{n.rule or n.words}" for n in author_notes.alive(s, author_notes.NO) if n.state == author_notes.ON]
    tags = novels.get_book(s, novel_id).tags
    labels = (("genre", "流派"), ("power", "力量的路数"), ("tone", "基调"))
    fixed = [f"{label}：{tags[key]}" for key, label in labels if tags.get(key)]
    return "## 作者说过的\n" + _listed(said) + "\n\n## 已经定下的\n" + _listed(fixed)


def author_words(s: Session) -> list[str]:
    first = [n.words for n in author_notes.alive(s, author_notes.FIRST)]
    labels = ((author_notes.WANT, "一定要有"), (author_notes.KEEP, "想到过"), (author_notes.THEME, "想表达"))
    later = [
        f"{label}：{n.words}"
        for kind, label in labels
        for n in author_notes.alive(s, kind)
        if n.origin in ("said", "unsorted") and not any(n.words in x for x in first)
    ]
    return [*(f"开书时说：{x}" for x in first), *later]


def _listed(lines: list[str]) -> str:
    return "\n".join(f"- {line}" for line in lines) or "没有"


# ---- 写进书 ----


def refs_by_name(s: Session) -> dict[str, str]:
    rows = s.execute(select(Entry.name, Entry.id).where(Entry.state != REJECTED).order_by(Entry.created.desc()))
    return {name: ids.make_ref("entry", entry_id) for name, entry_id in rows}


def apply(s: Session, ops: list[dict]) -> list[dict]:
    """把 resolve 过的改动写成待确认的，返回真的动了的 [{ref, name, was, note, mine}]，was 是改名前的名字，
    mine 是动了作者自己写的。已经删了、被作者拒绝过的跳过。"""
    mine, done, to_link = authors_own(s), [], []
    for op in ops:
        if op["op"] == "add":
            if op["name"] in refs_by_name(s):  # 等作者选的时候，他自己写了一条同名的
                continue
            made = entries.create(
                s,
                op["kind"],
                op["name"],
                intro=op["intro"],
                rules=op["rules"],
                change_note=op["note"],
                source="ai",
                pending=True,
            )
            ref, was = ids.make_ref("entry", made), ""
        else:
            ref = op["ref"]
            row = s.get(Entry, _id_of(ref))
            if row is None or row.state == REJECTED:
                continue
            was = row.name
            changed = {cell: op[cell] for cell in ("name", "intro") if op[cell]} | {"change_note": op["note"]}
            if op["op"] == "off":
                changed = {"spare": True, "change_note": op["note"]}
            setting_edit.propose(s, ref, changed, rules=op["rules"] or None)
        if op["links"]:
            to_link.append((ref, op["links"]))
        name = op["name"] or was
        done.append({"ref": ref, "name": name, "was": was, "note": op["note"], "mine": _id_of(ref) in mine})
    named = refs_by_name(s)  # 都建好了再连：互相指着的两条都要先在
    for ref, links in to_link:
        found = [named.get(x, x) for x in links]
        setting_edit.propose(s, ref, {"links": [x for x in found if x in named.values()]})
    return done


def _id_of(ref: str) -> str:
    return ref.partition(":")[2]


def put_systems(root: Path, novel_id: str, new: list[dict], *, clear: bool = False) -> None:
    """放进几套力量体系，换掉同名的；clear 是连别的也拿走。作者动过的留着，和留着的同名的不放。
    要在 novels.session_with_files 里面调：整份存一次，和旁边的写入算一个事务。"""
    stored = abilities.get_abilities(root, novel_id)
    with novels.session(root, novel_id) as s:
        touched = bool(changes.touched_by_author(s, "books", "abilities"))
    # 作者改的是整份，看不出动了哪一套：和哪份模板都不一样的，就当是他动过的
    untouched = [x for t in library.templates(root) for x in library.bare_systems(t.systems)] if touched else None
    coming, names = library.bare_systems(new), {x["name"] for x in new}
    kept = [
        x
        for x, bare in zip(stored["systems"], library.bare_systems(stored["systems"]))
        if bare in coming or (untouched is not None and bare not in untouched) or not (clear or x["name"] in names)
    ]
    here = {x["name"] for x in kept}
    systems = [*kept, *(x for x in new if x["name"] not in here)]
    if systems != stored["systems"]:
        abilities.put_abilities(root, novel_id, {**stored, "systems": systems})


def check_systems(systems: list[PowerSystem]) -> list[dict]:
    """模型写的力量体系合不合规矩；返回存得进书的样子。"""
    try:
        return library.bare_systems([x.stored() for x in systems])
    except ValidationError as exc:
        raise AgentOutputError(f"systems 不合格：{describe_errors(exc)}") from exc


# ---- 谁写的、点头 ----


def authors_own(s: Session) -> set[str]:
    """作者自己写的、亲手改过的条目 id。"""
    written = s.scalars(select(Entry.id).where(Entry.source == "self"))
    return {*written, *changes.touched_by_author(s, "entries")}


def accept_all(s: Session, *, but_authors: bool) -> None:
    """待确认的条目和人物全部收下。but_authors 是没有经作者点头：动了他自己写的那几条，仍然留着等他。"""
    spared = authors_own(s) if but_authors else set()
    for model in (Entry, EntryRule, Character, PersonItem):
        for row in s.scalars(select(model).where(model.state == PENDING)):
            if (row.entry_id if model is EntryRule else row.id) not in spared:
                setting_edit.accept(s, row.id)


def refuse_if_written(s: Session) -> None:
    """开始写正文以后，世界的底子就锁住了。"""
    if s.scalar(select(Chapter.id).where(Chapter.status != chapterstore.PLANNED).limit(1)):
        raise InvalidInput("已经开始写正文，不能再换模板或融合。可以直接改各类里的条目。")


def waiting(s: Session) -> bool:
    """还有没有等作者点头的条目。"""
    return s.scalar(select(Entry.id).where(Entry.state == PENDING).limit(1)) is not None
