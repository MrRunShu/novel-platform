"""一张卡的路线图排成一列：阶段是分界，步排在分界中间。一步属于它前面最近的那个阶段，这一点只在这里算，不存。

位置是一串字：排在谁后面，就是谁的位置再接上一截。写下以后步的位置永远不改，所以插、拆、并、换段、调分界隔着多少次撤掉哪一次，
剩下的步先后都不变。接的那一截越新越小：空出来的地方插进一段新的，再把旧的撤回来，旧的整段排在新的后面，不会穿插。
"""

import string
import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.models import Stage, Step

_DIGITS = string.digits + string.ascii_uppercase + string.ascii_lowercase  # 从小到大，和库里比文字的次序一样
_WIDTH = 7
_TOP = len(_DIGITS) ** _WIDTH - 1


def _after(previous: str, following: str | None) -> str:
    """紧跟在 previous 后面、排在 following 前面的位置。"""
    number = _TOP - time.time_ns() // 1_000_000
    if following is not None and following.startswith(previous):  # 时钟往回拨过、同一毫秒里插了几次，也要排在它前面
        number = min(number, _number(following[len(previous) :][:_WIDTH]) - 1)
    out = ""
    for _ in range(_WIDTH):
        number, digit = divmod(number, len(_DIGITS))
        out = _DIGITS[digit] + out
    return previous + out


def _number(digits: str) -> int:
    out = 0
    for digit in digits:
        out = out * len(_DIGITS) + _DIGITS.index(digit)
    return out


class Column:
    """一列阶段和步，按先后。正式的是一列；AI 展开一张梗概得来的草稿自成一列。"""

    def __init__(self, rows: list[Stage | Step]) -> None:
        self.rows = sorted(rows, key=lambda x: (x.position, x.id))

    @property
    def stages(self) -> list[Stage]:
        return [x for x in self.rows if isinstance(x, Stage)]

    @property
    def steps(self) -> list[Step]:
        return [x for x in self.rows if isinstance(x, Step)]

    def by_stage(self) -> list[tuple[Stage, list[Step]]]:
        """[(阶段, 它的步)]。第一个阶段前面的步（它原来的阶段被撤掉了）算第一个阶段的。"""
        out = [(x, []) for x in self.stages]
        at = -1
        for row in self.rows:
            if isinstance(row, Stage):
                at += 1
            else:
                out[max(at, 0)][1].append(row)
        return out

    def steps_in(self, stage: Stage) -> list[Step]:
        return next(steps for x, steps in self.by_stage() if x is stage)

    def stage_of(self, step: Step) -> Stage:
        return next(x for x, steps in self.by_stage() if step in steps)

    def put(self, row: Stage | Step, before: Stage | Step | None) -> None:
        """排到 before 前面；None 是最后。别的行一格都不动。"""
        if row in self.rows:
            self.rows.remove(row)
        at = len(self.rows) if before is None else self.rows.index(before)
        previous = self.rows[at - 1].position if at else ""
        row.position = _after(previous, self.rows[at].position if before is not None else None)
        self.rows.insert(at, row)
        if isinstance(row, Stage) and not row.lineup:
            row.lineup = " ".join(x.id for x in self.stages)

    def end_of(self, stage: Stage) -> Stage | None:
        """排到这个阶段最后，就是排到谁前面。"""
        after = self.stages[self.stages.index(stage) + 1 :]
        return after[0] if after else None

    def move_border(self, stage: Stage, before: Step) -> None:
        """这个阶段改成从 before 开始；紧挨在它前面、没有步的阶段跟着走，仍排在它前面。"""
        at = self.rows.index(stage)
        borders = [stage]
        while at and isinstance(self.rows[at - 1], Stage):
            at -= 1
            borders.insert(0, self.rows[at])
        for border in borders:
            self.put(border, before)


def columns(s: Session, card_ids: list[str], *, drafts: bool = False) -> dict[str, list[Column]]:
    """{卡 id: 它的几列}。正式的每张卡恰好一列；草稿是每张展开过的梗概一列。"""
    s.flush()
    found: dict[str, dict] = {card_id: {} if drafts else {None: []} for card_id in card_ids}
    for model in (Stage, Step):
        rows = select(model).where(
            model.card_id.in_(card_ids), model.draft_of.is_not(None) if drafts else model.draft_of.is_(None)
        )
        for row in s.scalars(rows):
            found[row.card_id].setdefault(row.draft_of, []).append(row)
    return {card_id: [Column(rows) for rows in each.values()] for card_id, each in found.items()}


def column_of(s: Session, row: Stage | Step) -> Column:
    """这个阶段、这一步所在的那一列。"""
    s.flush()
    same = [
        x
        for model in (Stage, Step)
        for x in s.scalars(select(model).where(model.card_id == row.card_id, model.draft_of.is_(row.draft_of)))
    ]
    return Column(same)


# ---- 还原改动以后 ----

_KEPT = "前后的分界后来又调过，保留现在的"


@contextmanager
def keep_stage_order(s: Session, tables: set[str]) -> Iterator[list[dict]]:
    """包着一次还原。步的位置永不改，先后不会乱；阶段的分界能挪，把一条挪回原处可能越过后来挪过的另一条，两个阶段就倒了过来。
    倒了的那一列保留还原以前的分界；这次才放回来的阶段插在它该在的地方，先空着。给出的清单里写明是哪几个。"""
    notes: list[dict] = []
    if "stages" not in tables:
        yield notes
        return
    before = {x.id: x.position for x in s.scalars(select(Stage))}
    yield notes
    s.expire_all()
    cards = set(s.scalars(select(Stage.card_id)))
    found = {drafts: columns(s, list(cards), drafts=drafts) for drafts in (False, True)}
    for column in (x for each in found.values() for card in each.values() for x in card):
        if not _turned(column, before):
            continue
        told = [x for x in column.stages if x.position != before.get(x.id, x.position)]
        for stage in told:
            stage.position = before[stage.id]
        column.rows.sort(key=lambda x: (x.position, x.id))
        for stage in [x for x in column.stages if x.id not in before]:
            if spot := _should_be_before(column, stage):
                column.put(stage, spot[0])
                told.append(stage)
        notes += [{"table": "stages", "key": {"id": x.id}, "column": "position", "reason": _KEPT} for x in told]
    s.flush()


def _goes_first(one: Stage, other: Stage) -> bool | None:
    """两个阶段一起在图上时谁在前；从没有哪一个加进来时另一个也在，就不知道。"""
    for lineup in (one.lineup.split(), other.lineup.split()):
        if one.id in lineup and other.id in lineup:
            return lineup.index(one.id) < lineup.index(other.id)
    return None


def _turned(column: Column, before: dict[str, str]) -> bool:
    stages = column.stages
    for i, one in enumerate(stages):
        for other in stages[i + 1 :]:
            both = one.id in before and other.id in before
            if (before[one.id] > before[other.id]) if both else _goes_first(one, other) is False:
                return True
    return False


def _should_be_before(column: Column, stage: Stage) -> tuple[Stage | None] | None:
    """放回来的阶段站错了地方时，该排到哪个阶段前面（None 是最后）；没站错返回 None。"""
    stages = column.stages
    at = stages.index(stage)
    late = [x for x in stages[:at] if _goes_first(stage, x)]
    early = [x for x in stages[at + 1 :] if _goes_first(x, stage)]
    if late:
        return (late[0],)
    return (column.end_of(early[-1]),) if early else None
