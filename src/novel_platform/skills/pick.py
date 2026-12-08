"""选技巧：先看目录（名字加一句话），让模型挑出这次任务用得上的，再把它们和保底条目的全文拼起来。

技巧只是增强：选条目失败时退回只给保底全文，不抛异常，不让技巧库拖垮写作。
挑名单可以单配一个便宜的模型：用 with_picker 挂在主模型上跟着走，各调用点照旧只传主模型。"""

import logging

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable

from novel_platform.errors import NovelPlatformError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_skill_names
from novel_platform.skills import library

MAX_PICKED = 8  # 与 prompts/skill_pick.md 里的「最多 8 个」一致
_PICKER = "skill_picker"  # 运行配置 configurable 里放挑技巧用的模型的键
_log = logging.getLogger(__name__)


def with_picker(model: Runnable, picker: Runnable) -> Runnable:
    """给主模型挂上专门挑技巧的模型：这之后传着 model 走的挑选调用都用 picker。"""
    return model.with_config(configurable={_PICKER: picker})


def choose_skills(
    model: BaseChatModel | None, stage: str, task_text: str, *, block: str, genres: list[str]
) -> tuple[list[library.Skill], list[library.Skill]]:
    """(保底条目, 模型挑中的条目)。model 为 None 或目录为空时不调模型，挑中的是空。

    genres 是这本书的题材标签（没有就传空列表）；选条目的提示词要靠它排除只适用于别的题材的条目。"""
    listed, always = library.directory_for(stage, statuses=library.allowed_statuses())
    return always, pick_from(model, listed, task_text, block=block, genres=genres)


def always_text(skill: library.Skill) -> str:
    """一条保底条目发给模型的文本。现在发全文；用户若定下只发某一部分（比如「做法和检查」），只改这个函数。"""
    return library.render([skill])


def pick_skills(model: BaseChatModel | None, stage: str, task_text: str, *, block: str, genres: list[str]) -> str:
    """返回「### 名字 + 用法说明 + 正文」拼成的文本；没有任何技巧可给时返回空字符串。

    stage 是 book / volume / card / chapter。"""
    always, picked = choose_skills(model, stage, task_text, block=block, genres=genres)
    return "\n\n".join([*(always_text(s) for s in always), library.render(picked)]).strip()


def with_skills(model: BaseChatModel | None, stage: str, text: str, *, block: str, genres: list[str]) -> str:
    """把 text 当任务描述挑技巧，挑出的文本作为「## 可用的写作技巧」一节放在 text 前面；没有技巧就原样返回 text。
    技巧在前：保底条目每次都一样，排在会变的任务文字前面才缓存得上。"""
    skills_text = pick_skills(model, stage, text, block=block, genres=genres)
    return f"## 可用的写作技巧\n{skills_text}\n\n{text}" if skills_text else text


def _genre_line(genres: list[str]) -> str:
    return f"这本书的题材：{'、'.join(genres) if genres else '未定'}"


def pick_from(
    model: BaseChatModel | None, listed: list[library.Skill], task_text: str, *, block: str, genres: list[str]
) -> list[library.Skill]:
    """让模型从 listed 里挑出这次用得上的，最多 MAX_PICKED 条。model 为 None 或 listed 为空时不调模型；挑失败是空。"""
    if model is None or not listed:
        return []
    model = getattr(model, "config", {}).get("configurable", {}).get(_PICKER, model)
    by_name = {s.name: s for s in listed}
    directory = "\n".join(library.catalog_line(s) for s in listed)
    # 目录在前：同一环节的目录不变，排在会变的任务前面才缓存得上
    user = f"## 技巧目录\n{directory}\n\n## 这次的任务\n{_genre_line(genres)}\n{task_text}"
    try:
        names = ask(model, "skill_pick", user, parse_skill_names, format_retries=1, block=block)
    except NovelPlatformError as exc:
        _log.warning("选技巧失败，只给保底条目：%s", exc)
        return []
    picked = [by_name[n] for n in dict.fromkeys(names) if n in by_name]  # 去重、丢掉目录里没有的名字
    return picked[:MAX_PICKED]


def chat_skills(
    stage: str, cells: tuple[str, ...], *, named: tuple[str, ...] = ()
) -> tuple[list[library.Skill], list[library.Skill]]:
    """一个聊天对话能用的技巧：(常备、全文放进系统提示的, 其余每轮挑着用的)，两份合起来就是能按需读的范围。

    全文是 stage 这一环节的保底条目加 named 点名的几条；其余是按层筛出的这一环节的条目加 cells 这些格子里的。
    stage 为空串（普通聊天、推演）没有保底也不按层筛。"""
    listed, always = library.directory_for(stage, statuses=library.allowed_statuses()) if stage else ([], [])
    full = {s.name: s for s in [*always, *filter(None, map(library.get, named))]}
    rest = {s.name: s for s in [*listed, *library.readable(cells)] if s.name not in full}
    return list(full.values()), list(rest.values())


def chat_skills_text(full: list[library.Skill]) -> str:
    """系统提示里的写作技巧：常备的那一节，全文；没有就是空串。
    按话题挑出的不进系统提示，随作者那一轮的消息带（见 context.with_turn_extras）。"""
    if not full:
        return ""
    return "\n\n".join(["## 常备的写作技巧（全文）", *(always_text(s) for s in full)])
