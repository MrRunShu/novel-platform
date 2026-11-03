"""世界观补完里，作者回复的形状：每种动作一个类，按 action 判别。只管形状（字段、类型、非空），
依赖当前暂停状态的检查（动作是否属于当前暂停、选项在不在卡片里等）在 service。
"""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from novel_platform.parsing import NonEmptyStr


class AnswerItem(BaseModel):
    """一道题的回答：选的项（label）和自己写的文字。"""

    model_config = ConfigDict(extra='forbid')
    choices: list[str] = []
    text: str = ''


class CardAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['answer']
    answers: dict[str, AnswerItem]


class CardSkip(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['skip']


class CardRestAuto(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['rest_auto']


class CardBack(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['back']

class CardBackRound(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['back_round']

class Goto(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['goto']
    step: NonEmptyStr

class StepSave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['save']
    docs: dict[str, str]

class StepCancel(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['cancel']

class StepApprove(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['approve']


class StepObject(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['object']
    feedback: NonEmptyStr


class FinalConfirm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['confirm']


class FinalRedo(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['redo']
    step: str


class ErrorRetry(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['retry']


WorldReply = Annotated[
    Union[CardAnswer, CardSkip, CardRestAuto, CardBack, StepApprove, StepObject, FinalConfirm, FinalRedo, ErrorRetry, CardBackRound, Goto, StepSave, StepCancel],
    Field(discriminator='action'),
]

# 校验一份回复：WORLD_REPLY.validate_python(dict) 返回对应动作的对象，形状不合格抛 ValidationError
WORLD_REPLY = TypeAdapter(WorldReply)
