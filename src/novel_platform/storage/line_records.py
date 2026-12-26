"""写后更新从正文里摘的线上记录。线库不看它：线上的点是步（lines.py）。

写章链换成新的以后没有人再写它，这个文件、两张表（line_records、line_entries）和 lines.py 里转出的几个名字一起删。
"""

from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, LineEntry, LineRecord, Seed
from novel_platform.storage.timeline import Timeline

KEEP = object()  # set_entries 里“这一项沿用现有的值”
_TEXT_MAX = 2000
_NOTE_MAX = 500


def entries_of(s: Session, record_id: str) -> list[LineEntry]:
    return list(s.scalars(select(LineEntry).where(LineEntry.record_id == record_id)))


def of_line(s: Session, order: Timeline, line_id: str) -> list[dict]:
    """这条线上的记录，按故事的先后。"""
    mine = select(LineRecord, LineEntry).join(LineEntry, LineEntry.record_id == LineRecord.id)
    rows = s.execute(mine.where(LineEntry.line_id == line_id)).all()
    found = [(place.at if (place := order.place_of(rec)) else (), rec, entry) for rec, entry in rows]
    out = []
    for _, rec, entry in sorted(found, key=lambda x: (x[0], x[1].created)):
        place = order.place_of(rec)
        seed = s.get(Seed, entry.closes_seed_id) if entry.closes_seed_id else None
        planted = s.scalars(select(Seed).where(Seed.record_id == rec.id).order_by(Seed.created))
        out.append(
            {
                **{k: getattr(rec, k) for k in ("id", "text", "note", "start", "end", "state")},
                "label": place.label() if place else "",
                "chapter_gone": bool(place and place.gone),
                "plants": [{"id": x.id, "what": x.what} for x in planted],
                "closes_seed": seed and {"id": seed.id, "what": seed.what},
                "closes_line": entry.closes_line,
            }
        )
    return out


def node_note(record: dict) -> str:
    """埋下了什么、收了什么，写成一句；都没有是空串。"""
    parts = ["埋下：" + "、".join(x["what"] for x in record["plants"])] if record["plants"] else []
    if record["closes_seed"]:
        parts.append(f"收了伏笔：{record['closes_seed']['what']}")
    if record["closes_line"]:
        parts.append("收了这条线")
    return "；".join(parts)


def add_record(
    root: Path,
    novel_id: str,
    line_id: str,
    text: str,
    note: str = "",
    *,
    card_id: str | None = None,
    chapter_id: str | None = None,
    start: int | None = None,
    end: int | None = None,
    state: str = "",
    closes_seed_id: str | None = None,
    closes_line: bool = False,
) -> dict:
    """在一条线上加一条记录，返回 {id}。"""
    text = checks.check_text(text, "记录的原文", _TEXT_MAX)
    if not text:
        raise InvalidInput("记录的原文不能为空")
    with novels.session(root, novel_id) as s:
        chapter = s.get(Chapter, chapter_id) if chapter_id else None
        if chapter_id and chapter is None:
            raise NotFound("找不到这一章")
        card_id = chapter.card_id if chapter else card_id
        rec = LineRecord(id=ids.new_id(s), card_id=card_id, chapter_id=chapter_id, text=text, start=start, end=end)
        rec.note, rec.state, rec.created = checks.check_text(note, "记录的说明", _NOTE_MAX), state, stamp()
        s.add(rec)
        s.flush()
        s.add(LineEntry(record_id=rec.id, line_id=line_id, closes_seed_id=closes_seed_id, closes_line=closes_line))
        return {"id": rec.id}


def set_entries(root: Path, novel_id: str, record_id: str, entries: list[tuple]) -> None:
    """记录属于哪几条线，整组换掉。每项是 (线 id, KEEP, 收的伏笔 id, 收了这条线)。"""
    with novels.session(root, novel_id) as s:
        s.execute(delete(LineEntry).where(LineEntry.record_id == record_id))
        s.add_all(
            LineEntry(record_id=record_id, line_id=line_id, closes_seed_id=seed_id, closes_line=closes)
            for line_id, _, seed_id, closes in entries
        )


def move(s: Session, from_id: str, into_id: str) -> None:
    """并线：记录跟着挪，两条线上都有的留 into 那一行。"""
    there = select(LineEntry.record_id).where(LineEntry.line_id == into_id)
    s.execute(delete(LineEntry).where(LineEntry.line_id == from_id, LineEntry.record_id.in_(there)))
    s.execute(update(LineEntry).where(LineEntry.line_id == from_id).values(line_id=into_id))
