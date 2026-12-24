"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

模型回复解析失败抛 AgentOutputError；指导文件（配置）不合格抛 InvalidInput。
具体到模型回复：parse_outline_proposal、parse_card_plan、parse_check 等不合格都抛 AgentOutputError。
结果都是字典/列表。
"""

import json
import logging
import re
from typing import Annotated, Literal, Optional

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.skills.switches import switch_names
from novel_platform.storage import beats, cardplan, docs, ledger, plan, units
from novel_platform.storage.lines import NAME_MAX as LINE_NAME_MAX
from novel_platform.storage.outline_plan import DIRECTION_COUNT
from novel_platform.storage.resources import KINDS as RESOURCE_KINDS

logger = logging.getLogger(__name__)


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


# 聊天问题卡：1~4 个问题，id 不重复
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


class Step(BaseModel):
    id: NonEmptyStr
    title: NonEmptyStr
    intro: NonEmptyStr  # 总览的世界观卡每站下面那一行说明
    docs: Annotated[list[str], Field(min_length=1)]
    questions: Questions  # 流程图里作者要答的固定问题
    required: list[str] = []
    max_rounds: Annotated[StrictInt, Field(gt=0)] = 2  # 本步追问轮数上限，也是作者"再改改"的次数上限

    @model_validator(mode="after")
    def _required_in_questions(self):
        ids = {q.id for q in self.questions}
        unknown = [r for r in self.required if r not in ids]
        if unknown:
            raise ValueError(f"required 里有不是本步问题的 id：{unknown}")
        return self


class PlanTarget(BaseModel):
    id: NonEmptyStr
    title: NonEmptyStr
    spec: NonEmptyStr
    target_words: Optional[Annotated[int, Field(gt=0)]] = None


class PlanStep(BaseModel):
    """卷页固定流程的一步（主线、卷纲）：固定问题、追问上限、技巧名单的写法同世界观的 Step。
    draft_first 为真的步没有固定问题，一进这一步就起草（卷纲）；为假的步要有 1 到 4 个固定问题。"""

    id: NonEmptyStr
    title: NonEmptyStr
    questions: Annotated[list[Question], Field(max_length=4), AfterValidator(_check_unique_ids)]
    draft_first: StrictBool = False
    max_rounds: Annotated[StrictInt, Field(gt=0)] = 2  # 追问上限，也是作者看稿后"再改改"的次数上限

    @model_validator(mode="after")
    def _questions_match_draft_first(self):
        if self.draft_first and self.questions:
            raise ValueError(f"{self.id}：先起草的步（draft_first）不问固定问题，questions 要为空")
        if not self.draft_first and not self.questions:
            raise ValueError(f"{self.id}：至少要有一个固定问题")
        return self


class PlanGuide(BaseModel):
    targets: list[PlanTarget]
    volume_steps: list[PlanStep]  # 进卷页的固定流程，按先后：主线、卷纲

    @model_validator(mode="after")
    def _volume_step_ids(self):
        # 程序按 id 认每一步（做完记录、存下怎么写），步骤和先后必须和 plan.VOLUME_STEPS 对上
        ids = tuple(s.id for s in self.volume_steps)
        if ids != plan.VOLUME_STEPS:
            raise ValueError(f"volume_steps 的 id 必须依次是 {'、'.join(plan.VOLUME_STEPS)}，现在是：{list(ids)}")
        return self

    @model_validator(mode="after")
    def _exactly_two_targets(self):
        # 程序按 id 取这两个目标，多一个少一个都没有对应的处理
        ids = sorted(t.id for t in self.targets)
        if ids != ["chapter", "outline"]:
            raise ValueError(f"targets 的 id 必须恰好是 outline、chapter 各一个，现在是：{ids}")
        return self


class Guide(BaseModel):
    docs: Annotated[list[DocSpec], Field(min_length=1)]
    steps: Annotated[list[Step], Field(min_length=1)]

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
    """把 pydantic 的错误整理成一行中文说明：位置：原因；位置：原因。校验函数抛的 ValueError，pydantic 会在前面加
    英文的 "Value error, "，作者看到的是中文原因，去掉它。"""
    parts = []
    for err in exc.errors():
        loc = ".".join(_FIELD_LABELS.get(p, str(p)) if isinstance(p, str) else str(p) for p in err["loc"])
        # 校验函数抛的 ValueError 已经是中文原因；pydantic 自带的类型、长度错误是英文，按类型换成中文
        msg = err["msg"].removeprefix("Value error, ") if err["type"] == "value_error" else _type_reason(err["type"])
        parts.append(f"{loc}：{msg}" if loc else msg)
    return "；".join(parts)


# 模型回复里常见字段的中文叫法；没列的原样显示
_FIELD_LABELS = {"directions": "方向列表", "title": "标题", "desc": "说明"}


def _type_reason(err_type: str) -> str:
    if err_type == "missing":
        return "模型没有给出这一项"
    if err_type.endswith("_too_short") or err_type == "too_short":
        return "太短或是空的"
    if err_type.endswith("_too_long") or err_type == "too_long":
        return "太长"
    return "格式不对"


def _validate(model, data, what: str, context: dict | None = None):
    """用 pydantic 模型校验模型回复里取出的数据，返回模型实例；不合格抛 AgentOutputError。
    context 是校验时要对照的外部材料（比如名单），模型里的校验函数从 info.context 取。"""
    try:
        return model.model_validate(data, context=context)
    except ValidationError as exc:
        raise AgentOutputError(f"{what}不合格：{describe_errors(exc)}") from exc


def _none_as_empty(value):
    return "" if value is None else value


class _Skipped(BaseModel):
    n: Annotated[StrictInt, Field(ge=1)]  # 被跳过的固定问题序号，从 1 起
    reason: NonEmptyStr


class Respond(BaseModel):
    """回应：对作者的话说一句，再决定问一个问题还是起草。多余的字段（模型自作主张加的）一律忽略。"""

    say: Annotated[str, BeforeValidator(_none_as_empty)] = ""
    action: Literal["ask", "draft"]
    question: Annotated[str, BeforeValidator(_none_as_empty)] = ""
    fixed: Annotated[StrictInt, Field(ge=0)] = 0  # 问第几个固定问题（从 1 起）；0 是自己追问的
    skipped: list[_Skipped] = []


def parse_respond(reply: str) -> dict:
    """回应回复：{'say', 'action', 'question', 'fixed', 'skipped'}。找不到 JSON 或结构不合格抛 AgentOutputError。
    只管形状；固定问题能不能这样问、追问有没有超限由流程图按状态判断。"""
    return _validate(Respond, extract_json(reply), "回应回复").model_dump()


class ReviewTalk(BaseModel):
    """看稿时对作者一句话的判断：讨论（稿不动）还是改稿，外加回作者的一句话。多余的字段一律忽略。"""

    say: NonEmptyStr
    action: Literal["discuss", "revise"]


def parse_review_talk(reply: str) -> dict:
    """看稿时的判断回复：{'say', 'action'}。找不到 JSON 或结构不合格抛 AgentOutputError。
    只管形状；改稿次数用没用完由流程图判断。"""
    return _validate(ReviewTalk, extract_json(reply), "看稿判断回复").model_dump()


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
    当作新文件，一次回复最多 5 个，超出的当正文。X 是已有设定、但不在 names 里（不归这一步改）：这一段整段丢掉、记一条日志，
    不报错——作者已有的那份设定不动，报错重问模型多半还会再写，流程就卡在出错暂停。
    已知局限：正文里单独成行的短词（如【火球术】）仍会被当成新文件，这由 Service 和提示词约束（只在允许新增派系时才开这个模式）。"""
    tags = []  # (名字, 标签行起点, 标签行终点)，同名只认第一次出现；名字为 None 是要丢掉的段（只当分隔）
    seen = set()
    for match in _DOC_TAG.finditer(reply):
        name = match.group(1).strip().removesuffix(".md")
        if name in seen:
            continue
        if name not in names:
            if taken_names is None:
                continue
            if name in taken_names:
                logger.warning(f"起草回复写了不归这一步改的已有设定【{name}】，这一段丢掉")
                tags.append((None, match.start(), match.end()))
                continue
            if not _is_new_doc_name(name) or len(seen - set(names)) >= _NEW_DOC_MAX:
                continue
        seen.add(name)
        tags.append((name, match.start(), match.end()))
    sections = {}
    for i, (name, _, end) in enumerate(tags):
        stop = tags[i + 1][1] if i + 1 < len(tags) else len(reply)
        if name is not None:
            sections[name] = reply[end:stop].strip()
    for name in names:
        if not sections.get(name):
            raise AgentOutputError(f"起草回复缺少文件：{name}")
    new_names = [name for name, _, _ in tags if name is not None and name not in names]
    for name in new_names:
        if not sections[name]:
            raise AgentOutputError(f"新文件内容是空的：{name}")
    return {name: sections[name] for name in [*names, *new_names]}


