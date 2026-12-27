"""转折点：写之前先问作者出了什么事、怎么选。

草稿的 body：{what 出了什么事, options: [{text 怎么选, effect 会怎样}], names: [{name, what}] 头一次出现的名字,
             turn 阶段卡上写的那一句, points: [一起写在这一章的几条，形状见 next_chapter 的 Idea]}
"""

from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from pydantic import Field, StrictBool, StrictInt

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many, tell
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.outline import drafting, make, material
from novel_platform.outline.drafting import Answer, opinions, read_answer
from novel_platform.storage import drafts, novels
from novel_platform.storage import setting_fields as fields

if TYPE_CHECKING:
    from novel_platform.service import Service


_LEAST, _MOST = 2, 3  # 给几种选法


class _Way(Reply):
    text: NonEmptyStr = Field(alias="怎么选")
    effect: NonEmptyStr = Field(alias="会怎样")


class _Name(Reply):
    name: NonEmptyStr = Field(alias="名字")
    what: NonEmptyStr = Field(alias="是什么")


class _Turning(Reply):
    what: NonEmptyStr = Field(alias="出了什么事")
    options: Many[_Way] = Field(alias="选法", min_length=1)
    names: Many[_Name] = Field([], alias="名字")


class _Pick(Answer):
    """选的是第几种，从 1 数；字改过才给。"""

    n: StrictInt = Field(ge=1)
    text: fields.Sentence | None = None
    effect: fields.Text | None = None


class _Choice(Answer):
    what: fields.Sentence | None = Field(None, title="出了什么事")
    pick: _Pick | None = Field(None, title="选的哪一种")
    own: fields.Text = Field("", title="自己写的")
    ends_stage: StrictBool | None = Field(None, title="写完这一章，阶段就完了")


def draft(
    service: "Service", novel_id: str, card_id: str, wish: str = "", points: list[dict] | None = None, turn: str = ""
) -> dict:
    """问转折点怎么选，返回这件活。points 是一起写在这一章的几条，turn 是阶段卡上写的那一句；都不给就是照 wish 把摆着的那一份重来。"""
    with novels.session(service.root, novel_id) as s:
        stage = drafting.open_stage(s, card_id)
        old = drafts.of_card(s, card_id)
        old = old if points is None and old and old["kind"] == drafts.TURN else None
    if points is None and old is None:
        raise InvalidInput("先在「这一章写什么」里选上转折点")
    if old:  # 重来的，那一句在阶段卡上改掉了就问现在的
        turn = next((x["text"] for x in stage["turns"] if x["text"] == old["body"]["turn"] and not x["chapter_id"]), "")
        turn = turn or (drafting.next_turn(stage) or {"text": ""})["text"]
        if not turn:
            raise InvalidInput("阶段卡上没有还没写的转折点")
    else:
        drafting.turn_of(stage, turn)
    said, together = opinions(old["said"] if old else [], wish), old["body"]["points"] if old else points

    def parse(reply: str, dropped: list[str] | None) -> dict:
        x = read_loose(_Turning, reply, "转折点", dropped)
        if len(x.options) < _LEAST:
            if dropped is None:
                raise AgentOutputError("选法要给两三种")
            tell(dropped, "另外的选法", "", "只给了一种")
        x.options = x.options[:_MOST]
        return x.model_dump()

    def think(model: BaseChatModel, dropped: list[str]) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("这次写到的转折点", turn),
            section("同一章里还要写的", "\n".join(f"- {x['text']}" for x in together)),
            section("你上次写的，作者想重来", told(old["body"]) if old else ""),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )
        found = drafting.question(model, "turning_point", m, text, parse, dropped)
        return {**found, "turn": turn, "points": together}

    again = {"act": drafts.TURN, "given": {"wish": wish, "points": points, "turn": turn if points is not None else ""}}
    label = "想转折点怎么选"
    return drafting.start(
        service, novel_id, card_id, drafts.TURN, label, think, said=said, stage_id=stage["id"], again=again
    )


def told(body: dict, names: dict[str, str] | None = None) -> str:
    """这份草稿写给模型看。"""
    return "\n".join([body["what"], *(f"{n}. {x['text']}：{x['effect']}" for n, x in enumerate(body["options"], 1))])


def settle(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    """作者选好了：answer 是 {what 改过才给, pick: {n, text、effect 改过才给}, own 自己写的一种，写了就用它，
    ends_stage 写完这一章阶段就完了，勾过、去掉过才给}。建好这一章、马上写。"""
    x, body = read_answer(_Choice, answer), found["body"]
    options = [dict(o) for o in body["options"]]
    if x.pick and x.pick.n > len(options):
        raise InvalidInput("没有这一种选法")
    if x.own:
        chosen = {"text": x.own, "effect": ""}
    elif x.pick:
        chosen = options.pop(x.pick.n - 1) | x.pick.model_dump(include={"text", "effect"}, exclude_none=True)
    else:
        raise InvalidInput("先选一种，或者自己写一种")
    names = "；".join(f"{n['name']}：{n['what']}" for n in body["names"])
    point = {
        "text": (x.what or body["what"]) + (f"（{names}）" if names else ""),
        "turning": True,
        "turn": body["turn"],
        "choice": chosen["text"],
        "effect": chosen["effect"],
        "options": options,
        "kinds": [],
        "viewpoint": "",
        "uses": [],
        "advance": False,
        "ends_stage": False,
    }
    points = [point, *body["points"]]
    if x.ends_stage is not None:  # 说的是整章，一起写的几条上原来勾的不再算
        points = [{**p, "ends_stage": x.ends_stage} for p in points]
    return make.make_chapter(service, novel_id, found, points) | {"said": chosen["text"]}
