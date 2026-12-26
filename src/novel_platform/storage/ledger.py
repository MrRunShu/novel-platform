"""旧的信息账本（facts、knowings 表），只有写后更新还在对照它。谁知道什么现在从步取（route.Route.holdings）。
写章链换成新的以后，这个文件和两张表一起删。"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import novels
from novel_platform.storage.models import Fact, Knowing, Line


def _enabled(s: Session) -> bool:
    return s.scalar(select(Line.id).where(Line.is_reference.is_(True), Line.state == "").limit(1)) is not None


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
