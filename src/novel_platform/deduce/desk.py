"""一次推演摊开在桌上的东西：图、进度、作者说过的话。改它们都从这里打开，同一个事务里存回去。"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.deduce.next_action import Progress
from novel_platform.storage import deduction, lines, novels, route
from novel_platform.storage.models import Deduction, Line
from novel_platform.storage.route import Route


@dataclass
class Desk:
    s: Session
    root: Path
    novel_id: str
    route: Route
    p: Progress
    words: list[dict]  # 作者中途说的话，形状见 Deduction.said

    def said(self, text: str, *, once: bool = False) -> None:
        """记下作者的一句话，后面每次想、写都带上。once 是只说这一步的，再开一次推演就不带了；别的也算他对这张卡的要求。"""
        if not once:
            deduction.add_wish(self.s, self.route.card_id, text)
        n = self.route.step(self.p.step_id)["n"] if self.p.step_id else len(self.route.steps) + 1
        self.words.append({"n": n, "text": text} | ({"once": True} if once else {}))


def progress_of(s: Session, run: Deduction) -> Progress:
    """推到哪了。作者可能已经在线库里处理过这次提的新线，处理过的不算还等点头。"""
    p = Progress.model_validate(run.progress)
    there = set(s.scalars(select(Line.id).where(Line.id.in_(p.lines), Line.state == lines.PENDING)))
    p.lines = [x for x in p.lines if x in there]
    return p


@contextmanager
def desk(root: Path, novel_id: str, run_id: str) -> Iterator[Desk]:
    """打开一次推演的图和进度来改，改完一起存。"""
    with novels.session(root, novel_id) as s:
        run = deduction.row(s, run_id)
        opened = Desk(s, root, novel_id, route.read(s, run.card_id), progress_of(s, run), list(run.said))
        yield opened
        run.progress, run.said = opened.p.model_dump(), opened.words
