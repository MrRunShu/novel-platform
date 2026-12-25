"""一次推演摊开在桌上的东西：图、进度、作者说过的话。改它们都从这里打开，同一个事务里存回去。"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform.deduce.next_action import Progress
from novel_platform.storage import deduction, novels, route
from novel_platform.storage.route import Route


@dataclass
class Desk:
    """问和答都要用的几样。said 是把作者的一句话记进「中途说的话」。"""

    s: Session
    root: Path
    novel_id: str
    route: Route
    p: Progress
    said: Callable[[str], None]


@contextmanager
def desk(root: Path, novel_id: str, run_id: str) -> Iterator[Desk]:
    """打开一次推演的图和进度来改，改完一起存。"""
    with novels.session(root, novel_id) as s:
        row = deduction.row(s, run_id)
        p = Progress.model_validate(row.progress)

        def said(text: str) -> None:
            row.said = [*row.said, {"n": _step_no(found, p), "text": text}]

        found = route.read(s, row.card_id)
        yield Desk(s, root, novel_id, found, p, said)
        row.progress = p.model_dump()


def _step_no(found: Route, p: Progress) -> int:
    return found.step(p.step_id)["n"] if p.step_id else len(found.steps) + 1