def split_extras(reply: str, reserved) -> tuple[str, dict[str, str]]:
    """从起草回复里切出保留标签（单独成行的【结构建议】之类）各自的内容，返回 (剩下的回复, {标签: 内容})。
    一块从标签行到下一个单独成行的【…】（或结尾）；同名只认第一块，重复的块直接丢掉。保留标签不能被当成文件名，所以先于 parse_docs 切走。"""
    matches = list(_DOC_TAG.finditer(reply))
    extras: dict[str, str] = {}
    kept, cursor = [], 0
    for i, match in enumerate(matches):
        name = match.group(1).strip()
        if name not in reserved:
            continue
        stop = matches[i + 1].start() if i + 1 < len(matches) else len(reply)
        kept.append(reply[cursor : match.start()])
        cursor = stop
        extras.setdefault(name, reply[match.end() : stop].strip())
    kept.append(reply[cursor:])
    return "".join(kept), extras


def parse_draft(reply: str, names: list[str], taken_names: Optional[set[str]] = None, reserved=()) -> dict:
    """世界观起草回复 -> {"docs": parse_docs 的结果, "extras": {保留标签: 内容}}；extras 只切出来，怎么用由写盘处决定。"""
    rest, extras = split_extras(reply, reserved)
    return {"docs": parse_docs(rest, names, taken_names), "extras": extras}


def parse_guide(text: str) -> dict:
    """校验指导文件（世界观的站和设定清单），不合格抛 InvalidInput。"""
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
    """校验规划指导文件（卷纲、章两个目标，卷页固定流程的两步「主线」「卷纲」），不合格抛 InvalidInput。"""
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


OUTLINE_FIRST_SECTION = "这一卷讲什么"  # 卷纲必须的第一节，提示词 plan_outline_draft.md 里写的同名


def parse_outline_proposal(reply: str) -> dict:
    """卷纲草稿 {"body"}：整段 Markdown 原样返回。要有"这一卷讲什么"一节（聊天里的建议卡和卷纲预览都靠它），
    没有或是空的当格式错误，让模型重写。"""
    body = reply.strip()
    if not plan.section_text(body, OUTLINE_FIRST_SECTION):
        raise AgentOutputError(f"卷纲缺少“{OUTLINE_FIRST_SECTION}”一节或这一节是空的")
    return {"body": body}


class Direction(BaseModel):
    title: Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    desc: Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Directions(BaseModel):
    directions: list[Direction]

    @field_validator("directions")
    @classmethod
    def _check_count(cls, items: list[Direction]) -> list[Direction]:
        if len(items) != DIRECTION_COUNT:
            raise ValueError(f"要恰好 {DIRECTION_COUNT} 个方向，收到 {len(items)} 个")
        if len({d.title.casefold() for d in items}) != len(items):
            raise ValueError("方向的标题之间不能重复")
        return items


def parse_directions(reply: str) -> list[dict]:
    """三个方向：{"directions": [{"title", "desc"} × 3]} -> [{title, desc}]。不合格抛 AgentOutputError。"""
    return [d.model_dump() for d in _validate(Directions, extract_json(reply), "方向").directions]


# ---- 节拍：提议、检验、卡页方向里顺带的建议 ----

BEAT_SUGGESTION_MAX = 4  # 卡页方向里最多顺带建议几个节拍
_BeatText = Annotated[StrictStr, StringConstraints(strip_whitespace=True, max_length=beats.TEXT_MAX)]


