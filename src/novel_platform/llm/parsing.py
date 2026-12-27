"""把模型的回复解析成结构化结果，以及验收规则。解析失败抛 AgentOutputError。"""

import json
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from novel_platform.errors import AgentOutputError, describe_errors
from novel_platform.storage import checks, route_cells
from novel_platform.storage import setting_fields as fields


def extract_json(text: str) -> dict:
    """从回复里取出第一个完整的 JSON 对象。用 raw_decode 只读一个完整的值，JSON 后面再附带花括号的话也不影响
    （"第一个 { 到最后一个 }"会把多余文字包进去）。"""
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            return decoder.raw_decode(text, pos)[0]
        except json.JSONDecodeError:
            pos = text.find("{", pos + 1)
    raise AgentOutputError("模型回复里找不到可解析的 JSON 对象")


# ---- 校验模型（pydantic）----

# 去首尾空白后非空的字符串
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Reply(BaseModel):
    """模型回复里的一块。写成 null 的格子当没写。"""

    @model_validator(mode="before")
    @classmethod
    def _null_is_missing(cls, data: Any) -> Any:
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data


def read_reply(model, reply: str, what: str, context: dict | None = None):
    """模型的回复 -> model 的实例；what 是报错时怎么叫它。没有 JSON、不合格都抛 AgentOutputError。context 见 validate。"""
    return validate(model, extract_json(reply), what, context)


def validate(model, data, what: str, context: dict | None = None):
    """用 pydantic 模型校验模型回复里取出的数据，返回模型实例；不合格抛 AgentOutputError。
    context 是校验时要对照的外部材料（比如名单），模型里的校验函数从 info.context 取。"""
    try:
        return model.model_validate(data, context=context)
    except ValidationError as exc:
        raise AgentOutputError(f"{what}不合格：{describe_errors(exc)}") from exc


TITLE_MAX = 16


def parse_title(reply: str) -> str:
    """对话起名：一行短话。去掉首尾空白和引号、书名号、句末标点；空的抛 AgentOutputError，过长的截到 TITLE_MAX 字。"""
    lines = [x.strip() for x in reply.strip().splitlines() if x.strip()]
    title = lines[0].strip("\"'“”‘’「」『』《》 。.！!？?，,；;：:") if lines else ""
    if not title:
        raise AgentOutputError("起名回复是空的")
    return title[:TITLE_MAX]


_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=checks.TEXT_MAX)
]  # 和 checks.check_text 同一个上限


# ---- 写后更新（prompts/chapter_update.md） ----


class _OnLine(BaseModel):
    """这一章的一步推进了哪条线。"""

    number: StrictInt = Field(alias="第几步")
    line: NonEmptyStr = Field(alias="线")
    ended: StrictBool = Field(False, alias="有了结果")


class _NewLine(BaseModel):
    name: NonEmptyStr = Field(alias="名称", max_length=60)
    role: Annotated[_Text, Field(min_length=1)] = Field(alias="作用")


class _PlannedCheck(BaseModel):
    """打算写在这一章的一件事写出来没有；写出来了就给出原文。"""

    number: StrictInt = Field(alias="编号")
    written: StrictBool = Field(alias="写出来了")
    text: _Text = Field("", alias="原文")


class _Arrival(BaseModel):
    """正文里新出场的人和东西。档位只有人物有。"""

    name: Annotated[NonEmptyStr, Field(max_length=60)] = Field(alias="名字")
    kind: Literal["人物", "势力", "地点", "物品"] = Field(alias="是什么")
    tier: Literal[("", *fields.TIERS)] = Field("", alias="档位")
    intro: _Text = Field("", alias="一句话")


_Said = Annotated[_Text, Field(min_length=1)]


class _Aside(BaseModel):
    """正文里真写出来的一件有趣的小事。"""

    kinds: list[route_cells.PointKind] = Field(alias="类型", min_length=1)
    viewpoint: _Text = Field("", alias="谁的视角")
    event: _Said = Field(alias="一句话")
    quote: _Said = Field(alias="原文")

    @model_validator(mode="after")
    def _says_whose_view(self):
        if route_cells.OTHERS_VIEW in self.kinds and not self.viewpoint:
            raise ValueError(f"插曲「{self.event[:30]}」是{route_cells.OTHERS_VIEW}，要写明「谁的视角」")
        return self


