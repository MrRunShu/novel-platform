"""这本书现在有没有 AI 的活在跑。只管这一件事：记改动在 changelog，两者互不相干。

在跑的时候不让退回整句话（退回会把正在写的东西抽掉）；退回的时候新的活等它退完再开始。
替一本书干活的后台线程都从 start 开：还有线程没退出，放书的文件夹就不能换，它会往旧地方写。
"""

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from novel_platform.errors import Conflict

_running: Counter = Counter()  # 书 id -> 正在跑的 AI 的活有几件
_gate = threading.Lock()  # 退回期间拿着
_threads: Counter = Counter()  # 书 id -> 有几个后台线程还没退出
_count = threading.Lock()  # 护着 _threads


def start(novel_id: str, work: Callable[[], None], name: str) -> None:
    """开一个后台线程替这本书干活。还没真正跑起来就算上，退出了才算完。"""

    def run() -> None:
        try:
            work()
        finally:
            with _count:
                _threads[novel_id] -= 1

    with _count:
        _threads[novel_id] += 1
    threading.Thread(target=run, daemon=True, name=name).start()


def at_work() -> list[str]:
    """哪几本书还有后台线程没退出。"""
    with _count:
        return [novel_id for novel_id, n in _threads.items() if n > 0]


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


def wait_idle(novel_id: str, seconds: float) -> None:
    """等在跑的活放手：叫停的活收完尾，到不再算「在跑」，中间还差一点点。等不到也不报错，由后面的 quiet 拒绝。"""
    until = time.monotonic() + seconds
    while busy(novel_id) and time.monotonic() < until:
        time.sleep(0.01)


@contextmanager
def quiet(novel_id: str) -> Iterator[None]:
    """里面保证没有 AI 的活在跑，也不会有新的开始；已经有在跑的就拒绝。"""
    with _gate:
        if busy(novel_id):
            raise Conflict("AI 还在干活，等它做完再退回")
        yield
