"""待确认的东西：列出来、采纳、拒绝。id 全书唯一，所以页面只给 id，这里按哪张表里有这个 id 交给管它的模块。"""

from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import abilities, ids, lines, novels, setting_edit, setting_text
from novel_platform.storage.models import (
    Card,
    Chapter,
    Character,
    Entry,
    EntryRule,
    Line,
    LineEntry,
    LineRecord,
    PersonItem,
    SettingChange,
    Step,
)
from novel_platform.storage.setting_fields import PENDING, ref_of


def accept(root: Path, novel_id: str, obj_id: str, *, line_id: str | None = None) -> None:
    """采纳。line_id（移到别的线）只有线上的记录接受，别的收到就报错。"""
    with novels.session(root, novel_id) as s:
        if _on_line(s, obj_id) is None:
            if line_id is not None:
                raise InvalidInput(lines.RETARGET_ONLY_RECORDS)
            _settings(s, obj_id).accept(s, obj_id)
            return
    lines.accept(root, novel_id, obj_id, line_id=line_id)


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝。"""
    with novels.session(root, novel_id) as s:
        if _on_line(s, obj_id) is None:
            _settings(s, obj_id).reject(s, obj_id)
            return
    lines.reject(root, novel_id, obj_id)


def decide(root: Path, novel_id: str, verb: Literal["accept", "reject"], obj_ids: list[str]) -> None:
    """几样一次收下或忽略：要么都算，要么都不算；一样东西和它的变化一起给也行。"""
    with novels.session_with_files(root, novel_id) as (s, _):  # 线那边自己开事务，这样才并得进来
        systems = {p["id"] for p in abilities.proposals(s)}
        settings = []
        for obj_id in sorted(
            obj_ids, key=lambda i: s.get(Line, i) is not None
        ):  # 线放最后：拒绝一条线会带走它上面的记录
            if obj_id in systems:
                getattr(abilities, verb)(s, obj_id)
            elif _on_line(s, obj_id) is not None:
                getattr(lines, verb)(root, novel_id, obj_id)
            else:
                settings.append(obj_id)
        getattr(setting_edit, verb)(s, *settings)


def waiting(s: Session) -> list[dict]:
    """全书等作者点头的，每样 {id, kind: setting | person | line, name, text, link, card_id 哪张卡带出来的（说不清是空串）}。"""
    of_step = dict(s.execute(select(Step.id, Step.card_id)).all())
    of_chapter = dict(s.execute(select(Chapter.id, Chapter.card_id)).all())
    out = []

    def add(row, kind: str, name: str, text: str, link: str, card_id: str | None = "") -> None:
        out.append({"id": row.id, "kind": kind, "name": name, "text": text, "link": link, "card_id": card_id or ""})

    for model, kind in ((Entry, "setting"), (Character, "person")):
        for x in s.scalars(select(model).where(model.state == PENDING).order_by(model.created)):
            add(x, kind, x.name, x.intro, ref_of(x), of_step.get(x.from_step))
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
            }
        )
    on_card = {line_id: card_id for card_id, on in s.execute(select(Card.id, Card.attached_lines)) for line_id in on}
    records = s.execute(
        select(LineRecord, Line)
        .join(LineEntry, LineEntry.record_id == LineRecord.id)
        .join(Line, Line.id == LineEntry.line_id)
        .where(LineRecord.state == PENDING)
        .order_by(LineRecord.created)
    ).all()
    for record, line in records:
        on_card.setdefault(line.id, record.card_id or of_chapter.get(record.chapter_id))
    for x in s.scalars(select(Line).where(Line.state == PENDING).order_by(Line.serial)):
        add(x, "line", x.name, x.role, ids.make_ref("line", x.id), on_card.get(x.id))
    for record, line in {record.id: (record, line) for record, line in reversed(records)}.values():
        link = ids.make_ref("chapter", record.chapter_id) if record.chapter_id else ids.make_ref("line", line.id)
        add(record, "line", line.name, record.text, link, record.card_id or of_chapter.get(record.chapter_id))
    return out


def _on_line(s: Session, obj_id: str) -> Line | LineRecord | None:
    ids.check_id(obj_id, "待确认的项")
    return s.get(Line, obj_id) or s.get(LineRecord, obj_id)


def _settings(s: Session, obj_id: str):
    """设定这边的：力量体系的提议存在一格里，其余的在各自的表里。"""
    return abilities if any(p["id"] == obj_id for p in abilities.proposals(s)) else setting_edit
