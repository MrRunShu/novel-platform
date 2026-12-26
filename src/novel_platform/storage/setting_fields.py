"""设定里有哪些东西、每样有哪些格子、每一格能填什么，规矩只在这里。

一样东西的引用是 "种类:id"：entry 条目、rule 条目的一条小规则、person 人物、item 人物的一项（能力、状态、资源、关系）、
system 一套力量体系（整份存在一格里，存取在 abilities）。
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound, describe_errors
from novel_platform.storage import abilities, ids, kinds
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Book, Character, Entry, EntryRule, PersonItem, SettingChange

ENTRY, RULE, PERSON, ITEM, SYSTEM = "entry", "rule", "person", "item", "system"
MODELS = {ENTRY: Entry, RULE: EntryRule, PERSON: Character, ITEM: PersonItem}
_LABELS = {ENTRY: "设定", RULE: "小规则", PERSON: "人物", ITEM: "一项"}

PENDING, REJECTED = "pending", "rejected"
ABILITY, STATE, RESOURCE, RELATION = ITEM_COLUMNS = ("能力", "状态", "资源", "关系")  # 人物的各项分这四栏
HELD = "持有"
TIERS = ("工具人", "次要人物", "主要人物", "主角")  # 人物的档位，从轻到重
BORN = "born"  # 没有内容的变化：从哪一章起才有这条设定、这条小规则、这个人

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\r\n]*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Sentence = Annotated[Text, StringConstraints(min_length=1)]


class _Cells(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class EntryCells(_Cells):
    name: Name = Field(title="名字")
    intro: Text = Field("", title="介绍")
    happened: Text = Field("", title="发生在")
    tags: list[Name] = Field([], title="标签")
    links: list[str] = Field([], title="关联")
    later: Text = Field("", title="以后的打算")
    spare: StrictBool = Field(False, title="备用")
    hinders: StrictBool = Field(False, title="会不会拦住主角")
    change_note: Text = Field("", title="改动说明")


class PersonCells(_Cells):
    name: Name = Field(title="名字")
    tier: Literal[("", *TIERS)] = Field("", title="档位")
    intro: Text = Field("", title="一句话")
    main: str | None = Field(None, title="主要归属")
    others: list[str] = Field([], title="其他归属")
    tags: list[Name] = Field([], title="性格标签")
    manner: Text = Field("", title="办事方式")
    identity: Text = Field("", title="身份和经历")
    stance: Text = Field("", title="立场")
    last_resort: Text = Field("", title="底牌")
    secret: Text = Field("", title="秘密")
    later: Text = Field("", title="以后的打算")
    spare: StrictBool = Field(False, title="备用")


CELLS = {Entry: EntryCells, Character: PersonCells}
# 会跟着章变的格子
CHANGING = {
    Entry: {"intro", "tags"},
    Character: PersonCells.model_fields.keys() - {"name", "later", "spare"},
}


def parse(ref) -> tuple[str, str]:
    """引用 -> (种类, id)。只查形状。"""
    kind, _, obj_id = ref.partition(":") if isinstance(ref, str) else ("", "", "")
    if kind not in MODELS:
        raise InvalidInput("设定的引用格式不对")
    return kind, ids.check_id(obj_id, _LABELS[kind])


def target(s: Session, ref):
    """引用指着的那一行；不在了 NotFound。"""
    kind, obj_id = parse(ref)
    found = s.get(MODELS[kind], obj_id)
    if found is None:
        raise NotFound(f"找不到这{_LABELS[kind]}")
    return found


def ref_of(row) -> str:
    return ids.make_ref(next(kind for kind, model in MODELS.items() if isinstance(row, model)), row.id)


def names(s: Session, refs) -> dict[str, str]:
    """点名的条目、人物、力量体系现在叫什么 {引用: 名字}。不在了的、作者拒绝过的不在返回里；别的种类、形状不对报错。"""
    wanted: dict[str, set[str]] = {ENTRY: set(), PERSON: set(), SYSTEM: set()}
    for ref in refs:
        kind, _, obj_id = ref.partition(":") if isinstance(ref, str) else ("", "", "")
        if kind not in wanted:
            raise InvalidInput("只能点名设定、人物或力量体系")
        wanted[kind].add(ids.check_id(obj_id, "设定"))
    found = {}
    for kind, model in ((ENTRY, Entry), (PERSON, Character)):
        rows = select(model.id, model.name).where(model.id.in_(wanted[kind]), model.state != REJECTED)
        found |= {ids.make_ref(kind, i): name for i, name in s.execute(rows)} if wanted[kind] else {}
    if wanted[SYSTEM]:
        systems = abilities.read(s)["systems"]
        found |= {ids.make_ref(SYSTEM, x["id"]): x["name"] for x in systems if x["id"] in wanted[SYSTEM]}
    return {ref: found[ref] for ref in refs if ref in found}


def settle(s: Session, row, given: dict | None = None, *, by_author: bool = True) -> None:
    """作者亲手动了 AI 提的一样东西（条目、人物、人物的一项、一次变化），就算收下：不然他之后点「忽略」，会把自己改的也丢掉。
    变化说的那一项或小规则跟着收下。顺带记下他动过（mine）；by_author 为假是程序自己收的，不记。
    given 是他这次给了条目、人物的哪几格，值已经写到行上了（条目的整组小规则也算一格 rules，见 entries.rules_snapshot）：
    AI 改过的一条只收下这几格，别的格子还等着，退回时也不动这几格。AI 新写的一条没法只要一半，整条算收下。"""
    if isinstance(row, (Entry, Character)):
        row.updated_at = stamp()
        row.mine = stamp() if by_author else row.mine
        if row.state == PENDING and row.prev and given is not None:
            row.prev = row.prev | given | {"mine": row.mine}  # 退回 AI 的那几格以后，仍然记得他动过
            if _waiting(s, row):
                return
        if row.state == PENDING:
            row.prev = None
    if row.state == PENDING:
        row.state = ""
    if isinstance(row, SettingChange) and (row.item_id or row.rule_id):
        holder = s.get(PersonItem, row.item_id) if row.item_id else s.get(EntryRule, row.rule_id)
        holder.state = ""
        if isinstance(holder, PersonItem):
            settle(s, holder, by_author=by_author)
    elif isinstance(row, PersonItem) and by_author:
        row.mine = s.get(Character, row.person_id).mine = stamp()


def _waiting(s: Session, row: Entry | Character) -> bool:
    """AI 改的格子里还有没有作者没点头的。"""
    if any(row.prev[cell] != getattr(row, cell) for cell in CELLS[type(row)].model_fields):
        return True
    rules = select(EntryRule.id, EntryRule.text).where(EntryRule.entry_id == row.id, EntryRule.state == "")
    return {(r["id"], r["text"]) for r in row.prev.get("rules", []) if not r["state"]} != {
        *map(tuple, s.execute(rules))
    }


# ---- 填得对不对 ----


def refusal(shape: type[BaseModel], exc: ValidationError) -> InvalidInput:
    return InvalidInput(describe_errors(exc, {name: cell.title or name for name, cell in shape.model_fields.items()}))


def check(s: Session, model: type, changed: dict, before: dict | None = None) -> dict:
    """要改的几格 {格子: 值} 合不合格；返回整理过的。before 是这几格现在的值：本来就指着的东西后来删了，不能因此别的也存不了，
    所以只查新填的引用。"""
    shape = CELLS[model]
    cells = shape.model_construct()
    try:
        for field, value in changed.items():
            setattr(cells, field, value)
    except ValidationError as exc:
        raise refusal(shape, exc) from exc
    out = {field: getattr(cells, field) for field in changed}
    for field in ("links", "others"):
        if field in out:
            out[field] = list(dict.fromkeys(out[field]))
    old = before or {}
    if any(not isinstance(target(s, ref), (Entry, Character)) for ref in _added(out, old, "links")):
        raise InvalidInput("关联只能指着设定或人物")
    main = [out["main"]] if out.get("main") and out["main"] != old.get("main") else []
    for ref in [*_added(out, old, "others"), *main]:
        if getattr(target(s, ref), "kind_id", None) != kinds.FACTION:
            raise InvalidInput("归属只能是「势力与种族」里的一条")
    return out


def _added(now: dict, old: dict, cell: str) -> list[str]:
    return [ref for ref in now.get(cell, []) if ref not in old.get(cell, [])]


def check_power(s: Session, path: list | None) -> list | None:
    """力量体系里的一项（路径）；规矩见 abilities.check_ref。"""
    return path and abilities.check_ref(s.scalar(select(Book.abilities)), path)
