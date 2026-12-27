"""这一章写什么：给三条建议，作者挑、改、自己写。

草稿的 body：{ideas: [Idea], turn: 阶段卡上头一个还没写的转折点，没有是空串, given: [前几批提过、没要的那几句]}
Idea：{text, kinds, viewpoint, why, uses: [引用], advance, ends_stage}。第几条从 1 数。
"""

import re
from functools import partial
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from pydantic import Field, StrictBool, StrictInt, model_validator

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import load_prompt
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_reply
from novel_platform.outline import drafting, make, material, turning
from novel_platform.outline.drafting import Answer, opinions, read_answer
from novel_platform.storage import changes, drafts, novels, refs, route
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.mdsections import bare
from novel_platform.storage.route_cells import OTHERS_VIEW, POINT_KINDS, PointKind

if TYPE_CHECKING:
    from novel_platform.service import Service

_COUNT = 3
_ONLY = re.compile(r"只(?:要|想要|想看|写|提|来)[^，。；！？,;!?\n]*")


class _Idea(Reply):
    text: NonEmptyStr = Field(alias="写什么")
    kinds: list[PointKind] = Field(alias="类型", min_length=1)
    viewpoint: str = Field("", alias="谁的视角")
    why: str = Field("", alias="理由")
    uses: list[str] = Field([], alias="用上")
    advance: StrictBool = Field(False, alias="走一步")
    ends_stage: StrictBool = Field(False, alias="阶段完了")

    @model_validator(mode="after")
    def _says_whose_view(self) -> "_Idea":
        if OTHERS_VIEW not in self.kinds:
            self.viewpoint = ""
        elif not self.viewpoint.strip():
            raise ValueError("选了他人视角，要写明是谁的视角")
        return self


class _Ideas(Reply):
    ideas: list[_Idea] = Field(alias="建议")


class Picked(Answer):
    """挑的一条。text 是他改过的字，没改不给。"""

    n: StrictInt = Field(ge=1)
    text: fields.Sentence | None = None


class _Keep(Answer):
    keep: list[Picked] = Field(title="留着的几条")


class _Chosen(Answer):
    picked: list[Picked] = Field([], title="挑的几条")
    own: fields.Text = Field("", title="自己写的")
    turn: StrictBool = Field(False, title="这一章写转折点")
    goal: fields.Sentence | None = Field(None, title="阶段目标")


# ---- 起草 ----


def draft(service: "Service", novel_id: str, card_id: str, wish: str = "", keep: list[dict] = ()) -> dict:
    """提三条建议，返回这件活。摆着一份就是换一批：keep 是作者勾上留着的几条 [{n, text 改过才给}]，只换别的。"""
    with novels.session(service.root, novel_id) as s:
        stage = drafting.open_stage(s, card_id)
        old = drafts.of_card(s, card_id)
        old = old if old and old["kind"] == drafts.CHAPTER else None
    batch = old["body"]["ideas"] if old else []
    kept = _pick(batch, read_answer(_Keep, {"keep": list(keep)}).keep)
    if len(kept) == _COUNT:
        raise InvalidInput("三条都留着了，没有要换的")
    given = [*(old["body"]["given"] if old else []), *(x["text"] for n, x in enumerate(batch, 1) if n not in kept)]
    said, turn = opinions(old["said"] if old else [], wish), drafting.next_turn(stage)

    def think(model: BaseChatModel) -> dict:
        m = material.read(service.root, novel_id, card_id)
        new = iter(_ask(model, m, list(kept.values()), given, said, wish))
        ideas = [kept.get(n) or next(new) for n in range(1, _COUNT + 1)]
        return {"ideas": ideas, "turn": turn["text"] if turn else "", "given": given}

    again = {"act": drafts.CHAPTER, "given": {"wish": wish, "keep": list(keep)}}
    label = "想这一章写什么"
    return drafting.start(
        service, novel_id, card_id, drafts.CHAPTER, label, think, said=said, stage_id=stage["id"], again=again
    )


def _pick(ideas: list[dict], picked: list[Picked]) -> dict[int, dict]:
    """{第几条: 那一条，字换成他改过的}，照他给的先后。"""
    if any(x.n > len(ideas) for x in picked):
        raise InvalidInput("没有这一条建议")
    return {x.n: {**ideas[x.n - 1], **({"text": x.text} if x.text else {})} for x in picked}


