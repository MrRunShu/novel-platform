"""待确认的东西：列出来、采纳、拒绝。id 全书唯一，所以页面只给 id，这里按哪张表里有这个 id 交给管它的模块。"""

from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import abilities, entries, ids, lines, novels, proposals, setting_edit, setting_text
from novel_platform.storage.models import (
    Chapter,
    Character,
    Entry,
    EntryRule,
    Line,
    PersonItem,
    SettingChange,
    Step,
)
from novel_platform.storage.setting_fields import BORN, CELLS, PENDING, parse, ref_of


def accept(root: Path, novel_id: str, obj_id: str) -> None:
    """采纳。"""
    with novels.session(root, novel_id) as s:
        if not _is_line(s, obj_id):
            _settings(s, obj_id).accept(s, obj_id)
            return
    lines.accept(root, novel_id, obj_id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝。"""
    with novels.session(root, novel_id) as s:
        if not _is_line(s, obj_id):
            _settings(s, obj_id).reject(s, obj_id)
            return
    lines.reject(root, novel_id, obj_id)


def decide(root: Path, novel_id: str, verb: Literal["accept", "reject"], obj_ids: list[str]) -> None:
    """几样一次收下或忽略：要么都算，要么都不算；一样东西和它的变化一起给也行。
    「id.格子」是一个人、一条设定上的某一格，见 waiting；单给 id 是整个人、整条。"""
    with novels.session_with_files(root, novel_id) as (s, _):  # 线那边自己开事务，这样才并得进来
        systems = {p["id"] for p in abilities.proposals(s)}
        settings, cells = [], {}
        for obj_id in obj_ids:
            whole, _, field = obj_id.partition(".")
            if field:
                cells.setdefault(whole, set()).add(field)
            elif obj_id in systems:
                getattr(abilities, verb)(s, obj_id)
            elif _is_line(s, obj_id):
                getattr(lines, verb)(root, novel_id, obj_id)
            else:
                settings.append(obj_id)
        getattr(setting_edit, verb)(s, *settings)
        for obj_id, chosen in cells.items():
            row = s.get(Entry, obj_id) or s.get(Character, obj_id)
            setting_edit.decide_cells(s, obj_id, verb == "accept", chosen, set(_parts(s, row)))


def waiting(s: Session) -> list[dict]:
    """全书等作者点头的，每样 {id, kind: setting | person | line, name, text, link, card_id 哪张卡带出来的（说不清是空串）,
    revised 是不是原来就有、AI 改过的，of 这一格是谁的}。写了、改了的每一格各算一样，id 是「id.格子」，name 是格子的名字：
    他能一格一格地定，点头的就是他看到的。"""
    of_step = dict(s.execute(select(Step.id, Step.card_id)).all())
    of_chapter = dict(s.execute(select(Chapter.id, Chapter.card_id)).all())
    came_in = {  # 正文里写到才有的，是哪一章
        obj_id: chapter_id
        for person_id, entry_id, chapter_id in s.execute(
            select(SettingChange.person_id, SettingChange.entry_id, SettingChange.chapter_id).where(
                SettingChange.field == BORN
            )
        )
        for obj_id in (person_id, entry_id)
    }
    out = []

    def add(row, kind: str, name: str, text: str, link: str, card_id: str | None = "", revised=False) -> None:
        told = {"id": row.id, "kind": kind, "name": name, "text": text, "link": link}
        out.append(told | {"card_id": card_id or "", "revised": revised, "of": ""})

    for model, kind in ((Entry, "setting"), (Character, "person")):
        for x in s.scalars(select(model).where(model.state == PENDING).order_by(model.created)):
            card_id = of_step.get(x.from_step) or of_chapter.get(came_in.get(x.id))
            parts, revised = _parts(s, x), x.prev is not None
            if len(parts) > 1:
                same = {"kind": kind, "link": ref_of(x), "card_id": card_id or "", "revised": revised, "of": x.name}
                out += [
                    {"id": f"{x.id}.{k}", "name": title, "text": text, **same} for k, (title, text) in parts.items()
                ]
            else:
                told = "" if x.prev is None else "：".join(next(iter(parts.values()), ()))
                add(x, kind, x.name, told or x.intro, ref_of(x), card_id, revised=revised)
    for x in s.scalars(select(EntryRule).where(EntryRule.state == PENDING)):
        entry = s.get(Entry, x.entry_id)
        if entry.state != PENDING:  # 跟着整条一起来的，收下那一条就收下了
            add(x, "setting", entry.name, x.text, ref_of(entry))
    for x in s.scalars(select(SettingChange).where(SettingChange.state == PENDING).order_by(SettingChange.created)):
        name, tag, text = setting_text.told(s, x)
        person_id = x.person_id or (s.get(PersonItem, x.item_id).person_id if x.item_id else None)
        entry_id = x.entry_id or (s.get(EntryRule, x.rule_id).entry_id if x.rule_id else None)
        holder = s.get(Character, person_id) if person_id else s.get(Entry, entry_id)
        kind = "person" if person_id else "setting"
        add(
            x,
            kind,
            name,
            "：".join(filter(None, (tag, text))),
            ref_of(holder),
            of_chapter.get(x.chapter_id),
        )
    for p in abilities.proposals(s):
        link = ids.make_ref("system", p["was"]["id"]) if p["was"] else ""
        out.append(
            {
                "id": p["id"],
                "kind": "setting",
                "name": p["system"]["name"],
                "text": p["summary"],
                "link": link,
                "card_id": "",
                "revised": p["was"] is not None,
                "of": "",
            }
        )
    of_line = proposals.cards_of_lines(s)
    for x in s.scalars(select(Line).where(Line.state == PENDING).order_by(Line.serial)):
        add(x, "line", x.name, x.role, ids.make_ref("line", x.id), of_line.get(x.id))
    return out


_UNSAID = ("name", "spare", "hinders", "change_note")  # 名字另外写着；后面几格不是内容
_REFS = ("main", "others", "links")


def _parts(s: Session, row: Entry | Character) -> dict[str, tuple[str, str]]:
    """这一条上等他点头的几格 {格子: (名字, 写了什么)}：改过的是改了的那几格，新写的人是写了的那几格。
    新条目是整条一样，这里是空的：别的在它自己的页面上，点名字就看到。"""
    if row.prev is None and isinstance(row, Entry):
        return {}
    before, out = row.prev or {}, {}
    for field, cell in CELLS[type(row)].model_fields.items():
        value = getattr(row, field)
        if field in _UNSAID or value == before.get(field, cell.get_default(call_default_factory=True)):
            continue
        if row.prev is None and field in ("tier", *_REFS):
            continue
        out[field] = (cell.title, _shown(s, field, value) or "（清空）")
    if "rules" in before:
        old, new = ([x["text"] for x in rules] for rules in (before["rules"], entries.rules_snapshot(s, row.id)))
        said = [f"加上：{x}" for x in new if x not in old] + [f"去掉：{x}" for x in old if x not in new]
        if said:
            out["rules"] = ("规则", "\n".join(said))
    return out


def _shown(s: Session, field: str, value) -> str:
    listed = value if isinstance(value, list) else [value] if value else []
    if field in _REFS:
        listed = [target.name for ref in listed if (target := s.get(Entry, parse(ref)[1]))]
    return "、".join(listed)


def _is_line(s: Session, obj_id: str) -> bool:
    return s.get(Line, ids.check_id(obj_id, "待确认的项")) is not None


def _settings(s: Session, obj_id: str):
    """设定这边的：力量体系的提议存在一格里，其余的在各自的表里。"""
    return abilities if any(p["id"] == obj_id for p in abilities.proposals(s)) else setting_edit
