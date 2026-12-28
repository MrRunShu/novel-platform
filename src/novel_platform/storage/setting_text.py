"""设定写成给模型看的文字：一句话的名单，和整条的全文。只管写法；该不该让他看到，setting_view 在取的时候就定了。

人物的能力、状态、资源写成介绍里平常的句子，不另起“当前状态”这样的标题：写章的 AI 看到单列的清单，会忍不住往正文里抄。
"""

import re

from sqlalchemy.orm import Session

from novel_platform.storage import abilities
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character, Entry, EntryRule, PersonItem, SettingChange

_BRIEF_MAX = 60
# 这两个数没实测过
_CHANGES_TOLD = 8  # 怎么变过来的，最多讲最近几次
_CHANGE_MAX = 100  # 每次变成什么最多写多少字：身份、立场一变就是一整段，现在的那一份全文里有
_SENTENCE = re.compile(r"[^。！？!?\n]*[。！？!?]?")


def brief(x: dict) -> str:
    """名单里的一句话。人物带上档位和归属：重名的人靠它分得开。"""
    about = x["intro"] if "intro" in x else x["text"]
    if "tier" in x:
        who = "，".join(filter(None, [x["tier"], x["main"] and x["main"]["name"]]))
        return "。".join(filter(None, [who, _first_sentence(about or x["identity"])]))
    return _first_sentence(about)


def _first_sentence(text: str) -> str:
    return short(_SENTENCE.match(text.strip())[0].strip())


def short(text: str, most: int = _BRIEF_MAX) -> str:
    return text if len(text) <= most else text[:most] + "…"


def grade(systems: list[dict], power: list | None) -> str:
    """力量体系里的一项写成文字：“序列 › 风暴 › 序列 8 · 78 级”。体系后来改没了的那一段写不出来，到那里为止。"""
    if not power:
        return ""
    system, steps = abilities.walk(systems, power)
    names = [x["name"] for x in (system, *(node for _, node in steps)) if x]
    number = ""
    if names and not isinstance(power[-1], str):
        node = steps[-1][1] if steps else None
        number = f" · {power[-1]:g} {((node or {}).get('range') or {}).get('unit', '')}".rstrip()
    return " › ".join(names) + number


def item_name(column: str, name: str, value: str, grade: str) -> str:
    """人物的一样在页面上叫什么：能力、状态显示现在的样子（升到了哪一级、伤成什么样），资源是它自己的名字。"""
    return name if column == fields.RESOURCE else value or grade.split(" › ")[-1].split(" · ")[0] or name


def whole(x: dict) -> str:
    """一样设定的全文。"""
    write = {"entry": _entry, "person": _person, "system": _system}[x["ref"].partition(":")[0]]
    lines = write(x)
    lines += [f"{p['title']}：{_proposed([p])}" for p in x.get("proposed", [])]
    if x.get("later"):
        lines.append("以后的打算：" + x["later"])
    return "\n".join(lines)


def came_about(changes: list[dict]) -> str:
    """怎么变过来的，一行一次。changes 是 setting_view.Settings.history 里的一份；没变过是空串。"""
    if not changes:
        return ""
    more = [f"- （更早还变过 {len(changes) - _CHANGES_TOLD} 次）"] if len(changes) > _CHANGES_TOLD else []
    return "\n".join(["怎么变过来的：", *more, *map(_came, changes[-_CHANGES_TOLD:])])


def _came(x: dict) -> str:
    # 章删了的，记着的是它前面那一章的号
    where = f"第 {x['chapter_no']} 章{'起' if x['chapter_id'] else '以后'}" if x["chapter_no"] else "开头"
    return f"- {where}，{x['title']}：{short(' '.join(x['said'].split()), _CHANGE_MAX)}"


def _head(x: dict, notes: list[str], about: str) -> str:
    notes = [n for n in [*notes, "还没定，等作者确认" if x.get("pending") else ""] if n]
    return x["name"] + (f"（{'，'.join(notes)}）" if notes else "") + ("：" + about if about else "")


def _entry(x: dict) -> list[str]:
    lines = [_head(x, [x["kind"]], x["intro"])]
    if x["happened"]:
        lines.append("发生在：" + x["happened"])
    if x["tags"]:
        lines.append("标签：" + "、".join(x["tags"]))
    lines += ["- " + _later_said(r["text"], r) for r in x["rules"]]
    if x["links"]:
        lines.append("关联：" + "、".join(link["name"] for link in x["links"]))
    return lines