class _BeatItem(BaseModel):
    """模型写的一个节拍；字段名是中文，和 prompts/beats.md 约定的一致。缺的字段按空串补。"""

    who: _BeatText = Field("", alias="谁")
    place: _BeatText = Field("", alias="地点")
    line: _BeatText = Field("", alias="线")
    goal: Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=beats.TEXT_MAX)] = (
        Field(alias="目标")
    )
    conflict: _BeatText = Field("", alias="冲突")
    outcome: _BeatText = Field("", alias="结果")
    plant: _BeatText = Field("", alias="埋下")
    close_seed: _BeatText = Field("", alias="回收伏笔")
    why: _BeatText = Field("", alias="理由")
    change: _BeatText = Field("", alias="主角变化")
    note: _BeatText = Field("", alias="备注")

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, value):
        return {k: v for k, v in value.items() if v is not None} if isinstance(value, dict) else value


def _beat_fields(item: _BeatItem, line_ids: dict[str, str], seed_codes: dict[str, str], *, strict: bool) -> dict:
    """把线名、伏笔编号转成 id。strict：对不上就抛 AgentOutputError（让模型重问）；否则只丢掉对不上的那一项（挂线，或回收的伏笔）。"""
    line_id = None
    if item.line:
        if item.line in line_ids:
            line_id = line_ids[item.line]
        elif strict:
            raise AgentOutputError(f"线名不在线库里：{item.line}（线只能用线库里已有的线名；不挂线就不写）")
    seed_id = None
    if item.close_seed:
        if item.close_seed in seed_codes:
            seed_id = seed_codes[item.close_seed]
        elif strict:
            raise AgentOutputError(
                f"伏笔编号不在清单里：{item.close_seed}（只能用没收的伏笔清单里的编号；不收伏笔就不写）"
            )
    return {
        "who": item.who,
        "place": item.place,
        "line_id": line_id,
        "goal": item.goal,
        "conflict": item.conflict,
        "outcome": item.outcome,
        "plant": item.plant,
        "why": item.why,
        "change": item.change,
        "note": item.note,
        "close_seed_id": seed_id,
    }


def parse_beats(reply: str, line_ids: dict[str, str], seed_codes: dict[str, str]) -> list[dict]:
    """{"beats": [{谁, 地点, 线, 目标, 冲突, 结果, 理由, 主角变化, 备注, 埋下, 回收伏笔}…]} -> 节拍字段字典的列表（线名、伏笔编号已转成 id）。
    理由、主角变化、备注可以不写，缺了是空串。
    不合格（没有节拍、字段太长、线名或伏笔编号对不上）抛 AgentOutputError。"""
    items = extract_json(reply).get("beats")
    if not isinstance(items, list) or not items:
        raise AgentOutputError("beats 必须是一个非空数组")
    parsed = [_validate(_BeatItem, item, f"第 {n} 个节拍") for n, item in enumerate(items, 1)]
    return [_beat_fields(item, line_ids, seed_codes, strict=True) for item in parsed]


def parse_direction_beats(reply: str, line_ids: dict[str, str]) -> list[dict]:
    """卡页方向的回复里顺带的"节拍建议"（可选，最多 BEAT_SUGGESTION_MAX 个）。只是附带的，所以宽松：
    写不合格的节拍直接丢掉，线名对不上只丢掉挂线，不让方向跟着重问。"""
    items = extract_json(reply).get("节拍建议")
    found = []
    for raw in items if isinstance(items, list) else []:
        try:
            item = _BeatItem.model_validate(raw)
        except ValidationError:
            continue
        found.append(_beat_fields(item, line_ids, {}, strict=False))
    return found[:BEAT_SUGGESTION_MAX]


# ---- 卷页「主线」一步的起草 ----

MAINLINE_MIN_NODES = 2  # 至少有开头和卷末
# 文字稿里每个节点逐行列的栏：(栏名, 节点字段)；回收伏笔显示模型写的编号
_MAINLINE_ROWS = (
    ("谁", "who"),
    ("地点", "place"),
    ("冲突", "conflict"),
    ("结果", "outcome"),
    ("主角变化", "change"),
    ("理由", "why"),
    ("备注", "note"),
    ("埋下", "plant"),
    ("回收", "close_seed"),
)


_PREVIEW_KEYS = ("goal", "who", "place", "conflict", "outcome", "change", "why", "note", "plant")


class _MainlineLine(BaseModel):
    name: Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=LINE_NAME_MAX)] = (
        Field(alias="名字")
    )
    role: Annotated[StrictStr, StringConstraints(strip_whitespace=True, max_length=plan.TEXT_MAX)] = Field(
        "", alias="作用"
    )


def _mainline_doc(nodes: list[tuple[int, dict, str]], role: str) -> str:
    """给作者看稿的文字稿：每个节点一段"顺序. 目标"，下面逐行写各栏，空的不写。nodes 每项 (顺序, 节点字段, 回收的编号)。"""
    blocks = [f"作用：{role}"] if role else []
    for n, fields, code in nodes:
        values = {**fields, "close_seed": code}
        rows = [f"{label}：{values[key]}" for label, key in _MAINLINE_ROWS if values[key]]
        blocks.append("\n".join([f"{n}. {fields['goal']}", *rows]))
    return "\n\n".join(blocks)


