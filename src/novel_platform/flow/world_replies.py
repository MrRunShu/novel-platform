"""流程暂停时，作者回复的形状：每种动作一个类，按 action 判别。只管形状（字段、类型、非空），
依赖当前暂停状态的检查（动作是否属于当前暂停、选项在不在卡片里等）在 service。
世界观、卷纲、故事卡共用同一张动作表 FLOW_REPLY。
"""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class AnswerItem(BaseModel):
    """一道题的回答：选的项（label）和自己写的文字。"""

    model_config = ConfigDict(extra="forbid")
    choices: list[str] = []
    text: str = ""


class CardAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["answer"]
    answers: dict[str, AnswerItem]


class CardSkip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["skip"]


class CardRestAuto(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["rest_auto"]


class CardBackRound(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["back_round"]


class Discard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discard"]


class ErrorRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["retry"]


FlowReply = Annotated[
    Union[CardAnswer, CardSkip, CardRestAuto, CardBackRound, Discard, ErrorRetry],
    Field(discriminator="action"),
]
# 校验一份回复：FLOW_REPLY.validate_python(dict) 返回对应动作的对象，形状不合格抛 ValidationError
FLOW_REPLY = TypeAdapter(FlowReply)
