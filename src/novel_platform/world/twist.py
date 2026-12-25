"""特化：想出和别人不一样的那一处，先替作者筛一遍，选定后把整套设定改顺。"""

from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.skills import library as skill_library
from novel_platform.skills import retrieve
from novel_platform.world import sheet
from novel_platform.world.build import BLOCK
from novel_platform.world.sheet import Op, PowerSystem, Reply, Sheet

_SKILLS = 3
_ENOUGH = 2  # 筛完剩不到这么多个，就带着原因再想一次


class Idea(Reply):
    name: str = Field(min_length=1)
    one: str = Field(min_length=1)
    play: str = Field(min_length=1)
    cost: str = Field(min_length=1)
    size: Literal["small", "big"]


class _Ideas(Reply):
    ideas: list[Idea] = Field(min_length=1)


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
    only_small: bool = False,
) -> tuple[list[Idea], str]:
    """想几个点子，返回 (筛过的，最推荐的排第一；为什么推荐它)。refused 是作者不要的。only_small：推卡时用，世界的根已经不能动。
    怎么想都筛不过时是空的。"""
    query = retrieve.make_query("给网络小说想一个新鲜的点子", fields=[("这本书", background)])
    skills = skill_library.render(retrieve.find(query)[:_SKILLS])
    material = f"{background}\n\n## 现在的世界\n{world}"
    if skills:
        material = f"## 可用的写作技巧\n{skills}\n\n{material}"
    if only_small:
        material += "\n\n## 大小\n世界已经定了，只给 small。"
    bad, good, why = [f"{x}（作者不要）" for x in refused], [], ""
    for _ in range(2):
        text = material + (f"\n\n## 不行的\n{_listed(bad)}" if bad else "")
        ideas = ask(writer, "twist_ideas", text, lambda r: _parse_ideas(r, only_small), format_retries=1, block=BLOCK)
        numbered = {f"i{n}": idea for n, idea in enumerate(ideas, 1)}
        review = _review(reviewer, background, numbered)
        passed = {v.id for v in review.verdicts if v.ok}
        good = [*(numbered[i] for i in sorted(passed, key=lambda i: i != review.best)), *good]
        why = review.best_why or why
        if len(good) >= _ENOUGH:
            break
        bad += [f"{numbered[v.id].one}（{v.why}）" for v in review.verdicts if not v.ok]
    return good, why


def _parse_ideas(reply: str, only_small: bool) -> list[Idea]:
    ideas = validate(_Ideas, extract_json(reply), "点子").ideas
    if only_small and any(x.size == "big" for x in ideas):
        raise AgentOutputError("只要 small 的")
    return ideas


def _review(reviewer: BaseChatModel, background: str, ideas: dict[str, Idea]) -> _Review:
    def parse(reply: str) -> _Review:
        review = validate(_Review, extract_json(reply), "筛点子的回复")
        if sorted(v.id for v in review.verdicts) != sorted(ideas):
            raise AgentOutputError(f"{'、'.join(ideas)} 每个都要有一个结论，编号照抄")
        if any(v.ok for v in review.verdicts) and not any(v.ok and v.id == review.best for v in review.verdicts):
            raise AgentOutputError("best 要写一个 ok 为 true 的编号")
        return review

    listed = "\n".join(f"- {no}（{x.size}）：{x.name}。{x.one}{x.play}；代价：{x.cost}" for no, x in ideas.items())
    return ask(reviewer, "idea_review", f"{background}\n\n## 点子\n{listed}", parse, format_retries=1, block=BLOCK)


def _listed(lines: list[str]) -> str:
    return "\n".join(f"- {line}" for line in lines)


# ---- 改条目 ----


class _Rewrite(Reply):
    size: Literal["small", "big"]
    ops: list[Op] = Field([])
    same: list[str] = Field([])
    systems: list[PowerSystem] = Field([])


def rewrite(model: BaseChatModel, background: str, now: Sheet, changes: list[str], size: str) -> dict:
    """把 changes（作者定下的几处改动）落到设定里，返回 {ops, systems}，ops 交给 sheet.apply。
    size 是 small、big，或空（作者自己说的点子，由模型判断）。大改动漏看了一条就重问。"""

    def parse(reply: str) -> dict:
        got = validate(_Rewrite, extract_json(reply), "改设定的回复")
        if size and got.size != size:
            raise AgentOutputError(f"size 写 {size}")
        ops = now.resolve(got.ops)
        moved = {op.id for op in got.ops if op.id}
        if both := moved & set(got.same):
            raise AgentOutputError(f"这几条既在 ops 又在 same 里：{'、'.join(sorted(both))}")
        if got.size == "big" and (missed := [no for no in now.entries if no not in moved and no not in got.same]):
            raise AgentOutputError(f"这几条还没看过，改了的写进 ops，不用改的写进 same：{'、'.join(missed)}")
        if not (ops or got.systems):
            raise AgentOutputError("一处都没改，改动没有落到设定里")
        return {"ops": ops, "systems": sheet.check_systems(got.systems)}

    text = "\n\n".join(
        (
            background,
            f"## 现在的设定\n{now.text()}",
            f"## 类别\n{'、'.join(now.kinds)}",
            f"## 作者定了要改的\n{_listed(changes)}",
            f"## 改多大\n{size or '由你判断'}",
        )
    )
    return ask(model, "world_rewrite", text, parse, format_retries=1, block=BLOCK)
