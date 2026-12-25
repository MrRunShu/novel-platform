"""力量体系：每本书一份，整份存在 books.abilities（JSON）。结构深、改动成片，所以不为每一层各开存取；
校验在存下的那一处做一次。规则不在这里，是「力量与规则」一类的条目。

结构：{systems: 体系[]}。每个体系有层[]（最多 4 层，作者自己起名）和条目树。第 1 层的条目是体系的 items，
下一层的条目挂在上一层某一项的 children 下；某一层"共用"时，它的条目只写一遍在这一层的 shared_items 里，
上一层的项不再有 children。体系和各项的 id 由本模块生成，人物的能力引用 体系 id＋按层的项 id 路径，改名不会让引用失效。

AI 提的改动按体系各存一份在 books.ability_proposals，形状见 propose；作者点头才换进去。
"""

import copy
import math
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound, describe_errors
from novel_platform.storage import ids, novels
from novel_platform.storage.files import now
from novel_platform.storage.models import Book

MAX_LAYERS = 4
DEFAULT_UNIT = "级"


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
    mine: bool = False  # 作者写的或改过的，由 put 记，传进来的不算数
    layers: list[Layer] = Field(default=[], max_length=MAX_LAYERS)
    items: list[Item] = []  # 第 1 层的条目


class Abilities(_Model):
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
    """给没有 id 的体系、层、条目生成 id；带了 id 的保留（引用靠它），全份文档内不许重复。"""
    seen: set[str] = set()

    def visit(node) -> None:
        if node.id:
            ids.check_id(node.id, "条目")
        else:
            node.id = ids.new_id(s)
            while node.id in seen:  # new_id 只躲库里的对象，躲不开这份文档里刚发的
                node.id = ids.new_id(s)
        if node.id in seen:
            raise InvalidInput("力量体系里有重复的 id")
        seen.add(node.id)

    def walk_items(items: list[Item]) -> None:
        for item in items:
            visit(item)
            walk_items(item.children)

    for system in data.systems:
        visit(system)
        walk_items(system.items)
        for layer in system.layers:
            visit(layer)
            walk_items(layer.shared_items)


def read(s: Session) -> dict:
    """整份；还没写过是 {systems: []}。"""
    stored = s.scalar(select(Book.abilities))
    return Abilities.model_validate(stored or {}).model_dump(mode="json")