def parse_mainline(reply: str, seed_codes: dict[str, str], line_names: set[str], main_name: str | None) -> dict:
    """主线起草回复 {"线": {名字, 作用} 或 null, "节点": [{谁, 地点, 目标, 冲突, 结果, 主角变化, 理由, 备注, 埋下, 回收伏笔}…]}
    -> {"line": {name, role} 或 None, "nodes": [节点字段字典…], "docs": {"主线：<线名>": 文字稿},
        "preview": {"name": 线名, "role": 新线的作用（已有主线时空串）, "nodes": [{goal, who, place, conflict, outcome, change, why, note,
        plant, close}…]}}；preview 给页面逐个画节点，close 是回收的伏笔编号（没有是空串）。
    seed_codes 是没收的伏笔 {编号: id}；line_names 是线库里全部线名（含待确认的）；main_name 是书里已有的主线名，没有是 None
    （有主线时「线」一律忽略，节点接在已有主线上）。节点的线在写库时才定（挂主线），所以节点里的「线」忽略。
    不合格抛 AgentOutputError 让模型重写：节点不到两个、某栏超长、目标空、回收的编号不在清单里、
    没有主线时新线名空或和线库里的线重名。伏笔（埋下、回收）可以全空，不做必填或比例校验。"""
    data = extract_json(reply)
    raw_nodes = data.get("节点")
    if not isinstance(raw_nodes, list) or len(raw_nodes) < MAINLINE_MIN_NODES:
        raise AgentOutputError(f"节点必须是数组，至少 {MAINLINE_MIN_NODES} 个（第一个是开头，最后一个是卷末）")
    line = None
    if main_name is None:
        if not isinstance(data.get("线"), dict):
            raise AgentOutputError("书里还没有主线：要写「线」{名字, 作用}")
        found = _validate(_MainlineLine, data["线"], "线")
        if found.name in line_names:
            raise AgentOutputError(f"线库里已经有一条叫「{found.name}」的线，主线要换一个名字")
        line = {"name": found.name, "role": found.role}
    nodes, shown = [], []
    for n, raw in enumerate(raw_nodes, 1):
        item = _validate(_BeatItem, raw, f"第 {n} 个节点").model_copy(update={"line": ""})
        fields = _beat_fields(item, {}, seed_codes, strict=True)
        nodes.append(fields)
        shown.append((n, fields, item.close_seed))
    name = main_name if line is None else line["name"]
    role = line["role"] if line else ""
    preview = {
        "name": name,
        "role": role,
        "nodes": [{**{key: fields[key] for key in _PREVIEW_KEYS}, "close": code} for _, fields, code in shown],
    }
    return {"line": line, "nodes": nodes, "docs": {f"主线：{name}": _mainline_doc(shown, role)}, "preview": preview}


class _Link(BaseModel):
    from_id: StrictStr
    to_id: StrictStr
    link: Literal["所以", "但是", "断了"]


class _BeatVerdict(BaseModel):
    id: StrictStr
    state_changed: StrictBool
    exposes_gap: StrictBool
    opponent_harder: StrictBool
    reasons: dict[str, StrictStr] = Field(default_factory=dict)  # 三项里不满足的，写原因


class _BeatsCheck(BaseModel):
    links: list[_Link]
    items: list[_BeatVerdict]


def parse_beats_check(reply: str, beat_ids: set[str]) -> dict:
    """节拍检验：{"links": [{from_id, to_id, link}], "items": [{id, state_changed, exposes_gap, opponent_harder, reasons}]}。
    引用的节拍 id 必须在这一卷的节拍里，否则抛 AgentOutputError。"""
    result = _validate(_BeatsCheck, extract_json(reply), "节拍检验结果")
    mentioned = {x for link in result.links for x in (link.from_id, link.to_id)} | {v.id for v in result.items}
    if stray := sorted(mentioned - beat_ids):
        raise AgentOutputError(f"检验结果里有不在这一卷的节拍编号：{'、'.join(stray)}")
    return result.model_dump()


def _blank_card_as_none(value):
    """模型不想给补卡时常写成两项都空的对象。"""
    if isinstance(value, dict) and not any(str(value.get(k) or "").strip() for k in ("标题", "故事")):
        return None
    return value


def _whole_float_as_int(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


_OptionalText = Annotated[StrictStr, BeforeValidator(_none_as_empty)]


class _ReviewCard(BaseModel):
    title: NonEmptyStr = Field(alias="标题")
    story: NonEmptyStr = Field(alias="故事")


class _Finding(BaseModel):
    chapter: NonEmptyStr = Field(alias="本卡")
    category: Literal["冲突", "缺前提", "像伏笔", "读者视角", "可以更精彩"] = Field(alias="类别")
    against: _OptionalText = Field("", alias="对照")
    problem: NonEmptyStr = Field(alias="问题")
    advice: _OptionalText = Field("", alias="建议")
    skill: _OptionalText = Field("", alias="技巧")
    quote: _OptionalText = Field("", alias="原句")
    card: Annotated[_ReviewCard | None, BeforeValidator(_blank_card_as_none)] = Field(None, alias="补卡")


class _Tension(BaseModel):
    chapter: NonEmptyStr = Field(alias="本卡")
    score: Annotated[StrictInt, Field(ge=1, le=5), BeforeValidator(_whole_float_as_int)] = Field(alias="分")


class _Review(BaseModel):
    findings: list[_Finding] = Field(alias="问题")
    tension: list[_Tension] = Field(alias="张力")


def _card_chapter(text: str, chapter_nos: set[int]) -> int:
    """「本卡」要写成「第 N 章」且 N 是这张卡的章号，否则抛 AgentOutputError（重问）。"""
    found = re.fullmatch(r"第\s*(\d+)\s*章", text)
    if found is None or int(found.group(1)) not in chapter_nos:
        raise AgentOutputError(f"「本卡」要写成这张卡里的「第 N 章」：{text}")
    return int(found.group(1))


def parse_review(reply: str, chapter_nos: set[int]) -> dict:
    """并入正文前的审核：{items: [{chapter, category, against, problem, advice, skill, quote, card: {title, story}|None}],
    tension: {第几章: 分}}。类别不在名单、章号不对抛 AgentOutputError。"""
    result = _validate(_Review, extract_json(reply), "审核结果")
    items = [{**x.model_dump(), "chapter": _card_chapter(x.chapter, chapter_nos)} for x in result.findings]
    return {"items": items, "tension": {_card_chapter(x.chapter, chapter_nos): x.score for x in result.tension}}


class ChapterCheck(BaseModel):
    reached: StrictBool
    note: StrictStr = ""


def parse_check(reply: str) -> dict:
    """一章写完后的章末检查结果：{"reached", "note"}。找不到 JSON 或结构不合格抛 AgentOutputError。"""
    result = _validate(ChapterCheck, extract_json(reply), "章检查结果")
    return {"reached": result.reached, "note": result.note.strip()}


# ---- 故事卡规划（拆章）：字段名按 prompts/plan_chapters.md 约定，是中文 ----

_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=plan.TEXT_MAX)
]  # 和 plan.check_text 同一个上限
_PLOT_KEYWORDS = (1, 3)  # 情节类"不发的东西"的关键词个数
_NEED_KINDS = ("设定", "人物")


