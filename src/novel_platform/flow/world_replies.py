"""流程暂停时，作者回复的形状：每种动作一个类，按 action 判别。只管形状（字段、类型、非空），
依赖当前暂停状态的检查（动作是否属于当前暂停、问题 id 对不对等）在 service。
"""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from novel_platform.llm.parsing import NonEmptyStr


class TextAnswer(BaseModel):
    """一道题的回答：只有文字。"""

    model_config = ConfigDict(extra="forbid")
    text: str = ""


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CardAnswer(_Reply):
    action: Literal["answer"]
    answers: dict[str, TextAnswer]


class CardSkip(_Reply):
    action: Literal["skip"]


class CardRestAuto(_Reply):
    action: Literal["rest_auto"]


class CardBackRound(_Reply):
    action: Literal["back_round"]


class Discard(_Reply):
    action: Literal["discard"]


class ErrorRetry(_Reply):
    action: Literal["retry"]


class Save(_Reply):
    action: Literal["save"]


class Revise(_Reply):
    action: Literal["revise"]
    text: NonEmptyStr  # 作者对这一稿的一句话修改要求


class Talk(_Reply):
    action: Literal["talk"]
    text: NonEmptyStr  # 作者看稿时说的一句话：讨论还是改稿由流程图判断


class SkipStep(_Reply):
    action: Literal["skip_step"]


FlowReply = Annotated[
    Union[CardAnswer, CardSkip, CardRestAuto, CardBackRound, Discard, ErrorRetry, Save, Revise, Talk, SkipStep],
    Field(discriminator="action"),
]
# 校验一份回复：FLOW_REPLY.validate_python(dict) 返回对应动作的对象，形状不合格抛 ValidationError
FLOW_REPLY = TypeAdapter(FlowReply)
