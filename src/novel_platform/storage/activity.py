"""这本书现在有没有 AI 的活在跑。只管这一件事：记改动在 changelog，两者互不相干。

在跑的时候不让退回整句话（退回会把正在写的东西抽掉）；退回的时候新的活等它退完再开始。
"""

import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

from novel_platform.errors import InvalidInput

_running: Counter = Counter()  # 书 id -> 正在跑的 AI 的活有几件
_gate = threading.Lock()  # 退回期间拿着


@contextmanager
def working(novel_id: str) -> Iterator[None]:
    """里面算一件在跑的 AI 的活。"""
    with _gate:
        _running[novel_id] += 1
    try:
        yield
    finally:
        with _gate:
            _running[novel_id] -= 1


def busy(novel_id: str) -> bool:
    return _running[novel_id] > 0


@contextmanager
def quiet(novel_id: str) -> Iterator[None]:
    """里面保证没有 AI 的活在跑，也不会有新的开始；已经有在跑的就拒绝。"""
    with _gate:
        if busy(novel_id):
            raise InvalidInput("AI 还在干活，等它做完再退回")
        yield
