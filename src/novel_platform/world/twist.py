"""特化：想出和别人不一样的那一处，先替作者筛一遍，选定后把整套设定改顺。"""

import logging
import re
from functools import partial
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import bulleted, joined
from novel_platform.llm.parsing import Reply, read_reply, validate
from novel_platform.skills import library as skill_library
from novel_platform.skills import retrieve
from novel_platform.storage.book_style import Style
from novel_platform.userskills.offer import Offer
from novel_platform.world import sheet
from novel_platform.world.build import BLOCK, create, need_style
from novel_platform.world.sheet import Op, PowerSystem, Sheet

_log = logging.getLogger(__name__)
_SKILLS = 3
_ENOUGH = 2  # 筛完剩不到这么多个，就带着原因再想一次


class Idea(Reply):
    name: str = Field(min_length=1)
    one: str = Field(min_length=1)
    play: str = Field(min_length=1)
    cost: str = ""  # 只有白得来、什么都难不住他的能力才有
    size: Literal["small", "big"]

    def told(self) -> str:
        return with_cost(self.one, self.cost)


def with_cost(what: str, cost: str) -> str:
    """给作者看的一句，有代价的另起一句。"""
    if not cost:
        return what
    return f"{what}{'' if what.endswith(('。', '！', '？', '…', '”', '」')) else '。'}代价：{cost}"


class _Ideas(Reply):
    ideas: list[Idea] = Field(min_length=1)
    style: Style | None = None


class _Verdict(Reply):
    id: str
    ok: bool
    why: str = ""


class _Review(Reply):
    verdicts: list[_Verdict]
    best: str = ""
    best_why: str = ""


def think(
    writer: BaseChatModel,
    reviewer: BaseChatModel,
    background: str,
    world: str,
    *,
    refused: list[str] = (),
    with_style: bool = False,
    offer: Offer,
) -> tuple[list[Idea], str, Style | None]:
    """想几个点子，返回 (筛过的，最推荐的排第一；为什么推荐它；写法)。with_style：顺带猜这本书的写法，不要就是 None。refused 是作者不要的。怎么想都筛不过时是空的。"""
    query = retrieve.make_query("给网络小说想一个新鲜的点子", fields=[("这本书", background)])
    skills = skill_library.render(retrieve.find(query)[:_SKILLS])
    material = f"{background}\n\n## 现在的世界\n{world}"
    if skills:
        material = f"## 可用的写作技巧\n{skills}\n\n{material}"
    if with_style:
        material += "\n\n" + load_prompt("book_style")

    def parse(reply: str) -> _Ideas:
        found = read_reply(_Ideas, reply, "点子")
        need_style(found.style, wanted=with_style)
        return found

    bad, good, why, style = [f"{x}（作者不要）" for x in refused], [], "", None
    for _ in range(2):
        text = material + (f"\n\n## 不行的\n{bulleted(bad)}" if bad else "")
        found = create(writer, "twist_ideas", text, parse, offer)
        style = style or found.style
        numbered = {f"i{n}": idea for n, idea in enumerate(found.ideas, 1)}
        review = _review(reviewer, background, numbered, offer)
        passed = {v.id for v in review.verdicts if v.ok}
        good = [*(numbered[i] for i in sorted(passed, key=lambda i: i != review.best)), *good]
        why = _by_name(review.best_why, numbered) or why
        if len(good) >= _ENOUGH:
            break
        bad += [f"{numbered[v.id].one}（{v.why}）" for v in review.verdicts if not v.ok]
    return good, why, style if with_style else None


def _by_name(why: str, ideas: dict[str, Idea]) -> str:
    """作者没见过编号，换成点子的名字。"""
    return re.sub(
        r"(?<![A-Za-z0-9])i\d+(?![A-Za-z0-9])", lambda m: f"「{ideas[m[0]].name}」" if m[0] in ideas else m[0], why
    )


def _review(reviewer: BaseChatModel, background: str, ideas: dict[str, Idea], offer: Offer) -> _Review:
    def parse(reply: str) -> _Review:
        review = read_reply(_Review, reply, "筛点子的回复")
        if sorted(v.id for v in review.verdicts) != sorted(ideas):
            raise AgentOutputError(f"{'、'.join(ideas)} 每个都要有一个结论，编号照抄")
        if any(v.ok for v in review.verdicts) and not any(v.ok and v.id == review.best for v in review.verdicts):
            raise AgentOutputError("best 要写一个 ok 为 true 的编号")
        return review

    listed = "\n".join(f"- {no}（{x.size}）：{x.name}。{with_cost(x.one + x.play, x.cost)}" for no, x in ideas.items())
    text = f"{background}\n\n## 点子\n{listed}"
    return ask(reviewer, "idea_review", text, parse, format_retries=1, block=BLOCK, offer=offer)


# ---- 改条目 ----


class _Rewrite(Reply):
    ops: list[Any] = Field([])
    systems: list[Any] = Field([])
    style: Any = None


def _each(kind: type[Reply], rows: list, *, lenient: bool) -> list:
    """一样一样查。lenient 时写坏的那几样丢掉，别的照收。"""
    good, wrong = [], []
    for row in rows:
        try:
            good.append(validate(kind, row, "其中一处"))
        except AgentOutputError as exc:
            wrong.append(str(exc))
    if wrong and not lenient:
        raise AgentOutputError("；".join(wrong))
    if wrong:
        _log.warning("改设定有几处写坏了，没有收：%s", "；".join(wrong))
    return good


def rewrite(
    model: BaseChatModel,
    background: str,
    now: Sheet,
    changes: list[str],
    size: str,
    wishes: list[str] = (),
    *,
    with_style: bool = False,
    offer: Offer,
) -> dict:
    """把 changes（作者定下的几处改动）落到设定里，返回 {ops, systems, style}，ops 交给 sheet.apply。
    wishes 是他写在「想要」里的：设定里已经有的、和世界无关的不用动，所以只有它们时可以一处都不改。
    size 是 small、big，或空（作者自己说的点子，由模型判断）。with_style：顺带猜这本书的写法，它没写就是 None。"""

    def parse(reply: str, *, lenient: bool) -> dict:
        got = read_reply(_Rewrite, reply, "改设定的回复")
        systems = now.fit_layers(_each(PowerSystem, got.systems, lenient=lenient))
        ops = now.resolve(_each(Op, got.ops, lenient=lenient), systems, lenient=lenient)
        try:
            stored = sheet.check_systems(systems)
        except AgentOutputError as exc:
            if not lenient:
                raise
            _log.warning("力量体系写坏了，没有收：%s", exc)
            stored = []
        if changes and not (ops or stored):
            raise AgentOutputError("一处都没改，改动没有落到设定里")
        try:
            style = validate(Style, got.style, "写法") if got.style else None
        except AgentOutputError:  # 顺带猜的，写坏了就当没猜
            style = None
        return {"ops": ops, "systems": stored, "style": style}

    text = joined(
        background,
        now.about_hero(),
        f"## 现在的设定\n{now.text()}",
        f"## 类别\n{'、'.join(now.kinds)}",
        f"## 作者定了要改的\n{bulleted(changes, '没有')}",
        f"## 作者还想要的\n{bulleted(wishes, '没有')}",
        f"## 改多大\n{size or '由你判断'}",
    )
    if with_style:
        text += "\n\n" + load_prompt("book_style")
    first, last = partial(parse, lenient=False), partial(parse, lenient=True)
    return create(model, "world_rewrite", text, first, offer, lenient=last)
