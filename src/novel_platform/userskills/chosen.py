"""作者这一回指定的 Skill：聊天的一轮、一件后台活各放一份，要用的地方自己取。

中间隔着七八层，一层层传参数，漏一层就悄悄没了，所以用上下文变量，和 changelog.scope 同一个办法。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

KEY = "skill"  # 记在活的 detail、作者那句话里的哪一格，值是 {id, name}


class _Slot:
    """装在盒子里再放进变量：聊天的工具跑在上下文的副本里，在那里换掉变量，外面看不到；换盒子里的看得到。"""

    def __init__(self, skill: dict | None) -> None:
        self.skill = skill


_slot: ContextVar[_Slot] = ContextVar("chosen_skill")


@contextmanager
def scope(skill: dict | None) -> Iterator[None]:
    """里面指定的是 skill；None 是没有指定，外面指定过的也不带进来。"""
    token = _slot.set(_Slot(skill))
    try:
        yield
    finally:
        _slot.reset(token)


def current() -> dict | None:
    slot = _slot.get(None)
    return slot.skill if slot else None


def choose(skill: dict) -> None:
    """从现在起，这个 scope 里指定的换成它。要在 scope 里调。"""
    _slot.get().skill = skill
