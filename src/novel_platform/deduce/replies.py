"""推演、审核两个 agent 的回复是什么形状。只管形状；用没用错名字、数目对不对，写进库的时候查（push、checks）。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator

from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import extract_json
from novel_platform.storage import kinds

Said = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Maybe = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[^/:\r\n]*$")]

PERSON = "人物"
KINDS = {
    "规矩": kinds.LAW, "地方": kinds.PLACE, "东西": kinds.THING, "势力": kinds.FACTION, "威胁": kinds.THREAT,
}  # fmt: skip


class Reply(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _null_is_blank(cls, data):
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data


class NewThing(Reply):
    kind: Literal["人物", "规矩", "地方", "东西", "势力", "威胁"] = Field(alias="类")
    name: Name = Field(alias="名字")
    intro: Said = Field(alias="一句话")
    hinders: bool = Field(False, alias="拦路")


class Way(Reply):
    text: Said = Field(alias="做法")
    effect: Maybe = Field("", alias="会怎样")
    why: Maybe = Field("", alias="为什么")


class Thought(Reply):
    """想一步：出了什么事，他有哪几条路。"""

    twist: bool = Field(False, alias="要意外")  # 想不出好的变故，要人帮着想
    look: list[str] = Field([], alias="想看")
    event: Maybe = Field("", alias="变故")
    short: Maybe = Field("", alias="短句")
    ways: list[Way] = Field([], alias="怎么办")
    fork: bool = Field(False, alias="走向不同")
    line: Maybe = Field("", alias="线")
    line_role: Maybe = Field("", alias="新线")  # 线是新的才写：它最终要到哪里
    new: list[NewThing] = Field([], alias="新东西")


class Change(Reply):
    who: Said = Field(alias="谁")
    column: Literal["能力", "状态", "资源", "关系", "知道"] = Field(alias="栏")
    name: Maybe = Field("", alias="什么")
    to: Maybe = Field("", alias="对谁")
    value: Maybe = Field("", alias="变成")
    delta: float | None = Field(None, alias="增减")
    unit: Maybe = Field("", alias="单位")
    good: bool | None = Field(None, alias="有利")
    ended: bool = Field(False, alias="没了")


class Traces(Reply):
    """一步留下了什么：让什么变了，靠什么成立，埋下、收了什么。"""

    changes: list[Change] = Field([], alias="变化")
    uses: list[str] = Field([], alias="用到")
    new: list[NewThing] = Field([], alias="新东西")
    plants: list[Said] = Field([], alias="埋下")
    closes: list[str] = Field([], alias="收了")


class Outcome(Traces):
    """写结果：选了以后怎么样，带来什么变化。"""

    done: bool = Field(alias="办成")
    result: Said = Field(alias="结果")
    situation: Maybe = Field("", alias="新情况")
    good: bool | None = Field(None, alias="有利")
    arrived: bool = Field(False, alias="到了")


class Fault(Reply):
    """审核的一条意见。"""

    step: str = Field("", alias="步")
    about: str = Field("", alias="哪一问")
    quote: Said = Field(alias="原话")
    why: Said = Field(alias="为什么")
    fix: Maybe = Field("", alias="怎么改")

    @model_validator(mode="before")
    @classmethod
    def _step_as_text(cls, data):
        return data | {"步": str(data.get("步") or "")} if isinstance(data, dict) else data


class Recap(Reply):
    short: Said = Field(alias="一句话")
    whole: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] = Field(alias="经过")


class Idea(Reply):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] = Field(alias="讲什么")
    hook: Said = Field(alias="看什么")


def parse(shape: type[Reply], reply: str | dict) -> Reply:
    """reply 是模型的原文，或已经取出来的一条。"""
    data = extract_json(reply) if isinstance(reply, str) else reply
    try:
        return shape.model_validate(data)
    except ValidationError as exc:
        raise AgentOutputError("；".join(map(_told, exc.errors()))) from exc


def _told(err: dict) -> str:
    """一处错，写成照着就能改的话：「变化」第 1 条的「栏」只能是能力、状态、资源、关系、知道。"""
    place = "的".join(f"第 {x + 1} 条" if isinstance(x, int) else f"「{x}」" for x in err["loc"]) or "回复"
    if err["type"] == "literal_error":
        return f"{place}只能是{err['ctx']['expected'].replace(' or ', '、').replace(', ', '、')}".replace("'", "")
    wanted = {"missing": "没有写", "list_type": "要写成列表", "model_type": "要写成例子里那样的一组"}
    wanted |= {"float_parsing": "要写成数字", "bool_parsing": "只能是 true 或 false", "string_too_short": "是空的"}
    wanted |= {"string_too_long": "太长", "string_pattern_mismatch": "里不能有「/」「:」和换行"}
    return place + wanted.get(err["type"], "格式不对")


def parse_thought(reply: str, *, may_defer: bool, event: str = "") -> Thought:
    """may_defer 是还能不能先不写、只说要看什么或要人帮着想。event 是作者定好的变故，模型不必再抄一遍。"""
    found = parse(Thought, reply)
    if found.ways:
        if (found.event or event) and len(found.ways) < 2:
            raise AgentOutputError("有变故时，怎么办要写 2～3 条")
        return found
    if may_defer and (found.twist or found.look):
        return found
    raise AgentOutputError("还没有写怎么办：这一次要把这一步写出来")