class _Need(BaseModel):
    kind: Literal["设定", "人物"] = Field(alias="类型")
    name: NonEmptyStr = Field(alias="名称")


class _Withheld(BaseModel):
    name: NonEmptyStr = Field(alias="名称")
    kind: Literal["人物", "设定", "情节"] = Field(alias="类型")
    keywords: list[StrictStr] = Field(default_factory=list, alias="关键词")


class _PersonShift(BaseModel):
    person: NonEmptyStr = Field(alias="人物")
    before: _Text = Field("", alias="从")
    after: _Text = Field(alias="到")
    chapter: StrictInt = Field(alias="发生在章")


class _LineUse(BaseModel):
    """单元或章里涉及的一条线。线名是否合格在 CardPlan._cross_checks 里一起查。"""

    name: NonEmptyStr = Field(alias="线")
    note: _Text = Field("", alias="说明")
    closes_line: StrictBool = Field(False, alias="收了这条线")


class _PlannedUnit(BaseModel):
    number: StrictInt = Field(alias="单元")
    name: _Text = Field("", alias="名称")
    phase: str | None = Field(None, alias="起承转合")
    functions: list[StrictStr] = Field(alias="功能")
    secondary: list[StrictStr] = Field(default_factory=list, alias="次要目标")
    lines: list[_LineUse] = Field(default_factory=list, alias="线")


def _yes_no(value):
    """ "是／否"（模型常这样写）和布尔都收；空、没写当否。别的值留给校验去报错。"""
    if value in ("是", "true", "True"):
        return True
    if value in ("否", "", None, "false", "False"):
        return False
    return value


_YesNo = Annotated[bool, BeforeValidator(_yes_no)]


class _PlannedSeed(BaseModel):
    """这一章打算埋的一笔伏笔。线可空（不挂线）；线名是否合格在 CardPlan._cross_checks 里查。"""

    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=plan.TEXT_MAX)] = Field(
        alias="内容"
    )
    plan_close: _Text = Field("", alias="打算在哪收")
    line: StrictStr | None = Field(None, alias="线")


class _SeedClose(BaseModel):
    """这一章要收的一笔伏笔：编号是输入清单里的 S1、S2……，或本次规划里更早的章自己埋的 P<章号>-<序号>。"""

    code: NonEmptyStr = Field(alias="编号")


class _PlannedKnowing(BaseModel):
    """这一章让谁知道哪件事：事实是一句话，谁是人物名或「读者」。"""

    fact: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=ledger.FACT_MAX)] = Field(
        alias="事实"
    )
    who: NonEmptyStr = Field(alias="谁")


class _PlannedChapter(BaseModel):
    number: StrictInt = Field(alias="章号")
    unit: StrictInt = Field(alias="单元")
    # 沿用的章内容由服务器从库里取，所以功能、章末情形等可以不写（写了也不采用）；新内容的章由 _reuse_problems 查功能非空
    task: _Text = Field("", alias="功能")
    end_state: _Text = Field("", alias="章末情形")
    needs: list[_Need] = Field(default_factory=list, alias="需要的设定")
    withheld: list[_Withheld] = Field(default_factory=list, alias="不发的东西")
    lines: list[_LineUse] = Field(default_factory=list, alias="线")
    switches: list[StrictStr] = Field(default_factory=list, alias="开关")
    reuse: StrictInt | None = Field(None, alias="沿用第几章")
    replaces: StrictInt | None = Field(None, alias="改写第几章")
    reason: _Text = Field("", alias="理由")
    plant: list[_PlannedSeed] = Field(default_factory=list, alias="本章埋伏笔")
    close: list[_SeedClose] = Field(default_factory=list, alias="本章收伏笔")
    # 新章、改写章必填 1–5（_reuse_problems 查）；沿用的章取库里的，可以不写
    tension: StrictInt | None = Field(None, alias="张力", ge=1, le=plan.TENSION_MAX)
    knowings: list[_PlannedKnowing] = Field(default_factory=list, alias="谁知道")

    @field_validator("knowings", mode="before")
    @classmethod
    def _ignored_without_ledger(cls, value, info: ValidationInfo):
        """书里没有参照线（names["账本"] 为假）时信息账本不启用：模型写了「谁知道」也整个丢掉，不校验、不报错。"""
        return value if (info.context or {}).get("names", {}).get("账本") else []


_STATUS_SUFFIX = re.compile(r"(?:[（(［\[][^）)］\]]*[）)］\]]\s*)+$")


class _ResourceChange(BaseModel):
    person: NonEmptyStr = Field(alias="人物")
    resource: NonEmptyStr = Field(alias="资源")
    kind: StrictStr = Field(alias="变化")
    chapter: StrictInt = Field(alias="发生在章")
    note: _Text = Field("", alias="说明")

    @field_validator("resource")
    @classmethod
    def _strip_status_suffix(cls, value: str, info: ValidationInfo) -> str:
        """名单里资源写成"名字［现在：持有］"，模型有时把括号里的状态也抄成名字。比对和落库前统一剥掉末尾的"（…）""［…］"；
        真实资源名可能自带括号（"怀表（旧）"），所以人物已有的名字先精确匹配，不中才剥。"""
        known = ((info.context or {}).get("names", {}).get("资源", {})).get(info.data.get("person"), ())
        if value in known:
            return value
        return _STATUS_SUFFIX.sub("", value).strip() or value


class _NewLine(BaseModel):
    """新线候选。后面五项都可以不写：三段文字、"是否主线""是否长线"（缺省否）；作者采纳前都只是建议。"""

    name: NonEmptyStr = Field(alias="名称")
    role: _Text = Field("", alias="作用")
    main_impact: _Text = Field("", alias="怎么影响主线")
    planned_clash: _Text = Field("", alias="会和哪条线相撞")
    people_note: _Text = Field("", alias="涉及人物关系")
    is_main: _YesNo = Field(False, alias="是否主线")
    is_long: _YesNo = Field(False, alias="是否长线")


def _new_line_dicts(new_lines: list[_NewLine], main_taken: bool = False) -> list[dict]:
    """新线候选 -> 落库用的字典（同名只留最后一条）。全书只有一条主线：库里已有主线（main_taken）或前面的候选已经标了主线，
    后面的"是否主线"忽略。"""
    out = {}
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


