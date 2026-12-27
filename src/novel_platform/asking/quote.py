"""在作者的原话里找一段：比的时候不看标点和空白，取回来的还是他原来的字。"""

import re

from novel_platform.storage.mdsections import bare, original, spans

__all__ = ["left_out", "original", "says_nothing"]

_CLAUSE = re.compile(r"[^，,。.！!？?；;、…\n]+")
_FILLER = {"还有", "然后", "对了", "不过", "但是", "而且", "所以", "哈哈", "好吧", "那个", "就是", "其实", "另外"}
_JUST_GO = {"开始", "开始吧", "继续", "继续吧", "接着", "接着来", "接着做", "下一步", "往下", "往下走"}
_REST_OF_CLAUSE = 4  # 半句已经归了类，剩下的字少于这么多，多半是「开头是」「吧」


def says_nothing(text: str) -> bool:
    """「开始」「继续」这种只是叫我们往下走的话，不是他对这本书的要求。"""
    return bare(text).lower() in _JUST_GO


def left_out(text: str, quotes: list[str]) -> list[str]:
    """哪一段都没引到的话，按小句取，连着的算一段。说了两遍的只要引过一遍就不算漏。"""
    covered = {i for q in quotes for start, end in spans(q, text) for i in range(start, end)}
    missed: list[tuple[int, int]] = []
    adjacent = False
    for clause in _CLAUSE.finditer(text):
        chars = [i for i in range(*clause.span()) if text[i].isalnum()]
        free = "".join(" " if i in covered else text[i] for i in chars)
        if any(i in covered for i in chars):
            skip = max(map(len, free.split()), default=0) < _REST_OF_CLAUSE
        else:
            skip = len(free) < 2 or free in _FILLER
        if skip:
            adjacent = False
            continue
        start = missed.pop()[0] if adjacent else clause.start()
        missed.append((start, clause.end()))
        adjacent = True
    return [text[start:end].strip() for start, end in missed]
