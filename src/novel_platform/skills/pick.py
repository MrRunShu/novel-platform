"""选技巧：先看目录（名字加一句话），让模型挑出这次任务用得上的，再把它们和保底条目的全文拼起来。

技巧只是增强：选条目失败时退回只给保底全文，不抛异常，不让技巧库拖垮写作。"""

import logging

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import NovelPlatformError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_skill_names
from novel_platform.skills import library

MAX_PICKED = 8  # 与 prompts/skill_pick.md 里的「最多 8 个」一致
_log = logging.getLogger(__name__)


def choose_skills(
    model: BaseChatModel | None, stage: str, task_text: str, *, block: str, genres: list[str]
) -> tuple[list[library.Skill], list[library.Skill]]:
    """(保底条目, 模型挑中的条目)。model 为 None 或目录为空时不调模型，挑中的是空。

    genres 是这本书的题材标签（没有就传空列表）；选条目的提示词要靠它排除只适用于别的题材的条目。"""
    listed, always = library.directory_for(stage, statuses=library.allowed_statuses())
    picked = _ask_names(model, listed, task_text, block, genres) if model is not None and listed else []
    return always, picked


def always_text(skill: library.Skill) -> str:
    """一条保底条目发给模型的文本。现在发全文；用户若定下只发某一部分（比如「做法和检查」），只改这个函数。"""
    return library.render([skill])


def pick_skills(model: BaseChatModel | None, stage: str, task_text: str, *, block: str, genres: list[str]) -> str:
    """返回「### 名字 + 用法说明 + 正文」拼成的文本；没有任何技巧可给时返回空字符串。

    stage 是 book / volume / card / chapter。"""
    always, picked = choose_skills(model, stage, task_text, block=block, genres=genres)
    return "\n\n".join([*(always_text(s) for s in always), library.render(picked)]).strip()


def with_skills(model: BaseChatModel | None, stage: str, text: str, *, block: str, genres: list[str]) -> str:
    """把 text 当任务描述挑技巧，把挑出的文本作为「## 可用的写作技巧」一节接在 text 末尾；没有技巧就原样返回 text。"""
    skills_text = pick_skills(model, stage, text, block=block, genres=genres)
    return f"{text}\n\n## 可用的写作技巧\n{skills_text}" if skills_text else text


def _genre_line(genres: list[str]) -> str:
    return f"这本书的题材：{'、'.join(genres) if genres else '未定'}"


def _ask_names(
    model: BaseChatModel, listed: list[library.Skill], task_text: str, block: str, genres: list[str]
) -> list[library.Skill]:
    by_name = {s.name: s for s in listed}
    directory = "\n".join(library.catalog_line(s) for s in listed)
    user = f"## 这次的任务\n{_genre_line(genres)}\n{task_text}\n\n## 技巧目录\n{directory}"
    try:
        names = ask(model, "skill_pick", user, parse_skill_names, format_retries=1, block=block)
    except NovelPlatformError as exc:
        _log.warning("选技巧失败，只给保底条目：%s", exc)
        return []
    picked = [by_name[n] for n in dict.fromkeys(names) if n in by_name]  # 去重、丢掉目录里没有的名字
    return picked[:MAX_PICKED]


def skill_section(*names: str) -> str:
    """按名字直取几条技巧，写成接在输入末尾的「## 可用的写作技巧」一节；库里一条都没有就返回空字符串。"""
    found = [skill for skill in map(library.get, names) if skill]
    return f"\n\n## 可用的写作技巧\n{library.render(found)}" if found else ""
