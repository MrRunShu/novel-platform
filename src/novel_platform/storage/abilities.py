"""能力与规则：每本书一份，整份读、整份写（books.abilities，JSON）。结构深、改动成片，所以不为每一层
各开存取，前端本地改完整体保存；校验在 put 这一个入口做一次。

结构：规则[]；力量体系[]，每个体系有层[]（最多 4 层，作者自己起名）和条目树。第 1 层的条目是体系的 items，
下一层的条目挂在上一层某一项的 children 下；某一层"共用"时，它的条目只写一遍在这一层的 shared_items 里，
上一层的项不再有 children。概述不在这里：它是"能力与规则"这份设定的正文。
体系和各项的 id 由本模块生成，人物等级引用 体系 id＋按层的项 id 路径，所以改名不会让引用失效。
"""

import copy
import hashlib
import json
import math
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids, novels

MAX_LAYERS = 4
DEFAULT_UNIT = "级"
DOC_NAME = "能力与规则"  # "概述"所在的那份设定


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 多出来的字段多半是前端拼错了，别悄悄丢


class NumberRange(_Model):
    start: float
    end: float
    unit: str = DEFAULT_UNIT

    @field_validator("unit")
    @classmethod
    def _blank_unit_is_default(cls, unit: str) -> str:
        # 空单位存下来界面会显示空白；回落成默认而不是报错，免得打断正在编辑的界面
        return unit if unit.strip() else DEFAULT_UNIT

    @model_validator(mode="after")
    def _ordered(self):
        if self.start > self.end:
            raise ValueError("数字范围的起点不能大于终点")
        return self


class Predecessor(_Model):
    item_id: str  # 同一层、同一个父项下的另一项
    note: str = ""  # 什么时候、怎么来的


class Item(_Model):
    id: str = ""  # 空表示新增，put 时生成
    name: str = Field(min_length=1)
    text: str = ""
    later: str = ""  # 以后的打算
    range: NumberRange | None = None  # 有数字就不再往下分
    predecessor: Predecessor | None = None
    children: list["Item"] = []


class Layer(_Model):
    id: str = ""  # 层也要能被改动提议按 id 指到
    name: str = Field(min_length=1)
    shared: bool = False  # 每个上一层的项下面都用同一套
    shared_items: list[Item] = []


class System(_Model):
    id: str = ""
    name: str = Field(min_length=1)
    text: str = ""
    applies_to: str = ""  # 适用对象：人、物品、势力……
    mine: bool = False  # 作者写的或改过的，由 put_abilities 记，传进来的不算数
    layers: list[Layer] = Field(default=[], max_length=MAX_LAYERS)
    items: list[Item] = []  # 第 1 层的条目


class Rule(_Model):
    id: str = ""
    name: str = Field(min_length=1)
    text: str = ""


class Abilities(_Model):
    realistic: bool = False  # 现实向：只写和现实不一样的地方
    supernatural: str = ""  # 超常设定，现实向时用
    rules: list[Rule] = []
    systems: list[System] = []

    @model_validator(mode="after")
    def _consistent(self):
        for system in self.systems:
            _check_system(system)
        return self


def _check_siblings(items: list[Item], where: str) -> None:
    """同一层同一父项下：前身指向的必须是另一个同辈。"""
    names = {i.id: i for i in items if i.id}
    for item in items:
        pre = item.predecessor
        if pre is not None and (pre.item_id not in names or pre.item_id == item.id):
            raise ValueError(f"{where}的「{item.name}」的前身必须是同一层的另一项")


def _check_system(system: System) -> None:
    layers = system.layers
    for upper, lower in pairwise(layers):
        if upper.shared and not lower.shared:
            raise ValueError(f"体系「{system.name}」：上一层已经共用，这一层只能也是共用")
    for layer in layers:
        if not layer.shared and layer.shared_items:
            raise ValueError(f"体系「{system.name}」的层「{layer.name}」不共用，不能有共用条目")
        _check_siblings(layer.shared_items, f"体系「{system.name}」的层「{layer.name}」")
    if system.items and not layers:
        raise ValueError(f"体系「{system.name}」有条目但还没有层")
    _check_level(system, system.items, 0)


