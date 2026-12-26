"""AI 展开一段梗概得来的草稿：写进来、丢掉、采纳进正式的那一列。草稿不在 route.read 里，看它用 route.read_drafts；
作者改草稿的字和改正式的一样，用 route.edit_stage、edit_step。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import route
from novel_platform.storage.models import Stage
from novel_platform.storage.route_order import Column, column_of


def _column(s: Session, stage_id: str) -> Column | None:
    first = s.scalars(select(Stage).where(Stage.draft_of == stage_id).limit(1)).first()
    return column_of(s, first) if first else None


def put(s: Session, stage_id: str, stages: list[dict]) -> None:
    """换成这一份：stages 每项是阶段的几格加 steps [步的几格]。原来那一份丢掉。"""
    drop(s, stage_id)
    card_id = s.get_one(Stage, stage_id).card_id
    for cells in stages:
        cells, steps = {k: v for k, v in cells.items() if k != "steps"}, cells["steps"]
        made = route.add_stage(s, card_id, cells, route.AI, draft_of=stage_id)
        for step in steps:
            route.add_step(s, made, step, route.AI)


def drop(s: Session, stage_id: str) -> None:
    """丢掉草稿，梗概留着。"""
    for stage in list(s.scalars(select(Stage).where(Stage.draft_of == stage_id))):
        route.delete_stage(s, stage.id)


def adopt(s: Session, stage_id: str) -> list[str]:
    """草稿放到梗概那一张的位置上，梗概原话搬给第一张，返回这几步的 id，按先后。它们还没有登记变化。"""
    drafts, premise = _column(s, stage_id), s.get_one(Stage, stage_id)
    if drafts is None:
        raise InvalidInput("这段梗概还没有展开的草稿")
    column = column_of(s, premise)
    previous = next((x for x in reversed(column.steps) if x.position < premise.position), None)
    drafts.stages[0].premise = premise.premise
    for row in drafts.rows:
        row.draft_of = None
        if isinstance(row, Stage):
            row.lineup, row.describe_dirty = "", False
        else:
            row.follows = [route.outcome_of(previous)]
            previous = row
        column.put(row, premise)
    s.flush()
    s.delete(premise)
    s.flush()
    return [x.id for x in drafts.steps]