def _find_need(names: dict, need: _Need) -> str | None:
    """名字对到 ref：先在它声明的那一类名单里找，找不到再看另一类（模型常把类型标错，名字却是真的）。"""
    order = [need.kind, *(k for k in _NEED_KINDS if k != need.kind)]
    return next((names[k][need.name] for k in order if need.name in names[k]), None)


def _resource_problems(changes: list[_ResourceChange], names: dict, count: int) -> list[str]:
    """资源变化的校验（附录 1.4 第 7 条）：按章顺序走一遍，"使用""消耗""变化"的资源必须是人物已有的，或这张卡前面刚"获得"
    且还没"消耗"的。names["资源"] 是 {人物名: [已有资源名]}。"""
    problems, usable = [], {}
    for r in sorted(changes, key=lambda r: r.chapter):  # 稳定排序：同一章里按模型写的先后
        if r.person not in names["人物"]:
            problems.append(f"资源变化里的人物「{r.person}」不在人物名单里")
            continue
        if r.kind not in RESOURCE_KINDS:
            problems.append(f"资源变化「{r.resource}」的种类只能是 {'、'.join(RESOURCE_KINDS)}：{r.kind!r}")
            continue
        if not 1 <= r.chapter <= count:
            problems.append(f"资源变化「{r.resource}」发生在第 {r.chapter} 章，这一章不存在")
            continue
        have = usable.setdefault(r.person, set(names.get("资源", {}).get(r.person, ())))
        if r.kind == RESOURCE_KINDS[0]:
            have.add(r.resource)
        elif r.resource not in have:
            problems.append(
                f"第 {r.chapter} 章{r.person}「{r.kind}」的资源「{r.resource}」不是他已有的，也不是这张卡前面刚获得的"
            )
        elif r.kind == RESOURCE_KINDS[2]:
            have.discard(r.resource)
    return problems


def _reuse_problems(chapters: list[_PlannedChapter], existing: set[int]) -> list[str]:
    """重新规划时"沿用／改写现有第 N 章"的校验。existing 是现有章的位置号集合，没有现有章表就是空的。
    沿用、改写的号必须存在、各只能用一次、不能同时沿用又改写；
    沿用的章排到了比以前更靠前的位置，要写理由；不沿用也不改写的章是新内容，功能不能空。"""
    problems, reused, replaced = [], set(), set()
    last_reused = 0
    for c in chapters:
        if c.reuse is not None and c.replaces is not None:
            problems.append(f"第 {c.number} 章不能既写「沿用第几章」又写「改写第几章」")
        if c.reuse is None and c.tension is None:
            problems.append(f"第 {c.number} 章的张力不能是空的：每一章都要打 1 到 {plan.TENSION_MAX} 分")
        if c.reuse is None and c.replaces is None:
            if not c.task:
                problems.append(f"第 {c.number} 章的功能不能是空的")
            continue
        for label, no, used in (("沿用", c.reuse, reused), ("改写", c.replaces, replaced)):
            if no is None:
                continue
            if no not in existing:
                where = (
                    f"现有章表里没有第 {no} 章"
                    if existing
                    else "这张卡现在没有章表，不能写「沿用第几章」「改写第几章」"
                )
                problems.append(f"第 {c.number} 章{label}的第 {no} 章不存在：{where}")
            elif no in used:
                problems.append(f"现有第 {no} 章被{label}了不止一次")
            used.add(no)
        if c.reuse in existing:
            if c.reuse < last_reused and not c.reason:
                problems.append(
                    f"第 {c.number} 章沿用现有第 {c.reuse} 章，但先后和以前不同：要在「理由」里写为什么调整"
                )
            last_reused = max(last_reused, c.reuse)
    for no in sorted(reused & replaced):
        problems.append(f"现有第 {no} 章既被沿用又被改写")
    return problems


_PLANT_CODE = re.compile(r"P(\d+)-(\d+)")  # 本次规划里自己埋的伏笔：第几章的第几笔


def _seed_problems(chapters: list[_PlannedChapter], line_names: set[str], codes) -> list[str]:
    """ "本章埋伏笔""本章收伏笔"的校验（沿用的章内容取自库，模型写的不采用，不查）。埋的伏笔挂的线必须在线库或新线候选里；
    收的编号必须在没收的伏笔清单里（codes 是它的编号集合），或是本次规划里更早的章自己埋的那一笔（P<章号>-<序号>）。"""
    problems = []
    planted = {c.number: len(c.plant) for c in chapters if c.reuse is None}
    for c in (c for c in chapters if c.reuse is None):
        for seed in c.plant:
            if seed.line and seed.line not in line_names:
                problems.append(
                    f"第 {c.number} 章埋的伏笔「{seed.what[:20]}」挂的线「{seed.line}」既不在线库里，也不在新线候选里"
                )
        for close in c.close:
            found = _PLANT_CODE.fullmatch(close.code)
            if found:
                number, index = int(found[1]), int(found[2])
                if not (number < c.number and 1 <= index <= planted.get(number, 0)):
                    problems.append(
                        f"第 {c.number} 章收的伏笔「{close.code}」不对：P 开头的编号只能是更早的章自己埋的第几笔，"
                        f"第 {number} 章没有第 {index} 笔（或不在这一章之前）"
                    )
            elif close.code not in codes:
                problems.append(f"第 {c.number} 章收的伏笔「{close.code}」不在【没收的伏笔】清单里，只能写清单里的编号")
    return problems


