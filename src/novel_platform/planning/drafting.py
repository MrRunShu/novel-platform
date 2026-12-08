"""专门起草：要紧的内容（故事引擎、大纲、世界观、人物、卷纲）新写或大改时，用一次干净上下文的模型调用来写。

调用方只说"写什么、作者要什么"：材料怎么拼、带哪几条技巧、回复合不合格都在这里。这里只出稿，不写库。
几种内容做法相同、只有内容不同，差别全在 _KINDS 这张表里。"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_outline_proposal
from novel_platform.skills import library
from novel_platform.skills.pick import choose_skills
from novel_platform.storage import abilities, docs, novels, plan, refs

_BLOCK = "起草"
_PERSON = "人物"
_OUTLINE = "卷纲"
MAX_EXTRA_SKILLS = 3  # 固定技巧之外最多再挑几条

_PERSON_SPEC = (
    "一个人物。第一行写“标签：”加几个自由文字标签，用顿号隔开；空一行后写人物描述：身份和起点处境、性格和说话方式、"
    "和其他人物的关系。性格要写出不同的面，不要压成两三个标签。主角的金手指是什么可以用一两句话交代，"
    "金手指带来的资源清单、等级不写。描述里不要使用“##”标题，要分段就用普通段落。不要写人名标题行。"
)
_SCENE_LINES = "节名用二级标题（##）。“关键场景”一节每个场景单独一行，用“- ”开头。"


def _with_items(*names: str) -> Callable[[str, str], str]:
    """合格要求：有"小标题：内容"的行，且 names 这几个小标题一个不少。"""

    def check(text: str, name: str) -> str:
        found = {item["name"] for item in docs.doc_items(text)}
        if not found:
            raise AgentOutputError("要按“小标题：内容”一项一行写")
        if missing := [n for n in names if n not in found]:
            raise AgentOutputError(f"缺少这些行（行首的小标题一个字不能改）：{'、'.join(f'{n}：' for n in missing)}")
        return text

    return check


def _check_person(text: str, name: str) -> str:
    """整理成人物入库后读出来的样子，作者看到的稿和库里的逐字相同。"""
    lines = text.splitlines()
    if lines[0].startswith("## "):
        lines = lines[1:]
    try:
        person = docs.check_person(docs.parse_person(name, lines))
    except InvalidInput as exc:
        raise AgentOutputError(str(exc)) from exc
    if not person["body"]:
        raise AgentOutputError("没有人物描述")
    return refs.person_text(person)


@dataclass(frozen=True)
class _Kind:
    stage: str  # 技巧库的环节，另挑技巧时用
    skills: tuple[str, ...]  # 固定带全文的技巧
    check: Callable[[str, str], str]  # (回复, 人物名) -> 稿子；不合格抛 AgentOutputError


_KINDS = {
    "故事引擎": _Kind(
        "book",
        ("松紧循环", "循环定套路换事件", "中段燃料", "冲突从哪来", "总基调与文风", "卖点规则生剧情", "危机的三种死法"),
        _with_items("爽点来源"),
    ),
    "大纲": _Kind("book", ("卖点一句话", "核心定位", "全书重心"), _with_items("卖点一句话", "核心定位")),
    "世界观": _Kind("book", ("设定只写生剧情的", "世界层层套只埋入口"), _with_items()),
    _PERSON: _Kind(
        "book",
        ("人物设定三问", "优点缺点同一根", "先让人喜欢再揭反差", "伙伴替主角露情绪", "配角按功能分"),
        _check_person,
    ),
    _OUTLINE: _Kind(
        "volume",
        (
            "主线串剧情逐级升",
            "卷的核心问题",
            "主角的想要",
            "主角和对手躲不开",
            "因果串起线的节点",
            "反推法先定后面",
            "卷的高潮",
            "一卷三个节点",
        ),
        lambda text, name: parse_outline_proposal(text)["body"],
    ),
}


@dataclass(frozen=True)
class Target:
    """要起草的东西。ref 是要写进去的地方；新人物时是它要进的派系。"""

    kind: str  # _KINDS 的键
    ref: str
    name: str  # 人物名；其余为空串
    title: str  # 给作者看的叫法


def target_of(root: Path, novel_id: str, ref: str, name: str = "") -> Target:
    """入口校验一次：ref 是设定、已有人物、卷纲，或派系（配 name 表示这个派系里的新人物）。"""
    parsed = refs.parse_ref(ref)
    obj_id = parsed.parts[0]
    if parsed.kind == docs.DOC:
        doc_name = docs.get_doc(root, novel_id, obj_id)["name"]
        if doc_name not in _KINDS:
            raise InvalidInput(f"「{doc_name}」不用起草，直接改")
        return Target(doc_name, ref, "", doc_name)
    if parsed.kind == docs.PERSON:
        person = docs.get_person(root, novel_id, obj_id)["name"]
        return Target(_PERSON, ref, person, f"人物「{person}」")
    if parsed.kind == docs.FACTION:
        faction = docs.get_faction(root, novel_id, obj_id)
        person = docs.check_person({"name": name})["name"]
        if any(p["name"] == person for p in faction["people"]):
            raise InvalidInput(f"这个派系里已有人物：{person}；要改他用 person:<人物id>")
        return Target(_PERSON, ref, person, f"人物「{person}」")
    if parsed.kind == "outline":
        number = plan.read_volume(root, novel_id, obj_id)["position"]
        return Target(_OUTLINE, ref, "", f"第 {number} 卷卷纲")
    raise InvalidInput("只有设定、人物和卷纲能起草")


def needs_draft(root: Path, novel_id: str, ref: str) -> bool:
    """这个地方是要起草的那几种、而且现在还是空的：头一版不让顺手写。"""
    parsed = refs.parse_ref(ref)
    obj_id = parsed.parts[0]
    if parsed.kind == docs.DOC:
        doc = docs.get_doc(root, novel_id, obj_id)
        return doc["name"] in _KINDS and not docs.has_content(doc["text"])
    if parsed.kind == docs.PERSON:
        return not docs.has_content(docs.get_person(root, novel_id, obj_id)["body"])
    if parsed.kind == "outline":
        return not docs.has_content(plan.read_outline(root, novel_id, volume=obj_id))
    return False


def _abilities_text(root: Path, novel_id: str) -> str:
    structure = abilities.get_abilities(root, novel_id)
    if not any(structure.values()):
        return ""
    return json.dumps(structure, ensure_ascii=False)


def _skills_text(model: BaseChatModel, kind: _Kind, material: str, genres: list[str]) -> str:
    """固定技巧的全文，加按这次任务另挑的几条；技巧库不在就是空串。"""
    fixed = [s for s in map(library.get, kind.skills) if s is not None]
    _, picked = choose_skills(model, kind.stage, material, block=_BLOCK, genres=genres)
    extra = [s for s in picked if s.name not in kind.skills][:MAX_EXTRA_SKILLS]
    return library.render([*fixed, *extra])


def draft(
    root: Path,
    novel_id: str,
    categories: dict[str, str],
    specs: dict[str, str],
    model: BaseChatModel,
    target: Target,
    *,
    brief: str,
    said: list[str],
    previous: str = "",
) -> str:
    """出一份稿。specs 是指导文件里的写法说明 {设定名或"卷纲": 说明}；previous 是还没写进库的上一稿，
    没有就拿库里现在的内容当现稿。回复格式不合格重问一次。"""
    kind = _KINDS[target.kind]
    spec = _PERSON_SPEC if target.kind == _PERSON else specs[target.kind]
    if target.kind == _OUTLINE:
        spec = f"{spec}\n{_SCENE_LINES}"
    # 新人物的 ref 是派系，不能拿派系全文当现稿
    is_new = target.kind == _PERSON and refs.parse_ref(target.ref).kind == docs.FACTION
    current = previous or ("" if is_new else refs.read_ref(root, novel_id, target.ref, categories))
    meta = novels.get_meta(root, novel_id)
    material = context.draft_input(
        what=target.title,
        spec=spec,
        brief=brief,
        said=said,
        title=meta["title"],
        genres=meta["genres"],
        docs={d["name"]: d["text"] for d in docs.list_docs(root, novel_id, categories)},
        abilities=_abilities_text(root, novel_id),
        current=current,
    )
    if skills := _skills_text(model, kind, material, meta["genres"]):
        material = f"## 要照做的写作技巧\n{skills}\n\n{material}"  # 技巧在前：固定技巧不变，排前面才缓存得上

    def parse(reply: str) -> str:
        text = reply.strip()
        if text.startswith("```") and text.endswith("```"):  # 模型偶尔把整份包进代码块
            text = text[3:-3].partition("\n")[2].strip()
        if not text:
            raise AgentOutputError("正文是空的")
        return kind.check(text, target.name)

    return ask(model, "draft_content", material, parse, format_retries=1, block=_BLOCK)