_PERSON_TEXTS = {
    c: fields.PersonCells.model_fields[c].title for c in ("manner", "identity", "stance", "last_resort", "secret")
}


def _person(x: dict) -> list[str]:
    notes = [x["tier"], x["main"] and x["main"]["name"], *(o["name"] for o in x["others"])]
    lines = [_head(x, notes, x["intro"])]
    if x["tags"]:
        lines.append("性格：" + "、".join(x["tags"]))
    lines += [f"{label}：{x[cell]}" for cell, label in _PERSON_TEXTS.items() if x.get(cell)]
    lines += [_item(i) for i in x["items"]]
    return lines


def _item(i: dict) -> str:
    text = i["value"] or i["grade"]
    if i["column"] == fields.RELATION:
        return _later_said(f"和{i['to']['name']}：{text}", i)
    if i["value"] and i["grade"] and i["grade"] not in i["value"]:
        text = f"{i['value']}（{i['grade']}）"
    amount = "" if i["amount"] is None else f"{i['amount']} {i['unit']}".strip()
    status = i["status"] if i["status"] not in ("", fields.HELD) else ""
    about = "，".join(filter(None, [text if text != i["name"] else "", amount, status, i["note"]]))
    return _later_said(i["name"] + ("：" + about if about else ""), i)


def _later_said(text: str, x: dict) -> str:
    """作者没点头的补在后面：“序列 9；第 5 章写成序列 8，还没确认”。"""
    said = _proposed(x.get("proposed", []))
    return "；".join(filter(None, [text + ("（还没定）" if x.get("pending") else ""), said]))


def _proposed(proposed: list[dict]) -> str:
    said = [f"第 {p['chapter_no']} 章写成{p['said']}" if p["chapter_no"] else f"开场就是{p['said']}" for p in proposed]
    return "，".join(said) + "，还没确认" if said else ""


def changed_to(value: str, grade: str, change, unit: str) -> str:
    """一次变化把小规则、人物的一项变成了什么，写成几个字。change 有 delta、status、ended。"""
    amount = (
        "" if change.delta is None else f"{'多' if change.delta > 0 else '少'}了 {abs(change.delta):g} {unit}".strip()
    )
    ended = "没有了" if change.ended else ""
    return "、".join(filter(None, [value or grade, amount, change.status, ended])) or "变了利弊"


def told(s: Session, change: SettingChange) -> tuple[str, str, str]:
    """一次变化给作者看的三样：(说的是谁, 哪一栏, 写成了什么)。"""
    if item := change.item_id and s.get(PersonItem, change.item_id):
        name = item.name or s.get(Character, item.to_person_id).name
        said = changed_to(change.value or "", grade(abilities.read(s)["systems"], change.power), change, item.unit)
        return f"{s.get(Character, item.person_id).name} · {name}", item.column, said
    if rule := change.rule_id and s.get(EntryRule, change.rule_id):
        return s.get(Entry, rule.entry_id).name, "小规则", changed_to(change.value or "", "", change, "")
    row = s.get(Entry, change.entry_id) if change.entry_id else s.get(Character, change.person_id)
    if change.field not in fields.CHANGING[type(row)]:
        return row.name, "", "从这一章起才有"
    refs = change.value if isinstance(change.value, list) else [change.value]
    known = fields.names(s, [x for x in refs if change.field in ("main", "others") and x])
    said = "、".join(known.get(x, x) for x in refs if x)
    return row.name, fields.CELLS[type(row)].model_fields[change.field].title, said or "空的"


def _system(x: dict) -> list[str]:
    lines = [_head(x, [f"用在{x['applies_to']}身上" if x["applies_to"] else ""], x["text"])]
    lines += _levels(x.get("items", []), 0)
    for layer in x.get("layers", []):
        if layer.get("shared"):
            lines += [f"{layer['name']}（每一项下面都一样）：", *_levels(layer.get("shared_items", []), 1)]
    return lines


def _levels(items: list[dict], depth: int) -> list[str]:
    out = []
    for item in items:
        span = item.get("range")
        size = f"（{span['start']:g}～{span['end']:g} {span['unit']}）" if span else ""
        about = "：" + item["text"] if item.get("text") else ""
        out.append("  " * depth + "- " + item["name"] + size + about)
        if item.get("later"):
            out.append("  " * depth + "  以后的打算：" + item["later"])
        out += _levels(item.get("children", []), depth + 1)
    return out
