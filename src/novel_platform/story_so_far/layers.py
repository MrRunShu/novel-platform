"""前情由哪些段组成：最近的一章一段，再往前一个阶段一小段，更早的几段并一段，一层一层往上。

怎么分段只看前面的章，不看站在哪一章：多写一章，已经分好的段不变，缩过的就都还能用。
"""

import logging
from collections.abc import Callable, Container
from dataclasses import dataclass
from functools import partial
from itertools import groupby
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.llm.context import clipped
from novel_platform.stopping import Stopped
from novel_platform.storage import chapterstore, novels, route, timeline
from novel_platform.storage.timeline import Moment
from novel_platform.story_so_far import notes
from novel_platform.story_so_far.shrink import Shrinker

# 这几个数，除了写明的，都没实测过，看效果再调
LIMIT = 3000  # 全部加起来大约多少字
RECENT = 10  # 最近几章一定一章一段
_BLOCK = 10  # 一小段最多几章
_FAN = 5  # 满几段就并成一段
# 第一层、第二层、再往上，一段写多少字。这一个实测过（一本真书 100 章、30 道剧情题，2026-12-28）：
# 原来是 200、250、300，答得出 21% 的要点，改成这样是 36%
_SIZES = (250, 700, 1000)
_NEAR = 2  # 为了不超长再往一起并时，缩过的里最近的几段不动
_FEW = 6  # 没缩成时，每一章至少留几个字
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Segment:
    """挨着的几章。first、last 是全书第几章；level 是第几层，0 是单独一章，用的是现成的概述。
    made 为假的是没缩成，用各章的概述截短了顶着。"""

    chapter_ids: tuple[str, ...]
    first: int
    last: int
    level: int
    text: str
    made: bool = True

    def shown(self) -> str:
        return f"第 {self.first if self.first == self.last else f'{self.first}～{self.last}'} 章：{self.text}"


@dataclass(frozen=True)
class Recap:
    """segments 从第一章到最近一章，不断档，不重叠。"""

    segments: tuple[Segment, ...] = ()

    @property
    def one_by_one(self) -> set[str]:
        """单独讲的是哪几章（id）。"""
        return {x.chapter_ids[0] for x in self.segments if x.level == 0}

    def text(self, without: Container[str] = ()) -> str:
        """给模型看的。without 是别处已经讲了的章：单独讲的里去掉它们，并在一起讲的不动。"""
        return "\n".join(x.shown() for x in self.segments if x.level or x.chapter_ids[0] not in without)


def read(
    root: Path,
    novel_id: str,
    moment: Moment,
    model: BaseChatModel,
    tell: Callable[[int, int], None] | None = None,
    failed: set[str] | None = None,
) -> Recap:
    """到 moment（timeline 的 before_chapter、after_chapter、before_card）为止的前情。缩过的直接用，没有的当场让 model 缩，
    每次动手前叫一声 tell(第几段, 一共几段)。
    failed 是同一件活里几次都传的同一个集合：这件活里没缩成过的记在里面，不再为它花钱；换一件活会再试，那时可能换了模型。
    缩不成的截短了顶着，不抛错；只有被叫停照样往外抛。"""
    try:
        return _read(root, novel_id, moment, model, tell, failed)
    except Stopped:
        raise
    except Exception:
        _log.warning("前情没有拼成，这次不给", exc_info=True)
        return Recap()


def _read(root: Path, novel_id: str, moment: Moment, model: BaseChatModel, tell, failed) -> Recap:
    chapters = [*timeline.written_until(root, novel_id, moment)][::-1]
    numbers = timeline.chapter_numbers(root, novel_id)
    single = [_single(x, numbers.get(x["id"], x["position"])) for x in chapters]
    blocks = _blocks(root, novel_id, chapters)
    while blocks and sum(map(len, blocks)) > len(chapters) - RECENT:
        blocks.pop()
    if not blocks:
        return Recap(tuple(single))
    folded = [x for block in blocks for x in block]
    told = notes.read(root, novel_id, moment, folded)
    shrink = Shrinker(novels.novel_dir(root, novel_id), model, _count(len(blocks)), tell, failed)
    merged = partial(_merged, shrink, {x.chapter_ids[0]: x.text for x in single})
    first, rest = [], single
    for block in blocks:
        mine, rest = rest[: len(block)], rest[len(block) :]
        first.append(merged(mine, 1, [told[x["id"]] for x in block]))
    out = Recap((*_fitted(merged, _layered(merged, first), sum(len(x.text) for x in rest)), *rest))
    shrink.tidy()
    return out


