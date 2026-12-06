"""信息账本（facts、knowings 表）：谁在哪一章知道了哪件事。悬疑线的"读者知道什么、谁被瞒着"靠它不自相矛盾。

只有书里存在至少一条已确认的参照线（真相时间线）时账本才启用，没有时规划里写的"谁知道"一律不落库、也不报错。
规划时登记（apply_plan_ledger），写完一章后只对照这一章登记的条目（mark_done），不从正文里开放地找。
对外一律是字典；收 Session 的函数在规划落库、写完后更新自己的事务里用。
"""

from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from novel_platform.storage import ids, lines, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, Fact, Knowing, Line

FACT_MAX = 200


def _enabled(s: Session) -> bool:
    return s.scalar(select(Line.id).where(Line.is_reference.is_(True), Line.state == "").limit(1)) is not None


def enabled(root: Path, novel_id: str) -> bool:
    """这本书的信息账本是否启用：有已确认的参照线。规划输入、写完后更新的输入都按它决定要不要出账本一段。"""
    with novels.session(root, novel_id) as s:
        return _enabled(s)


def drop_orphan_facts(s: Session) -> None:
    """没有任何条目指着的事实没有意义（章被换掉、规划被拒绝后会剩下）。"""
    s.flush()
    s.execute(delete(Fact).where(Fact.id.not_in(select(Knowing.fact_id))))


def apply_plan_ledger(s: Session, chapters: list[Chapter], specs: list[list[dict] | None]) -> None:
    """规划落库：chapters 是这张卡落库后的章行（已 flush），specs 和它一一对应，每项是 [{fact, who}]，沿用的章是 None。
    事实按文字精确匹配本书已有的，没有才建；每个人对每件事最多一行，已经有的不动（含已确认的），
    所以同一件事先出现的章就是"第一次知道"的章。书里没有参照线时不登记，只清理没有条目的事实。"""
    if _enabled(s):
        facts = {f.text: f for f in s.scalars(select(Fact))}
        known = set(s.execute(select(Knowing.fact_id, Knowing.who)).all())
        for row, spec in zip(chapters, specs, strict=True):
            for item in spec or []:
                fact = facts.get(item["fact"])
                if fact is None:
                    fact = facts[item["fact"]] = Fact(id=ids.new_id(s), text=item["fact"], created=stamp())
                    s.add(fact)
                if (fact.id, item["who"]) not in known:
                    known.add((fact.id, item["who"]))
                    s.add(Knowing(id=ids.new_id(s), fact_id=fact.id, who=item["who"], chapter_id=row.id))
    drop_orphan_facts(s)


def list_ledger(
    root: Path,
    novel_id: str,
    *,
    volume: int | None = None,
    exclude_chapter_ids: frozenset[str] | set[str] = frozenset(),
) -> dict:
    """{facts: [{id, text, knowings: [{id, who, chapter_id, chapter_label, done}]}]}：事实按建立先后，每件事里按章的先后。
    volume 是第几卷：只留这一卷的章里的条目。exclude_chapter_ids 里的章名下的条目不列（规划时这些章要被换掉，条目会跟着删）。
    没有参照线时是 {"facts": []}。"""
    with novels.session(root, novel_id) as s:
        if not _enabled(s):
            return {"facts": []}
        out = []
        for fact in sorted(s.scalars(select(Fact)), key=lambda f: (f.created, f.text)):
            rows = []
            for k in s.scalars(select(Knowing).where(Knowing.fact_id == fact.id)):
                place = lines.live_place(s, None, k.chapter_id)
                if k.chapter_id in exclude_chapter_ids:
                    continue
                if place is not None and (volume is None or place[0] == volume):
                    item = {"id": k.id, "who": k.who, "chapter_id": k.chapter_id, "done": k.done}
                    rows.append((place, {**item, "chapter_label": lines.place_label(place[0], place[3], place[2])}))
            if rows:
                out.append(
                    {"id": fact.id, "text": fact.text, "knowings": [x for _, x in sorted(rows, key=lambda r: r[0][:3])]}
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
