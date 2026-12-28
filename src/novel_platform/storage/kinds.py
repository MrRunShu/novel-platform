"""设定的种类：九类内置的，加作者自己建的。

内置的 id 固定，每本书都一样：世界模板、程序里的判断（哪一类装势力、哪一类是秘密）靠它认，不靠名字。
"""

from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids
from novel_platform.storage.models import Entry, Kind


class _Builtin(NamedTuple):
    name: str
    card_style: str
    initial: str
    purpose: str


def _fixed_id(word: str) -> str:
    return word.rjust(ids.ID_LEN, "0")


PREMISE, THREAT, LAW, FACTION = map(_fixed_id, ("premise", "threat", "law", "faction"))
PLACE, THING, DAILY, SECRET, HISTORY = map(_fixed_id, ("place", "thing", "daily", "secret", "history"))

_FACTION_STYLE = "fac"  # 势力那一类的版面是专门画的，作者自己建的种类不能选
BUILTIN = {
    PREMISE: _Builtin("世界前提", "slab", "前", "时代、和现实差在哪、世界怎么变成这样的。所有条目的根。"),
    THREAT: _Builtin("威胁", "file", "胁", "主角这一方要对付的东西，和它们的规则：怎么杀人、人怎么躲。"),
    LAW: _Builtin("力量与规则", "law", "力", "世界的铁律，和读者默认的规则。一条一条，写章时 AI 不能写破。"),
    FACTION: _Builtin(
        "势力与种族",
        _FACTION_STYLE,
        "势",
        "一条是一个具体的国家、组织、教派或种族，有自己的名字，不写统称；人物挂在它们下面。",
    ),
    PLACE: _Builtin("地点", "place", "地", "典型的地点，路怎么走、有多远。"),
    THING: _Builtin("物品与资源", "thing", "物", "货币、硬通货、稀缺物、奇物，以及现在在谁手里。"),
    DAILY: _Builtin("日常与社会运转", "slip", "常", "普通人怎么过日子。不制造冲突，但写到了不能写错。"),
    SECRET: _Builtin("秘密与留白", "seal", "秘", "世界真相、谁知道、打算什么时候揭；故意不说清的东西。"),
    HISTORY: _Builtin("历史", "era", "史", "这个世界过去发生过的大事，按先后排。"),
}
TIMELINE = "era"  # 按「发生在」排先后的那种样子
CARD_STYLES = tuple(b.card_style for b in BUILTIN.values() if b.card_style != _FACTION_STYLE)
_DEFAULT_STYLE = "thing"
_NAME_MAX = 30


def seed(s: Session) -> None:
    """建书时把内置的种类放进去。"""
    for position, (kind_id, builtin) in enumerate(BUILTIN.items(), 1):
        s.add(Kind(id=kind_id, position=position, **builtin._asdict()))


def list_kinds(s: Session) -> list[dict]:
    """全部种类，按目录的先后。builtin 为真的不能改名、不能删。"""
    return [
        {
            "id": k.id,
            "name": k.name,
            "purpose": k.purpose,
            "card_style": k.card_style,
            "initial": k.initial,
            "builtin": k.id in BUILTIN,
            "template_id": k.template_id,
        }
        for k in s.scalars(select(Kind).order_by(Kind.position))
    ]


def names_of(s: Session, refs: list[str]) -> dict[str, str]:
    """这几条设定、几个人物各是哪一类 {引用: 种类的名字}，人物是「人物」。"""
    names = select(Entry.id, Kind.name).join(Kind, Kind.id == Entry.kind_id)
    of_entry = {ids.make_ref("entry", entry_id): name for entry_id, name in s.execute(names)}
    return {ref: of_entry.get(ref, "人物") for ref in refs}


def row(s: Session, kind_id) -> Kind:
    found = s.get(Kind, ids.check_id(kind_id, "种类"))
    if found is None:
        raise NotFound("找不到这个种类")
    return found


def _check(s: Session, name, purpose, kind_id: str | None = None) -> tuple[str, str]:
    name = checks.check_name(name, "种类的名字", _NAME_MAX)
    if not name:
        raise InvalidInput("种类的名字不能为空")
    taken = s.scalar(select(Kind.id).where(Kind.name == name))
    if taken is not None and taken != kind_id:
        raise InvalidInput(f"已经有一个叫「{name}」的种类")
    return name, checks.check_text(purpose, "装什么", checks.TEXT_MAX)


def create(s: Session, name: str, purpose: str = "", card_style: str = _DEFAULT_STYLE) -> str:
    """作者加一个种类，排在目录最后，返回 id。"""
    name, purpose = _check(s, name, purpose)
    if card_style not in CARD_STYLES:
        raise InvalidInput("没有这种卡面样子")
    last = s.scalar(select(func.coalesce(func.max(Kind.position), 0)))
    made = Kind(id=ids.new_id(s), position=last + 1, name=name, purpose=purpose, card_style=card_style, initial=name[0])
    s.add(made)
    s.flush()
    return made.id


def _own(s: Session, kind_id) -> Kind:
    found = row(s, kind_id)
    if found.id in BUILTIN:
        raise InvalidInput("内置的种类不能改名，也不能删")
    return found


def edit(s: Session, kind_id: str, name: str, purpose: str) -> None:
    found = _own(s, kind_id)
    found.name, found.purpose = _check(s, name, purpose, found.id)
    found.initial = found.name[0]


def delete(s: Session, kind_id: str, *, with_entries: bool = False) -> None:
    """删作者自己的种类。里面还有条目时要写明连条目一起删。"""
    found = _own(s, kind_id)
    inside = list(s.scalars(select(Entry).where(Entry.kind_id == found.id)))
    if inside and not with_entries:
        raise InvalidInput(f"「{found.name}」里还有 {len(inside)} 条设定")
    for entry in inside:
        s.delete(entry)
    s.flush()
    s.delete(found)
