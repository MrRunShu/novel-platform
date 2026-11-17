"""问答讨论的共用零件：世界观补完和章节规划都用。"""

import functools
from typing import Callable

from novel_platform import errors
from novel_platform.errors import AgentOutputError, LLMError

SKIPPED = {"id": "", "question": "（本步问题）", "answer": "作者跳过"}  # 作者跳过一张卡时记的那一条


def answer_text(answer: dict) -> str:
    """一题的回答：选的项和自己写的拼成一段。"""
    parts = []
    if answer.get("choices"):
        parts.append("、".join(answer["choices"]))
    if answer.get("text", "").strip():
        parts.append(answer["text"].strip())
    return "；".join(parts)


def check_answers(answers: dict, card: dict) -> None:
    """answers 里的问题 id 要在当前卡片里，选的项要在该问题的选项 label 里，单选题最多一项。
    answers 的值要有 choices 属性（AnswerItem）。"""
    questions = {q["id"]: q for q in card["questions"]}
    for qid, item in answers.items():
        if qid not in questions:
            raise errors.InvalidInput(f"卡片里没有这个问题: {qid!r}")
        labels = {o["label"] for o in questions[qid]["options"]}
        if any(c not in labels for c in item.choices):
            raise errors.InvalidInput(f"问题 {qid} 的选项不在卡片里: {item.choices}")
        if not questions[qid]["multi"] and len(item.choices) > 1:
            raise errors.InvalidInput(f"问题 {qid} 是单选题，只能选一项")


def records(card: dict, answers: dict, round: int) -> list:
    """把作者对一张卡的回答整理成记录；没答的题不记。"""
    records = []
    for q in card["questions"]:
        text = answer_text(answers.get(q["id"], {}))
        item = answers.get(q["id"], {})
        if text:
            records.append(
                {
                    "id": q["id"],
                    "question": q["question"],
                    "answer": text,
                    "round": round,
                    "choices": item.get("choices", []),
                    "text": item.get("text", ""),
                }
            )
    return records


def prefill(records: list, round_no: int) -> dict:
    """把某一轮的记录还原成 {问题 id: {'choices', 'text'}}，前端点开时直接填好。"""
    return {
        r["id"]: {"choices": r.get("choices", []), "text": r.get("text", "")}
        for r in records
        if r.get("round", 0) == round_no
    }


def rounds_of(records: list) -> int:
    """这一步的问答里出现过的最大轮次；没有记录就是 0。"""
    return max((r.get("round", 0) for r in records), default=0)


def catch_model_errors(node: Callable) -> Callable:
    """调模型的节点用：出错时不往外抛，把错误记进状态（转到 error_pause）；成功时清掉 error。"""

    @functools.wraps(node)
    def wrapper(state: dict) -> dict:
        try:
            return {**node(state), "error": None}
        except (LLMError, AgentOutputError) as exc:
            return {"error": {"node": node.__name__, "message": str(exc)}}

    return wrapper
