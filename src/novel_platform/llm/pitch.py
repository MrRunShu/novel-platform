"""卖点候选：对着作者已写好的大纲，让模型给 3 个「卖点一句话 + 核心定位 + 读者会追问什么」，并把选定的写回大纲里固定的两行。

候选只是锦上添花：模型报错或两次都答得不合格，都返回空列表，前端跳过这一步，不让开书流程挂。
"""

import logging

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, LLMError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_pitches
from novel_platform.skills.pick import skill_section

_BLOCK = "卖点候选"
_ROLE = "pitch"
_SKILL = "书名推几个方向挑"  # 库里讲怎么从几个角度想卖点和书名的条目；直取它，不让模型再挑一次
# 大纲里固定的两行行首：大纲的 spec（worldbuild_guide.json）、起草提示词和 replace_lines 都认这两个字面值
PITCH_LINE = "卖点一句话："
POSITIONING_LINE = "核心定位："
_log = logging.getLogger(__name__)


def suggest_pitches(model: BaseChatModel, picked_docs: dict[str, str]) -> list[dict]:
    """picked_docs 是 {设定名: 正文}（调用方已挑选、截断，见 book_names.pick_docs）。
    返回 [{point, positioning, ask}]，失败或没有设定时是 []。格式不对重试一次（ask 的 format_retries）。"""
    if not picked_docs:
        return []
    user = context.book_name_input(picked_docs) + skill_section(_SKILL)
    try:
        return ask(model, _ROLE, user, parse_pitches, format_retries=1, block=_BLOCK)
    except (AgentOutputError, LLMError) as exc:
        _log.warning("卖点候选失败，降级为空：%s", exc)
        return []


def replace_lines(outline: str, point: str, positioning: str) -> str:
    """把大纲里「卖点一句话：」「核心定位：」两行换成选定的内容；哪一行找不到就追加到末尾。
    某一项传空串就不动大纲里原来的那一行（也不追加）。"""
    lines = outline.split("\n")
    missing = []
    for prefix, content in ((PITCH_LINE, point), (POSITIONING_LINE, positioning)):
        if not content.strip():
            continue
        new = f"{prefix}{content.strip()}"
        at = next((i for i, line in enumerate(lines) if line.lstrip().startswith(prefix)), None)
        if at is None:
            missing.append(new)
        else:
            lines[at] = new
    if missing:
        lines += ["", *missing] if lines and lines[-1].strip() else missing
    return "\n".join(lines)
