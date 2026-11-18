"""写完一章后的程序检查：只给作者提示，不阻断、不自动重写。
字数只显示；"不发的东西"靠关键词在正文里出现与否提示可能越界，不下判断；
最后一章再让模型判断一次有没有写到这张卡的终点。
"""

import logging

from novel_platform.errors import NovelPlatformError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_check

_log = logging.getLogger(__name__)


def _withheld_hits(text: str, withheld: list[dict]) -> list[dict]:
    """正文里出现了关键词的"不发的东西"：[{name, keywords: 命中的词}]。
    人物、设定类没写关键词时，名字本身就是关键词。"""
    hits = []
    for item in withheld:
        found = [k for k in (item["keywords"] or [item["name"]]) if k and k in text]
        if found:
            hits.append({"name": item["name"], "keywords": found})
    return hits


def _reached(model, text: str, plan_end: str, block: str) -> tuple[bool | None, str]:
    """(有没有写到终点, 一句话)。模型调用失败不影响这一章：什么也没判断出来。"""
    try:
        result = ask(
            model,
            "chapter_check",
            f"## 这张卡该写到哪\n{plan_end}\n\n## 这一章的正文\n{text}",
            parse_check,
            block=block,
        )
    except NovelPlatformError:
        _log.warning("检查终点失败", exc_info=True)
        return None, ""
    return result["reached"], result["note"]


def check_chapter(model, *, text: str, bundle: dict, plan_end: str, is_last: bool, block: str = "") -> dict:
    """{words, withheld_hits, reached, note}。bundle 是开写时存下的快照（拿它对照，不事后重新拼）；
    reached 只在最后一章、且 model 不是 None 时才调一次模型，其余是 None（model 传 None 表示这个检查被关掉了）。"""
    reached, note = (None, "")
    if is_last and model is not None:
        reached, note = _reached(model, text, plan_end, block)
    return {
        "words": len(text),
        "withheld_hits": _withheld_hits(text, bundle["withheld"]),
        "reached": reached,
        "note": note,
    }