class _Planted(BaseModel):
    """正文里留下、还没交代的事。"""

    what: _Said = Field(alias="一句话")
    quote: _Said = Field(alias="原文")


class _Closed(BaseModel):
    code: NonEmptyStr = Field(alias="编号")
    how: _Text = Field("", alias="怎么收的")
    quote: _Said = Field(alias="原文")


class _Want(BaseModel):
    """他想要什么、还没得到；空的是得到了或不想要了。"""

    who: NonEmptyStr = Field(alias="谁")
    what: _Text = Field("", alias="想要什么")


# 写后更新能改的栏：人物的各项、人物的格子、设定的格子
PERSON_CELLS = {fields.PersonCells.model_fields[cell].title: cell for cell in ("identity", "stance")} | {"归属": "main"}
ENTRY_CELLS = {fields.EntryCells.model_fields["intro"].title: "intro"}


_ItemName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60, pattern=r"^[^\r\n]*$")]


class _ChangeCandidate(BaseModel):
    """这一章让谁（人物或设定）的哪一栏变成了什么。"""

    who: NonEmptyStr = Field(alias="谁")
    column: Literal[(*fields.ITEM_COLUMNS, *PERSON_CELLS, *ENTRY_CELLS)] = Field(alias="栏")
    name: _ItemName = Field("", alias="什么")  # 哪一样能力、状态、资源；关系是对方的名字，模型写在「对谁」
    whom: _ItemName = Field("", alias="对谁", exclude=True)
    to: _Text = Field("", alias="变成")
    delta: FiniteFloat | None = Field(None, alias="增减")
    good: StrictBool | None = Field(None, alias="有利")
    ended: StrictBool = Field(False, alias="没了")
    why: _Text = Field("", alias="为什么")
    quote: NonEmptyStr = Field(alias="原文")

    @model_validator(mode="after")
    def _name_of_relation(self):
        if self.column == fields.RELATION:
            self.name = self.whom
        return self

    def problem(self, body: str, names: dict, has: set[tuple[str, str, str]]) -> str:
        """names 见 ChapterUpdate._cross_checks；has 是到这一条为止谁的哪一栏有哪几样，这一条的结果也记进去。没有问题是空串。"""
        what = f"变化「{self.who} · {self.name or self.column}」"
        if self.who not in names["设定" if self.column in ENTRY_CELLS else "人物"]:
            return f"{what}：「{self.who}」不在名单里，或没有「{self.column}」这一栏"
        if self.quote not in body:
            return f"{what}的原文必须是正文里的原句，正文里找不到：「{self.quote[:30]}」"
        if self.column not in fields.ITEM_COLUMNS:
            if not self.to or self.name or self.delta or self.ended or self.good is not None:
                return f"{what}：「{self.column}」只写「变成」"
            return "" if self.column != "归属" or self.to in names["势力"] else f"{what}：没有叫「{self.to}」的势力"
        if self.column == fields.RELATION and (self.name not in names["人物"] or self.name == self.who):
            return f"{what}：关系的「对谁」要写人物名单里另一个人的名字"
        if not self.name or not (self.to or self.delta or self.ended or self.good is not None):
            return f"{what}要写明是哪一样、变成了什么"
        if (self.delta and self.column != fields.RESOURCE) or (self.good is not None and self.column != fields.STATE):
            return f"{what}：「增减」只有资源能写，「有利」只有状态能写"
        mine = (self.who, self.column, self.name)
        if mine not in has and (self.ended or (self.delta or 0) < 0):
            return f"{what}：他原来没有这一样，不能用掉或没有了"
        (has.discard if self.ended else has.add)(mine)
        return ""


