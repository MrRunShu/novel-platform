"""书名候选：对着作者已写好的设定，让模型给 3 个书名。

候选只是锦上添花：模型报错或两次都答得不合格，都返回空列表，前端退回只显示输入框，不让流程挂。
"""

import logging

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, LLMError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_book_names
from novel_platform.skills.pick import skill_section
from novel_platform.storage import docs

_BLOCK = "书名候选"
_ROLE = "book_name"
_SKILL = "书名推几个方向挑"  # 库里讲怎么给书名选角度的条目；直取它，不让模型再挑一次
MAIN_DOC = "大纲"  # 先取它：书名主要看大纲；其余设定按原顺序补到字数用完
_DOC_MAX = 1500  # 每份设定最多取的字数
_TOTAL_MAX = 6000  # 全部设定合计上限，长设定不让这一次调用的输入失控
_log = logging.getLogger(__name__)


def pick_docs(entries: list[dict]) -> dict[str, str]:
    """从全书设定里挑出给模型看的 {名字: 截断后的正文}：只取有内容的，大纲在前，合计不超过 _TOTAL_MAX。"""
    filled = [e for e in entries if docs.has_content(e["text"])]
    filled.sort(key=lambda e: e["name"] != MAIN_DOC)  # 稳定排序：大纲提前，其余保持原顺序
    picked, left = {}, _TOTAL_MAX
    for entry in filled:
        if left <= 0:
            break
        text = entry["text"].strip()[: min(_DOC_MAX, left)]
        picked[entry["name"]] = text
        left -= len(text)
    return picked


def suggest(model: BaseChatModel, entries: list[dict]) -> list[str]:
    """没有任何设定内容时不调模型，直接返回 []；其余见模块说明。格式不对重试一次（ask 的 format_retries）。"""
    picked = pick_docs(entries)
    if not picked:
        return []
    try:
        return ask(
            model,
            _ROLE,
            context.book_name_input(picked) + skill_section(_SKILL),
            parse_book_names,
            format_retries=1,
            block=_BLOCK,
        )
    except (AgentOutputError, LLMError) as exc:
        _log.warning("书名候选失败，降级为空：%s", exc)
        return []
