"""待确认的东西：列出来、采纳、拒绝。id 全书唯一，所以页面只给 id，这里按哪张表里有这个 id 交给管它的模块。"""

from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import (
    abilities,
    chapterstore,
    entries,
    ids,
    lines,
    novels,
    proposals,
    setting_changes,
    setting_edit,
    setting_text,
    stage_end,
)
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
from novel_platform.storage.timeline import Timeline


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
            if "+" in obj_id:  # 同一样东西在几章里变了几次，一起定
                settings += obj_id.split("+")
            elif field:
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
    """全书等作者点头的。正文里写出来的，要等那个阶段写完才列（见 stage_end）。每样 {id, kind: setting | person | line, name, text, link, card_id 哪张卡带出来的（说不清是空串）,
    revised 是不是原来就有、AI 改过的，of 这一格是谁的}。写了、改了的每一格各算一样，id 是「id.格子」，name 是格子的名字：
    他能一格一格地定，点头的就是他看到的。"""
    held = stage_end.unfinished(s)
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
            if x.prev is None and came_in.get(x.id) in held:
                continue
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
    for changes in _by_thing(s, held):
        x = changes[0]
        name, tag, _ = setting_text.told(s, x)
        person_id = x.person_id or (s.get(PersonItem, x.item_id).person_id if x.item_id else None)
        entry_id = x.entry_id or (s.get(EntryRule, x.rule_id).entry_id if x.rule_id else None)
        holder = s.get(Character, person_id) if person_id else s.get(Entry, entry_id)
        same = {"kind": "person" if person_id else "setting", "link": ref_of(holder), "revised": True, "of": ""}
        text = "：".join(filter(None, (tag, _course(s, changes))))
        card_id = of_chapter.get(x.chapter_id) or ""
        out.append({"id": "+".join(c.id for c in changes), "name": name, "text": text, "card_id": card_id, **same})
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


def _by_thing(s: Session, held: set[str]) -> list[list[SettingChange]]:
    """等点头的变化，同一张卡里同一样东西变了几次的放在一起，按先后。阶段还没写完的不在里面。"""
    order, out = Timeline(s), {}
    rows = list(s.scalars(select(SettingChange).where(SettingChange.state == PENDING).order_by(SettingChange.created)))
    placed = setting_changes.in_order(order, rows)
    for x in [*placed, *(x for x in rows if x not in placed)]:
        if x.chapter_id in held:
            continue
        place = order.place_of(x) if x in placed and x.chapter_id else None
        key = (setting_changes.owner_ref(x), x.field, place.card_id) if place else x.id
        out.setdefault(key, []).append(x)
    return list(out.values())


def _course(s: Session, changes: list[SettingChange]) -> str:
    """写成了什么；变了几次的，说清哪一章变成什么。"""
    said = [setting_text.told(s, x)[2] for x in changes]
    if len(said) == 1:
        return said[0]
    order = Timeline(s)
    return " → ".join(f"第 {order.place_of(x).chapter_no} 章{text}" for x, text in zip(changes, said))


def written_on(root: Path, novel_id: str, obj_ids: list[str]) -> list[tuple[int, str, str]]:
    """作者不要这几样了：正文里已经照着写的是哪几章 [(第几章, 章 id, 照着谁写的)]。从变的那一章起，提到了他（它）名字的都算。"""
    with novels.session(root, novel_id) as s:
        order, since = Timeline(s), _since(s, obj_ids)
    out = []
    for card_id, chapter_id in order.chapters if since else []:
        place = order.chapter(chapter_id)
        if place.at < min(since.values()) or place.at not in order.written:
            continue
        body = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)["body"]
        if names := [x for x, at in since.items() if place.at >= at and x in body]:
            out.append((place.chapter_no, chapter_id, "、".join(names)))
    return out


def _since(s: Session, obj_ids: list[str]) -> dict[str, tuple]:
    """这几样说的是谁、从故事的哪里起 {名字: at}。"""
    order, out = Timeline(s), {}
    for obj_id in [x for one in obj_ids for x in one.partition(".")[0].split("+")]:
        change = s.get(SettingChange, obj_id)
        row = s.get(Character, obj_id) or s.get(Entry, obj_id)
        if row and row.prev is None:
            born = (SettingChange.person_id == obj_id) | (SettingChange.entry_id == obj_id)
            change = s.scalar(select(SettingChange).where(born, SettingChange.field == BORN))
        if change is None or change.chapter_id is None:
            continue
        name = setting_text.told(s, change)[0].partition(" · ")[0]
        at = setting_changes.happened_at(order, change)
        out[name] = min(at, out.get(name, at))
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
