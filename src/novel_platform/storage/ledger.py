"""信息账本（facts、knowings 表）：谁在哪一章知道了哪件事。悬疑线的"读者知道什么、谁被瞒着"靠它不自相矛盾。

只有书里存在至少一条已确认的参照线（真相时间线）时账本才启用，没有时一律当没有这本账。
对外一律是字典。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import novels
from novel_platform.storage.models import Fact, Knowing, Line
from novel_platform.storage.timeline import Timeline


def _enabled(s: Session) -> bool:
    return s.scalar(select(Line.id).where(Line.is_reference.is_(True), Line.state == "").limit(1)) is not None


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
