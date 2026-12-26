"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

模型回复解析失败抛 AgentOutputError；规划指导文件（配置）不合格抛 InvalidInput。
具体到模型回复：parse_outline_draft、parse_check 等不合格都抛 AgentOutputError。
结果都是字典/列表。
"""

import json
from typing import Annotated, Literal, Optional

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    FiniteFloat,
    StrictBool,
    StrictStr,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from novel_platform.errors import AgentOutputError, InvalidInput, describe_errors
from novel_platform.storage import checks, mdsections
from novel_platform.storage import setting_fields as fields


def extract_json(text: str, kind: type = dict) -> dict | list:
    """从回复里取出第一个完整的 JSON 对象（kind=list 时取第一个 JSON 数组）。用 raw_decode 只读一个完整的值，
    JSON 后面再附带花括号的话也不影响（"第一个 { 到最后一个 }"会把多余文字包进去）。"""
    opener = "{" if kind is dict else "["
    decoder = json.JSONDecoder()
    pos = text.find(opener)
    while pos != -1:
        try:
            data, _ = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            pos = text.find(opener, pos + 1)
            continue
        if isinstance(data, kind):
            return data
        pos = text.find(opener, pos + 1)
    raise AgentOutputError(f"模型回复里找不到可解析的 JSON {'对象' if kind is dict else '数组'}")


# ---- 校验模型（pydantic）----

# 去首尾空白后非空的字符串
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _check_unique_ids(questions: list) -> list:
    """问题 id 不能重复。"""
    ids = [q.id for q in questions]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise ValueError(f"重复的问题 id：{dup}")
    return questions


class Option(BaseModel):
    label: str
    description: str


class Question(BaseModel):
    id: NonEmptyStr
    header: Annotated[NonEmptyStr, Field(max_length=12)]
    question: NonEmptyStr
    options: Annotated[list[Option], Field(max_length=5)] = []  # 卷纲的框架题要五项：推荐加四个备选
    multi: StrictBool


class Card(BaseModel):
    """聊天问题卡：1~4 个问题，id 不重复。"""

    questions: Annotated[list[Question], Field(min_length=1, max_length=4), AfterValidator(_check_unique_ids)]


class PlanTarget(BaseModel):
    id: NonEmptyStr
    title: NonEmptyStr
    spec: NonEmptyStr
    target_words: Optional[Annotated[int, Field(gt=0)]] = None


class PlanGuide(BaseModel):
    targets: list[PlanTarget]

    @model_validator(mode="after")
    def _exactly_two_targets(self):
        # 程序按 id 取这两个目标，多一个少一个都没有对应的处理
        ids = sorted(t.id for t in self.targets)
        if ids != ["chapter", "outline"]:
            raise ValueError(f"targets 的 id 必须恰好是 outline、chapter 各一个，现在是：{ids}")
        return self


def validate(model, data, what: str, context: dict | None = None):
    """用 pydantic 模型校验模型回复里取出的数据，返回模型实例；不合格抛 AgentOutputError。
    context 是校验时要对照的外部材料（比如名单），模型里的校验函数从 info.context 取。"""
    try:
        return model.model_validate(data, context=context)
    except ValidationError as exc:
        raise AgentOutputError(f"{what}不合格：{describe_errors(exc)}") from exc


def parse_plan_guide(text: str) -> dict:
    """校验规划指导文件（卷纲、章两个目标），不合格抛 InvalidInput。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidInput(f"规划指导文件不是合法的 JSON：{exc}") from exc
    try:
        guide = PlanGuide.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"规划指导文件：{describe_errors(exc)}") from exc
    return guide.model_dump()


TITLE_MAX = 16


def parse_title(reply: str) -> str:
    """对话起名：一行短话。去掉首尾空白和引号、书名号、句末标点；空的抛 AgentOutputError，过长的截到 TITLE_MAX 字。"""
    lines = [x.strip() for x in reply.strip().splitlines() if x.strip()]
    title = lines[0].strip("\"'“”‘’「」『』《》 。.！!？?，,；;：:") if lines else ""
    if not title:
        raise AgentOutputError("起名回复是空的")
    return title[:TITLE_MAX]


OUTLINE_FIRST_SECTION = "这一卷讲什么"  # 卷纲必须的第一节，plan_guide.json 里卷纲的写法说明写的同名