def _check_level(system: System, items: list[Item], depth: int) -> None:
    """条目树第 depth 层的这一组条目：下一层存在且不共用时才能有 children，有数字的项不再往下分。"""
    _check_siblings(items, f"体系「{system.name}」")
    below = system.layers[depth + 1] if depth + 1 < len(system.layers) else None
    for item in items:
        if item.children and (below is None or below.shared or item.range is not None):
            raise ValueError(f"体系「{system.name}」的「{item.name}」下面不能再分")
        _check_level(system, item.children, depth + 1)


def _fill_ids(s: Session, data: Abilities) -> None:
    """给没有 id 的体系、规则、条目生成 id；带了 id 的保留（引用靠它），全份文档内不许重复。"""
    seen: set[str] = set()

    def visit(node) -> None:
        if node.id:
            ids.check_id(node.id, "条目")
        else:
            node.id = ids.new_id(s)
            while node.id in seen:  # new_id 只躲库里的对象，躲不开这份文档里刚发的
                node.id = ids.new_id(s)
        if node.id in seen:
            raise InvalidInput("能力与规则里有重复的 id")
        seen.add(node.id)

    def walk_items(items: list[Item]) -> None:
        for item in items:
            visit(item)
            walk_items(item.children)

    for rule in data.rules:
        visit(rule)
    for system in data.systems:
        visit(system)
        walk_items(system.items)
        for layer in system.layers:
            visit(layer)
            walk_items(layer.shared_items)


def get_abilities(root: Path, novel_id: str) -> dict:
    """整份；还没写过是一份空的。"""
    with novels.session(root, novel_id) as s:
        stored = novels.get_book(s, novel_id).abilities
    return Abilities.model_validate(stored or {}).model_dump(mode="json")