class CardPlan(BaseModel):
    story: _Text = Field("", alias="故事")
    endpoint: _Text = Field("", alias="终点")
    person_shifts: list[_PersonShift] = Field(default_factory=list, alias="人物状态变化")
    units: list[_PlannedUnit] = Field(alias="单元表")
    chapters: list[_PlannedChapter] = Field(alias="章表")
    resource_changes: list[_ResourceChange] = Field(default_factory=list, alias="资源变化")
    new_lines: list[_NewLine] = Field(default_factory=list, alias="新线候选")
    questions: list[StrictStr] = Field(default_factory=list, alias="缺信息的问题")

    @model_validator(mode="after")
    def _cross_checks(self, info: ValidationInfo):
        """附录一 1.4 的校验，所有问题一起报，重问时模型能一次改全。names 是 {"设定": {名字: ref}, "人物": {...},
        "线": {已确认的线名: id}, "资源": {人物名: [已有资源名]}}，后两项没给就当线库、资源都是空的。"""
        names, existing = info.context["names"], info.context.get("existing", set())
        count, problems = len(self.chapters), []
        # 1 章数与章号
        try:
            plan.check_chapter_count(count)
        except InvalidInput as exc:
            problems.append(f"{exc}（现在是 {count} 章）")
        if [c.number for c in self.chapters] != list(range(1, count + 1)):
            problems.append("章号要从 1 开始连续编号")
        # 2 末章章末
        if self.chapters and not self.chapters[-1].end_state and self.chapters[-1].reuse is None:
            problems.append("最后一章的章末情形不能是空的")
        problems += _reuse_problems(self.chapters, existing)
        # 3 单元
        if [u.number for u in self.units] != list(range(1, len(self.units) + 1)):
            problems.append("单元号要从 1 开始连续编号")
        used = {c.unit for c in self.chapters}
        for c in self.chapters:
            if c.unit not in {u.number for u in self.units}:
                problems.append(f"第 {c.number} 章属于第 {c.unit} 个单元，单元表里没有这个单元")
        for u in self.units:
            if u.number not in used:
                problems.append(f"第 {u.number} 个单元下没有一章，每个单元至少含一章")
            if not any(f.strip() for f in u.functions):
                problems.append(f"第 {u.number} 个单元的功能不能是空的")
            if u.phase and u.phase not in units.PHASES[1:]:
                problems.append(f"第 {u.number} 个单元的起承转合只能是 {'、'.join(units.PHASES[1:])}：{u.phase!r}")
        # 4、5 需要的设定、不发的东西
        for c in (c for c in self.chapters if c.reuse is None):  # 沿用的章内容取自库，模型写的不采用
            for need in c.needs:
                if _find_need(names, need) is None:
                    problems.append(
                        f"第 {c.number} 章需要的{need.kind}「{need.name}」不在名单里，不要编名单里没有的名字"
                    )
            for item in c.withheld:
                kept = [k.strip() for k in item.keywords if k.strip()]
                if item.kind != "情节":
                    continue
                if not kept:
                    # 缺关键词不值得让整次规划重问：落库时回落成 [名称]，只是越界检查变粗
                    logger.warning("规划第 %s 章不发的情节「%s」没给关键词，改用名称做关键词", c.number, item.name)
                elif len(kept) > _PLOT_KEYWORDS[1]:
                    problems.append(f"第 {c.number} 章不发的情节「{item.name}」要 1 到 3 个关键词")
        # 开关：名字必须在名单里（沿用的章取自库，模型写的不采用）
        allowed = switch_names()
        for c in (c for c in self.chapters if c.reuse is None):
            unknown = [n for n in c.switches if n not in allowed]
            if unknown:
                problems.append(f"第 {c.number} 章的开关「{'、'.join(unknown)}」不在开关名单里，只能从名单里选")
        # 6 线
        confirmed = names.get("线", {})
        candidates = {n.name for n in self.new_lines}
        for where, uses in [(f"第 {u.number} 个单元", u.lines) for u in self.units] + [
            (f"第 {c.number} 章", c.lines) for c in self.chapters if c.reuse is None
        ]:
            for use in uses:
                if use.name not in confirmed and use.name not in candidates:
                    problems.append(f"{where}的线「{use.name}」既不在线库里，也不在新线候选里")
        for n in self.new_lines:
            if n.name in confirmed:
                problems.append(f"新线候选「{n.name}」和线库里已有的线重名")
            if not n.role:
                problems.append(f"新线候选「{n.name}」的作用不能是空的")
        # 伏笔：线名、收的编号
        problems += _seed_problems(self.chapters, set(confirmed) | candidates, names.get("伏笔", {}))
        # 7 资源变化
        problems += _resource_problems(self.resource_changes, names, count)
        # 8 人物状态变化
        for s in self.person_shifts:
            if s.person not in names["人物"]:
                problems.append(f"人物状态变化里的人物「{s.person}」不在人物名单里")
            if not 1 <= s.chapter <= count:
                problems.append(f"人物「{s.person}」状态变化发生在第 {s.chapter} 章，这一章不存在")
        if problems:
            raise ValueError("；".join(problems))
        return self

    def to_plan(self, names: dict) -> dict:
        """校验过的规划 -> cardplan.replace_plan 要的形状：人物、设定已对成 ref / person_id；线仍按名字写
        （新线候选落库前没有 id，由 replace_plan 一处对成 id）。"故事"带出去，重新规划时用它更新卡纲的"故事介绍"；缺信息的问题单独带出来。"""

        def uses(items: list[_LineUse]) -> list[dict]:
            return [{"name": i.name, "note": i.note, "closes_line": i.closes_line} for i in items]

        def chapter_spec(c: _PlannedChapter) -> dict:
            if c.reuse is not None:
                return {"reuse": c.reuse, "unit": c.unit}
            seeds = {
                "plant": [{"what": p.what, "plan_close": p.plan_close, "line": p.line or None} for p in c.plant],
                "close": [_seed_close(x.code, names) for x in c.close],
            }
            spec = {
                "task": c.task,
                "end_state": c.end_state,
                "needs": list(dict.fromkeys(_find_need(names, n) for n in c.needs)),
                "withheld": [_withheld_item(w) for w in c.withheld],
                "switches": list(dict.fromkeys(c.switches)),
                "tension": c.tension,
                "unit": c.unit,
                "lines": uses(c.lines),
                "seeds": seeds,
            }
            if names.get("账本"):
                spec["knowings"] = [{"fact": k.fact, "who": k.who} for k in c.knowings]
            return {**spec, "replaces": c.replaces} if c.replaces is not None else spec

        chapters = [chapter_spec(c) for c in self.chapters]
        unit_specs = [
            {
                "name": u.name,
                "phase": u.phase or "",
                "functions": [f.strip() for f in u.functions if f.strip()],
                "secondary": [t.strip() for t in u.secondary if t.strip()],
                "lines": uses(u.lines),
            }
            for u in self.units
        ]
        shifts = sorted(
            (
                {
                    "kind": cardplan.PERSON,
                    "chapter_no": s.chapter,
                    "person_id": names["人物"][s.person].partition(":")[2],
                    "before": s.before,
                    "after": s.after,
                }
                for s in self.person_shifts
            ),
            key=lambda s: s["chapter_no"],
        )
        planned = [
            {
                "person_id": names["人物"][r.person].partition(":")[2],
                "resource": r.resource,
                "kind": r.kind,
                "chapter_no": r.chapter,
                "note": r.note,
            }
            for r in sorted(self.resource_changes, key=lambda r: r.chapter)
        ]
        new_lines = _new_line_dicts(self.new_lines, main_taken=bool(names.get("主线")))
        return {
            "story": self.story,
            "endpoint": self.endpoint,
            "chapters": chapters,
            "shifts": shifts,
            "units": unit_specs,
            "planned_resources": planned,
            "new_lines": new_lines,
            "questions": self.questions,
        }


