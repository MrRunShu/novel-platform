"""世界观补完里，作者回复的形状：每种动作一个类，按 action 判别。只管形状（字段、类型、非空），
依赖当前暂停状态的检查（动作是否属于当前暂停、选项在不在卡片里等）在 service。
"""

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from novel_platform.parsing import NonEmptyStr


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


class CardBack(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["back"]


class CardBackRound(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["back_round"]


class Goto(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["goto"]
    step: NonEmptyStr
    issue: Optional[int] = Field(default=None, ge=0)  # 从通读页某条问题跳来时，那条问题在 issues 里的序号


class StepSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["save"]
    docs: dict[str, str]


class StepCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["cancel"]


class StepNext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["next"]  # 跳回页上「没什么要改」，翻到下一站的跳回页


class StepApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve"]


class StepObject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["object"]
    feedback: NonEmptyStr


class StepEditObject(BaseModel):
    """可编辑页上「带意见让模型改」：docs 是作者此刻编辑框里的全部文字，作为模型改写的上一版。"""

    model_config = ConfigDict(extra="forbid")
    action: Literal["object"]
    feedback: NonEmptyStr
    docs: dict[str, str]


class FinalConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm"]


class FinalRedo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["redo"]
    step: str


class ErrorRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["retry"]


# 可编辑页（step_edit）和审阅页（step_review）都叫 object，但带的字段不同；判别字段不能有重复取值，
# 所以两张表分开，由 service 按暂停的 kind 选用。
_SHARED_REPLIES = (
    CardAnswer,
    CardSkip,
    CardRestAuto,
    CardBack,
    StepApprove,
    FinalConfirm,
    FinalRedo,
    ErrorRetry,
    CardBackRound,
    Goto,
    StepSave,
    StepCancel,
    StepNext,
)

WorldReply = Annotated[Union[_SHARED_REPLIES + (StepObject,)], Field(discriminator="action")]
StepEditReply = Annotated[Union[_SHARED_REPLIES + (StepEditObject,)], Field(discriminator="action")]

# 校验一份回复：WORLD_REPLY.validate_python(dict) 返回对应动作的对象，形状不合格抛 ValidationError
WORLD_REPLY = TypeAdapter(WorldReply)
# 用法同 WORLD_REPLY；停在可编辑页时用它，object 要带 docs
STEP_EDIT_REPLY = TypeAdapter(StepEditReply)


class PlanEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["edit"]
    body: NonEmptyStr
    # 只管形状；位置是否合法由 service 校验，所以这里不限制取值
    position: Optional[str] = None


class PlanDiscard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["discard"]


PlanReply = Annotated[
    Union[CardAnswer, CardSkip, CardBackRound, StepApprove, StepObject, PlanEdit, PlanDiscard, ErrorRetry],
    Field(discriminator="action"),
]

# 用法同 WORLD_REPLY；章节规划（卷纲和故事卡）用它，不接受 goto/save/rest_auto 等世界观才有的动作
PLAN_REPLY = TypeAdapter(PlanReply)