def _single(chapter: dict, no: int) -> Segment:
    said = chapter["summary"].strip()
    if not said:  # 作者自己写的、更新没做成的章
        said = f"（没有概述，开头是）{clipped(''.join(chapter['body'].split()), chapterstore.CHAPTER_SUMMARY_MAX)}"
    return Segment((chapter["id"],), no, no, 0, said)


def _blocks(root: Path, novel_id: str, chapters: list[dict]) -> list[list[dict]]:
    """第一层怎么分：一个阶段一份，太长的切开；不跨故事卡。最后一份可能还没满。"""
    stage_of = {}
    with novels.session(root, novel_id) as s:
        for card_id in dict.fromkeys(x["card_id"] for x in chapters):
            stage_of |= {x["id"]: x["stage_id"] for x in route.look(s, card_id).chapters}
    runs = [list(run) for _, run in groupby(chapters, key=lambda x: (x["card_id"], stage_of.get(x["id"])))]
    return [run[i : i + _BLOCK] for run in runs for i in range(0, len(run), _BLOCK)]


def _layered(merged: Callable[..., Segment], layer: list[Segment]) -> list[Segment]:
    """满 _FAN 段就并成上一层的一段，从最早的数起；没满的留在原来那一层。"""
    left, level = [], 1
    while len(layer) >= _FAN:
        full, level = len(layer) - len(layer) % _FAN, level + 1
        left = layer[full:] + left
        layer = [merged(layer[i : i + _FAN], level) for i in range(0, full, _FAN)]
    return layer + left


def _count(blocks: int) -> int:
    """最多要缩几段：各层的，加上为了不超长再并的一段。"""
    total = 1
    while blocks:
        total, blocks = total + blocks, blocks // _FAN
    return total


def _fitted(merged: Callable[..., Segment], folded: list[Segment], others: int) -> list[Segment]:
    """加上别的 others 字还超长，就把最远的几段并成一段，够了就不再多并。"""
    over = others + sum(len(x.text) for x in folded) - LIMIT
    most = len(folded) - _NEAR
    if over <= 0 or most < 2:
        return folded
    level = folded[0].level + 1
    enough = (n for n in range(2, most) if sum(len(x.text) for x in folded[:n]) - _size(level) >= over)
    n = next(enough, most)
    return [merged(folded[:n], level), *folded[n:]]


def _size(level: int) -> int:
    return _SIZES[min(level, len(_SIZES)) - 1]


def _merged(
    shrink: Shrinker, said: dict[str, str], parts: list[Segment], level: int, told: list[str] | None = None
) -> Segment:
    """told 是给模型看的材料，不给就是下面各段的文字。下面有没缩成的，这一段也先不缩：缩了，下次补上它又要重来。
    said 是每一章的概述 {章 id: 概述}，没缩成时从它截。"""
    size, chapter_ids = _size(level), tuple(i for x in parts for i in x.chapter_ids)
    where = chapter_ids, parts[0].first, parts[-1].last, level
    told = told or [x.text for x in parts]
    if not all(x.made for x in parts):
        text = None
    elif sum(map(len, told)) <= size:  # 本来就这么短，问模型只会丢东西
        text = "".join(_sentence(line) for x in told for line in x.splitlines() if line.strip())
    else:
        text = shrink(told, size)
    if text is None:
        most = max(size // len(chapter_ids), _FEW)
        return Segment(*where, "".join(_sentence(clipped(said[i], most)) for i in chapter_ids), made=False)
    return Segment(*where, text)


def _sentence(line: str) -> str:
    """接在一起时看得出到哪里断。"""
    line = line.strip().removeprefix("- ")
    return line if line.endswith(("。", "！", "？", "…", "”")) else f"{line}。"
