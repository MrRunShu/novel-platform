"""把模型的回复解析成结构化结果，以及验收规则。解析失败抛 AgentOutputError。"""

import json
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    StringConstraints,
    ValidationError,
    model_validator,
)

from novel_platform.errors import AgentOutputError, describe_errors
from novel_platform.llm import loose
from novel_platform.llm.loose import Code, Many, Number, Numbers, Pick, Picks, Yes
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


def read_loose(model, reply: str, what: str, dropped: list[str] | None = None):
    """同 read_reply，先把小毛病理顺（llm/loose.py）。dropped 是最后一次才给：不合格的那几条丢掉、写进去，别的照收。"""
    return loose.fit(model, extract_json(reply), what, dropped)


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


class Point(Reply):
    """一章里的一个点是哪几种、从谁那里看。"""

    kinds: Picks[route_cells.PointKind] = Field(alias="类型", min_length=1)
    viewpoint: _Text = Field("", alias="谁的视角")

    @model_validator(mode="after")
    def _says_whose_view(self):
        route_cells.check_view(self.kinds, self.viewpoint)
        if route_cells.OTHERS_VIEW not in self.kinds:
            self.viewpoint = ""
        return self


# ---- 写后更新（prompts/chapter_update.md） ----


class _OnLine(BaseModel):
    """这一章的一步推进了哪条线。"""

    number: Number = Field(alias="第几步")
    line: NonEmptyStr = Field(alias="线")
    ended: Yes = Field(False, alias="有了结果")


class _NewLine(BaseModel):
    name: NonEmptyStr = Field(alias="名称", max_length=60)
    role: Annotated[_Text, Field(min_length=1)] = Field(alias="作用")


class _PlannedCheck(BaseModel):
    """打算写在这一章的一件事写出来没有；写出来了就给出原文。"""

    number: Number = Field(alias="编号")
    written: Yes = Field(alias="写出来了")
    quote: _Text = Field("", alias="原文")


class _Arrival(BaseModel):
    """正文里新出场的人和东西。档位只有人物有。"""

    name: Annotated[NonEmptyStr, Field(max_length=60)] = Field(alias="名字")
    kind: Pick[Literal["人物", "势力", "地点", "物品"]] = Field(alias="是什么")
    tier: Pick[Literal[("", *fields.TIERS)]] = Field("", alias="档位")
    intro: _Text = Field("", alias="一句话")


_Said = Annotated[_Text, Field(min_length=1)]


class _Aside(Point):
    """正文里真写出来的一件有趣的小事。result 是它带来了什么、谁变了。"""

    event: _Said = Field(alias="一句话")
    result: _Text = Field("", alias="影响")
    quote: _Said = Field(alias="原文")


class _Planted(BaseModel):
    """正文里留下、还没交代的事。"""

    what: _Said = Field(alias="一句话")
    quote: _Said = Field(alias="原文")


class _Closed(BaseModel):
    code: Code = Field(alias="编号")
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
    column: Pick[Literal[(*fields.ITEM_COLUMNS, *PERSON_CELLS, *ENTRY_CELLS)]] = Field(alias="栏")
    name: _ItemName = Field("", alias="什么")  # 哪一样能力、状态、资源；关系是对方的名字，模型写在「对谁」
    whom: _ItemName = Field("", alias="对谁", exclude=True)
    to: _Text = Field("", alias="变成")
    delta: FiniteFloat | None = Field(None, alias="增减")
    good: Yes | None = Field(None, alias="有利")
    ended: Yes = Field(False, alias="没了")
    why: _Text = Field("", alias="为什么")
    quote: NonEmptyStr = Field(alias="原文")

    @model_validator(mode="after")
    def _name_of_relation(self):
        if self.column == fields.RELATION:
            self.name = self.whom
        return self

    @property
    def label(self) -> str:
        return f"{self.who} · {self.name or self.column}"

    def problem(self, body: str, names: dict, has: set[tuple[str, str, str]]) -> str:
        """names 见 _sift；has 是到这一条为止谁的哪一栏有哪几样，这一条的结果也记进去。没有问题是空串。"""
        what = f"变化「{self.label}」"
        if self.who not in names["设定" if self.column in ENTRY_CELLS else "人物"]:
            return f"{what}：「{self.who}」不在名单里，或没有「{self.column}」这一栏"
        if missing := _not_quoted(self, body):
            return f"{what}的{missing}"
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
    result: _Text = Field("", alias="影响")
    planned: Many[_PlannedCheck] = Field([], alias="打算对照")
    changes: Many[_ChangeCandidate] = Field([], alias="变化")
    arrived: Many[_Arrival] = Field([], alias="新出场")
    on_lines: Many[_OnLine] = Field([], alias="线")
    new_lines: Many[_NewLine] = Field([], alias="新开的线")
    asides: Many[_Aside] = Field([], alias="插曲")
    planted: Many[_Planted] = Field([], alias="埋下")
    closed: Many[_Closed] = Field([], alias="收了")
    wants: Many[_Want] = Field([], alias="想要")
    scenes: Numbers = Field([], alias="写到的场景")


def _not_quoted(x: BaseModel, body: str) -> str:
    """原文在正文里有没有；有就换成正文里的原句，返回空串，没有说清。"""
    if found := loose.quote_in(body, x.quote):
        x.quote = found
        return ""
    return f"原文必须是正文里的原句，正文里找不到：「{x.quote[:30]}」"


