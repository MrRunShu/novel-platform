"""作者这一回指定的几个 Skill：聊天的一轮、一件后台活各放一份，要用的地方自己取。

中间隔着七八层，一层层传参数，漏一层就悄悄没了，所以用上下文变量，和 changelog.scope 同一个办法。
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

KEY = "chosen_skills"  # 记在活的 detail、作者那句话里的哪一格，值是 [{id, name}]
MOST = 5  # 一句话最多指定几个：每一个都带着全文


class _Slot:
    """装在盒子里再放进变量：聊天的工具跑在上下文的副本里，在那里换掉变量，外面看不到；换盒子里的看得到。"""

    def __init__(self, skills: Iterable[dict]) -> None:
        self.skills = list(skills)
        self.jobs: list[tuple[str, str, set[str]]] = []  # 开了的活：哪一种、叫什么、那时指定着哪几个


_slot: ContextVar[_Slot] = ContextVar("chosen_skill")


@contextmanager
def scope(skills: Iterable[dict]) -> Iterator[None]:
    """里面指定的是 skills 这几个；空的是没有指定，外面指定过的也不带进来。"""
    token = _slot.set(_Slot(skills))
    try:
        yield
    finally:
        _slot.reset(token)


def current() -> list[dict]:
    slot = _slot.get(None)
    return list(slot.skills) if slot else []


def started(kind: str, label: str) -> None:
    """开了一件后台活。记下那时指定着哪几个：后来才指定的，那件是没带上的。"""
    if slot := _slot.get(None):
        slot.jobs.append((kind, label, {x["id"] for x in slot.skills}))


def without(skill_id: str) -> list[tuple[str, str]]:
    """这个 scope 里开了、没带上这一个的活 [(哪一种, 叫什么)]。"""
    return [(kind, label) for kind, label, ids in _slot.get().jobs if skill_id not in ids]


def choose(skill: dict) -> None:
    """从现在起，这个 scope 里指定的多它一个。要在 scope 里调。"""
    slot = _slot.get()
    if all(x["id"] != skill["id"] for x in slot.skills):
        slot.skills.append(skill)
