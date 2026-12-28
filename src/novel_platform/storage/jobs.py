"""jobs 表的读写：一件大活占着哪个对象、干到哪一步、最后怎么样了。谁在跑、怎么停在 novel_platform/jobs.py。

占位就是 state 为 running（在跑）或 waiting（等作者回答，没有线程）的那一行；同一个对象同时只有一行，库里有唯一索引兜底。
改一行都要说清它现在该是什么状态：被停掉、被判成中断之后，旧线程再来写就改不动任何一行。
"""

import uuid
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from novel_platform.storage import card_names, novels
from novel_platform.storage.files import now
from novel_platform.storage.models import Job

RUNNING, WAITING, DONE = "running", "waiting", "done"
STOPPED, FAILED, INTERRUPTED = "stopped", "failed", "interrupted"
_OCCUPYING = (RUNNING, WAITING)
BROKE = (FAILED, INTERRUPTED)  # 出错、中断的：作者没有叫停，摆出来请他接着来
UNFINISHED = (*BROKE, STOPPED)
_COLUMNS = ("id", "owner_id", "kind", "label", "can_stop", "state", "step", "detail", "error", "rev")


def _as_dict(s: Session, row: Job) -> dict:
    told = {column: getattr(row, column) for column in _COLUMNS}
    return told | {"label": card_names.shown(s, row.label)}


def claim(
    root: Path, novel_id: str, owner_id: str, kind: str, label: str, can_stop: bool, detail: dict, keep: str = ""
) -> dict:
    """占住 owner_id 干一件活，返回这件活。调用方先查没有活占着；这个对象上一次留下的结果到这里才清掉。
    keep 是哪一种活：它没做完的留着，还能接着来。"""
    with novels.session(root, novel_id) as s:
        old = Job.owner_id == owner_id, Job.state.not_in(_OCCUPYING)
        s.execute(delete(Job).where(*old, ~((Job.kind == keep) & Job.state.in_(UNFINISHED))))
        row = Job(
            id=uuid.uuid4().hex,
            owner_id=owner_id,
            kind=kind,
            label=label,
            can_stop=can_stop,
            state=RUNNING,
            step="",
            detail=detail,
            error="",
            rev=0,
            created=now(),
        )
        s.add(row)
        return _as_dict(s, row)


def change(root: Path, novel_id: str, job_id: str, was: str, *, detail: dict | None = None, **fields) -> dict | None:
    """这件活现在是 was 才改：fields 整格换掉，detail 并进已有的；返回改后的这件活。
    不是 was（被停了、被判成中断、行没了）返回 None，什么都不改。"""
    with novels.session(root, novel_id) as s:
        row = s.get(Job, job_id)
        if row is None or row.state != was:
            return None
        for name, value in fields.items():
            setattr(row, name, value)
        if detail:
            row.detail = {**row.detail, **detail}
        row.rev += 1
        return _as_dict(s, row)


def remove(root: Path, novel_id: str, job_id: str, *, finished_only: bool = False) -> dict | None:
    """整行拿掉，返回拿掉的那一行；没有这一行、或 finished_only 而它还占着位，什么都不动，返回 None。"""
    with novels.session(root, novel_id) as s:
        row = s.get(Job, job_id)
        if row is None or (finished_only and row.state in _OCCUPYING):
            return None
        told = _as_dict(s, row)
        s.delete(row)
        return told


def forget(root: Path, novel_id: str, owner_id: str) -> None:
    """这个对象删掉了：它的活的记录一起清。"""
    with novels.session(root, novel_id) as s:
        s.execute(delete(Job).where(Job.owner_id == owner_id))


def read(root: Path, novel_id: str, job_id: str) -> dict | None:
    with novels.session(root, novel_id) as s:
        row = s.get(Job, job_id)
        return None if row is None else _as_dict(s, row)


def holder(root: Path, novel_id: str, owner_id: str) -> dict | None:
    """现在占着 owner_id 的活；没有是 None。"""
    with novels.session(root, novel_id) as s:
        row = s.scalar(select(Job).where(Job.owner_id == owner_id, Job.state.in_(_OCCUPYING)))
        return None if row is None else _as_dict(s, row)


def broken(s: Session, owner_id: str, kind: str, states: tuple[str, ...] = BROKE) -> dict | None:
    """owner_id 上这一种活，最近一件出错、中断了的（states 能把他自己停掉的也算上）；没有是 None。"""
    mine = select(Job).where(Job.owner_id == owner_id, Job.kind == kind, Job.state.in_(states))
    row = s.scalar(mine.order_by(Job.created.desc()).limit(1))
    return None if row is None else _as_dict(s, row)


def list_jobs(root: Path, novel_id: str) -> list[dict]:
    with novels.session(root, novel_id) as s:
        return [_as_dict(s, row) for row in s.scalars(select(Job).order_by(Job.created, Job.id)).all()]


def interrupt_orphans(root: Path, novel_id: str) -> None:
    """这个进程里还没有活在跑时调：库里写着 running 的都是上次没干完软件就关了，改成 interrupted。
    等作者的没有线程，重启不影响，不动。只在单进程部署下成立，和别处的进程内占位一样。"""
    with novels.session(root, novel_id) as s:
        s.execute(update(Job).where(Job.state == RUNNING).values(state=INTERRUPTED, rev=Job.rev + 1))
