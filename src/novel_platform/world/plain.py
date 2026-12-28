"""AI 写的设定里，中文中间夹着的英文单词：找出来，好请它换成中文。"""

import re

from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import extract_json

_CHINESE = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,}(?![A-Za-z0-9])")


def english_in(reply: str, known: str) -> list[str]:
    """reply 是模型回的 JSON。known 是给它的材料，里面有的（作者写过的、模板里的）不算；全大写的缩写（NPC）也不算。"""
    try:
        said = " ".join(x for x in _texts(extract_json(reply)) if _CHINESE.search(x))
    except AgentOutputError:
        return []
    there = {x.lower() for x in _WORD.findall(known)}
    return [x for x in dict.fromkeys(_WORD.findall(said)) if not x.isupper() and x.lower() not in there]


def _texts(node) -> list[str]:
    """每个格子里的字；格子的名字本来就是英文，不看。"""
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        return [text for x in node for text in _texts(x)]
    return [node] if isinstance(node, str) else []
