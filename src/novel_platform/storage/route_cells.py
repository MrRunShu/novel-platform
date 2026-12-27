"""路线图上的阶段、步、一步带来的变化各有哪几格，每一格能填什么。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from novel_platform.storage import setting_fields as fields

USER, AI = "user", "ai"
OTHERS_VIEW = "他人视角"
POINT_KINDS = ("成长", "关系", "麻烦", "见闻", "日常", OTHERS_VIEW)  # 一章里的一个点是哪几种
SLOW = "舒缓"
STAGE_PACES = ("紧凑", "平稳", SLOW)
KNOWS = "知道"  # 变化的第五栏：谁知道了哪件事；另四栏和人物的各项一样（setting_fields）


PointKind = Literal[POINT_KINDS]
# 一个阶段写完，它的目标怎么样了
OUTCOMES = ("办成了，还多得了别的", "办成了，但有代价", "没办成，而且更糟", "没办成，却得了别的")


def check_view(kinds: list[str], viewpoint: str) -> None:
    """选了他人视角，要写明是谁的。"""
    if OTHERS_VIEW in kinds and not viewpoint:
        raise ValueError("选了他人视角，要写明是谁的视角")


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
    kinds: list[PointKind] = Field([], title="种类")
    viewpoint: fields.Text = Field("", title="谁的视角")
    aside: StrictBool = Field(False, title="是插曲")
    turning: StrictBool = Field(False, title="是转折点")
    advance: StrictBool = Field(False, title="往阶段目标走了一步")
    recalls: list[str] = Field([], title="提到的伏笔")
    noted: StrictBool = Field(False, title="写完以后记的")

    @model_validator(mode="after")
    def _says_whose_view(self) -> "StepCells":
        check_view(self.kinds, self.viewpoint)
        return self


class Turn(Cells):
    text: fields.Sentence = Field(title="转折点")
    chapter_id: str | None = Field(None, title="写在了哪一章")


class StageCells(Cells):
    name: fields.Name | Literal[""] = Field("", title="阶段名称")
    premise: fields.Text = Field("", title="梗概")
    intro: fields.Text = Field("", title="阶段介绍")
    lead_in: fields.Text = Field("", title="中间的事")
    lead_in_step_id: str = Field("", title="中间的事是哪一步")
    lead_in_ask: Literal["", "asking", "noted"] = Field("", title="中间的事怎么办")
    est_chapters: int | None = Field(None, ge=1, title="预计章数")
    goal: fields.Text = Field("", title="阶段目标")
    situation: fields.Text = Field("", title="处境")
    pace: Literal[("", *STAGE_PACES)] = Field("", title="节奏")
    ending: fields.Text = Field("", title="结尾")
    outcome: Literal[("", *OUTCOMES)] = Field("", title="目标的结果")
    refs: list[str] = Field([], title="引用内容")
    turns: list[Turn] = Field([], title="转折点")
    before: fields.Text = Field("", title="主角开始什么样")
    after: fields.Text = Field("", title="主角写完什么样")
    ended: StrictBool = Field(False, title="写完了")


class ChangeHead(Cells):
    who: fields.Sentence = Field(title="谁")
    column: Literal["能力", "状态", "资源", "关系", "知道"] = Field(title="哪一栏")
    name: fields.Text = Field("", title="叫什么")
    to: fields.Sentence | None = Field(None, title="对谁")
    unit: fields.Text = Field("", title="单位")
    chapter_id: str | None = Field(None, title="写在哪一章")


# 说的是故事本身的几格：改了，对应的章就跟不上了，登记过的变化也不作数了
STORY = {"event", "choice", "done", "result", "situation", "situation_good"}


def check(shape: type[Cells], changed: dict, now: dict | None = None) -> dict:
    """要改的几格 {格子: 值} 合不合格；返回整理过的，没给的不在里面。
    now 是和别的格子互相牵着的几格现在的值：只改其中一格时，也要和另一格对得上。"""
    try:
        return shape.model_validate({**(now or {}), **changed}).model_dump(include=changed.keys())
    except ValidationError as exc:
        raise fields.refusal(shape, exc) from exc
