"""世界模板和它们的大类。内容都在文件里，加一份模板只加一个文件，这里不认识任何一份。

自带的在 prompts/worlds/，大类的名单和先后在 prompts/world_groups.json；作者自己存的在数据目录的 world_templates/，全部书共用。
"""

import json
import logging
import re
import uuid
from collections.abc import Collection
from functools import cache
from itertools import count
from pathlib import Path

from pydantic import BaseModel, ValidationError

from novel_platform.config import PROMPTS_DIR
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import kinds, novels, setting_view, timeline
from novel_platform.storage.abilities import Abilities, get_abilities
from novel_platform.storage.book_style import Style
from novel_platform.storage.files import write_text
from novel_platform.storage.setting_fields import Name

_log = logging.getLogger(__name__)
OWN = "own"  # 作者自己存的模板都在这个大类里
_OWN_DIR = "world_templates"
_MARK = re.compile(r"\[\[[^\]|]*\|?([^\]]*)\]\]")  # 文字里的引用标记，换到别的书就指不到了，只留名字


class About(BaseModel):
    """简介。自己存的模板没有。"""

    differs: str = ""  # 和相近的有什么不同
    world: str = ""
    hero: str = ""  # 主角通常是谁
    power: str = ""  # 力量怎么升
    appeal: str = ""  # 读者爱看什么


class Choice(BaseModel):
    id: str
    text: str
    effect: str = ""


class Question(BaseModel):
    """用这份模板之前要先问作者的事。"""

    key: str
    title: str
    again: str  # 第二次问用的问法
    options: list[Choice]  # 推荐的排第一


class TemplateEntry(BaseModel):
    name: Name
    intro: str = ""
    rules: list[str] = []
    links: list[str] = []  # 别条的名字
    happened: str = ""
    spare: bool = False
    only: list[str] = []  # 只在选了这些选项时才有；空是都有


class OwnKind(BaseModel):
    """作者自己建的种类，跟着模板带走。"""

    name: str
    purpose: str
    card_style: str


class Template(BaseModel):
    id: str
    name: str
    initial: str = ""  # 卡面上的那一个字
    one: str = ""
    groups: list[str] = []
    aliases: list[str] = []  # 搜索时也认的别名
    about: About = About()
    tags: dict[str, str] = {}
    questions: list[Question] = []
    kinds: list[OwnKind] = []
    entries: dict[str, list[TemplateEntry]]  # 种类的名字 -> 条目
    systems: list[dict] = []  # 形状见 abilities.System
    style: Style | None = None  # 只有 AI 现写的有：顺带猜的写法

    def choose(self, picked: Collection[str] = ()) -> "Template":
        """自带的问题答完以后的样子：没选中的选项，它的条目去掉。没答的按推荐的算。铺进书、给模型看之前都要先选。"""
        options = {next((o.id for o in q.options if o.id in picked), q.options[0].id) for q in self.questions}
        rows = {kind: [e for e in rows if not e.only or options & set(e.only)] for kind, rows in self.entries.items()}
        return self.model_copy(update={"entries": rows})


@cache
def _builtin() -> tuple[Template, ...]:
    files = sorted((PROMPTS_DIR / "worlds").glob("*.json"))
    return tuple(Template.model_validate_json(f.read_text(encoding="utf-8")) for f in files)


@cache
def _groups() -> tuple[dict, ...]:
    return tuple(json.loads((PROMPTS_DIR / "world_groups.json").read_text(encoding="utf-8")))


def genres() -> list[str]:
    """流派大类的名字，按先后；放作者自己模板的那一类不算流派。"""
    return [g["name"] for g in _groups() if g["id"] != OWN]


def group_names(group_ids: list[str]) -> list[str]:
    return [g["name"] for g in _groups() if g["id"] in group_ids]


def _own(root: Path) -> list[Template]:
    found = []
    for file in sorted((root / _OWN_DIR).glob("*.json")):
        try:
            found.append(Template.model_validate_json(file.read_text(encoding="utf-8")))
        except (OSError, ValidationError) as exc:
            _log.warning("自己存的模板 %s 读不了，跳过：%s", file.name, exc)
    return found


