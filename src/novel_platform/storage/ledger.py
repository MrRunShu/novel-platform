"""信息账本（facts、knowings 表）：谁在哪一章知道了哪件事。悬疑线的"读者知道什么、谁被瞒着"靠它不自相矛盾。

只有书里存在至少一条已确认的参照线（真相时间线）时账本才启用，没有时一律当没有这本账。
写完一章后只对照这一章登记的条目（mark_done），不从正文里开放地找。
对外一律是字典；收 Session 的函数在写完后更新自己的事务里用。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import novels
from novel_platform.storage.models import Fact, Knowing, Line
from novel_platform.storage.timeline import Timeline


def _enabled(s: Session) -> bool:
    return s.scalar(select(Line.id).where(Line.is_reference.is_(True), Line.state == "").limit(1)) is not None


def enabled(root: Path, novel_id: str) -> bool:
    """这本书的信息账本是否启用：有已确认的参照线。写完后更新的输入按它决定要不要出账本一段。"""
    with novels.session(root, novel_id) as s:
        return _enabled(s)


def list_ledger(root: Path, novel_id: str) -> dict:
    """{facts: [{id, text, knowings: [{id, who, chapter_id, chapter_label, done}]}]}：事实按建立先后，每件事里按章的先后。
    没有参照线时是 {"facts": []}。"""
    with novels.session(root, novel_id) as s:
        if not _enabled(s):
            return {"facts": []}
        out, order = [], Timeline(s)
        for fact in sorted(s.scalars(select(Fact)), key=lambda f: (f.created, f.text)):
            rows = []
            for k in s.scalars(select(Knowing).where(Knowing.fact_id == fact.id)):
                place = order.chapter(k.chapter_id)
                if place is not None:
                    item = {"id": k.id, "who": k.who, "chapter_id": k.chapter_id, "done": k.done}
                    rows.append((place.at, {**item, "chapter_label": place.label()}))
            if rows:
                out.append(
                    {"id": fact.id, "text": fact.text, "knowings": [x for _, x in sorted(rows, key=lambda r: r[0])]}
                )
        return {"facts": out}


def planned_for_chapter(root: Path, novel_id: str, chapter_id: str) -> list[dict] | None:
    """这一章登记的、还没确认写出来的条目 [{fact, who}]（按事实建立先后）；账本没启用是 None。"""
    with novels.session(root, novel_id) as s:
        if not _enabled(s):
            return None
        rows = s.execute(
            select(Fact.text, Knowing.who)
            .join(Knowing, Knowing.fact_id == Fact.id)
            .where(Knowing.chapter_id == chapter_id, Knowing.done.is_(False))
            .order_by(Fact.created, Fact.text, Knowing.who)
        ).all()
        return [{"fact": text, "who": who} for text, who in rows]


def mark_done(s: Session, chapter_id: str, items: list[dict]) -> None:
    """写完后对照：items 是 [{fact, who}]（模型确认已经写出来的），只把这一章登记过的同一条标成已确认；对不上的忽略。"""
    wanted = {(i["fact"], i["who"]) for i in items}
    rows = s.execute(
        select(Knowing, Fact.text).join(Fact, Fact.id == Knowing.fact_id).where(Knowing.chapter_id == chapter_id)
    ).all()
    for knowing, text in rows:
        if (text, knowing.who) in wanted:
            knowing.done = True
