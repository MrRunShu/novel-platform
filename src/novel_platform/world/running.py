"""开书和融合在后台调模型时共用的一样。"""

from collections.abc import Callable

from novel_platform.errors import AgentOutputError


def readable(label: str, call: Callable):
    """回复两次都不合格时，换成作者看得懂的话：原来的原因是写给模型看的，已经记在日志里。"""
    try:
        return call()
    except AgentOutputError as exc:
        raise AgentOutputError(f"{label}没有成功：AI 两次给出的内容都不完整，可以重试。") from exc
