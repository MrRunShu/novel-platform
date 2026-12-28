"""设定的条目和它的小规则：新建、排先后、小规则的增删改。

改条目的格子、确认、拒绝、删除和人物是同一套做法，在 setting_edit；跟着章变的在 setting_changes；读在 setting_view。
"""

from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import checks, happened, ids, kinds, setting_changes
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
    """新建一条，排在这一类最后（历史按时间放，见 put_in_time），返回 id。cells 是其余的格子，见 setting_fields.EntryCells。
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
    for text in _texts(rules):
        _add_rule(s, entry.id, text)
    if born:
        setting_changes.add(s, fields.ref_of(entry), setting_changes.BORN, born)
    put_in_time(s, entry)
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


def put_in_time(s: Session, entry: Entry) -> None:
    """历史里的一条，照「发生在」放到该在的位置；新建的、改了「发生在」的才调，所以作者自己挪过的不会被排回去。别的类不管。"""
    if kinds.row(s, entry.kind_id).card_style != kinds.TIMELINE:
        return
    others = select(Entry).where(Entry.kind_id == entry.kind_id, Entry.id != entry.id).order_by(Entry.position)
    row = list(s.scalars(others))
    at = happened.spot([e.happened for e in row], entry.happened)
    if at < len(row):
        move(s, entry.id, row[at].id)
    elif row and row[-1].position >= entry.position:
        move(s, entry.id)


def sort_by_time(s: Session, kind_id: str) -> None:
    """作者点了「按时间排好」：整类照「发生在」重排。"""
    row = list(s.scalars(select(Entry).where(Entry.kind_id == kind_id).order_by(Entry.position)))
    for position, i in enumerate(happened.order([e.happened for e in row]), 1):
        row[i].position = position


def step(s: Session, entry_id: str, d: Literal[-1, 1]) -> None:
    """和同一类里前一条（-1）、后一条（1）在用的换个先后；已经在头上、在末尾的不动。"""
    entry = fields.target(s, ids.make_ref(fields.ENTRY, entry_id))
    shown = Entry.kind_id == entry.kind_id, Entry.spare.is_(False), Entry.state != fields.REJECTED
    row = list(s.scalars(select(Entry.id).where(*shown).order_by(Entry.position)))
    at = row.index(entry.id) if entry.id in row else -1
    if at < 0 or not 0 <= at + d < len(row):
        return
    before = row[at - 1] if d < 0 else next(iter(row[at + 2 :]), None)
    move(s, entry_id, before)


# ---- 小规则 ----


def _texts(rules) -> list[str]:
    """一组小规则必须是一条一条的文字：聊天的 AI 会只给一句话，当成一组就拆成一个字一条了。"""
    if isinstance(rules, str) or any(not isinstance(text, str) for text in rules):
        raise InvalidInput("小规则要写成一组文字，一条一句")
    return list(rules)


def _rule_text(text) -> str:
    text = checks.check_text(text, "小规则", 5000)
    if not text:
        raise InvalidInput("小规则不能为空")
    return text


def _add_rule(s: Session, entry_id: str, text: str) -> EntryRule:
    position = _next(s, EntryRule.position, EntryRule.entry_id == entry_id)
    rule = EntryRule(id=ids.new_id(s), entry_id=entry_id, position=position, text=_rule_text(text), state="")
    s.add(rule)
    s.flush()
    return rule


def add_rule(s: Session, entry_id: str, text: str) -> str:
    """作者给条目加一条小规则，开场就有；返回它的 id。"""
    fields.target(s, ids.make_ref(fields.ENTRY, entry_id))
    rule = _add_rule(s, entry_id, text)
    _settle(s, entry_id)
    return rule.id


def edit_rule(s: Session, rule_id: str, text: str) -> None:
    """作者直接换掉一条小规则现在的样子，不留记录：后来变过就改最近那一次变成的，没变过就改开场的。"""
    rule = fields.target(s, ids.make_ref(fields.RULE, rule_id))
    rule.state = ""
    said = [c for c in setting_changes.confirmed(s, rule) if c.value]
    if said:
        said[-1].value = _rule_text(text)
    else:
        rule.text = _rule_text(text)
    _settle(s, rule.entry_id)


def _settle(s: Session, entry_id: str) -> None:
    """作者动了小规则：整组小规则算他收下的一格。"""
    s.flush()
    fields.settle(s, s.get(Entry, entry_id), {"rules": rules_snapshot(s, entry_id)})


def delete_rule(s: Session, rule_id: str) -> None:
    """整条删掉，连同它的变化。从哪一章起没有了，用 setting_changes.add(ended=True)。"""
    rule = fields.target(s, ids.make_ref(fields.RULE, rule_id))
    s.delete(rule)
    _settle(s, rule.entry_id)


def save_rules(s: Session, entry_id: str, wanted: list[dict], seen: list[str] | None = None) -> None:
    """作者在页面上存一条设定时，小规则整组照 [{id, text}] 来，没有 id 的是新加的，没列出来的删掉。
    页面上不在这一组里的（待确认的、后来没有了的）不动，seen 给了就只删他打开页面时见过的那几个 id。"""
    old = {r.id: r for r in rules_of(s, entry_id) if not r.state}
    now = {i: setting_changes.standing(setting_changes.confirmed(s, r), r.text) for i, r in old.items()}
    listed = {x["id"] for x in wanted if x.get("id")}
    for rule_id in old.keys() - listed:
        if not now[rule_id]["ended"] and (seen is None or rule_id in seen):
            delete_rule(s, rule_id)
    for position, x in enumerate(wanted, 1):
        rule_id = x.get("id") or add_rule(s, entry_id, x["text"])
        if rule_id in now and now[rule_id]["value"] != x["text"]:
            edit_rule(s, rule_id, x["text"])
        fields.target(s, ids.make_ref(fields.RULE, rule_id)).position = position
    if fields.target(s, ids.make_ref(fields.ENTRY, entry_id)).state:  # 一句没改也算他看过、收下了这一组
        _settle(s, entry_id)


def matched(s: Session, entry_id: str, texts: list[str]) -> list[dict]:
    """只有文字的一组小规则，对上现在一字不差的那几条的 id，给 save_rules 用：没改字的留着原来的行和它的变化。"""
    now = {
        setting_changes.standing(setting_changes.confirmed(s, r), r.text)["value"]: r.id
        for r in rules_of(s, entry_id)
        if not r.state
    }
    return [{"id": now.pop(text, ""), "text": text} for text in _texts(texts)]


# ---- AI 改整组小规则、作者不要时换回来 ----


def rules_of(s: Session, entry_id: str) -> list[EntryRule]:
    return list(s.scalars(select(EntryRule).where(EntryRule.entry_id == entry_id).order_by(EntryRule.position)))


def rules_snapshot(s: Session, entry_id: str) -> list[dict]:
    return [{"id": r.id, "position": r.position, "text": r.text, "state": r.state} for r in rules_of(s, entry_id)]


def replace_rules(s: Session, entry_id: str, texts: list[str]) -> None:
    """整组换成这几句。没改字的那几条留着原来的行；AI 单条补的、等作者点头的不动。"""
    old = {r.text: r for r in rules_of(s, entry_id) if r.state == ""}
    for position, text in enumerate(_texts(texts), 1):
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
