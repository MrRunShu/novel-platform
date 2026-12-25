"""写完一章后的程序检查：只给作者提示，不阻断、不自动重写。
字数只显示；"不发的东西"靠关键词在正文里出现与否提示可能越界，不下判断；
每一章再让模型判断一次有没有写到计划章末（最后一章的计划章末就是卡的终点）。
"""

import logging
import re

from novel_platform.errors import AgentOutputError, NovelPlatformError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_check
from novel_platform.storage import chapterstore

_log = logging.getLogger(__name__)

HARD_LIMIT = 3000  # 一章的汉字数硬上限；超过就自动压缩一次
_HAN = re.compile(r"[㐀-䶿一-鿿]")  # CJK 统一表意文字和扩展 A


def han_count(text: str) -> int:
    """汉字数：不数标点、数字、字母、空白。"""
    return len(_HAN.findall(text))


def compress_if_over(model, title: str, body: str, *, block: str) -> tuple[str, str, bool]:
    """(标题, 正文, 是否仍超限)。没超限原样返回。超限就让模型压缩一次，不再压第二次。
    压缩失败、回复是空的、压缩后汉字反而更多：保留原稿，只记日志，不能让写好的章变成"写章出错"。
    回复没有标题行就沿用原标题。"""
    if han_count(body) <= HARD_LIMIT:
        return title, body, False
    try:
        new_title, new_body = ask(
            model, "chapter_compress", chapterstore.chapter_text(title, body), _parse_compressed, block=block
        )
    except NovelPlatformError:
        _log.warning("压缩超长章失败，保留第一版", exc_info=True)
        return title, body, True
    if han_count(new_body) > han_count(body):
        _log.warning("压缩后的汉字反而更多，保留第一版")
        return title, body, True
    return new_title or title, new_body, han_count(new_body) > HARD_LIMIT


def _parse_compressed(reply: str) -> tuple[str, str]:
    new_title, new_body = chapterstore.parse_chapter_text(reply.strip())
    if not new_body.strip():
        raise AgentOutputError("压缩后的正文是空的")
    return new_title.strip(), new_body.strip()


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
    """(有没有写到计划章末, 一句话)。模型调用失败不影响这一章：什么也没判断出来。"""
    try:
        result = ask(
            model,
            "chapter_check",
            f"## 计划章末\n{plan_end}\n\n## 这一章的正文\n{text}",
            parse_check,
            block=block,
        )
    except NovelPlatformError:
        _log.warning("检查章末失败", exc_info=True)
        return None, ""
    return result["reached"], result["note"]


def check_chapter(model, *, text: str, bundle: dict, plan_end: str, block: str = "") -> dict:
    """{words, withheld_hits, reached, note}。bundle 是开写时存下的快照（拿它对照，不事后重新拼）；
    reached 对每一章都判断一次：model 是 None（开关关了）或这一章没有计划章末时不调，reached 是 None。"""
    reached, note = (None, "")
    if model is not None and plan_end.strip():
        reached, note = _reached(model, text, plan_end, block)
    return {
        "words": len(text),
        "withheld_hits": _withheld_hits(text, bundle["withheld"]),
        "reached": reached,
        "note": note,
    }
