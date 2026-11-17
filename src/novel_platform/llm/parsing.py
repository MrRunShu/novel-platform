"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

模型回复解析失败抛 AgentOutputError；指导文件（配置）不合格抛 InvalidInput。
具体到模型回复：parse_followup、parse_docs、parse_outline、parse_taskcard 不合格都抛 AgentOutputError。
结果都是字典/列表（可直接进 LangGraph 的状态）。
"""

import json
import re
from typing import Annotated, Optional

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.storage import docs
from novel_platform.storage.plan import POSITIONS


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


# 1~4 个问题，id 不重复；追问回复的 Card 和指导文件的步骤共用
Questions = Annotated[list[Question], Field(min_length=1, max_length=4), AfterValidator(_check_unique_ids)]


class Card(BaseModel):
    questions: Questions


class DocSpec(BaseModel):
    name: str  # 不去空白：结尾的空格要判为非法
    spec: NonEmptyStr
    category: str  # 同样不去空白；类别名和设定名用同一套名字规则

    @field_validator("name", "category")
    @classmethod
    def _is_filename(cls, value: str) -> str:
        try:
            return docs.check_name(value)
        except InvalidInput as exc:
            raise ValueError(str(exc)) from exc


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
    intro: NonEmptyStr  # 总览的世界观卡每站下面那一行说明
    docs: Annotated[list[str], Field(min_length=1)]


class PlanTarget(QuestionSet):
    id: NonEmptyStr
    title: NonEmptyStr
    spec: NonEmptyStr
    # 不用模块里的 Questions：它同时约束追问卡，放宽会让追问卡也能为空
    questions: Annotated[list[Question], Field(max_length=4), AfterValidator(_check_unique_ids)]
    target_words: Optional[Annotated[int, Field(gt=0)]] = None

    @model_validator(mode="after")
    def _questions_unless_chapter(self):
        # 章直接按故事卡写，不问作者问题；卷纲和故事卡必须至少问一个
        if self.id != "chapter" and not self.questions:
            raise ValueError(f"目标 {self.id} 至少要有 1 个问题")
        return self


class PlanGuide(BaseModel):
    targets: list[PlanTarget]
    max_rounds: Annotated[StrictInt, Field(gt=0)] = 1

    @model_validator(mode="after")
    def _exactly_three_targets(self):
        # 规划流程只认这三个目标，多一个少一个都没有对应的处理
        ids = sorted(t.id for t in self.targets)
        if ids != ["card", "chapter", "outline"]:
            raise ValueError(f"targets 的 id 必须恰好是 outline、card、chapter 各一个，现在是：{ids}")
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


class Followup(BaseModel):
    done: StrictBool
    card: Optional[Card] = None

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
    """追问回复：{'done', 'card'}。找不到 JSON 或结构不合格抛 AgentOutputError。"""
    return _validate(Followup, extract_json(reply), "追问回复").model_dump()


# 单独成行的【名】；正文行内的【火球术】不是分隔符
_DOC_TAG = re.compile(r"^[ \t\r]*【([^【】\n]+)】[ \t\r]*$", re.MULTILINE)
_NEW_DOC_NAME_MAX = 12  # 比设定名上限（30）严：正文里单独成行的长短语多半是小标题，不是新文件
_NEW_DOC_MAX = 5


def _is_new_doc_name(name: str) -> bool:
    if len(name) > _NEW_DOC_NAME_MAX:
        return False
    try:
        docs.check_name(name)
    except InvalidInput:
        return False
    return True


def parse_docs(reply: str, names: list[str], taken_names: Optional[set[str]] = None) -> dict[str, str]:
    """起草回复：按单独成行的【文件名】切分，返回 {文件名: 全文}：先 names 的顺序，再新文件按出现顺序。
    【名.md】等价于【名】。names 里缺文件或内容为空抛 AgentOutputError。
    taken_names 为 None：只认 names 里的名字，别的【…】不当分隔。
    taken_names 不为 None：它是不允许占用的名字（已有的全部设定名）；名字合法且不超过 12 字的其它单独成行的【X】
    当作新文件，一次回复最多 5 个，超出的当正文；X 与 names 或 taken_names 重名抛 AgentOutputError。
    已知局限：正文里单独成行的短词（如【火球术】）仍会被当成新文件，这由 Service 和提示词约束（只在允许新增派系时才开这个模式）。"""
    tags = []  # (名字, 标签行起点, 标签行终点)，同名只认第一次出现
    seen = set()
    for match in _DOC_TAG.finditer(reply):
        name = match.group(1).strip().removesuffix(".md")
        if name in seen:
            continue
        if name not in names:
            if taken_names is None or not _is_new_doc_name(name):
                continue
            if name in taken_names:
                raise AgentOutputError(f"新文件的名字和已有设定重名：{name}")
            if len(seen - set(names)) >= _NEW_DOC_MAX:
                continue
        seen.add(name)
        tags.append((name, match.start(), match.end()))
    sections = {}
    for i, (name, _, end) in enumerate(tags):
        stop = tags[i + 1][1] if i + 1 < len(tags) else len(reply)
        sections[name] = reply[end:stop].strip()
    for name in names:
        if not sections.get(name):
            raise AgentOutputError(f"起草回复缺少文件：{name}")
    new_names = [name for name, _, _ in tags if name not in names]
    for name in new_names:
        if not sections[name]:
            raise AgentOutputError(f"新文件内容是空的：{name}")
    return {name: sections[name] for name in [*names, *new_names]}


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
    """校验规划指导文件（卷纲、故事卡、章三个目标），不合格抛 InvalidInput；缺省的 max_rounds 补成 1。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidInput(f"规划指导文件不是合法的 JSON：{exc}") from exc
    try:
        guide = PlanGuide.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"规划指导文件：{describe_errors(exc)}") from exc
    return guide.model_dump()


BOOK_NAME_COUNT = 3
_BOOK_NAME_LEN = (4, 16)  # 与 prompts/book_name.md 的"每个 4 到 16 个字"一致


def _check_book_name(name: str) -> str:
    name = name.strip()
    if not _BOOK_NAME_LEN[0] <= len(name) <= _BOOK_NAME_LEN[1]:
        raise ValueError(f"书名要 {_BOOK_NAME_LEN[0]} 到 {_BOOK_NAME_LEN[1]} 个字：{name!r}")
    # 只许文字、数字和空格：isalnum 对汉字、字母、数字为真，对中英文标点、书名号、引号、符号都为假
    if not all(c.isalnum() or c == " " for c in name):
        raise ValueError(f"书名里不能有标点或符号：{name!r}")
    return name


class BookNames(BaseModel):
    names: list[StrictStr]

    @field_validator("names")
    @classmethod
    def _check_names(cls, names: list[str]) -> list[str]:
        if len(names) != BOOK_NAME_COUNT:
            raise ValueError(f"要恰好 {BOOK_NAME_COUNT} 个书名，收到 {len(names)} 个")
        names = [_check_book_name(n) for n in names]
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("书名之间不能重复")
        return names


def parse_book_names(reply: str) -> list[str]:
    """书名候选：{"names": [3 个书名]} -> 书名列表。不合格抛 AgentOutputError。"""
    return _validate(BookNames, extract_json(reply), "书名候选").names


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
