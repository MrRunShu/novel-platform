"""世界观每一步的"回应"：找技巧，并按程序的规则裁定模型想怎么做。

模型交出 {say, action, question, fixed, skipped}，只是它的打算。真正问什么、问不问、起不起草由这里按状态裁定，
不信模型：固定问题不能悄悄跳过，追问有次数上限，问号不能藏在 say 里。
"""

import re

from langchain_core.language_models import BaseChatModel

from novel_platform.skills import library
from novel_platform.skills.pick import pick_from

SKILLS_GIVEN = 3  # 每次回应最多给模型几条技巧全文
FOLLOWUP_ID = "followup"  # 追问没有固定问题的 id，回答用这个
_SENTENCE_BREAK = re.compile(r"(?<=[。！？!?])|(?=\n)")  # 句末标点之后、换行之前


def step_skills(model: BaseChatModel, names: tuple[str, ...], answer: str, *, block: str, genres: list[str]) -> str:
    """本步名单里的技巧全文。不超过 SKILLS_GIVEN 条全给；更多时按作者这次的回答挑，挑失败给名单前几条。
    名单里技巧库没有的名字跳过。"""
    listed = [skill for name in names if (skill := library.get(name))]
    if len(listed) > SKILLS_GIVEN:
        listed = pick_from(model, listed, answer, block=block, genres=genres)[:SKILLS_GIVEN] or listed[:SKILLS_GIVEN]
    return library.render(listed)


def strip_questions(say: str) -> str:
    """删掉 say 里以问号结尾的句子：问题只能从 question 字段出，作者才有地方回答。"""
    sentences = _SENTENCE_BREAK.split(say)
    return "".join(s for s in sentences if not s.rstrip().endswith(("？", "?"))).strip()


def asking(
    questions: list, n: int, text: str, *, say: str = "", followups: int = 0, skipped: list | None = None
) -> dict:
    """问第 n 个固定问题（text 为空就用原文）时要写进状态的字段。"""
    q = questions[n - 1]
    return {
        "say": say,
        "question": text or q["question"],
        "question_id": q["id"],
        "asked": n,
        "followups": followups,
        "skipped": skipped or [],
    }


def settle(reply: dict, questions: list, asked: int, followups: int, max_rounds: int, *, entry: bool) -> dict:
    """裁定模型的回应，返回要写进状态的字段 {say, question, question_id, asked, followups, skipped}；
    question 为 None 表示进入起草。

    entry 为真是刚进入这一步、还没问过任何固定问题（此时 asked 当 0 算）：不能追问，也不能直接起草。"""
    say = strip_questions(reply["say"])
    base = 0 if entry else asked
    last = len(questions)
    reasons = {s["n"]: s["reason"] for s in reply["skipped"]}
    action, fixed, question = reply["action"], reply["fixed"], reply["question"].strip()

    def skipped_of(numbers) -> list:
        return [{"n": n, "reason": reasons[n]} for n in numbers]

    def next_original() -> dict:
        return asking(questions, base + 1, "", say=say, followups=followups)

    if action == "ask" and fixed == 0:
        if not entry and question and followups < max_rounds:
            return {
                "say": say,
                "question": question,
                "question_id": FOLLOWUP_ID,
                "asked": asked,
                "followups": followups + 1,
                "skipped": [],
            }
        action = "draft"  # 追问到了上限，或者没写出问题
    if action == "ask":
        between = range(base + 1, fixed)
        if base < fixed <= last and all(n in reasons for n in between):
            return asking(questions, fixed, question, say=say, followups=followups, skipped=skipped_of(between))
        if base < last:
            return next_original()  # 编号不对，或者跳过的题没给原因
        # 固定问题已经问完还要问：当作起草
    if entry:
        return next_original()  # 作者还没说话，不起草
    unasked = range(asked + 1, last + 1)
    if all(n in reasons for n in unasked):
        return {
            "say": say,
            "question": None,
            "question_id": "",
            "asked": asked,
            "followups": followups,
            "skipped": skipped_of(unasked),
        }
    return next_original()