class ChapterUpdate(BaseModel):
    summary: NonEmptyStr = Field(alias="概述")
    planned: list[_PlannedCheck] = Field(default_factory=list, alias="打算对照")
    changes: list[_ChangeCandidate] = Field(default_factory=list, alias="变化")
    arrived: list[_Arrival] = Field(default_factory=list, alias="新出场")
    on_lines: list[_OnLine] = Field(default_factory=list, alias="线")
    new_lines: list[_NewLine] = Field(default_factory=list, alias="新开的线")
    asides: list[_Aside] = Field(default_factory=list, alias="插曲")
    planted: list[_Planted] = Field(default_factory=list, alias="埋下")
    closed: list[_Closed] = Field(default_factory=list, alias="收了")
    wants: list[_Want] = Field(default_factory=list, alias="想要")
    scenes: list[StrictInt] = Field(default_factory=list, alias="写到的场景")

    @model_validator(mode="after")
    def _cross_checks(self, info: ValidationInfo):
        """body 是本章正文；names 是 {"人物": {名字: ref}, "设定": {名字: ref}, "势力": {名字: ref},
        "各项": {人物名: {能力、状态、资源、关系: 现在有的几样的名字}}，"打算": 打算写的事有几件，
        "线": {没完的线名: id}，"旧线": 全部的线名，"步": {第几步: 它归的线名，不归哪条是空串},
        "伏笔": {没收的伏笔的编号: id}，"场景": 还没写到的场景有几个}。所有问题一起报。"""
        body, names, problems = info.context["body"], info.context["names"], []
        if sorted(x.number for x in self.planned) != list(range(1, names["打算"] + 1)):
            problems.append(
                f"「打算对照」要把 1 到 {names['打算']} 每一条都写一次" if names["打算"] else "没有打算要对照"
            )
        for x in self.planned:
            if x.written and (not x.text or x.text not in body):
                problems.append(f"打算第 {x.number} 条的原文必须是正文里的原句，正文里找不到：「{x.text[:30]}」")
        self.new_lines = [x for x in self.new_lines if x.name not in names["线"]]  # 说的就是那一条，当成接着写它
        new = {x.name for x in self.new_lines}
        problems += [f"「{x}」已经在故事线里了，不是新开的" for x in new & names["旧线"]]
        problems += [f"新开的线「{x}」要写明这一章哪一步是它的" for x in new - {x.line for x in self.on_lines}]
        for x in self.on_lines:
            if x.number not in names["步"]:
                problems.append(f"「第几步」只能写这一章写的步，没有第 {x.number} 步")
            elif x.line not in names["线"].keys() | new:
                problems.append(f"没有「{x.line}」这条故事线，照抄材料里的线名")
            elif names["步"][x.number] not in ("", x.line):
                problems.append(f"第 {x.number} 步已经归「{names['步'][x.number]}」了")
        had = names["各项"].items() if self.changes else ()
        has = {(who, column, name) for who, columns in had for column, mine in columns.items() for name in mine}
        problems += filter(None, [c.problem(body, names, has) for c in self.changes])
        for label, told in (("插曲", self.asides), ("埋下", self.planted), ("收了", self.closed)):
            problems += [
                f"「{label}」的原文必须是正文里的原句，正文里找不到：「{x.quote[:30]}」"
                for x in told
                if x.quote not in body
            ]
        problems += [f"没收的伏笔里没有编号「{x.code}」" for x in self.closed if x.code not in names["伏笔"]]
        came = {x.name for x in self.arrived if x.kind == "人物"}
        problems += [f"想要：「{x.who}」不在名单里" for x in self.wants if x.who not in names["人物"].keys() | came]
        problems += [f"想看的场景没有第 {n} 个" for n in self.scenes if not 1 <= n <= names["场景"]]
        if problems:
            raise ValueError("；".join(problems))
        return self


def parse_chapter_update(reply: str, body: str, names: dict) -> dict:
    """写后更新的回复 -> {summary, planned: [{number, written, text}], changes: [{who, column, name, to, delta, good, ended, why, quote}],
    arrived: [{name, kind, tier, intro}], on_lines: [{number, line, ended}], new_lines: [{name, role}],
    asides: [{kinds, viewpoint, event, quote}], planted: [{what, quote}], closed: [{code, how, quote}], wants: [{who, what}], scenes: [第几个]}；
    线、人物仍是名字，落库时才对成 id。不合格（原文不在正文里、人物不在名单、线名不认识……）抛 AgentOutputError，原因写全。"""
    result = read_reply(ChapterUpdate, reply, "写后更新的回复", context={"body": body, "names": names})
    return result.model_dump()