def parse_outline_draft(reply: str) -> str:
    """卷纲草稿：整段 Markdown 原样返回。要有"这一卷讲什么"一节（卷纲预览靠它），
    没有或是空的当格式错误，让模型重写。"""
    body = reply.strip()
    if not mdsections.section_text(body, OUTLINE_FIRST_SECTION):
        raise AgentOutputError(f"卷纲缺少“{OUTLINE_FIRST_SECTION}”一节或这一节是空的")
    return body


class ChapterCheck(BaseModel):
    reached: StrictBool
    note: StrictStr = ""


def parse_check(reply: str) -> dict:
    """一章写完后的章末检查结果：{"reached", "note"}。找不到 JSON 或结构不合格抛 AgentOutputError。"""
    result = validate(ChapterCheck, extract_json(reply), "章检查结果")
    return {"reached": result.reached, "note": result.note.strip()}


_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=checks.TEXT_MAX)
]  # 和 checks.check_text 同一个上限


def _yes_no(value):
    """ "是／否"（模型常这样写）和布尔都收；空、没写当否。别的值留给校验去报错。"""
    if value in ("是", "true", "True"):
        return True
    if value in ("否", "", None, "false", "False"):
        return False
    return value


_YesNo = Annotated[bool, BeforeValidator(_yes_no)]


class _NewLine(BaseModel):
    """新线候选。后面五项都可以不写：三段文字、"是否主线""是否长线"（缺省否）；作者采纳前都只是建议。"""

    name: NonEmptyStr = Field(alias="名称")
    role: _Text = Field("", alias="作用")
    main_impact: _Text = Field("", alias="怎么影响主线")
    planned_clash: _Text = Field("", alias="会和哪条线相撞")
    people_note: _Text = Field("", alias="涉及人物关系")
    is_main: _YesNo = Field(False, alias="是否主线")
    is_long: _YesNo = Field(False, alias="是否长线")


def _new_line_dicts(new_lines: list[_NewLine]) -> list[dict]:
    """新线候选 -> 落库用的字典（同名只留最后一条）。全书只有一条主线：前面的候选已经标了主线，
    后面的"是否主线"忽略。"""
    out, main_taken = {}, False
    for n in new_lines:
        is_main = n.is_main and not main_taken
        main_taken = main_taken or is_main
        out[n.name] = {
            "name": n.name,
            "role": n.role,
            "main_impact": n.main_impact,
            "planned_clash": n.planned_clash,
            "people_note": n.people_note,
            "is_main": is_main,
            "is_long": n.is_long,
        }
    return list(out.values())


# ---- 按批注改 ----


class _Change(BaseModel):
    target: StrictStr
    field: StrictStr
    value: StrictStr


class AnnotationReply(BaseModel):
    changes: list[_Change] = Field(min_length=1)
    reply: NonEmptyStr

    @model_validator(mode="after")
    def _within_whitelist(self, info: ValidationInfo):
        """每一处修改都必须是 annotate 允许的格子，字数不超上限，同一格不改两次；问题一起报，重问时能一次改全。"""
        cells, problems, seen = info.context["cells"], [], set()
        for c in self.changes:
            limit = cells.get((c.target, c.field))
            if limit is None:
                problems.append(f"「{c.target} / {c.field}」不是可改的格子，只能改标了「可改」的格子")
            elif len(c.value.strip()) > limit:
                problems.append(f"「{c.target} / {c.field}」最长 {limit} 字")
            if (c.target, c.field) in seen:
                problems.append(f"「{c.target} / {c.field}」改了不止一次")
            seen.add((c.target, c.field))
        if problems:
            raise ValueError("；".join(problems))
        return self


def parse_annotation(reply: str, cells: dict) -> dict:
    """按批注改的回复 -> {changes: [{target, field, value}], reply}。cells 是能改的格子；
    改了白名单外的格子、字数超限、没有任何修改都抛 AgentOutputError，原因写全。"""
    result = validate(AnnotationReply, extract_json(reply), "按批注改的回复", context={"cells": cells})
    return {
        "changes": [{"target": c.target, "field": c.field, "value": c.value.strip()} for c in result.changes],
        "reply": result.reply,
    }


# ---- 写完后更新：线上的记录、设定的变化、新线候选（prompts/line_update.md） ----


class _RecordCandidate(BaseModel):
    line: NonEmptyStr = Field(alias="线")
    text: NonEmptyStr = Field(alias="原文")
    note: _Text = Field("", alias="说明")
    closes_seed: _Text = Field("", alias="收的伏笔")  # 收了清单里的那一笔伏笔（照抄内容）；空＝没收伏笔
    closes_line: StrictBool = Field(False, alias="收了这条线")


