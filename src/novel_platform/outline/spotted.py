"""AI 在故事里认出来的一样新东西：回复里长什么样，理成等作者定的一行。摆出来、收回答在 newcomers。"""

from typing import Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.llm.loose import Pick, Yes
from novel_platform.llm.parsing import Reply
from novel_platform.storage import newcomers
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character, Entry
from novel_platform.storage.newcomers import PERSON

STAGE = "阶段卡"  # 从哪里看到的
_TIERS = tuple(x for x in fields.TIERS if x != "主角")


class Thing(Reply):
    """AI 认出来的一样；阶段卡顺带报的也是这个样子。"""

    kind: Pick[Literal[newcomers.KINDS]] = Field(alias="是什么")
    name: fields.Name = Field(alias="名字")
    named: Yes = Field(True, alias="有名字")
    intro: str = Field("", alias="一句话")
    tier: Pick[Literal[("", *fields.TIERS)]] = Field("", alias="档位")
    main: str = Field("", alias="主要归属")
    stance: str = Field("", alias="立场")
    clash: str = Field("", alias="对不上")


def as_row(x: Thing, place: str, factions: dict[str, str]) -> dict:
    person, main = x.kind == PERSON, x.main.strip()
    return {
        "kind": x.kind,
        "name": x.name,
        "named": x.named,
        "intro": x.intro.strip(),
        "tier": (x.tier if x.tier in _TIERS else "次要人物") if person else "",
        "main": factions.get(main, "") if person else "",
        "main_new": main if person and main not in factions else "",
        "stance": x.stance.strip() if person else "",
        "clash": x.clash.strip(),
        "from": place,
    }


def not_there(s: Session, things: list[dict]) -> list[dict]:
    """书里已经有的（等他点头的、他不要过的都算）不再摆。"""
    there = {x for model in (Character, Entry) for x in s.scalars(select(model.name))}
    return [x for x in things if x["name"] not in there]


def from_stage(s: Session, card_id: str, rows: list[dict]) -> None:
    """定下的阶段卡里冒出来的，加进同一张卡。没有新东西，不当成认过梗概。"""
    if rows := not_there(s, rows):
        newcomers.add(s, card_id, rows)
