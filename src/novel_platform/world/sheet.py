"""这本书的整套设定：写成给模型看的文字，和把模型的改动写回书里。凡是让模型改设定的都走这里。

给模型看时每条编一个短号（e1、e2……），不让它抄随机的 id；resolve 把编号对回引用并查一遍，apply 落库。
"""

import logging
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput, Locked, describe_errors
from novel_platform.llm.context import bulleted
from novel_platform.llm.parsing import Reply
from novel_platform.storage import (
    abilities,
    author_notes,
    chapterstore,
    entries,
    ids,
    kinds,
    novels,
    setting_edit,
    setting_fields,
    setting_text,
    setting_view,
    timeline,
)
from novel_platform.storage.models import Chapter, Character, Entry, EntryRule, PersonItem, SettingChange
from novel_platform.storage.setting_fields import PENDING, REJECTED, TIERS, Name
from novel_platform.world import library

_log = logging.getLogger(__name__)


class Op(Reply):
    """对设定的一处改动。edit 里没写的格子不变。"""

    op: Literal["edit", "add", "off"]
    id: str = ""
    kind: str = ""
    name: Name | Literal[""] = ""
    intro: str = ""
    rules: list[str] | None = None
    links: list[str] | None = None
    note: str = ""


class PowerItem(Reply):
    name: str = Field(min_length=1)
    text: str = ""
    children: list["PowerItem"] = []

    @model_validator(mode="before")
    @classmethod
    def _from_a_sentence(cls, data: Any) -> Any:
        """模型常把一级写成一句「名字：说明」。"""
        if not isinstance(data, str):
            return data
        name, _, text = data.partition("：")
        return {"name": name.strip(), "text": text.strip()}


class PowerSystem(Reply):
    name: str = Field(min_length=1)
    applies_to: str = ""
    text: str = ""
    layers: list[str] = Field(min_length=1)
    items: list[PowerItem] = []

    def stored(self) -> dict:
        return {**self.model_dump(), "layers": [{"name": name} for name in self.layers]}


_LATER = (author_notes.WANT, author_notes.KEEP, author_notes.THEME)  # 开书第一句以后又说的
_NUMBER = re.compile(r"(?<![A-Za-z0-9])[a-z]\d+(?![A-Za-z0-9])")


class Sheet:
    def __init__(self, s: Session) -> None:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        rows = {row.id: row for row in s.scalars(select(Entry))}
        self.entries = {
            f"e{n}": {**x, "mine": bool(rows[x["id"]].mine), "source": rows[x["id"]].source}
            for n, x in enumerate(view.entries, 1)
        }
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
        by_him = "作者写的" if x["source"] == "self" else "作者改过或同意的"  # AI 写的他点过头，不等于他说过
        marks = "".join(f" · {mark}" for mark, on in (("备用", x["spare"]), (by_him, x["mine"])) if on)
        return f"[{no}{marks}] " + setting_text.whole({**x, "pending": False, "later": ""})

    def named(self, text: str) -> str:
        """写给作者看的话里，模型顺手写的编号换成名字。"""
        return without_numbers(text, {no: f"「{x['name']}」" for no, x in self.entries.items()})

    def about_hero(self) -> str:
        """主角已经写好时说一声他叫什么；没写是空串，那时设定里只叫「主角」（见 world_rewrite、world_base 的提示词）。"""
        names = [p["name"] for p in self.people if p["tier"] == TIERS[-1]]
        return f"## 主角\n已经写好了：{'、'.join(names)}" if names else ""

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
                there = "、".join(x["name"] for x in items) or "空的"
                raise AgentOutputError(f"「{names[0]}」的这一层没有「{part}」，这一层是：{there}")
            path.append(node["id"])
            below = system["layers"][depth] if depth < len(system["layers"]) else {}
            items = below["shared_items"] if below.get("shared") else node["children"]
        try:
            return abilities.check_ref({"systems": self.systems}, path)
        except InvalidInput as exc:
            raise AgentOutputError(f"grade 不对：{exc}") from exc

    def resolve(self, ops: list[Op], systems: list[PowerSystem] = (), *, lenient: bool = False) -> list[dict]:
        """查一遍并把编号换成引用，得到 apply 收的改动；能存起来，等作者选了再用。systems 是这次一起写的力量体系，links 能连到它们。
        写重了、关联指空了这些小错自己收拾，不为它丢掉整份；不知道要动哪一条、要加什么的才退回去重写。
        lenient 是没有机会再重写了：只丢掉那几处，别的照收。"""
        ops = self._tidy(ops)
        names = {x["name"] for x in (*self.entries.values(), *self.systems)}
        known = names | {op.name for op in ops if op.name} | {x.name for x in systems}
        problems, out = [], []
        for op in ops:
            target, wrong = self.entries.get(op.id), ""
            if op.op == "off" and target is None:  # 本来就没有，不用拿掉
                continue
            if op.op == "add":
                if op.kind not in self.kinds or not op.name or not op.intro:
                    wrong = f"新加的「{op.name}」要写 kind（{'、'.join(self.kinds)} 之一）、name 和 intro"
            elif target is None:
                wrong = f"没有编号「{op.id}」"
            if wrong:
                problems.append(wrong)
                continue
            links = [self.entries[x]["ref"] if x in self.entries else x for x in op.links or []]
            links = [x for x in links if x in known or x.startswith("entry:")]
            rules = [r for r in op.rules or [] if r]
            ref = target["ref"] if target else ""
            out.append(
                {
                    **op.model_dump(),
                    "ref": ref,
                    "links": links,
                    "rules": rules,
                    "note": self.named(op.note) or f"改了「{op.name or target['name']}」",
                }
            )
        if problems and lenient:
            _log.warning("改设定有几处看不懂，没有收：%s", "；".join(problems))
        elif problems:
            raise AgentOutputError("；".join(problems))
        return out

    def _tidy(self, ops: list[Op]) -> list[Op]:
        """同一条改了几次的合成一次，后写的为准；新加的和已有的同名，就是改那一条；改名改成别条的名字，就不改名。"""
        numbers, merged = {x["name"]: no for no, x in self.entries.items()}, {}
        for op in ops:
            op = op.model_copy(update={"name": op.name.removesuffix(f"（{self._kind_of(op)}）")})
            if op.op == "add" and op.name in numbers:
                op = op.model_copy(update={"op": "edit", "id": numbers[op.name], "name": ""})
            elif op.op == "edit" and numbers.get(op.name, op.id) != op.id:
                op = op.model_copy(update={"name": ""})
            key = op.id or op.name
            if before := merged.get(key):
                wrote = {k: v for k, v in op.model_dump().items() if v not in ("", None)}
                op = before.model_copy(
                    update={**wrote, "note": "；".join(dict.fromkeys(filter(None, (before.note, op.note))))}
                )
            merged[key] = op
        return list(merged.values())

    def fit_layers(self, systems: list[PowerSystem]) -> list[PowerSystem]:
        """重写一套体系时，层的名字常被写成说明，和实际有几层对不上：用原来那一套的。"""
        before = {x["name"]: [layer["name"] for layer in x["layers"]] for x in self.systems}
        return [
            x
            if len(x.layers) == _depth(x.items) or x.name not in before
            else x.model_copy(update={"layers": before[x.name]})
            for x in systems
        ]

    def _kind_of(self, op: Op) -> str:
        return op.kind or self.entries.get(op.id, {}).get("kind", "")


