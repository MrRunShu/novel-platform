"""一本书一条事件流，每个事件带序号：页面先读现状拿到一个位置，再从那个位置往后听，断线重连接着听，不丢不重。

事件只存在内存里，最多留 keep 个；它只是通知和逐字输出，真相在库里。位置是「这条流的编号-序号」：
软件重启后流的编号换了，或页面落后太多、要的那一段已经不在了，就发一个 reset，页面重新读一次现状。
发事件的是后台线程，听的是服务器的事件循环：听的人等的时候不占线程。
"""

import asyncio
import threading
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from typing import TypeVar

T = TypeVar("T")
RESET = "reset"  # 页面给的位置接不上了：重新读现状
_KEEP = 5000  # 逐字输出一章几百到一千多个事件：够一个掉线几秒的页面接上


class Feed:
    def __init__(self, keep: int = _KEEP) -> None:
        self._id = uuid.uuid4().hex[:8]
        self._seq = 0
        self._events: deque[tuple[int, str, dict]] = deque(maxlen=keep)
        self._lock = threading.Lock()  # 只护着内存里的东西，拿着它不读写库、不等人
        self._listeners: set[Callable[[], None]] = set()
        self._closed = False

    def _position(self, seq: int) -> str:
        return f"{self._id}-{seq}"

    def publish(self, name: str, data: dict, then: Callable[[], None] | None = None) -> None:
        """发一个事件。then 在同一把锁里跑：要和这个事件一起变的内存状态放在里面改，
        snapshot 读到的状态和位置才对得上。"""
        with self._lock:
            if self._closed:
                return
            if then is not None:
                then()
            self._seq += 1
            self._events.append((self._seq, name, data))
            self._wake()

    def _wake(self) -> None:
        for wake in self._listeners:
            with suppress(RuntimeError):  # 那个事件循环已经关了
                wake()

    def snapshot(self, read: Callable[[], T]) -> tuple[str, T]:
        """(现在的位置, read() 的结果)：read 在锁里跑，读到的正好是这个位置之前所有事件的结果。"""
        with self._lock:
            return self._position(self._seq), read()

    def since(self, position: str) -> list[tuple[str, str, dict]]:
        """position 之后已经有的事件 [(位置, 事件名, 数据)]，不等。接不上（别的流的位置、落后太多）时只有一个 reset。"""
        feed_id, _, number = position.rpartition("-")
        with self._lock:
            oldest_kept = self._events[0][0] if self._events else self._seq + 1
            if feed_id != self._id or not number.isdigit() or not oldest_kept - 1 <= int(number) <= self._seq:
                return [(self._position(self._seq), RESET, {})]
            new = [event for event in self._events if event[0] > int(number)]
        return [(self._position(seq), name, data) for seq, name, data in new]

    async def listen(self, after: str | None) -> AsyncIterator[tuple[str, str, dict]]:
        """从 after 之后逐个给出事件，没有新的就等；after 不给就从现在开始。发过 reset、或流关掉并给完剩下的，就结束。"""
        changed = asyncio.Event()
        loop = asyncio.get_running_loop()

        def wake() -> None:
            loop.call_soon_threadsafe(changed.set)

        with self._lock:
            position = self._position(self._seq) if after is None else after
            self._listeners.add(wake)
        try:
            while True:
                changed.clear()
                closed = self._closed  # 先看关没关再取：关之前发的事件才不会漏
                events = self.since(position)
                for event in events:
                    yield event
                    position, name, _ = event
                    if name == RESET:
                        return
                if closed:
                    return
                if not events:
                    await changed.wait()
        finally:
            with self._lock:
                self._listeners.discard(wake)

    def close(self) -> None:
        """不再收新事件；正在听的把剩下的读完就结束。"""
        with self._lock:
            self._closed = True
            self._wake()
