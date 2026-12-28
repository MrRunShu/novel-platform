"""停止信号：一件活被叫停时，它线程里正在等的模型调用当场断开，抛 Stopped。

干活的线程用 stop_on(信号) 把自己包起来，里面经过 invoke / stream 的调用都能被掐断，调用方不用一层层传参数。
掐断的做法：调用是一个常驻事件循环里的任务，干活的线程只等它的结果；信号一响就取消任务，
和服务商的连接随之关掉，不留线程。模型对象的异步连接只属于一个事件循环，所以全程序只有这一个。
没有包 stop_on 的线程（页面请求、聊天回复）照旧在自己的线程里直接调用。
"""

import asyncio
import contextvars
import queue
import threading
from collections.abc import AsyncGenerator, Iterator
from contextlib import aclosing, contextmanager
from typing import Any

from langchain_core.runnables import Runnable

_POLL_SECONDS = 0.05  # 等结果时隔多久看一眼信号：点了停止最多晚这么久醒
_END = object()


class Stopped(Exception):
    """被叫停了：在两步之间、或调用中途抛出，结束这次运行。不是出错，不要包成别的异常。"""


_signal: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar("stop_signal", default=None)


@contextmanager
def stop_on(signal: threading.Event) -> Iterator[None]:
    """里面的 invoke / stream 都听 signal 的。"""
    token = _signal.set(signal)
    try:
        yield
    finally:
        _signal.reset(token)


def check() -> None:
    """不经过 invoke / stream 的慢事，做完一截调一次：被叫停了就抛 Stopped。"""
    if (signal := _signal.get()) and signal.is_set():
        raise Stopped


_loop: asyncio.AbstractEventLoop | None = None
_loop_lock = threading.Lock()


def _model_loop() -> asyncio.AbstractEventLoop:
    """跑模型调用的事件循环，第一次用到时才起。"""
    global _loop
    with _loop_lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="model-calls").start()
        return _loop


def _until_stopped(source: AsyncGenerator, signal: threading.Event) -> Iterator:
    """在事件循环里跑 source，逐个给出它的产出。信号响了就不再给出任何一个，抛 Stopped；
    被叫停、或消费方半路不要了，source 都当场取消。"""

    def check() -> None:
        if signal.is_set():
            raise Stopped

    async def relay() -> None:
        async with aclosing(source):
            async for item in source:
                if not wanted:  # Python 3.10 的 wait_for 碰上刚好有结果时会吞掉取消（langchain-openai 用它等每一块）
                    return
                items.put(item)

    check()
    wanted = True
    items: queue.SimpleQueue = queue.SimpleQueue()
    task = asyncio.run_coroutine_threadsafe(relay(), _model_loop())
    task.add_done_callback(lambda _: items.put(_END))
    try:
        while True:
            try:
                item = items.get(timeout=_POLL_SECONDS)
            except queue.Empty:
                check()
                continue
            check()
            if item is _END:
                return task.result()  # 调用出错在这里抛出
            yield item
    finally:
        wanted = False
        task.cancel()


def invoke(model: Runnable, messages: list, config: dict) -> Any:
    """model.invoke，能被叫停。"""
    signal = _signal.get()
    if signal is None:
        return model.invoke(messages, config=config)

    async def once() -> AsyncGenerator:
        yield await model.ainvoke(messages, config=config)

    [reply] = _until_stopped(once(), signal)
    return reply


def stream(model: Runnable, messages: list, config: dict) -> Iterator:
    """model.stream，能被叫停。"""
    signal = _signal.get()
    if signal is None:
        return model.stream(messages, config=config)
    return _until_stopped(model.astream(messages, config=config), signal)
