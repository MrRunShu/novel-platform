"""设定的条目和它的小规则：新建、排先后、小规则的增删改。

改条目的格子、确认、拒绝、删除和人物是同一套做法，在 setting_edit；跟着章变的在 setting_changes；读在 setting_view。
"""

from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import checks, ids, kinds, setting_changes
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Entry, EntryRule


def create(
    s: Session,
    kind_id: str,
    name: str,
    *,
    rules: list[str] = (),
    source: Literal["self", "ai", "template"] = "self",
    template: tuple[str, dict] | None = None,
    from_step: str = "",
    born: str | None = None,
    pending: bool = False,
    **cells,
) -> str:
    """新建一条，排在这一类最后，返回 id。cells 是其余的格子，见 setting_fields.EntryCells。
    template 是 (世界模板 id, 模板里的原样)。born 是从哪一章起才有，不给就是开场就有。重名不拦。"""
    kinds.row(s, kind_id)
    now = stamp()
    template_id, template_text = template or ("", None)
    entry = Entry(
        id=ids.new_id(s),
        kind_id=kind_id,
        position=_next(s, Entry.position, Entry.kind_id == kind_id),
        source=source,
        template_id=template_id,
        template_text=template_text,
        from_step=from_step,
        state=fields.PENDING if pending else "",
        mine=now if source == "self" else "",
        created=now,
        updated_at=now,
        **fields.check(s, Entry, {"name": name, **cells}),
    )
    s.add(entry)
    s.flush()
    for text in rules:
        _add_rule(s, entry.id, text)
    if born:
        setting_changes.add(s, fields.ref_of(entry), setting_changes.BORN, born)
    return entry.id


def link(s: Session, entry_id: str, refs: list[str]) -> None:
    """程序给刚铺好的条目连上关联：不算谁改过它，待确认的仍然待确认。"""
    entry = fields.target(s, ids.make_ref(fields.ENTRY, entry_id))
    entry.links = fields.check(s, Entry, {"links": refs})["links"]


def _next(s: Session, position, where) -> int:
    return (s.scalar(select(func.max(position)).where(where)) or 0) + 1


def move(s: Session, entry_id: str, before_id: str | None = None) -> None:
    """在它那一类里挪到 before_id 那一条前面；不给就挪到最后。"""
    entry = fields.target(s, ids.make_ref(fields.ENTRY, entry_id))
    others = select(Entry).where(Entry.kind_id == entry.kind_id, Entry.id != entry.id).order_by(Entry.position)
    row = list(s.scalars(others))
    at = next((i for i, e in enumerate(row) if e.id == before_id), None if before_id else len(row))
    if at is None:
        raise InvalidInput("要排在它前面的那一条不在这一类里")
    row.insert(at, entry)
    for position, each in enumerate(row, 1):
        each.position = position


# ---- 小规则 ----


def _rule_text(text) -> str:
    text = checks.check_text(text, "小规则", 5000)
    if not text:
        raise InvalidInput("小规则不能为空")
    return text


def _add_rule(s: Session, entry_id: str, text: str, state: str = "") -> EntryRule:
    position = _next(s, EntryRule.position, EntryRule.entry_id == entry_id)
    rule = EntryRule(id=ids.new_id(s), entry_id=entry_id, position=position, text=_rule_text(text), state=state)
    s.add(rule)
    s.flush()
    return rule


def add_rule(s: Session, entry_id: str, text: str, *, born: str | None = None, pending: bool = False) -> str:
    """给条目加一条小规则，返回它的 id。born 是从哪一章起才有，不给就是开场就有。
    pending 是 AI 补的、等作者点头，条目本身不受影响。"""
    fields.target(s, ids.make_ref(fields.ENTRY, entry_id))
    rule = _add_rule(s, entry_id, text, fields.PENDING if pending else "")
    if not pending:
        fields.settle(s, rule)
    if born:
        setting_changes.add(s, fields.ref_of(rule), setting_changes.BORN, born)
    return rule.id


def edit_rule(s: Session, rule_id: str, text: str) -> None:
    """作者直接换掉一条小规则现在的样子，不留记录：后来变过就改最近那一次变成的，没变过就改开场的。"""
    rule = fields.target(s, ids.make_ref(fields.RULE, rule_id))
    fields.settle(s, rule)
    said = [c for c in setting_changes.confirmed(s, rule) if c.value]
    if said:
        said[-1].value = _rule_text(text)
    else:
        rule.text = _rule_text(text)


def delete_rule(s: Session, rule_id: str) -> None:
    """整条删掉，连同它的变化。从哪一章起没有了，用 setting_changes.add(ended=True)。"""
    rule = fields.target(s, ids.make_ref(fields.RULE, rule_id))
    fields.settle(s, rule)
    s.delete(rule)


# ---- AI 改整组小规则、作者不要时换回来 ----


def rules_of(s: Session, entry_id: str) -> list[EntryRule]:
    return list(s.scalars(select(EntryRule).where(EntryRule.entry_id == entry_id).order_by(EntryRule.position)))


def rules_snapshot(s: Session, entry_id: str) -> list[dict]:
    return [{"id": r.id, "position": r.position, "text": r.text, "state": r.state} for r in rules_of(s, entry_id)]


def replace_rules(s: Session, entry_id: str, texts: list[str]) -> None:
    """整组换成这几句。没改字的那几条留着原来的行；AI 单条补的、等作者点头的不动。"""
    old = {r.text: r for r in rules_of(s, entry_id) if r.state == ""}
    for position, text in enumerate(texts, 1):
        rule = old.pop(text, None) or _add_rule(s, entry_id, text)
        rule.position = position
    for rule in old.values():
        s.delete(rule)


def restore_rules(s: Session, entry_id: str, snapshot: list[dict]) -> None:
    """换回 rules_snapshot 存下的那一组。还在的原地改回，它们身上的变化才不会跟着行一起没。"""
    now = {r.id: r for r in rules_of(s, entry_id)}
    for old in snapshot:
        rule = now.pop(old["id"], None) or EntryRule(entry_id=entry_id)
        for cell, value in old.items():
            setattr(rule, cell, value)
        s.add(rule)
    for rule in now.values():
        s.delete(rule)
