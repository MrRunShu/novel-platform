"""节拍表的两次独立模型调用（都不是能对话的 agent，输入全由程序从存下来的数据拼）：提节拍、检验节拍。
为什么分开：提议要创造，检验要挑错，同一次调用让模型自己检查自己，容易替自己掩护。
提出的节拍以待确认落库，作者采纳才算数；检验结果不存，每次现问。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_beats, parse_beats_check
from novel_platform.planning.plan_card import line_library
from novel_platform.skills.retrieve import make_query, with_skills
from novel_platform.storage import beats, novels, plan, proposals, seeds

_BLOCK = "节拍表"
DEFAULT_COUNT = 5  # 一次提几个
TASK_PROPOSE_BEATS = "提节拍"  # 检索文字开头的任务说明；固定成常量，测试按它断言


def request_beats(
    root: Path, novel_id: str, volume: str, model: BaseChatModel, *, answers: str = "", n: int = DEFAULT_COUNT
) -> list[dict]:
    """调一次模型提 n 个节拍候选（字段同 storage.beats 的 FIELDS，线名、伏笔编号已转成 id；不合格当格式错误重问，最多再问 2 次）。不写盘。
    answers 是作者在聊天里回答的话（原文）。"""
    library, line_ids = line_library(root, novel_id)
    unclosed = seeds.unclosed_seeds(root, novel_id)
    outline = plan.read_outline(root, novel_id, volume=volume)
    text = context.beats_input(
        outline=outline,
        library=library,
        seeds=unclosed,
        beats=beats.list_beats(root, novel_id, volume),
        answers=answers,
        n=n,
    )
    query = make_query(
        TASK_PROPOSE_BEATS,
        genres=novels.get_meta(root, novel_id)["genres"],
        fields=[("作者的话", answers), ("卷纲", outline)],
    )
    text = with_skills(text, query=query)
    codes = {x["code"]: x["id"] for x in unclosed}
    found = ask(model, "beats", text, lambda reply: parse_beats(reply, line_ids, codes), format_retries=2, block=_BLOCK)
    return found[:n]


def propose_beats(
    root: Path, novel_id: str, volume: str, model: BaseChatModel, answers: str = "", n: int = DEFAULT_COUNT
) -> list[dict]:
    """提节拍并以待确认落库，返回新节拍（storage.beats.list_beats 的样子）。"""
    return [
        beats.add_beat(root, novel_id, volume, fields, state=proposals.PENDING)
        for fields in request_beats(root, novel_id, volume, model, answers=answers, n=n)
    ]


def check_beats(root: Path, novel_id: str, volume: str, model: BaseChatModel) -> dict:
    """调一次模型检验这一卷的节拍表，返回 {links, items}（见 llm.parsing.parse_beats_check）。不存结果。"""
    current = beats.list_beats(root, novel_id, volume)
    if not current:
        raise InvalidInput("这一卷还没有节拍，没有可检验的")
    text = context.beats_check_input(current)
    known = {b["id"] for b in current}
    return ask(
        model, "beats_check", text, lambda reply: parse_beats_check(reply, known), format_retries=1, block=_BLOCK
    )
