"""搜前文：故事里排在这一章前面、已经写完的章，切成块，挑出和问的几句话意思最像的几块。

上一章不搜：写和查的时候本来就给它的全文。
前文只是帮忙：按意思搜不成就按原词，都不成就是没找到，不让写章和检查跟着失败；只有被叫停照样往外抛。
"""

import logging
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import islice
from pathlib import Path
from typing import TypedDict

import numpy as np

from novel_platform.recall import chunks, keywords, vectors
from novel_platform.stopping import Stopped
from novel_platform.storage import chapterstore, mdsections, novels, timeline
from novel_platform.storage.files import read_text

# 实测过（一本书 100 章、30 题，2026-12-28）：几句短问话轮流挑，给 8 块，九成的题至少找到一处；再掺上按原词的一路反而变差
MAX_FOUND = 8  # 最多给几块
PER_CHAPTER = 2  # 同一章最多几块
IN_ONE = 4  # 只翻一章时最多给几块，没实测过
_log = logging.getLogger(__name__)


class Passage(TypedDict):
    """前文里的一块原文。原样存进章的写章过程，所以是字典。"""

    chapter_id: str
    chapter_no: int
    title: str
    nth: int  # 那一章的第几块，从 0 数
    text: str


def find(root: Path, novel_id: str, chapter_id: str, queries: list[str], only: int = 0) -> list[Passage]:
    """和 queries 相关的几块前文，按故事的先后。queries 多长都行，长的自己切开，每一块各搜各的。
    only 是只翻全书第几章，0 是前面都找。"""

    def search() -> list[Passage]:
        asked = [x for query in queries for x in chunks.split(query)]
        pool = [x for x in _pool(root, novel_id, chapter_id) if only in (0, x["chapter_no"])] if asked else []
        most = (IN_ONE, IN_ONE) if only else (MAX_FOUND, PER_CHAPTER)
        return [pool[i] for i in _best(root, novel_id, asked, pool, *most)] if pool else []

    return _or_nothing(search)


def still_before(root: Path, novel_id: str, chapter_id: str, passages: list[Passage]) -> list[Passage]:
    """以前搜到的里现在还排在这一章前面的，章号、章名、先后照现在的。那一章的字后来改过的也留着。"""

    def check() -> list[Passage]:
        last, earlier = timeline.written_before(root, novel_id, chapter_id)
        numbers = timeline.chapter_numbers(root, novel_id)
        now = {x["id"]: _source(x, numbers) for x in filter(None, [last, *earlier])}
        kept = [Passage(**{**x, **now[x["chapter_id"]]}) for x in passages if x["chapter_id"] in now]
        return sorted(kept, key=place)

    return _or_nothing(check) if passages else []


def place(passage: Passage) -> tuple[int, int]:
    """在故事里的先后，排序用。"""
    return passage["chapter_no"], passage["nth"]


def searchable(root: Path, novel_id: str, chapter_id: str, only: int = 0) -> bool:
    """这一章前面有没有可搜的章：要花钱准备问话的，先问这个。only 是问全书第几章在不在里面，0 是随便哪一章。"""

    def found() -> list[dict]:
        _, earlier = timeline.written_before(root, novel_id, chapter_id)
        numbers = timeline.chapter_numbers(root, novel_id) if only else {}
        return list(islice((x for x in earlier if numbers.get(x["id"], 0) == only), 1))

    return bool(_or_nothing(found))


def _or_nothing(act: Callable[[], list]) -> list:
    try:
        return act()
    except Stopped:
        raise
    except Exception:
        _log.warning("搜前文时出了意外，这次不给前文", exc_info=True)
        return []


def render(passages: list[Passage]) -> str:
    return "\n\n".join(f"### 第 {x['chapter_no']} 章 {x['title']}\n{x['text']}" for x in passages)


def _pool(root: Path, novel_id: str, chapter_id: str) -> list[Passage]:
    _, earlier = timeline.written_before(root, novel_id, chapter_id)
    numbers = timeline.chapter_numbers(root, novel_id)
    return [
        Passage(**_source(x, numbers), nth=nth, text=text)
        for x in reversed(list(earlier))
        for nth, text in enumerate(chunks.split(x["body"]))
    ]


def _source(chapter: dict, numbers: dict[str, int]) -> dict:
    no = numbers.get(chapter["id"], chapter["position"])
    return {"chapter_id": chapter["id"], "chapter_no": no, "title": chapter["title"]}


def _best(root: Path, novel_id: str, asked: list[str], pool: list[Passage], most: int, per_chapter: int) -> list[int]:
    """挑中的是 pool 里的第几块，从前到后。几句话轮流，各拿自己最像的、还能拿的下一块：一句话占不满全部，要紧的几件事都找得到。"""
    waiting = [_ranked(row) for row in _scores(root, novel_id, asked, [x["text"] for x in pool])]
    chosen, taken = [], Counter()
    while waiting:
        for mine in list(waiting):
            if len(chosen) == most:
                return sorted(chosen)
            free = (i for i in mine if i not in chosen and taken[pool[i]["chapter_id"]] < per_chapter)
            if (i := next(free, None)) is None:
                waiting.remove(mine)
                continue
            chosen.append(i)
            taken[pool[i]["chapter_id"]] += 1
    return sorted(chosen)


def _scores(root: Path, novel_id: str, asked: list[str], texts: list[str]) -> np.ndarray:
    try:
        return vectors.scores(novels.novel_dir(root, novel_id), asked, texts, lambda: _every_chunk(root, novel_id))
    except Stopped:
        raise
    except Exception as exc:
        _log.warning("按意思搜不了前文，这次按原词搜：%s", exc)
        return keywords.scores(asked, texts)


def _ranked(scores: np.ndarray) -> Iterator[int]:
    """从最像的往下排，一点都对不上的不要。"""
    return (i for i in np.argsort(-scores, kind="stable").tolist() if scores[i] > 0)


def _every_chunk(root: Path, novel_id: str) -> Iterator[str]:
    for file in chapterstore.chapter_files(root, novel_id):
        yield from chunks.split(mdsections.parse_chapter_text(read_text(file))[1])
