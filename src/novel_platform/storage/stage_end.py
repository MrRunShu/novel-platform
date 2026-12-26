"""写完一个阶段才请作者看这几章的变化：哪几章的阶段还没写完，和这个阶段里变了又变回去的。

每写完一章都记一次（见 writing/chapter_update.py），后面几章照着写；问作者只在阶段写完时问一次。
"""

from collections import defaultdict
from contextlib import suppress

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import chapterstore, setting_changes, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Character, Entry, SettingChange, Stage, Step, StepChapter
from novel_platform.storage.route_order import Column
from novel_platform.storage.timeline import Timeline


def unfinished(s: Session) -> set[str]:
    """已经写完、可它那个阶段还有步没写的章。不归任何一步的章不算在里面。"""
    return {chapter_id for chapters, done in _stages(s) if not done for chapter_id in chapters}


def _stages(s: Session, card_id: str | None = None) -> list[tuple[set[str], bool]]:
    """每个阶段 (写到它的步的那几章, 这个阶段写完没有)。没分阶段的卡，整张算一个阶段。"""
    written = set(s.scalars(select(Chapter.id).where(Chapter.status == chapterstore.DONE)))
    told, cards = defaultdict(set), defaultdict(list)
    for step_id, chapter_id in s.execute(select(StepChapter.step_id, StepChapter.chapter_id)):
        told[step_id].add(chapter_id)
    for model in (Stage, Step):
        rows = select(model).where(model.draft_of.is_(None))
        for row in s.scalars(rows.where(model.card_id == card_id) if card_id else rows):
            cards[row.card_id].append(row)
    out = []
    for rows in cards.values():
        column = Column(rows)
        for steps in [x for _, x in column.by_stage()] if column.stages else [column.steps]:
            chapters = set().union(*(told[x.id] for x in steps))
            out.append((chapters, all(told[x.id] and told[x.id] <= written for x in steps)))
    return out


def let_pass(s: Session, card_id: str) -> None:
    """阶段写完时，这个阶段里变了又变回去的（断了的胳膊长回来了），对后面没有影响：直接记下，不拿去问作者。
    历次变化里照样查得到。"""
    s.flush()
    order = Timeline(s)
    for chapters, done in _stages(s, card_id):
        if not done:
            continue
        here = SettingChange.chapter_id.in_(chapters)
        groups = defaultdict(list)
        for change in s.scalars(select(SettingChange).where(here, SettingChange.field != fields.BORN)):
            groups[_owner(change), change.field].append(change)
        for (owner, field), changes in groups.items():
            waiting = [x.id for x in changes if x.state == fields.PENDING]
            if waiting and len(changes) > 1 and _back_to_start(s, order, owner, field, changes):
                with suppress(InvalidInput), s.begin_nested():  # 收不下的（例：数量对不上）留给作者看
                    setting_edit.accept(s, *waiting, by_author=False)


def _owner(change: SettingChange) -> tuple[str, str]:
    """(哪一列, 谁的 id)。"""
    return next((c, x) for c in setting_changes.OWNER_COLUMNS.values() if (x := getattr(change, c)))


def _back_to_start(s: Session, order: Timeline, owner: tuple, field: str, changes: list[SettingChange]) -> bool:
    """这个阶段结束时，和阶段开始前是不是一个样。"""
    column, obj_id = owner
    mine = {x.id for x in changes}
    told = select(SettingChange).where(getattr(SettingChange, column) == obj_id, SettingChange.field == field)
    ordered = setting_changes.in_order(order, s.scalars(told.where(SettingChange.state == "")))
    first = min(setting_changes.happened_at(order, x) for x in changes)
    before = [x for x in ordered if x.id not in mine and setting_changes.happened_at(order, x) < first]
    after = [*before, *setting_changes.in_order(order, changes)]
    if field != setting_changes.NOW:
        row = s.get(Entry, obj_id) or s.get(Character, obj_id)
        return after[-1].value == (before[-1].value if before else getattr(row, field))
    was, now = setting_changes.standing(before), setting_changes.standing(after)
    gone = not before or was["ended"]
    return now["ended"] if gone else now == was