def _depth(items: list[PowerItem]) -> int:
    return 1 + max(_depth(x.children) for x in items) if items else 0


def background(s: Session, novel_id: str) -> str:
    """每次调用都带的：作者说过的话，和已经定下的流派、路数、基调。"""
    said = author_words(s)
    said += [f"他不要的条目，别再提：{x['name']}" for x in setting_edit.rejected(s)]
    said += [f"不要：{n.rule or n.words}" for n in author_notes.alive(s, author_notes.NO) if n.state == author_notes.ON]
    tags = novels.get_book(s, novel_id).tags
    labels = (("genre", "流派"), ("power", "力量的路数"), ("tone", "基调"))
    fixed = [f"{label}：{tags[key]}" for key, label in labels if tags.get(key)]
    return (
        "## 作者说过的\n" + bulleted([flat(x) for x in said], "没有") + "\n\n## 已经定下的\n" + bulleted(fixed, "没有")
    )


def author_words(s: Session, *, labelled: bool = True) -> list[str]:
    """作者说过、还算数的话。他改了主意，被换掉的那几句从第一句话里也去掉。"""
    first = [n.words for n in author_notes.alive(s, author_notes.FIRST)]
    for old in author_notes.replaced(s):
        first = [x.replace(old, "") for x in first]
    later = [(label, x) for label, x in author_notes.told(s, *_LATER) if not any(x in y for y in first)]
    said = [*(("开书时说", x) for x in first if x.strip(" ，。,.")), *later]
    return [f"{label}：{words}" if labelled else words for label, words in said]


def flat(text: str) -> str:
    """压成一行：作者话里的换行和标题，拼进提示词以后会被当成提示词自己的。"""
    return " ".join(text.split())


def without_numbers(node, names: dict[str, str]):
    """写给作者看的话里，模型顺手写的编号（e3、t1）换成名字。"""
    if isinstance(node, dict):
        return {k: without_numbers(v, names) for k, v in node.items()}
    if isinstance(node, list):
        return [without_numbers(x, names) for x in node]
    return _NUMBER.sub(lambda m: names.get(m[0], m[0]), node) if isinstance(node, str) else node


# ---- 写进书 ----


def refs_by_name(s: Session) -> dict[str, str]:
    rows = s.execute(select(Entry.name, Entry.id).where(Entry.state != REJECTED).order_by(Entry.created.desc()))
    return {name: ids.make_ref("entry", entry_id) for name, entry_id in rows}