class _SeedCheck(BaseModel):
    """对照这一章伏笔清单里的一笔：内容照抄清单；写出来了就把正文里对应的原句放在"原文"（没写出来留空）。"""

    what: NonEmptyStr = Field(alias="内容")
    written: StrictBool = Field(alias="写出来了")
    text: _Text = Field("", alias="原文")


class _KnowingCheck(BaseModel):
    """对照这一章信息账本里登记的一条：事实和谁照抄登记的，写出来了就是正文里真的让他知道了。"""

    fact: NonEmptyStr = Field(alias="事实")
    who: NonEmptyStr = Field(alias="谁")
    written: StrictBool = Field(alias="写出来了")


# 写完后更新能改的栏：人物的各项、人物的格子、设定的格子
ITEM_COLUMNS = (fields.ABILITY, fields.STATE, fields.RESOURCE, fields.RELATION)
PERSON_CELLS = {fields.PersonCells.model_fields[cell].title: cell for cell in ("identity", "stance")} | {"归属": "main"}
ENTRY_CELLS = {fields.EntryCells.model_fields["intro"].title: "intro"}


_ItemName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60, pattern=r"^[^\r\n]*$")]


class _ChangeCandidate(BaseModel):
    """这一章让谁（人物或设定）的哪一栏变成了什么。"""

    who: NonEmptyStr = Field(alias="谁")
    column: Literal[(*ITEM_COLUMNS, *PERSON_CELLS, *ENTRY_CELLS)] = Field(alias="哪一栏")
    name: _ItemName = Field("", alias="名称")  # 哪一样能力、状态、资源；关系填对方的名字
    to: _Text = Field("", alias="变成")
    delta: FiniteFloat | None = Field(None, alias="数量增减")
    good: StrictBool | None = Field(None, alias="有利")
    ended: StrictBool = Field(False, alias="没有了")
    why: _Text = Field("", alias="为什么")
    quote: NonEmptyStr = Field(alias="原文")

    def problem(self, body: str, names: dict, has: set[tuple[str, str, str]]) -> str:
        """names 见 LineUpdate._cross_checks；has 是到这一条为止谁的哪一栏有哪几样，这一条的结果也记进去。没有问题是空串。"""
        what = f"变化「{self.who} · {self.name or self.column}」"
        if self.who not in names["设定" if self.column in ENTRY_CELLS else "人物"]:
            return f"{what}：「{self.who}」不在名单里，或没有「{self.column}」这一栏"
        if self.quote not in body:
            return f"{what}的原文必须是正文里的原句，正文里找不到：「{self.quote[:30]}」"
        if self.column not in ITEM_COLUMNS:
            if not self.to or self.name or self.delta or self.ended or self.good is not None:
                return f"{what}：「{self.column}」只写「变成」"
            return "" if self.column != "归属" or self.to in names["势力"] else f"{what}：没有叫「{self.to}」的势力"
        if self.column == fields.RELATION and (self.name not in names["人物"] or self.name == self.who):
            return f"{what}：关系的「名称」要写人物名单里另一个人的名字"
        if not self.name or not (self.to or self.delta or self.ended or self.good is not None):
            return f"{what}要写明是哪一样、变成了什么"
        if (self.delta and self.column != fields.RESOURCE) or (self.good is not None and self.column != fields.STATE):
            return f"{what}：「数量增减」只有资源能写，「有利」只有状态能写"
        mine = (self.who, self.column, self.name)
        if mine not in has and (self.ended or (self.delta or 0) < 0):
            return f"{what}：他原来没有这一样，不能用掉或没有了"
        (has.discard if self.ended else has.add)(mine)
        return ""


