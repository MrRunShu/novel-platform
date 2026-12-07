"""聊天问题卡（ask_user 的 question）作者回答的形状、校验和整理。卡本身的形状是 llm.parsing.Card。"""

from pydantic import BaseModel, ConfigDict

from novel_platform.errors import InvalidInput


class AnswerItem(BaseModel):
    """一道题的回答：选的项（label）和自己写的文字。"""

    model_config = ConfigDict(extra="forbid")
    choices: list[str] = []
    text: str = ""


def check_answers(answers: dict[str, AnswerItem], card: dict) -> None:
    """answers 里的问题 id 要在卡里，选的项要在该问题的选项 label 里，单选题最多一项。"""
    questions = {q["id"]: q for q in card["questions"]}
    for qid, item in answers.items():
        if qid not in questions:
            raise InvalidInput(f"卡片里没有这个问题: {qid!r}")
        labels = {o["label"] for o in questions[qid]["options"]}
        if any(c not in labels for c in item.choices):
            raise InvalidInput(f"问题 {qid} 的选项不在卡片里: {item.choices}")
        if not questions[qid]["multi"] and len(item.choices) > 1:
            raise InvalidInput(f"问题 {qid} 是单选题，只能选一项")


def answered_lines(card: dict, answers: dict) -> list[str]:
    """每道答了的题一行"问题：答案"（选的项和自己写的拼在一起），按卡里的顺序；answers 是 {题 id: {choices, text}}。"""
    lines = []
    for q in card["questions"]:
        item = answers.get(q["id"], {})
        parts = ("、".join(item.get("choices", [])), item.get("text", "").strip())
        if text := "；".join(p for p in parts if p):
            lines.append(f"{q['question']}：{text}")
    return lines
