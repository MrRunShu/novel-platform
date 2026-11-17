"""节点模板表（prompts/templates.json）与"按模板创建节点"。

创建的校验只在 validate_node 一处做：聊天里的 create_node 工具把它的错误原样回给模型重试，
所以每条错误都是能直接看懂的中文原因。"""

import json
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from pydantic import BaseModel, ValidationError, field_validator, model_validator

from novel_platform.errors import InvalidInput
from novel_platform.storage import changes, docs, refs

_TEMPLATES_FILE = Path(__file__).parent / "prompts" / "templates.json"
_CATEGORY = "category"  # 其模块的子模板就是"没单独指定的类别"里能建的节点模板
_FACTION = "faction"
_DOC = "doc"
ACCENTS = ("forest", "camel", "graphite")  # 纲块点缀色：森绿、米驼、石墨绿；显示名由前端映射
_DEFAULT_ACCENT = "graphite"


class Module(BaseModel):
    id: str
    title: str
    child_template: str


class Template(BaseModel):
    id: str
    title: str
    spec: str
    parent: list[str]
    modules: list[Module]
    required: list[str]
    accent: str = _DEFAULT_ACCENT  # 这种节点的纲块点缀色；多个模板可共用同一个

    @field_validator("accent")
    @classmethod
    def _known_accent(cls, v: str) -> str:
        if v not in ACCENTS:
            raise ValueError(f"accent 只能是 {' / '.join(ACCENTS)}：{v!r}")
        return v


class TemplateTable(BaseModel):
    templates: list[Template]
    category_children: dict[str, str]

    @model_validator(mode="after")
    def _consistent(self):
        ids = [t.id for t in self.templates]
        if len(set(ids)) != len(ids):
            raise ValueError("模板 id 重复")
        known = set(ids)
        for t in self.templates:
            for p in t.parent:
                if p not in known:
                    raise ValueError(f"模板 {t.id} 的 parent 指向不存在的模板：{p}")
            for m in t.modules:
                if m.child_template not in known:
                    raise ValueError(f"模板 {t.id} 的模块 {m.id} 指向不存在的模板：{m.child_template}")
        for cat, child in self.category_children.items():
            if child not in known:
                raise ValueError(f"category_children 里 {cat} 指向不存在的模板：{child}")
        if not any(t.id == _CATEGORY and t.modules for t in self.templates):
            raise ValueError(f"缺少带模块的 {_CATEGORY} 模板")
        if not {_DOC, _FACTION} <= known:
            raise ValueError(f"缺少 {_DOC} 或 {_FACTION} 模板")
        return self

    def get(self, template_id: str) -> Template:
        tpl = next((t for t in self.templates if t.id == template_id), None)
        if tpl is None:
            raise InvalidInput(f"不认识的节点模板：{template_id}")
        return tpl

    def category_child(self, category: str) -> str:
        """某个类别里能建的节点模板：有单独指定的用指定的，否则用分类模板的默认子模板。"""
        return self.category_children.get(category) or self.get(_CATEGORY).modules[0].child_template

    def faction_category(self) -> str:
        names = [c for c, child in self.category_children.items() if child == _FACTION]
        if not names:
            raise InvalidInput("没有可建派系的类别")
        return names[0]


def parse_templates(data: object) -> TemplateTable:
    try:
        return TemplateTable.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"节点模板表不合格：{exc}") from exc


@lru_cache(maxsize=1)
def load_templates() -> TemplateTable:
    return parse_templates(json.loads(_TEMPLATES_FILE.read_text(encoding="utf-8")))


def list_templates() -> dict:
    return load_templates().model_dump()


# ---- 创建节点 ----


class NodePlan(NamedTuple):
    kind: str  # 模板 id
    category: str | None  # 设定、派系放在哪个类别；person 为 None
    parent: str | None  # person：所属派系的 id
    name: str
    text: str  # 要写入的内容


_FIELD_LABEL = {"name": "名字", "content": "内容", "body": "人物描述"}


def _check_required(tpl: Template, name: str, content: str) -> None:
    values = {"name": name, "content": content, "body": content}
    for field in tpl.required:
        if not (values.get(field) or "").strip():
            raise InvalidInput(f"创建{tpl.title}需要{_FIELD_LABEL.get(field, field)}，不能为空")


def _existing_categories(root: Path, novel_id: str, categories: dict[str, str]) -> set[str]:
    return {d["category"] for d in docs.list_docs(root, novel_id, categories)} | set(categories.values())


