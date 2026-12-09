"""问答讨论的共用零件：流程图用。"""

import functools
from typing import Callable

from novel_platform.errors import AgentOutputError, LLMError

SKIPPED = {"id": "", "question": "（本步问题）", "answer": "作者跳过"}  # 作者跳过一个问题时记的那一条


def answer_text(answers: dict) -> str:
    """作者对当前问题的回答（{问题 id: {'text'}}）：各题的文字去掉首尾空白后拼成一段，没写的不算。"""
    parts = (item.get("text", "").strip() for item in answers.values())
    return "；".join(p for p in parts if p)


def catch_model_errors(node: Callable) -> Callable:
    """调模型的节点用：出错时不往外抛，把错误记进状态（转到 error_pause）；成功时清掉 error。"""

    @functools.wraps(node)
    def wrapper(state: dict) -> dict:
        try:
            return {**node(state), "error": None}
        except (LLMError, AgentOutputError) as exc:
            return {"error": {"node": node.__name__, "message": str(exc)}}

    return wrapper