class LineUpdate(BaseModel):
    records: list[_RecordCandidate] = Field(default_factory=list, alias="线记录")
    changes: list[_ChangeCandidate] = Field(default_factory=list, alias="变化")
    new_lines: list[_NewLine] = Field(default_factory=list, alias="新线候选")
    seed_check: list[_SeedCheck] = Field(default_factory=list, alias="伏笔对照")
    knowing_check: list[_KnowingCheck] = Field(default_factory=list, alias="知情对照")

    @field_validator("knowing_check", mode="before")
    @classmethod
    def _ignored_without_ledger(cls, value, info: ValidationInfo):
        """names 里没有"知情"（书里没有参照线）时账本不启用：模型写了「知情对照」也整个丢掉，不报错。"""
        return value if "知情" in (info.context or {}).get("names", {}) else []

    @model_validator(mode="after")
    def _cross_checks(self, info: ValidationInfo):
        """body 是本章正文；names 是 {"人物": {名字: ref}, "设定": {名字: ref}, "势力": {名字: ref}, "线": {已确认的线名: id}，
        "各项": {人物名: {能力、状态、资源、关系: 现在有的几样的名字}}，
        可选 "待批线": {这张卡上提的、仍待确认的线名: id}，
        可选 "伏笔": {"plant": [本章计划埋的伏笔内容], "close": [本章计划收的、已经埋下的伏笔内容]}，
        可选 "知情": [(事实, 谁)]（本章信息账本里计划的条目；没有这个键就是账本没启用，「知情对照」被丢掉）}。所有问题一起报。"""
        body, names, problems = info.context["body"], info.context["names"], []
        seeds = names.get("伏笔", {"plant": [], "close": []})
        candidates = {n.name for n in self.new_lines}
        for n in self.new_lines:
            if n.name in names["线"]:
                problems.append(f"新线候选「{n.name}」和线库里已有的线重名")
            if not n.role:
                problems.append(f"新线候选「{n.name}」的作用不能是空的")
        used = {r.line for r in self.records}
        for n in self.new_lines:
            if n.name not in used:
                problems.append(f"新线候选「{n.name}」没有对应的记录：新线要从一条记录开始")
        for r in self.records:
            if r.text not in body:
                problems.append(f"记录的原文必须是正文里的原句，正文里找不到：「{r.text[:30]}」")
            if r.line not in names["线"] and r.line not in names.get("待批线", {}) and r.line not in candidates:
                problems.append(f"记录的线「{r.line}」既不在线库里，也不在新线候选里")
        for r in self.records:
            if r.closes_seed and r.closes_line:
                problems.append(f"线「{r.line}」的记录同时写了「收的伏笔」和「收了这条线」：一个节点只能收一样")
            elif r.closes_seed and r.closes_seed not in seeds["close"]:
                problems.append(f"记录「收的伏笔」里的「{r.closes_seed[:20]}」不在本章计划收的伏笔清单里")
        for c in self.seed_check:
            if c.what not in seeds["plant"]:
                problems.append(
                    f"伏笔对照里的「{c.what[:20]}」不在本章计划埋的伏笔清单里：只对照清单，不要从正文里另找"
                )
            elif c.written and c.text and c.text not in body:
                problems.append(f"伏笔对照「{c.what[:20]}」的原文必须是正文里的原句，正文里找不到：「{c.text[:30]}」")
        planned = names.get("知情", [])
        for c in self.knowing_check:
            if (c.fact, c.who) not in planned:
                problems.append(
                    f"知情对照里的「{c.who}知道{c.fact[:20]}」不在本章计划让谁知道的清单里：只对照清单，不要从正文里另找"
                )
        had = names["各项"].items() if self.changes else ()
        has = {(who, column, name) for who, columns in had for column, mine in columns.items() for name in mine}
        problems += filter(None, [c.problem(body, names, has) for c in self.changes])
        if problems:
            raise ValueError("；".join(problems))
        return self


def parse_line_update(reply: str, body: str, names: dict) -> dict:
    """写完后更新的回复 -> {records: [{line, text, note, closes_seed(收的伏笔内容，空＝没收伏笔), closes_line}],
    changes: [{who, column, name, to, delta, good, ended, why, quote}], new_lines: [{name, role, main_impact, planned_clash, people_note, is_main, is_long}],
    seed_check: [{what, written, text}], knowing_check: [{fact, who, written}]}；线、人物仍是名字，落库时才对成 id。不合格（原文不在正文里、人物不在名单、
    线名不认识……）抛 AgentOutputError，原因写全。三样都可以是空的。"""
    result = validate(LineUpdate, extract_json(reply), "写完后更新的回复", context={"body": body, "names": names})
    return {
        "records": [
            {
                "line": r.line,
                "text": r.text,
                "note": r.note,
                "closes_seed": r.closes_seed,
                "closes_line": r.closes_line,
            }
            for r in result.records
        ],
        "changes": [c.model_dump() for c in result.changes],
        "new_lines": _new_line_dicts(result.new_lines),
        "seed_check": [{"what": c.what, "written": c.written, "text": c.text} for c in result.seed_check],
        "knowing_check": [{"fact": c.fact, "who": c.who, "written": c.written} for c in result.knowing_check],
    }