def _shown(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else str(number)


def check_ref(stored: dict | None, ref) -> list:
    """人物等级引用 [体系 id, 各层条目 id…, 末位可带一个数字] 对着这本书现在的力量体系校验，合格原样返回。
    只在写入时调用：已经存下的旧引用（体系后来被删）读出时不查，界面显示"已失效"。
    路径的走法和前端 abilityTree.listAt 一致：第 1 层是体系的 items，共用层看 shared_items，其余看上一项的 children。"""
    if not isinstance(ref, list) or not ref:
        raise InvalidInput("等级引用必须是列表：[体系 id, 各层条目 id…, 数字（可选）]")
    system = next((x for x in (stored or {}).get("systems", []) if x.get("id") == ref[0]), None)
    if system is None:
        raise InvalidInput("引用的体系已经不存在")
    layers = system.get("layers", [])
    items, node = system.get("items", []), None
    for at, part in enumerate(ref[1:], start=1):
        if isinstance(part, str):
            node = next((i for i in items if i.get("id") == part), None)
            if node is None:
                raise InvalidInput("引用的条目已经不存在")
            below = layers[at] if at < len(layers) else None
            items = below.get("shared_items", []) if below and below.get("shared") else node.get("children", [])
        elif isinstance(part, (int, float)) and not isinstance(part, bool) and math.isfinite(part):
            span = node.get("range") if node else None
            if span is None:
                raise InvalidInput("引用末尾的数字必须跟在一个有数字范围的条目后面")
            if at != len(ref) - 1:
                raise InvalidInput("引用里数字之后不能再有别的")
            if not span["start"] <= part <= span["end"]:
                unit = span.get("unit") or DEFAULT_UNIT
                raise InvalidInput(
                    f"等级 {_shown(part)} 不在 {_shown(span['start'])}～{_shown(span['end'])} {unit}的范围内"
                )
        else:
            raise InvalidInput("引用里只能是条目 id（字符串）或末尾的数字")
    return ref


def _validated(data) -> Abilities:
    try:
        return Abilities.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise InvalidInput(f"能力与规则的格式不对：{first['msg']}（{'.'.join(map(str, first['loc']))}）") from exc


def put_abilities(root: Path, novel_id: str, data, *, by_author: bool = True) -> dict:
    """整份校验后存下，返回补好 id 的整份。不合格一个字也不存。by_author 为假是程序铺的、AI 写的。"""
    doc = _validated(data)
    with novels.session(root, novel_id) as s:
        _fill_ids(s, doc)
        _mark_mine(doc, Abilities.model_validate(novels.get_book(s, novel_id).abilities or {}), by_author)
        saved = doc.model_dump(mode="json")
        novels.get_book(s, novel_id).abilities = saved
    return saved


def _mark_mine(doc: Abilities, before: Abilities, by_author: bool) -> None:
    """哪几套是作者的：以前就是的，和这次他加的、动过的。"""
    old = {x.id: x for x in before.systems}
    for system in doc.systems:
        was = old.get(system.id)
        system.mine = was.mine if was else False
        if by_author and system != was:
            system.mine = True


# ---- 对整份文档的局部修改（patch）：一组"增／改／删"，按 id 指到对象 ----
# 写成明确的三种操作而不是通用的 JSON patch：模型输出稳定；合并之后整份仍走 _validated，所以字段、层数、前身这些规矩只在一处。

ROOT = "root"
_STRUCTURE_KEYS = {"id", "items", "children", "layers", "shared_items", "rules", "systems"}  # 结构用增、删，不用"改"
MAX_OPS = 50


class AddOp(_Model):
    op: Literal["add"]
    parent: str  # root（加规则、体系）、体系 id（加层、第 1 层条目）、层 id（共用层或第 1 层的条目）、条目 id（它的下一层条目）
    kind: Literal["rule", "system", "layer", "item"]
    data: dict


class SetOp(_Model):
    op: Literal["set"]
    id: str  # root 表示整份文档上的 realistic、supernatural
    fields: dict = Field(min_length=1)


class RemoveOp(_Model):
    op: Literal["remove"]
    id: str


class Patch(_Model):
    overview: str | None = None  # 新的概述全文（那份设定的正文，不在 Abilities 里）
    ops: list[Annotated[AddOp | SetOp | RemoveOp, Field(discriminator="op")]] = Field(default=[], max_length=MAX_OPS)

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.ops and self.overview is None:
            raise ValueError("没有任何修改")
        return self


def parse_patch(raw) -> dict:
    """边界上校验一次 patch 的形状；返回规整后的字典。"""
    try:
        return TypeAdapter(Patch).validate_python(raw).model_dump(mode="json")
    except ValidationError as exc:
        first = exc.errors()[0]
        raise InvalidInput(f"改动的格式不对：{first['msg']}（{'.'.join(map(str, first['loc']))}）") from exc


def _items(items: list, system: dict):
    for item in items:
        yield item, items, "item", system
        yield from _items(item.get("children", []), system)


def walk(doc: dict):
    """文档里每个有 id 的对象：(对象, 它所在的列表, 种类, 所属体系)。本次 patch 刚加的对象还没补齐默认字段，所以用 get。"""
    for rule in doc["rules"]:
        yield rule, doc["rules"], "rule", None
    for system in doc["systems"]:
        yield system, doc["systems"], "system", system
        yield from _items(system.get("items", []), system)
        for layer in system.get("layers", []):
            yield layer, system["layers"], "layer", system
            yield from _items(layer.get("shared_items", []), system)


def find(doc: dict, obj_id: str):
    found = next((e for e in walk(doc) if obj_id and e[0].get("id") == obj_id), None)
    if found is None:
        raise InvalidInput("找不到要改的对象：id 要照 read_abilities 给出的原样写")
    return found


def _add_target(doc: dict, op: dict) -> list:
    """新对象要放进的那个列表。"""
    parent, kind = op["parent"], op["kind"]
    if parent == ROOT:
        if kind in ("rule", "system"):
            return doc["rules" if kind == "rule" else "systems"]
        raise InvalidInput("加规则或体系时 parent 才是 root")
    node, _, parent_kind, system = find(doc, parent)
    if kind == "layer" and parent_kind == "system":
        return node.setdefault("layers", [])
    if kind == "item" and parent_kind == "system":
        return node.setdefault("items", [])
    if kind == "item" and parent_kind == "item":
        return node.setdefault("children", [])
    if kind == "item" and parent_kind == "layer":
        if node.get("shared"):
            return node.setdefault("shared_items", [])
        if system["layers"][0] is node:
            return system.setdefault("items", [])
        raise InvalidInput("这一层的条目要挂在上一层的某一项下面：parent 填那一项的 id")
    raise InvalidInput(f"{kind} 不能加在这个 parent 下面")


def apply_op(doc: dict, op: dict) -> None:
    if op["op"] == "add":
        data = op["data"]
        if data.get("id"):
            raise InvalidInput("新增的对象不要带 id，系统自己生成")
        _add_target(doc, op).append(data)
    elif op["op"] == "set":
        node = doc if op["id"] == ROOT else find(doc, op["id"])[0]
        bad = _STRUCTURE_KEYS & op["fields"].keys()
        if bad:
            raise InvalidInput(f"set 只改这个对象自己的字段，不能碰 {'、'.join(sorted(bad))}：增删下一级用 add／remove")
        node.update(op["fields"])
    else:
        node, container, _, _ = find(doc, op["id"])
        container.remove(node)


def apply_patch(doc: dict, patch: dict) -> dict:
    """把 patch 里的结构操作依次套到整份文档上，返回新的一份（不改传入的）。合不合格由之后的整份校验管。
    新增对象没有 id，存的时候由 put_abilities 统一生成。"""
    merged = copy.deepcopy(doc)
    for op in patch["ops"]:
        apply_op(merged, op)
    return merged


def _check_new_names(before: dict, merged: dict) -> None:
    """patch 新增的对象不许和同一个父节点下的同类同名：模型想"更新"时常常又 add 一遍，采纳后就有两份。
    只查新增的（作者手改出来的重名不挡别的提议）；看合并后的结果，所以先删后加、改名腾出名字都放行，data 里自带的下一级也查到。
    整个名字就是"（待定）"的是还没起名的占位项，可以有好几个。"""
    old_ids = {node["id"] for node, *_ in walk(before)}
    # 旧对象排在前面，报错时才指得出它的 id
    entries = sorted(walk(merged), key=lambda e: e[0].get("id") not in old_ids)
    seen: dict[tuple[int, str], str | None] = {}  # (所在列表, 名字) -> 已占用者的 id，None 表示也是这次新增的
    clashes = []
    for node, siblings, _, _ in entries:
        name = node["name"].strip()
        if name.strip("（）() ") == "待定":
            continue
        old_id = node.get("id") if node.get("id") in old_ids else None
        key = (id(siblings), name)
        if key not in seen:
            seen[key] = old_id
        elif old_id is None:
            if seen[key]:
                clashes.append(f"已经有同名的「{name}」（id: {seen[key]}），要改它用 set，要换掉先 remove，不要再 add")
            else:
                clashes.append(f"这次的改动里同一个地方新增了两个「{name}」，同名的只 add 一次")
    if clashes:
        raise InvalidInput("；".join(dict.fromkeys(clashes)))


def check_patch(root: Path, novel_id: str, patch: dict) -> dict:
    """试着合并、整份校验、查新增的重名，返回合并后的结果；不存。"""
    before = get_abilities(root, novel_id)
    merged = apply_patch(before, patch)
    _validated(merged)
    _check_new_names(before, merged)
    return merged


def doc_hash(structure: dict, overview: str) -> str:
    """整份文档（结构加概述）的指纹：提议时记下，采纳时核对，对不上说明提议之后文档被改过。"""
    blob = json.dumps({"s": structure, "o": overview}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()
