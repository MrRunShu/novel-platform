"""把模型的回复解析成结构化结果，以及验收规则：统一放在这里。

模型回复解析失败抛 AgentOutputError；规划指导文件（配置）不合格抛 InvalidInput。
具体到模型回复：parse_outline_draft、parse_card_plan、parse_check 等不合格都抛 AgentOutputError。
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
    FiniteFloat,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from novel_platform.errors import AgentOutputError, InvalidInput, describe_errors
from novel_platform.skills.switches import switch_names
from novel_platform.storage import cardplan, chapterstore, checks, ledger, mdsections, units
from novel_platform.storage import setting_fields as fields

logger = logging.getLogger(__name__)
RESOURCE_KINDS = ("获得", "使用", "消耗", "变化")  # 规划出的资源变化有这几种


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


# ---- 故事卡规划（拆章）：字段名按 prompts/plan_chapters.md 约定，是中文 ----

_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=checks.TEXT_MAX)
]  # 和 checks.check_text 同一个上限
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

    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=checks.TEXT_MAX)] = Field(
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
    tension: StrictInt | None = Field(None, alias="张力", ge=1, le=chapterstore.TENSION_MAX)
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
            problems.append(f"第 {c.number} 章的张力不能是空的：每一章都要打 1 到 {chapterstore.TENSION_MAX} 分")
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
            chapterstore.check_chapter_count(count)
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
    "账本": 信息账本是否启用（书里有参照线）}（重名的键是"名字（哪一类、哪一方）"；"线""资源""主线""伏笔""账本"可缺）。
    账本启用时每章另有 knowings: [{fact, who}]；没启用时模型写的「谁知道」一律丢掉。
    每章的 seeds 是 {plant: [{what, plan_close, line(线名或 None)}], close: [{seed_id} | {plant: [章号, 序号]}]}。
    不合格（附录一 1.4 的任何一条）抛 AgentOutputError，原因写全。"""
    result = validate(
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