def get_abilities(root: Path, novel_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return read(s)


def _shown(number: float) -> str:
    return str(int(number)) if float(number).is_integer() else str(number)


def walk(systems: list[dict], path: list) -> tuple[dict | None, list[tuple[list, dict | None]]]:
    """顺着 [体系 id, 各层的项 id…, 末位可带一个数字] 往下走：(那套体系, 每一步的 (这一层的各项, 走到的那一项))，数字不算一步。
    体系没了是 None；哪一步的项没了，那一步是 None，到那里为止。
    第 1 层是体系的 items，共用层看 shared_items，其余看上一项的 children。"""
    system = next((x for x in systems if x["id"] == path[0]), None)
    steps, items = [], system["items"] if system else []
    for depth, part in enumerate(path[1:] if system else [], 1):
        if not isinstance(part, str):
            break
        node = next((i for i in items if i["id"] == part), None)
        steps.append((items, node))
        if node is None:
            break
        below = system["layers"][depth] if depth < len(system["layers"]) else {}
        items = below["shared_items"] if below.get("shared") else node["children"]
    return system, steps


def check_ref(stored: dict | None, ref) -> list:
    """人物等级的引用（路径，见 walk）对着这本书现在的力量体系校验，合格原样返回。
    只在写入时调用：已经存下的旧引用（体系后来被删）读出时不查。"""
    if not isinstance(ref, list) or not ref:
        raise InvalidInput("等级引用必须是列表：[体系 id, 各层条目 id…, 数字（可选）]")
    *head, last = ref
    number = last if isinstance(last, (int, float)) and not isinstance(last, bool) and math.isfinite(last) else None
    if any(not isinstance(x, str) for x in head) or (number is None and not isinstance(last, str)):
        raise InvalidInput("引用里只能是条目 id（字符串）或末尾的一个数字")
    system, steps = walk((stored or {}).get("systems", []), ref)
    if system is None:
        raise InvalidInput("引用的体系已经不存在")
    node = steps[-1][1] if steps else None
    if steps and node is None:
        raise InvalidInput("引用的条目已经不存在")
    if number is not None:
        span = node["range"] if node else None
        if span is None:
            raise InvalidInput("引用末尾的数字必须跟在一个有数字范围的条目后面")
        if not span["start"] <= number <= span["end"]:
            unit = span.get("unit") or DEFAULT_UNIT
            raise InvalidInput(
                f"等级 {_shown(number)} 不在 {_shown(span['start'])}～{_shown(span['end'])} {unit}的范围内"
            )
    return ref


def beside(s: Session, path: list, name: str) -> list | None:
    """path 指着的那一项变成了同一层里叫 name 的另一项时，新的路径；末尾是数字的，name 是几就换成几。找不到是 None。
    从最后一层往上找：升了上一层的，下面那一层（消化到几成）就从头来。"""
    system, steps = walk(read(s)["systems"], path)
    if system and not isinstance(path[-1], str) and name.replace(".", "", 1).isdigit():
        return [*path[:-1], float(name)]
    for depth, (items, _) in reversed(list(enumerate(steps, 1))):
        if found := next((x["id"] for x in items if x["name"] == name), None):
            return [*path[:depth], found]
    return None


# 报错里的叫法
_LABELS = {
    "systems": "体系", "layers": "层", "items": "条目", "children": "下一层", "shared_items": "共用的条目",
    "name": "名字", "text": "说明", "later": "以后的打算", "applies_to": "用在", "range": "数字范围", "start": "起点",
    "end": "终点", "unit": "单位", "predecessor": "前身", "data": "内容", "fields": "要改的格子",
}  # fmt: skip


def _validated(data) -> Abilities:
    try:
        return Abilities.model_validate(data)
    except ValidationError as exc:
        raise InvalidInput(f"力量体系的格式不对：{describe_errors(exc, _LABELS)}") from exc


def put(s: Session, data, *, by_author: bool = True) -> dict:
    """整份校验后存下，返回补好 id 的整份。不合格报 InvalidInput，一个字也不存。by_author 为假是程序铺的、AI 写的。
    没了的体系，AI 对它还没点头的改动也作废。"""
    doc = _validated(data)
    _fill_ids(s, doc)
    _mark_mine(doc, Abilities.model_validate(read(s)), by_author)
    saved = doc.model_dump(mode="json")
    book, here = _book(s), {x.id for x in doc.systems}
    book.abilities = saved
    book.ability_proposals = [p for p in book.ability_proposals if not p["was"] or p["was"]["id"] in here]
    return saved


def put_abilities(root: Path, novel_id: str, data, *, by_author: bool = True) -> dict:
    with novels.session(root, novel_id) as s:
        return put(s, data, by_author=by_author)


def _mark_mine(doc: Abilities, before: Abilities, by_author: bool) -> None:
    """哪几套是作者的：以前就是的，和这次他加的、动过的。"""
    old = {x.id: x for x in before.systems}
    for system in doc.systems:
        was = old.get(system.id)
        system.mine = was.mine if was else False
        if by_author and system != was:
            system.mine = True


# ---- 一套体系 ----


def put_system(s: Session, system: dict) -> dict:
    """存一套体系，返回补好 id 的这一套：id 是已有的就换掉那一套，没有 id 就加在最后。
    作者亲手存了，AI 对这一套还没点头的改动就作废。"""
    systems = read(s)["systems"]
    at = next((n for n, x in enumerate(systems) if x["id"] == system.get("id")), len(systems))
    if at == len(systems) and system.get("id"):
        raise NotFound("找不到这套力量体系")
    systems[at : at + 1] = [system]
    saved = put(s, {"systems": systems})["systems"][at]
    _forget_proposal(s, saved["id"])
    return saved


def delete_system(s: Session, system_id: str) -> None:
    """删一套体系。人物身上指着它的能力还在，只是不再带等级。"""
    systems = read(s)["systems"]
    left = [x for x in systems if x["id"] != system_id]
    if len(left) == len(systems):
        raise NotFound("找不到这套力量体系")
    put(s, {"systems": left})


# ---- 模型的局部修改（ops）：一组“增／改／删”，按 id 指到对象 ----
# 写成明确的三种操作而不是让模型重写整套：一套体系可能有上百项，重写会漏、会顺手改别的。
# 合并之后仍走 _validated，字段、层数、前身这些规矩只在一处。

ROOT = "root"
_STRUCTURE_KEYS = {"id", "items", "children", "layers", "shared_items"}  # 结构用增、删，不用"改"
MAX_OPS = 50


class AddOp(_Model):
    op: Literal["add"]
    parent: (
        str  # root（加体系）、体系 id（加层、第 1 层条目）、层 id（共用层或第 1 层的条目）、条目 id（它的下一层条目）
    )
    kind: Literal["system", "layer", "item"]
    data: dict


class SetOp(_Model):
    op: Literal["set"]
    id: str
    fields: dict = Field(min_length=1)


class RemoveOp(_Model):
    op: Literal["remove"]
    id: str


_KINDS = {"system": System, "layer": Layer, "item": Item}
_OPS = TypeAdapter(
    Annotated[
        list[Annotated[AddOp | SetOp | RemoveOp, Field(discriminator="op")]], Field(min_length=1, max_length=MAX_OPS)
    ]
)


def _parsed(ops) -> list[dict]:
    try:
        parsed = _OPS.dump_python(_OPS.validate_python(ops), mode="json")
        for op in parsed:
            if op["op"] == "add":  # 套上去之前就查：形状不对的会让后面顺着往下找时出错
                _KINDS[op["kind"]].model_validate(op["data"])
        return parsed
    except ValidationError as exc:
        raise InvalidInput(f"改动的格式不对：{describe_errors(exc, _LABELS)}") from exc


def _items(items: list, system: dict):
    for item in items:
        yield item, items, "item", system
        yield from _items(item.get("children", []), system)


def _walk(doc: dict):
    """文档里每个有 id 的对象：(对象, 它所在的列表, 种类, 所属体系)。刚加的对象还没补齐默认字段，所以用 get。"""
    for system in doc["systems"]:
        yield system, doc["systems"], "system", system
        yield from _items(system.get("items", []), system)
        for layer in system.get("layers", []):
            yield layer, system["layers"], "layer", system
            yield from _items(layer.get("shared_items", []), system)


def _find(doc: dict, obj_id: str):
    found = next((e for e in _walk(doc) if obj_id and e[0].get("id") == obj_id), None)
    if found is None:
        raise InvalidInput("找不到要改的对象：id 要照读到的原样写")
    return found


def _add_target(doc: dict, op: dict) -> list:
    """新对象要放进的那个列表。"""
    parent, kind = op["parent"], op["kind"]
    if (parent == ROOT) != (kind == "system"):
        raise InvalidInput("加体系时 parent 是 root，加别的时不是")
    if parent == ROOT:
        return doc["systems"]
    node, _, parent_kind, system = _find(doc, parent)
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


def _apply_op(doc: dict, op: dict) -> None:
    if op["op"] == "add":
        if op["data"].get("id"):
            raise InvalidInput("新增的对象不要带 id，系统自己生成")
        _add_target(doc, op).append(op["data"])
        return
    node, container, kind, _ = _find(doc, op["id"])
    if op["op"] == "set":
        if bad := _STRUCTURE_KEYS & op["fields"].keys():
            raise InvalidInput(f"set 只改这个对象自己的字段，不能碰 {'、'.join(sorted(bad))}：增删下一级用 add／remove")
        node.update(op["fields"])
    elif kind == "system":
        raise InvalidInput("整套体系只能由作者在世界观页删")
    else:
        container.remove(node)


def _check_new_names(before: dict, merged: dict) -> None:
    """新增的对象不许和同一个父节点下的同类同名：模型想"更新"时常常又 add 一遍，之后就有两份。
    只查新增的（作者手改出来的重名不挡别的改动）；看合并后的结果，所以先删后加、改名腾出名字都放行。"""
    old_ids = {node["id"] for node, *_ in _walk(before)}
    seen: dict[tuple[int, str], str | None] = {}  # (所在列表, 名字) -> 已占用者的 id，None 表示也是这次新增的
    clashes = []
    for node, siblings, *_ in sorted(_walk(merged), key=lambda e: e[0].get("id") not in old_ids):
        old_id = node.get("id") if node.get("id") in old_ids else None
        name = str(node.get("name", "")).strip()
        if (key := (id(siblings), name)) not in seen:
            seen[key] = old_id
        elif old_id is None and seen[key]:
            clashes.append(f"已经有同名的「{name}」（id: {seen[key]}），要改它用 set，不要再 add")
        elif old_id is None:
            clashes.append(f"同一个地方新增了两个「{name}」，同名的只 add 一次")
    if clashes:
        raise InvalidInput("；".join(dict.fromkeys(clashes)))


def _merged(before: dict, ops) -> dict:
    """ops 依次套到整份上，返回校验过的新的一份；不改传入的。"""
    doc = copy.deepcopy(before)
    for op in _parsed(ops):
        _apply_op(doc, op)
    _check_new_names(before, doc)
    return _validated(doc).model_dump(mode="json")


def apply(s: Session, ops) -> None:
    """照作者说的直接改。"""
    put(s, _merged(read(s), ops))


# ---- 等作者点头的 ----


def _book(s: Session) -> Book:
    return s.scalars(select(Book)).one()


def proposals(s: Session) -> list[dict]:
    """AI 提的、还没点头的改动，一套体系最多一份：[{id 这一份的 id, summary, created, system 改后的整套, was 改前的整套}]，
    新加的一套 was 是 None。"""
    return list(_book(s).ability_proposals)


def propose(s: Session, summary: str, ops) -> list[str]:
    """AI 提一次改动，先套上去查一遍，不合格当场报错。动到的每套体系各存一份，同一套（新加的看名字）还没点头的旧的那份被盖掉。返回动到的体系的名字。"""
    before = read(s)
    old = {x["id"]: x for x in before["systems"]}
    touched = [x for x in _merged(before, ops)["systems"] if x != old.get(x["id"])]
    if not touched:
        raise InvalidInput("这些改动和现在的内容一样")
    known, names = {x["id"] for x in touched if x["id"] in old}, {x["name"] for x in touched if x["id"] not in old}
    kept = [p for p in proposals(s) if (p["was"]["id"] not in known if p["was"] else p["system"]["name"] not in names)]
    made = [
        {"id": ids.new_id(s), "summary": summary, "created": now(), "system": x, "was": old.get(x["id"])}
        for x in touched
    ]
    _book(s).ability_proposals = [*kept, *made]
    return [x["name"] for x in touched]


def _take(s: Session, proposal_id: str) -> dict:
    found = next((p for p in proposals(s) if p["id"] == proposal_id), None)
    if found is None:
        raise NotFound("找不到这一项")
    _book(s).ability_proposals = [p for p in proposals(s) if p["id"] != proposal_id]
    return found


def accept(s: Session, proposal_id: str) -> None:
    found = _take(s, proposal_id)
    if found["was"] and found["was"] not in read(s)["systems"]:
        raise InvalidInput("这套力量体系后来又改过，请让 AI 重新提")
    put_system(s, found["system"])


def reject(s: Session, proposal_id: str) -> None:
    _take(s, proposal_id)


def _forget_proposal(s: Session, system_id: str) -> None:
    book = _book(s)
    book.ability_proposals = [p for p in book.ability_proposals if not p["was"] or p["was"]["id"] != system_id]
