"""转折点：写之前先问作者出了什么事、怎么选。

草稿的 body：{what 出了什么事, options: [{text 怎么选, effect 会怎样}], names: [{name, what}] 头一次出现的名字,
             turn 阶段卡上写的那一句, points: [一起写在这一章的几条，形状见 next_chapter 的 Idea],
             ends_stage 写完这一章阶段就完了, pick 他选的第几种（没选是 null）, own 他自己写的一种}。后两格只有撤销了「定下」、摆回来时才有字
另有一格 BACK 只给 go_back 用，不摆出去：前面那份建议 {body, said}。
"""

from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from pydantic import Field, StrictBool, StrictInt
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many, tell
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.outline import drafting, make, material
from novel_platform.outline.drafting import Answer, opinions, read_answer
from novel_platform.storage import drafts, novels, route
from novel_platform.storage import setting_fields as fields
from novel_platform.userskills.offer import Offer

if TYPE_CHECKING:
    from novel_platform.service import Service


BACK = "back"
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
    service: "Service",
    novel_id: str,
    card_id: str,
    wish: str = "",
    points: list[dict] | None = None,
    turn: str = "",
    ends_stage: bool | None = None,
    picked: dict | None = None,
    edits: dict | None = None,
) -> dict:
    """问转折点怎么选，返回这件活。points 是一起写在这一章的几条，turn 是阶段卡上写的那一句；ends_stage 是他说的写完这一章阶段完没完，
    picked 是他在那几条建议里怎么挑的（形状见 next_chapter），先不定时退回去用；
    edits 是重来以前他在卡上改过的（形状同 settle 的 answer），给模型看；都不给就是照 wish 把摆着的那一份重来。"""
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
    if old:
        ends_stage = old["body"]["ends_stage"]
    elif ends_stage is None:
        ends_stage = any(x["ends_stage"] for x in points)
    his = _shown(read_answer(_Choice, edits or {}))
    said, together = opinions(old["said"] if old else [], wish), old["body"]["points"] if old else points

    def parse(reply: str, dropped: list[str] | None) -> dict:
        x = read_loose(_Turning, reply, "转折点", dropped)
        if len(x.options) < _LEAST:
            if dropped is None:
                raise AgentOutputError("选法要给两三种")
            tell(dropped, "另外的选法", "", "只给了一种")
        x.options = x.options[:_MOST]
        return x.model_dump()

    def think(model: BaseChatModel, dropped: list[str], offer: Offer) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("这次写到的转折点", turn),
            section("同一章里还要写的", "\n".join(f"- {x['text']}" for x in together)),
            section("你上次写的，作者想重来", told(old["body"]) if old else ""),
            section("作者在卡上改的，看得出他想要什么样的", his),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )
        found = drafting.question(model, "turning_point", m, text, parse, dropped, offer)
        return {
            **found,
            "turn": turn,
            "points": together,
            "ends_stage": ends_stage,
            "pick": None,
            "own": "",
            BACK: _back(service, novel_id, card_id, picked),
        }

    again = {
        "act": drafts.TURN,
        "given": {
            "wish": wish,
            "points": points,
            "turn": turn if points is not None else "",
            "ends_stage": ends_stage,
            "picked": picked,
            "edits": edits,
        },
    }
    label = "想转折点怎么选"
    return drafting.start(
        service, novel_id, card_id, drafts.TURN, label, think, said=said, stage_id=stage["id"], again=again
    )


def _shown(his: "_Choice") -> str:
    pick = f"第 {his.pick.n} 种改成了：{'；'.join(filter(None, [his.pick.text, his.pick.effect]))}" if his.pick else ""
    changed = his.pick and (his.pick.text or his.pick.effect)
    rows = [
        his.what and f"出了什么事改成了：{his.what}",
        pick if changed else "",
        his.own and f"自己写了一种：{his.own}",
    ]
    return "\n".join(f"- {x}" for x in rows if x)


def _back(service: "Service", novel_id: str, card_id: str, picked: dict | None) -> dict | None:
    """这一份存下以前，卡上摆着的还是他挑过的那几条建议；重来的，是原来记着的那一份。"""
    with novels.session(service.root, novel_id) as s:
        now = drafts.of_card(s, card_id)
    if now and now["kind"] == drafts.CHAPTER:
        return {"body": now["body"] | (picked or {}), "said": now["said"]}
    return now["body"].get(BACK) if now else None


def go_back(s: Session, found: dict) -> None:
    """转折点先不定：把前面那几条建议摆回来，挑过的、改过的字都在。found 是刚丢掉的那一份。"""
    if not (back := found["body"].get(BACK)):
        return
    stage = next(x for x in route.look(s, found["card_id"]).stages if x["id"] == found["stage_id"])
    turn = drafting.next_turn(stage)
    body = back["body"] | {"turn": turn["text"] if turn else ""}
    drafts.put(s, found["card_id"], drafts.CHAPTER, body, said=back["said"], stage_id=stage["id"])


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
    ends_stage = (
        body["ends_stage"] if x.ends_stage is None else x.ends_stage
    )  # 说的是整章，一起写的几条上原来勾的不再算
    points = [{**p, "ends_stage": ends_stage} for p in points]
    his = {**body, "what": x.what or body["what"], "ends_stage": ends_stage, "own": x.own, "pick": x.pick and x.pick.n}
    if x.pick:  # 改过的字也在
        changed = x.pick.model_dump(include={"text", "effect"}, exclude_none=True)
        his["options"] = [o | changed if n == x.pick.n else o for n, o in enumerate(body["options"], 1)]
    return make.make_chapter(service, novel_id, found, points, his=his) | {"said": chosen["text"]}