def _ask(
    model: BaseChatModel, m: material.Material, kept: list[dict], given: list[str], said: list[str], wish: str
) -> list[dict]:
    count, taken = _COUNT - len(kept), {bare(x) for x in [*given, *(x["text"] for x in kept)]}
    used = any(m.waiting.intersection(x["uses"]) for x in kept)
    asked = False
    text = joined(
        m.text,
        section("已经提过的", "\n".join(f"- {x}" for x in given)),
        section("已经定了的", "\n".join(f"- {x['text']}" for x in kept)),
        section("这次要几条", f"「已经定了的」留着，只补 {count} 条。" if kept else ""),
        section("作者的意见", "\n".join(f"- {x}" for x in said)),
    )

    def parse(reply: str, last: bool = False) -> list[dict]:
        nonlocal asked
        found = read_reply(_Ideas, reply, "建议").ideas
        if len(found) != count:
            raise AgentOutputError(f"这次要正好 {count} 条建议")
        if again := [x.text for x in found if bare(x.text) in taken]:
            raise AgentOutputError(f"「{again[0]}」已经提过了，换别的")
        ideas = [{**x.model_dump(), "uses": m.refs(x.uses)} for x in found]
        if m.waiting and not (used or asked or last or any(m.waiting.intersection(x["uses"]) for x in ideas)):
            asked = True
            raise AgentOutputError("至少一条要用上没收的伏笔或好久没出场的人，在「用上」里写它的编号")
        return ideas

    system = f"{load_prompt('chapter_ideas').strip()}\n\n{_how_to_think(wish)}"
    # 问到最后一次还没用上的也收下：建议本身是好的，作者能自己换
    return drafting.question(model, "chapter_ideas", m, text, parse, system=system, lenient=partial(parse, last=True))


def _how_to_think(wish: str) -> str:
    """几种小事各怎么想。作者说了只要哪几种（「只要日常」），就只给那几种的。"""
    only = [x for x in POINT_KINDS if any(x in said for said in _ONLY.findall(wish))]
    left_out = tuple(f"{x}：" for x in POINT_KINDS if only and x not in only)
    return "\n".join(x for x in load_prompt("chapter_kinds").splitlines() if not x.startswith(left_out))


# ---- 定下来 ----


def settle(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    """作者挑好了。answer 是 {picked: [{n, text 改过才给}], own 自己写的, turn 这一章写转折点, goal 改过的阶段目标}，都能不给。
    写转折点的，先去问他怎么选，返回 {job}；不写的，建好这一章、马上写，返回见 make.make_chapter。"""
    x = read_answer(_Chosen, answer)
    points = list(_pick(found["body"]["ideas"], x.picked).values())
    if x.own:
        points.append({"text": x.own, "kinds": [], "viewpoint": "", "uses": [], "advance": False, "ends_stage": False})
    if not x.turn:
        if not points:
            raise InvalidInput("先挑一条，或者自己写一句")
        return make.make_chapter(service, novel_id, found, points, goal=x.goal) | {"said": _texts(points)}
    if x.goal:
        target = refs.card_ref(found["card_id"])
        with changes.editing(service.root, novel_id, by_author=True, summary="改了阶段目标", target=target) as (s, _):
            route.edit_stage(s, found["stage_id"], {"goal": x.goal}, route.USER)
    job = turning.draft(service, novel_id, found["card_id"], points=points)
    return {"job": job, "said": "；".join(filter(None, ["写转折点", _texts(points)]))}


def _texts(points: list[dict]) -> str:
    return "；".join(x["text"] for x in points)


def told(body: dict, names: dict[str, str]) -> str:
    """这份草稿写给模型看。"""
    lines = []
    for n, x in enumerate(body["ideas"], 1):
        uses = "、".join(names[ref] for ref in x["uses"] if ref in names)
        lines.append(f"{n}. （{'、'.join(x['kinds'])}）{x['text']}" + (f"（用上：{uses}）" if uses else ""))
    return "\n".join([*lines, *([f"也可以写转折点：{body['turn']}"] if body["turn"] else [])])
