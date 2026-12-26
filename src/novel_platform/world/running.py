"""开书和融合在后台干活时共用的两样。"""

from collections.abc import Callable
from contextlib import nullcontext

from novel_platform.errors import AgentOutputError
from novel_platform.storage import turns

Turn = tuple[str, str]  # 作者哪个对话的哪句话引出来的 (session_id, turn_id)，退回它就一起退


def during(turn: Turn | None):
    """里面的写入算在作者那句话头上。"""
    return turns.during(*turn) if turn else nullcontext()


def readable(label: str, call: Callable):
    """回复两次都不合格时，换成作者看得懂的话：原来的原因是写给模型看的，已经记在日志里。"""
    try:
        return call()
    except AgentOutputError as exc:
        raise AgentOutputError(f"{label}没有成功：AI 两次给出的内容都不完整，可以重试。") from exc