def _plan_in_category(table, tpl, root, novel_id, parent, name, content, categories) -> NodePlan:
    """doc 和 faction 都是"类别里的一份设定"，差别只在哪些类别接受哪个模板。名字是否重名由创建时查。"""
    if not parent or parent not in _existing_categories(root, novel_id, categories):
        raise InvalidInput(f"类别不存在：{parent!r}（新建大类要用 category 模板，并同时给出第一份设定）")
    accepted = table.category_child(parent)
    if accepted != tpl.id:
        raise InvalidInput(f"类别「{parent}」里只能建{table.get(accepted).title}，不能建{tpl.title}")
    return NodePlan(tpl.id, parent, None, name, content)


def _plan_person(table, tpl, root, novel_id, parent, name, content, categories) -> NodePlan:
    """parent 是派系的 ref（faction:<id>）。"""
    try:
        ref = refs.parse_ref(parent or "")
    except InvalidInput:
        ref = None
    if ref is None or ref.kind != docs.FACTION:
        raise InvalidInput(f"人物的 parent 要是派系的 ref（faction:<派系id>）：{parent!r}")
    docs.get_faction(root, novel_id, ref.parts[0])  # 不存在 NotFound
    return NodePlan(tpl.id, None, ref.parts[0], name, content)


_PLANNERS = {_DOC: _plan_in_category, _FACTION: _plan_in_category, "person": _plan_person}


def _plan_new_category(table, tpl, root, novel_id, parent, name, categories, first_doc) -> NodePlan:
    if parent:
        raise InvalidInput("新大类不挂在别的节点下，不要给 parent")
    docs.check_name(name)
    if name in _existing_categories(root, novel_id, categories):
        raise InvalidInput(f"已有同名类别：{name}")
    if not isinstance(first_doc, dict) or not (first_doc.get("name") or "").strip():
        raise InvalidInput("新建大类必须同时给出第一份设定（first_doc 的 name 和 text），不能建空大类")
    doc_name, text = first_doc["name"], first_doc.get("text") or ""
    _check_required(table.get(_DOC), doc_name, text)
    return NodePlan(tpl.id, name, None, doc_name, text)


def validate_node(
    root: Path,
    novel_id: str,
    template_id: str,
    parent: str | None,
    name: str,
    content: str,
    categories: dict[str, str],
    first_doc: dict | None = None,
) -> NodePlan:
    """创建节点的校验口：模板、类别、必填项都在这里查，抛 InvalidInput（派系不存在抛 NotFound）；
    名字是否和已有设定重名、是否合法由 docs 的创建函数查，它们在写入前就抛错。
    parent：doc、faction 是类别名；person 是派系的 ref（faction:<id>）；category 不给。"""
    table = load_templates()
    tpl = table.get(template_id)
    if template_id == _CATEGORY:
        return _plan_new_category(table, tpl, root, novel_id, parent, name, categories, first_doc)
    planner = _PLANNERS.get(template_id)
    if planner is None:
        raise InvalidInput("这种节点不能这样创建")
    content = content or ""
    _check_required(tpl, name, content)
    return planner(table, tpl, root, novel_id, parent, name, content, categories)


def create_node(
    root: Path,
    novel_id: str,
    template_id: str,
    parent: str | None,
    name: str,
    content: str,
    categories: dict[str, str],
    who: str,
    first_doc: dict | None = None,
) -> dict:
    """返回 {ref, id, name, change_id, kind}，新大类再带 category。ref 是 类型:id；name 是新建对象的名字
    （新大类时是它的第一份设定的名字）。"""
    if who not in changes.WHO:  # 先于写盘：record_change 在写盘之后才会发现 who 不对
        raise InvalidInput(f"who 只能是 {' / '.join(changes.WHO)}：{who!r}")
    plan = validate_node(root, novel_id, template_id, parent, name, content, categories, first_doc)
    if plan.kind == "person":
        person = docs.parse_person(plan.name, plan.text.splitlines())
        made = {**docs.add_person(root, novel_id, plan.parent, person), "kind": docs.PERSON}
    else:
        made = docs.create_doc(root, novel_id, plan.category, plan.name, plan.text, categories)
    ref = refs.make_ref(made["kind"], made["id"])
    written = refs.read_ref(root, novel_id, ref, categories)  # 落盘后的实际内容，撤销要拿它比对
    change_id = changes.record_change(root, novel_id, ref, who, f"新建了 {ref}", None, written)
    out = {"ref": ref, "id": made["id"], "name": plan.name, "change_id": change_id, "kind": plan.kind}
    if plan.kind == _CATEGORY:
        out["category"] = plan.category
    return out