def _sift(update: ChapterUpdate, body: str, names: dict) -> list[tuple[str, str, str]]:
    """拿正文和名单对一遍，对不上的从 update 里拿掉，返回 [(哪一类, 哪一条, 为什么)]。
    names 是 {"人物": {名字: ref}, "设定": {名字: ref}, "势力": {名字: ref}, "各项": {人物名: {能力、状态、资源、关系: 现在有的几样的名字}}，
    "打算": 打算写的事有几件，"线": {没完的线名: id}，"旧线": 全部的线名，"步": {第几步: 它归的线名，不归哪条是空串},
    "伏笔": {没收的伏笔的编号: id}，"场景": 还没写到的场景有几个}。"""
    out: list[tuple[str, str, str]] = []

    def keep(label: str, told: list, name: Callable[[Any], str], problem: Callable[[Any], str]) -> list:
        kept = []
        for x in told:
            if why := problem(x):
                out.append((label, name(x), why))
            else:
                kept.append(x)
        return kept

    if sorted(x.number for x in update.planned) != list(range(1, names["打算"] + 1)):
        every = f"「打算对照」要把 1 到 {names['打算']} 每一条都写一次"
        out.append(("打算写的事", "", every if names["打算"] else "没有打算要对照"))
        answered = {x.number: x for x in reversed(update.planned)}
        update.planned = [answered[n] for n in range(1, names["打算"] + 1) if n in answered]
    update.planned = keep(
        "打算写的事",
        update.planned,
        lambda x: f"第 {x.number} 条",
        lambda x: (why := _not_quoted(x, body)) and f"打算第 {x.number} 条的{why}" if x.written else "",
    )

    def on_line(x: _OnLine) -> str:
        if x.number not in names["步"]:
            return f"「第几步」只能写这一章写的步，没有第 {x.number} 步"
        if x.line not in names["线"].keys() | {y.name for y in update.new_lines}:
            return f"没有「{x.line}」这条故事线，照抄材料里的线名"
        mine = names["步"][x.number]
        return f"第 {x.number} 步已经归「{mine}」了" if mine not in ("", x.line) else ""

    update.new_lines = keep(
        "新开的线",
        [x for x in update.new_lines if x.name not in names["线"]],  # 说的就是那一条，当成接着写它
        lambda x: x.name,
        lambda x: f"「{x.name}」已经在故事线里了，不是新开的" if x.name in names["旧线"] else "",
    )
    update.on_lines = keep("线", update.on_lines, lambda x: x.line, on_line)
    used = {x.line for x in update.on_lines}
    update.new_lines = keep(
        "新开的线",
        update.new_lines,
        lambda x: x.name,
        lambda x: "" if x.name in used else f"新开的线「{x.name}」要写明这一章哪一步是它的",
    )

    had = names["各项"].items() if update.changes else ()
    has = {(who, column, name) for who, columns in had for column, mine in columns.items() for name in mine}
    update.changes = keep("变化", update.changes, lambda x: x.label, lambda x: x.problem(body, names, has))

    def quoted(label: str) -> Callable[[Any], str]:
        return lambda x: (why := _not_quoted(x, body)) and f"「{label}」的{why}"

    def closing(x: _Closed) -> str:
        return quoted("收了")(x) if x.code in names["伏笔"] else f"没收的伏笔里没有编号「{x.code}」"

    update.asides = keep("插曲", update.asides, lambda x: x.event, quoted("插曲"))
    update.planted = keep("埋下的伏笔", update.planted, lambda x: x.what, quoted("埋下"))
    update.closed = keep("收了的伏笔", update.closed, lambda x: x.how, closing)
    people = names["人物"].keys() | {x.name for x in update.arrived if x.kind == "人物"}
    update.wants = keep(
        "想要",
        update.wants,
        lambda x: f"{x.who}：{x.what}",
        lambda x: "" if x.who in people else f"想要：「{x.who}」不在名单里",
    )
    update.scenes = keep(
        "写到的场景",
        update.scenes,
        lambda n: f"第 {n} 个",
        lambda n: "" if 1 <= n <= names["场景"] else f"想看的场景没有第 {n} 个",
    )
    return out


def parse_chapter_update(reply: str, body: str, names: dict, dropped: list[str] | None = None) -> dict:
    """写后更新的回复 -> {summary, result 主要写的那件事带来了什么, planned: [{number, written, quote}], changes: [{who, column, name, to, delta, good, ended, why, quote}],
    arrived: [{name, kind, tier, intro}], on_lines: [{number, line, ended}], new_lines: [{name, role}],
    asides: [{kinds, viewpoint, event, result, quote}], planted: [{what, quote}], closed: [{code, how, quote}], wants: [{who, what}], scenes: [第几个]}；
    线、人物仍是名字，落库时才对成 id；原文都换成了正文里的原句。body 是本章正文，names 见 _sift。
    不合格（原文不在正文里、人物不在名单、线名不认识……）抛 AgentOutputError，原因写全；dropped 见 read_loose，
    丢掉的打算不在 planned 里：写没写出来说不准。"""
    update = read_loose(ChapterUpdate, reply, "写后更新的回复", dropped)
    wrong = _sift(update, body, names)
    if wrong and dropped is None:
        raise AgentOutputError(f"写后更新的回复不合格：{'；'.join(why for _, _, why in wrong)}")
    for x in wrong:
        loose.tell(dropped, *x)
    return update.model_dump()
