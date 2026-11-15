"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

模型回复解析失败抛 AgentOutputError；指导文件（配置）不合格抛 InvalidInput。
具体到模型回复：parse_card、parse_followup、parse_docs 不合格都抛 AgentOutputError；
parse_issues 找不到 JSON 或整体结构不合格抛 AgentOutputError，但对不上原文的单条问题直接丢弃、不抛错。
结果都是字典/列表（可直接进 LangGraph 的状态）。
"""

import json
from typing import Annotated, Optional

import pathvalidate
from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.storage import POSITIONS


def extract_json(text: str) -> dict:
    """从回复里取出第一个完整的 JSON 对象。用 raw_decode 只读一个完整的值，
    JSON 后面再附带花括号的话也不影响（"第一个 { 到最后一个 }"会把多余文字包进去）。"""
    decoder = json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            data, _ = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            pos = text.find("{", pos + 1)
            continue
        if isinstance(data, dict):
            return data
        pos = text.find("{", pos + 1)
    raise AgentOutputError("模型回复里找不到可解析的 JSON 对象")


def section(text: str, start_tag: str, end_tag: Optional[str] = None) -> str:
    """取 start_tag 之后、end_tag 之前的文本；没有 end_tag（模型漏写）则取到结尾；找不到 start_tag 返回空串。"""
    start = text.find(start_tag)
    if start == -1:
        return ""
    start += len(start_tag)
    end = text.find(end_tag, start) if end_tag else -1
    return (text[start:] if end == -1 else text[start:end]).strip()


# ---- 校验模型（pydantic）----

# 去首尾空白后非空的字符串
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _check_unique_ids(questions: list) -> list:
    """问题 id 不能重复。问题卡和指导文件的步骤共用这一处检查。"""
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
    options: Annotated[list[Option], Field(max_length=4)] = []
    multi: StrictBool


# 1~4 个问题，id 不重复；parse_card 和 Step 共用
Questions = Annotated[list[Question], Field(min_length=1, max_length=4), AfterValidator(_check_unique_ids)]


class Card(BaseModel):
    questions: Questions


class DocSpec(BaseModel):
    name: str  # 不去空白：结尾的空格要判为非法
    spec: NonEmptyStr

    @field_validator("name")
    @classmethod
    def _name_is_filename(cls, value: str) -> str:
        try:
            pathvalidate.validate_filename(value, platform="windows")
        except pathvalidate.ValidationError as exc:
            raise ValueError(str(exc))
        return value


class QuestionSet(BaseModel):
    """一组固定问题和其中必答的 id；世界观的步骤和章节规划的目标共用。"""

    questions: Questions
    required: list[str]

    @model_validator(mode="after")
    def _required_in_questions(self):
        ids = {q.id for q in self.questions}
        unknown = [r for r in self.required if r not in ids]
        if unknown:
            raise ValueError(f"required 里有不是本步问题的 id：{unknown}")
        return self


class Step(QuestionSet):
    id: NonEmptyStr
    title: NonEmptyStr
    docs: Annotated[list[str], Field(min_length=1)]


class PlanTarget(QuestionSet):
    id: NonEmptyStr
    title: NonEmptyStr
    spec: NonEmptyStr


class PlanGuide(BaseModel):
    targets: list[PlanTarget]
    max_rounds: Annotated[StrictInt, Field(gt=0)] = 1

    @model_validator(mode="after")
    def _exactly_four_targets(self):
        # 规划流程只认这四个目标，多一个少一个都没有对应的处理
        ids = sorted(t.id for t in self.targets)
        if ids != ["card", "card_edit", "chapter", "outline"]:
            raise ValueError(f"targets 的 id 必须恰好是 outline、card、chapter、card_edit 各一个，现在是：{ids}")
        return self


class Guide(BaseModel):
    docs: Annotated[list[DocSpec], Field(min_length=1)]
    steps: Annotated[list[Step], Field(min_length=1)]
    max_rounds: Annotated[StrictInt, Field(gt=0)] = 2

    @model_validator(mode="after")
    def _cross_checks(self):
        names = [d.name for d in self.docs]
        if len(set(names)) != len(names):
            raise ValueError("docs 的 name 有重复")
        step_ids = [s.id for s in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("steps 的 id 有重复")
        for s in self.steps:
            unknown = [n for n in s.docs if n not in names]
            if unknown:
                raise ValueError(f"步骤 {s.id} 引用了不存在的文件：{unknown}")
        return self


def describe_errors(exc: ValidationError) -> str:
    """把 pydantic 的错误整理成一行中文说明：位置：原因；位置：原因。"""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        parts.append(f"{loc}：{err['msg']}" if loc else err["msg"])
    return "；".join(parts)


def _validate(model, data, what: str):
    """用 pydantic 模型校验模型回复里取出的数据，返回模型实例；不合格抛 AgentOutputError。"""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise AgentOutputError(f"{what}不合格：{describe_errors(exc)}") from exc


def parse_card(data) -> dict:
    """问题卡：{'questions': [问题, …1~4 个]}。固定问题和模型追问共用；不合格抛 AgentOutputError。"""
    return _validate(Card, data, "问题卡").model_dump()


class Followup(BaseModel):
    done: StrictBool
    card: Optional[Card] = None
    suggestions: list[str] = []

    @model_validator(mode="before")
    @classmethod
    def _infer_done(cls, value):
        if isinstance(value, dict) and "done" not in value:
            value = dict(value)
            value["done"] = value.get("card") is None
        return value

    @model_validator(mode="after")
    def _card_when_not_done(self):
        if not self.done and self.card is None:
            raise ValueError("done 为假时必须给出 card")
        return self


def parse_followup(reply: str) -> dict:
    """追问回复：{'done', 'card', 'suggestions'}。找不到 JSON 或结构不合格抛 AgentOutputError。"""
    return _validate(Followup, extract_json(reply), "追问回复").model_dump()


# 通读一次最多保留的问题条数
MAX_ISSUES = 8


class Issue(BaseModel):
    doc: NonEmptyStr
    problem: NonEmptyStr
    quote: NonEmptyStr


class Issues(BaseModel):
    issues: list[Issue] = []

    @field_validator("issues", mode="before")
    @classmethod
    def _keep_first(cls, value):
        # 多出的直接丢弃，不报错
        return value[:MAX_ISSUES] if isinstance(value, list) else value


def parse_issues(reply: str, docs: dict) -> list[dict]:
    """通读回复：[{'doc', 'problem', 'quote'}]。结构不合格抛 AgentOutputError；
    doc 不在 docs 里、或 quote 不是该文件原文子串的条目丢弃，不抛错（通读只是提醒）。"""
    parsed = _validate(Issues, extract_json(reply), "通读回复")
    kept = []
    for issue in parsed.issues:
        if issue.doc not in docs:
            continue
        text = docs[issue.doc].replace("\r\n", "\n")
        if issue.quote.replace("\r\n", "\n") in text:
            kept.append(issue.model_dump())
    return kept


def parse_docs(reply: str, names: list[str]) -> dict[str, str]:
    """起草回复：按单独成段的【文件名】切分，返回 {文件名: 全文}（顺序同 names）。
    只认 names 里的名字（带 .md 后缀也算），别的【…】不当分隔；缺文件或内容为空抛 AgentOutputError。"""
    for name in names:
        reply = reply.replace(f"【{name}.md】", f"【{name}】")
    tags = {name: f"【{name}】" for name in names}
    positions = {name: reply.find(tag) for name, tag in tags.items()}
    ordered = sorted((pos, name) for name, pos in positions.items() if pos != -1)
    result = {}
    for i, (_, name) in enumerate(ordered):
        next_tag = tags[ordered[i + 1][1]] if i + 1 < len(ordered) else None
        result[name] = section(reply, tags[name], next_tag)
    for name in names:
        if not result.get(name):
            raise AgentOutputError(f"起草回复缺少文件：{name}")
    return {name: result[name] for name in names}


def parse_guide(text: str) -> dict:
    """校验指导文件（世界观补完的步骤和文件清单），不合格抛 InvalidInput；缺省的 max_rounds 补成 2。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidInput(f"指导文件不是合法的 JSON：{exc}") from exc
    try:
        guide = Guide.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"指导文件：{describe_errors(exc)}") from exc
    return guide.model_dump()