def templates(root: Path) -> list[Template]:
    return [*_builtin(), *_own(root)]


def get(root: Path, template_id: str) -> Template:
    found = next((t for t in templates(root) if t.id == template_id), None)
    if found is None:
        raise NotFound("找不到这份模板")
    return found


def shelf(root: Path) -> list[dict]:
    """按大类排好的模板 [{id, name, lead, templates}]。一份可以在几类里；没有模板的大类不列。"""
    everything = templates(root)
    grouped = [{**g, "templates": [t for t in everything if g["id"] in t.groups]} for g in _groups()]
    return [g for g in grouped if g["templates"]]


def save_own(root: Path, novel_id: str, name: str, groups: list[str], one: str = "") -> Template:
    """把这本书开场时的世界存成一份自己的模板。groups 是它另外还放进哪几个大类。人物和以后的打算不带走。"""
    name = name.strip()
    if not name:
        raise InvalidInput("模板要有名字")
    if any(t.name == name for t in templates(root)):
        raise InvalidInput(f"已经有一份叫「{name}」的模板")
    if unknown := set(groups) - {g["id"] for g in _groups()}:
        raise InvalidInput(f"没有这个大类：{'、'.join(unknown)}")
    with novels.session(root, novel_id) as s:
        book = novels.get_book(s, novel_id)
        title, tags = book.title, book.tags
        own_kinds = [OwnKind(**k) for k in kinds.list_kinds(s) if not k["builtin"]]
        view = setting_view.read(s, setting_view.AUTHOR, timeline.OPENING)
    if waiting := sum(1 for x in view.entries if x.get("pending")):
        raise InvalidInput(f"还有 {waiting} 条设定待确认，请先处理")
    if not view.entries:
        raise InvalidInput("这本书还没有设定，存不成模板")
    entries: dict[str, list[TemplateEntry]] = {}
    for x in view.entries:
        entries.setdefault(x["kind"], []).append(_as_template_entry(x))
    template = Template(
        id=uuid.uuid4().hex,
        name=name,
        initial=name[0],
        one=one.strip() or f"从《{title or '未命名'}》存下来的世界",
        groups=list(dict.fromkeys([*groups, OWN])),
        tags=tags,
        kinds=own_kinds,
        entries=entries,
        systems=bare_systems(get_abilities(root, novel_id)["systems"]),
    )
    (root / _OWN_DIR).mkdir(exist_ok=True)
    write_text(root / _OWN_DIR / f"{template.id}.json", template.model_dump_json(indent=2))
    return template


def _as_template_entry(x: dict) -> TemplateEntry:
    def plain(text: str) -> str:
        return _MARK.sub(r"\1", text)

    return TemplateEntry(
        name=x["name"],
        intro=plain(x["intro"]),
        rules=[plain(r["text"]) for r in x["rules"] if not r["ended"]],
        links=[link["name"] for link in x["links"] if link["name"]],
        happened=plain(x["happened"]),
        spare=x["spare"],
    )


def numbered(systems: list[dict]) -> list[dict]:
    """预览用：补齐没写的格子，给每一项一个只在这一次有意义的 id。"""
    n = count(1)

    def fill(node):
        if isinstance(node, dict):
            return {k: f"s{next(n)}" if k == "id" else fill(v) for k, v in node.items()}
        return [fill(x) for x in node] if isinstance(node, list) else node

    return fill(Abilities(systems=systems).model_dump(mode="json")["systems"])


def bare_systems(systems: list[dict]) -> list[dict]:
    """力量体系去掉 id：id 只在一本书里有意义。前身指着 id，也去掉。补齐没写的格子，所以两份能直接比。"""

    def bare(node):
        if isinstance(node, dict):
            return {k: bare(v) for k, v in node.items() if k not in ("id", "predecessor", "mine")}
        return [bare(x) for x in node] if isinstance(node, list) else node

    return bare(Abilities(systems=systems).model_dump(mode="json")["systems"])