def linkable(s: Session) -> dict[str, str]:
    """关联能连到的 {名字: 引用}：设定，和力量体系；同名的算设定。"""
    systems = {x["name"]: ids.make_ref(setting_fields.SYSTEM, x["id"]) for x in abilities.read(s)["systems"]}
    return systems | refs_by_name(s)


def apply(s: Session, ops: list[dict]) -> list[dict]:
    """把 resolve 过的改动写成待确认的，返回真的动了的 [{ref, name, was, note, mine}]，was 是改名前的名字，
    mine 是动了作者自己写的。已经删了的、作者不要过的跳过。"""
    done, to_link = [], []
    kind_ids = {k["name"]: k["id"] for k in kinds.list_kinds(s)}
    unwanted = {x["name"] for x in setting_edit.rejected(s)}
    for op in ops:
        links, mine = op["links"], False
        if op["op"] == "add":
            if op["name"] in refs_by_name(s) or op["name"] in unwanted:
                continue
            made = entries.create(
                s,
                kind_ids[op["kind"]],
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
            row = s.get(Entry, ids.id_of(ref))
            if row is None or row.state == REJECTED:
                continue
            was, mine = row.name, bool(row.mine)
            changed = {cell: op[cell] for cell in ("name", "intro") if op[cell]} | {"change_note": op["note"]}
            if op["op"] == "off":
                changed = {"spare": True, "change_note": op["note"]}
            setting_edit.propose(s, ref, changed, rules=op["rules"] or None)
        if links:
            to_link.append((ref, links))
        done.append({"ref": ref, "name": op["name"] or was, "was": was, "note": op["note"], "mine": mine})
    named = linkable(s)  # 都建好了再连：互相指着的两条都要先在
    for ref, links in to_link:
        found = [named.get(x, x) for x in links]
        entries.link(s, ids.id_of(ref), [x for x in found if x in named.values()])
    return done


def put_systems(root: Path, novel_id: str, new: list[dict], *, clear: bool = False) -> None:
    """放进几套力量体系，换掉同名的；clear 是连别的也拿走。作者动过的留着，和留着的同名的不放。
    要在 novels.session_with_files 里面调：整份存一次，和旁边的写入算一个事务。"""
    stored = abilities.get_abilities(root, novel_id)
    kept = systems_kept(stored["systems"], new, clear=clear)
    here = {x["name"] for x in kept}
    systems = [*kept, *(x for x in new if x["name"] not in here)]
    if systems != stored["systems"]:
        abilities.put_abilities(root, novel_id, {**stored, "systems": systems}, by_author=False)


def systems_kept(stored: list[dict], new: list[dict], *, clear: bool) -> list[dict]:
    """照 put_systems 的规矩放进 new 时，现在的哪几套会留着。"""
    coming, names = library.bare_systems(new), {x["name"] for x in new}
    return [
        x
        for x, bare in zip(stored, library.bare_systems(stored))
        if x["mine"] or bare in coming or not (clear or x["name"] in names)
    ]


def check_systems(systems: list[PowerSystem]) -> list[dict]:
    """模型写的力量体系合不合规矩；返回存得进书的样子。"""
    try:
        return library.bare_systems([x.stored() for x in systems])
    except ValidationError as exc:
        raise AgentOutputError(f"systems 不合格：{describe_errors(exc)}") from exc


# ---- 谁写的、点头 ----


WORLD, PEOPLE = (Entry, EntryRule), (Character, PersonItem)


def accept_all(s: Session, what: tuple[type, ...], *, but_authors: bool) -> None:
    """what（WORLD 或 PEOPLE）里待确认的全部收下。but_authors 是没有经作者点头：动了他自己写的那几条，仍然留着等他。"""
    spared = set(s.scalars(select(Entry.id).where(Entry.mine != ""))) if but_authors else set()
    for model in what:
        for row in s.scalars(select(model).where(model.state == PENDING)):
            if (row.entry_id if model is EntryRule else row.id) not in spared:
                setting_edit.accept(s, row.id, by_author=not but_authors)


def refuse_if_written(s: Session) -> None:
    """开始写正文以后，世界的底子就锁住了。"""
    if s.scalar(select(Chapter.id).where(Chapter.status != chapterstore.PLANNED).limit(1)):
        raise Locked("已经开始写正文，不能再换模板或融合。可以直接改各类里的条目。")


def waiting_ids(s: Session, what: tuple[type, ...]) -> list[str]:
    """what 里等作者点头的每一样，和它们没点头的变化。"""
    rows = [i for model in what for i in s.scalars(select(model.id).where(model.state == PENDING))]
    owner = SettingChange.person_id if Character in what else SettingChange.entry_id
    part = SettingChange.item_id if Character in what else SettingChange.rule_id
    mine = owner.is_not(None) | part.is_not(None)
    return [*rows, *s.scalars(select(SettingChange.id).where(SettingChange.state == PENDING, mine))]


def waiting(s: Session, what: tuple[type, ...]) -> bool:
    """what（WORLD 或 PEOPLE）里还有没有等作者点头的。"""
    return any(s.scalar(select(model.id).where(model.state == PENDING).limit(1)) for model in what)