def parse_plan_guide(text: str) -> dict:
    """校验规划指导文件（卷纲、故事卡、章和改故事卡四个目标），不合格抛 InvalidInput；缺省的 max_rounds 补成 1。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidInput(f"规划指导文件不是合法的 JSON：{exc}") from exc
    try:
        guide = PlanGuide.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"规划指导文件：{describe_errors(exc)}") from exc
    return guide.model_dump()


def parse_outline(reply: str) -> dict:
    """{"body"}。卷纲是整段 Markdown，不带标签，原样返回；空的抛 AgentOutputError。"""
    body = reply.strip()
    if not body:
        raise AgentOutputError("卷纲回复是空的")
    return {"body": body}


def parse_taskcard(reply: str) -> dict:
    """{"position", "body"}。【建议位置】可整个缺省（position 为 ''），【故事卡】必须有且非空。"""
    body = section(reply, "【故事卡】")
    if not body:
        raise AgentOutputError("故事卡缺少【故事卡】标签或正文是空的")
    position = section(reply, "【建议位置】", "【故事卡】")
    if position == "不指定":
        position = ""
    if position and position not in POSITIONS:
        raise AgentOutputError(f"建议位置不合法：{position}")
    return {"position": position, "body": body}


def parse_chapter(reply: str) -> dict:
    """{"title", "body"}。长正文用【标签】而不是 JSON：引号和换行放进 JSON 字符串偶尔转义出错。"""
    title = section(reply, "【标题】", "【正文】")
    body = section(reply, "【正文】")
    if not title or not body:
        raise AgentOutputError("章节缺少【标题】或【正文】")
    return {"title": title, "body": body}
