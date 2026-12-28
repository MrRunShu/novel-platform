"""卷纲要问模型的两件事：把缺的几格补上，给作者答不上的问题想几个答案。只拼材料、问、查回复，不写库。"""

import re

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import NonEmptyStr, read_reply
from novel_platform.planning import volume_text
from novel_platform.planning.step_text import step_text
from novel_platform.planning.world_text import world
from novel_platform.storage import author_notes, deduction, route, timeline, volumes, volumestore
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer

_BLOCK = "卷纲"
_RETRIES = 2
_CHOICES = 3
_NAME_IT = "这一卷还没有名字。JSON 里多写一格「卷名」：四到八个字，一看就知道是哪件大事。"
# 每一格写什么；作者不会看到这些话
ASKED = {
    "premise": "这一卷开头出了什么事，主角为什么非管不可",
    "ending": "读者看到哪一幕，就知道这一卷讲完了",
    "pull": "读者一路追着看的，是什么在一点点变：他的本事、他们俩的关系、一件事的真相……",
    "promise": "爽、甜、好笑、揪心、解谜……是哪一种，落在这个故事的什么事上",
    "question": "一句「他能不能……」，卷末才有答案",
    "result": "卷末做成了没有；走完这一卷，有什么和开头不一样了",
    "choice": "卷末那一下，他本来可以怎样，却选了什么；选完以后什么再也回不去",
    "shape": "整卷读下来的起伏，用这个故事自己的事说",
    "turn": "起伏在哪件事上拐弯；一路往上、一轮一轮、轻松的，没有拐弯就写空的",
    "pressure": "是什么在挡着他，它怎么一次比一次难对付",
}
_COUNTS = re.compile(r"第\s*[\d一二三四五六七八九十]+\s*[张章]|[\d一二三四五六七八九十几]+\s*(张故事卡|张卡|章)")


# ---- 材料 ----


def material(s: Session, volume: dict, before: list[str], first_card: str | None = None) -> str:
    """volume 是 volumes.read 的样子（升级时卷还没建，是空的一份），before 是排在前面的卡，first_card 是正要升级的那张。"""
    moment = timeline.before_card(first_card) if first_card else timeline.so_far(s)
    said = [f"- {label}：{x}" for label, x in author_notes.told(s, author_notes.WANT, author_notes.KEEP)]
    return joined(
        world(s, moment, before=before).text,
        section("前面留下的", volume_text.carried(s, before)),
        section("作者说过的", "\n".join(said)),
        section("这一卷的头一个故事", _card_text(s, first_card) if first_card else ""),
        section("这一卷定了的", volumes.cells_text(volume)),
    )


def _card_text(s: Session, card_id: str) -> str:
    aims = deduction.aims(s, card_id)
    head = {"讲什么": aims["recap"] or aims["outline"], "从哪里开始": aims["opening"], "到哪里结束": aims["endpoint"]}
    steps = [f"第 {x['n']} 步　{step_text(x)}" for x in route.look(s, card_id).steps]
    return "\n".join([f"「{aims['name']}」", *(f"{k}：{v}" for k, v in head.items() if v), *steps])


# ---- 补齐 ----


class _Debt(BaseModel):
    text: NonEmptyStr = Field(alias="事")
    here: StrictBool = Field(alias="这一卷")


class _Filled(BaseModel):
    cells: dict[str, str] = Field(alias="格子")
    shape: str = Field("", alias="走势是哪一种")
    debts: list[_Debt] = Field(alias="读者盼着的事")
    told: NonEmptyStr = Field(alias="讲给作者")
    name: str = Field("", alias="卷名", max_length=volumestore.NAME_MAX, pattern=r"^[^\r\n]*$")


def fill(
    model: BaseChatModel, text: str, keys: list[str], offer: Offer, *, not_this: str = "", unnamed: bool = False
) -> dict:
    """补上 keys 这几格：{cells, shape, debts [{text, plan}], told 讲给作者听的几句, name}。not_this 是完结条件不能照抄的那句话；
    unnamed 是这一卷还没有名字，顺带起一个，写在 name 里。"""
    titles = {volumes.CELLS[k].title: k for k in keys}
    user = joined(text, section("要写的几格", "\n".join(f"- {title}：{ASKED[k]}" for title, k in titles.items())))
    if unnamed:
        user = joined(user, section("还要起个名", _NAME_IT))

    def read(reply: str) -> dict:
        x = read_reply(_Filled, reply, "卷纲")
        cells = {titles[t]: said.strip() for t, said in x.cells.items() if t in titles}
        wrong = [f"「{t}」没有写" for t, k in titles.items() if not cells.get(k) and k != "turn"]
        wrong += [f"「{volumes.CELLS[k].title}」太长了" for k, v in cells.items() if len(v) > volumes.CELLS[k].limit]
        wrong += [f"不要写有几张卡、几章：「{found[0]}」" for v in cells.values() if (found := _COUNTS.search(v))]
        if "shape" in keys and x.shape not in volumes.SHAPES:
            wrong.append(f"走势只能是{'、'.join(volumes.SHAPES)}")
        if len({d.here for d in x.debts}) < 2:
            wrong.append("读者盼着的事，这一卷兑现的和留给以后的都要有")
        if not_this and bare(cells.get("ending", "")) == bare(not_this):
            wrong.append("完结条件不能就是头一个故事的结尾，要比它走得更远")
        if wrong:
            raise AgentOutputError("；".join(wrong))
        debts = [{"text": d.text, "plan": volumes.PAY if d.here else volumes.KEEP} for d in x.debts]
        return {
            "cells": cells,
            "shape": x.shape if "shape" in keys else "",
            "debts": debts,
            "told": x.told,
            "name": x.name if unnamed else "",
        }

    return ask(model, "volume_fill", user, read, _RETRIES, block=_BLOCK, offer=offer)


# ---- 候选 ----


class _Answers(BaseModel):
    answers: dict[str, list[NonEmptyStr]] = Field(alias="答案")


def options(
    model: BaseChatModel, text: str, questions: list[tuple[str, list[str], list[str]]], offer: Offer
) -> list[list[str]]:
    """给几个问题各想 3 个答案。每个问题是 (问什么, 他说过的半句, 他不要的)。"""
    asked = [
        f"{n}. {title}" + "".join(f"\n　他说过：{x}" for x in halves) + "".join(f"\n　他不要：{x}" for x in refused)
        for n, (title, halves, refused) in enumerate(questions, 1)
    ]

    def read(reply: str) -> list[list[str]]:
        said = read_reply(_Answers, reply, "答案").answers
        out = []
        for n, (_, _, refused) in enumerate(questions, 1):
            fresh = [x for x in dict.fromkeys(said.get(str(n), [])) if x not in refused][:_CHOICES]
            if len(fresh) < _CHOICES:
                raise AgentOutputError(f"第 {n} 个问题要有 {_CHOICES} 个不一样的答案")
            out.append(fresh)
        return out

    user = joined(text, section("要答案的问题", "\n".join(asked)))
    return ask(model, "volume_options", user, read, _RETRIES, block=_BLOCK, offer=offer)