def _seed_close(code: str, names: dict) -> dict:
    """要收的伏笔的编号 -> 落库用的 {seed_id}（清单里的）或 {plant: [章号, 序号]}（本次规划里更早的章埋的）。"""
    found = _PLANT_CODE.fullmatch(code)
    return {"plant": [int(found[1]), int(found[2])]} if found else {"seed_id": names["伏笔"][code]}


def _withheld_item(item: _Withheld) -> dict:
    """人物、设定类没给关键词时，名字本身就是关键词；程序只拿关键词提示"可能越界"。"""
    keywords = list(dict.fromkeys(k.strip() for k in item.keywords if k.strip())) or [item.name]
    return {"name": item.name, "type": item.kind, "keywords": keywords}


def parse_card_plan(reply: str, names: dict, existing: set[int] | None = None) -> dict:
    """规划回复 -> {endpoint, chapters, shifts, units, planned_resources, new_lines, questions}，
    交给 cardplan.replace_plan；人物、设定已对成 id，线按名字。
    existing 是重新规划时现有章的位置号集合，没有（新建卡）就不给：章可以写"沿用第几章"（结果里只有 {reuse, unit}，内容由
    replace_plan 从库里取）或"改写第几章"（完整内容，多一个 replaces）。
    names 是 {"设定": {名字: ref}, "人物": {名字: ref}, "线": {线名: id}, "资源": {人物名: [资源名]}, "主线": 库里已有的主线名, "伏笔": {编号: 伏笔 id},
    "账本": 信息账本是否启用（书里有参照线）}（重名的人物键是"名字（派系名）"；"线""资源""主线""伏笔""账本"可缺）。
    账本启用时每章另有 knowings: [{fact, who}]；没启用时模型写的「谁知道」一律丢掉。
    每章的 seeds 是 {plant: [{what, plan_close, line(线名或 None)}], close: [{seed_id} | {plant: [章号, 序号]}]}。
    不合格（附录一 1.4 的任何一条）抛 AgentOutputError，原因写全。"""
    result = _validate(
        CardPlan, extract_json(reply), "规划回复", context={"names": names, "existing": existing or set()}
    )
    return result.to_plan(names)


# ---- 按批注改计划 ----


class _Change(BaseModel):
    target: StrictStr
    field: StrictStr
    value: StrictStr


class AnnotationReply(BaseModel):
    changes: list[_Change] = Field(min_length=1)
    reply: NonEmptyStr

    @model_validator(mode="after")
    def _within_whitelist(self, info: ValidationInfo):
        """每一处修改都必须是 planview.editable_cells 允许的格子，字数不超上限，同一格不改两次；问题一起报，重问时能一次改全。"""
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
    """按批注改的回复 -> {changes: [{target, field, value}], reply}。cells 是 planview.editable_cells；
    改了白名单外的格子、字数超限、没有任何修改都抛 AgentOutputError，原因写全。"""
    result = _validate(AnnotationReply, extract_json(reply), "按批注改的回复", context={"cells": cells})
    return {
        "changes": [{"target": c.target, "field": c.field, "value": c.value.strip()} for c in result.changes],
        "reply": result.reply,
    }


# ---- 写完后更新：线上的记录、资源变化、新线候选（prompts/line_update.md） ----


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


class _UpdateResource(_ResourceChange):
    """和规划同一份资源规则（_resource_problems）；写完后更新只说这一章，所以章固定为 1。"""

    chapter: StrictInt = Field(1, alias="发生在章")
    result: _Text = Field("", alias="结果")


class LineUpdate(BaseModel):
    records: list[_RecordCandidate] = Field(default_factory=list, alias="线记录")
    resource_changes: list[_UpdateResource] = Field(default_factory=list, alias="资源变化")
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
        """body 是本章正文；names 是 {"人物": {名字: ref}, "资源": {人物名: [已有资源名]}, "线": {已确认的线名: id}，
        可选 "待批线": {本卡规划时建、仍待确认的线名: id}，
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
        problems += _resource_problems(self.resource_changes, names, 1)
        if problems:
            raise ValueError("；".join(problems))
        return self


def parse_line_update(reply: str, body: str, names: dict) -> dict:
    """写完后更新的回复 -> {records: [{line, text, note, closes_seed(收的伏笔内容，空＝没收伏笔), closes_line}],
    resource_changes: [{person, resource, kind, result, note}], new_lines: [{name, role, main_impact, planned_clash, people_note, is_main, is_long}],
    seed_check: [{what, written, text}], knowing_check: [{fact, who, written}]}；线、人物仍是名字，落库时才对成 id。不合格（原文不在正文里、人物不在名单、资源规则、
    线名不认识……）抛 AgentOutputError，原因写全。三样都可以是空的。"""
    result = _validate(LineUpdate, extract_json(reply), "写完后更新的回复", context={"body": body, "names": names})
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
        "resource_changes": [
            {"person": r.person, "resource": r.resource, "kind": r.kind, "result": r.result, "note": r.note}
            for r in result.resource_changes
        ],
        "new_lines": _new_line_dicts(result.new_lines),
        "seed_check": [{"what": c.what, "written": c.written, "text": c.text} for c in result.seed_check],
        "knowing_check": [{"fact": c.fact, "who": c.who, "written": c.written} for c in result.knowing_check],
    }
