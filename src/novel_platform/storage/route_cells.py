"""路线图上的阶段、步、一步带来的变化各有哪几格，每一格能填什么。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from novel_platform.storage import setting_fields as fields

USER, AI = "user", "ai"
KNOWS = "知道"  # 变化的第五栏：谁知道了哪件事；另四栏和人物的各项一样（setting_fields）


class Cells(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(Cells):
    text: fields.Sentence = Field(title="选项")
    effect: fields.Text = Field("", title="选了会怎样")
    why: fields.Text = Field("", title="为什么")
    by: Literal["ai", "user"] = Field(AI, title="谁写的")


class StepCells(Cells):
    event: fields.Text = Field("", title="变故")
    event_short: fields.Text = Field("", title="变故的短句")
    choice: fields.Text = Field("", title="选择")
    choice_why: fields.Text = Field("", title="为什么这么选")
    choice_by: Literal["", "ai", "user"] = Field("", title="谁选的")
    options: list[Option] = Field([], title="没选的选项")
    done: StrictBool | None = Field(None, title="办成没有")
    result: fields.Text = Field("", title="结果")
    situation: fields.Text = Field("", title="新情况")
    situation_good: StrictBool | None = Field(None, title="新情况有利还是不利")
    line_id: str | None = Field(None, title="属于哪条线")
    natural: fields.Text = Field("", title="自然后果的理由")
    natural_ok: StrictBool = Field(False, title="就这样")


class StageCells(Cells):
    name: fields.Name | Literal[""] = Field("", title="阶段名称")
    premise: fields.Text = Field("", title="梗概")
    intro: fields.Text = Field("", title="阶段介绍")
    lead_in: fields.Text = Field("", title="中间的事")
    lead_in_step_id: str = Field("", title="中间的事是哪一步")
    lead_in_ask: Literal["", "asking", "noted"] = Field("", title="中间的事怎么办")
    est_chapters: int | None = Field(None, ge=1, title="预计章数")


class ChangeHead(Cells):
    who: fields.Sentence = Field(title="谁")
    column: Literal["能力", "状态", "资源", "关系", "知道"] = Field(title="哪一栏")
    name: fields.Text = Field("", title="叫什么")
    to: fields.Sentence | None = Field(None, title="对谁")
    unit: fields.Text = Field("", title="单位")
    chapter_id: str | None = Field(None, title="写在哪一章")


# 说的是故事本身的几格：改了，对应的章就跟不上了，登记过的变化也不作数了
STORY = {"event", "choice", "done", "result", "situation", "situation_good"}


def check(shape: type[Cells], changed: dict) -> dict:
    """要改的几格 {格子: 值} 合不合格；返回整理过的，没给的不在里面。"""
    try:
        return shape.model_validate(changed).model_dump(include=changed.keys())
    except ValidationError as exc:
        raise fields.refusal(shape, exc) from exc
