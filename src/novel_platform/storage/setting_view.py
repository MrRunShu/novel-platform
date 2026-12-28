"""读设定的统一口子：谁来看、看的是故事里哪个时候，返回那时候的样子。所有要读设定的地方都走 read，不自己查表。

谁能看到什么，只在这个文件里定：

| | 页面 AUTHOR | 聊天 TALK | 规划推演 PLAN | 检查 CHECK | 写章 WRITE |
|---|---|---|---|---|---|
| 以后的打算 | 有 | 有 | 有 | 没有 | 没有 |
| 备用的 | 有，标 spare | 没有 | 没有 | 没有 | 没有 |
| AI 新写、没点头的条目、人物、小规则 | 有，标 pending | 同左 | 推演自己带出来的、写完的章里出场的才有 | 写完的章里出场的才有 | 同左 |
| AI 改过、没点头的 | 改之后的，标 pending | 同左 | 改之前的 | 改之前的 | 改之前的 |
| 没点头的变化 | 单列在 proposals | 写进了写完的章、或开场就有的，单列在 proposed | 写进了写完的章的、推演自己带出来的，单列在 proposed | 写进了写完的章的，单列在 proposed | 写进了写完的章的，先当真 |
| 那时还没有的东西、之后的变化 | 没有 | 没有 | 没有 | 没有 | 没有 |
| 已经结束的状态、没有了的小规则 | 有，标 ended | 没有 | 没有 | 没有 | 没有 |
| 「秘密与留白」一类、人物的「秘密」一栏 | 有 | 有 | 有 | 有 | 没有，名单里也没有 |
| 拒绝过的 | 没有（见 setting_edit.rejected） | 没有 | 没有 | 没有 | 没有 |

规划不拿没点头的当真：他要是不要，照着它定的阶段、写的步就都错了。推演自己带出来的例外，后面的步靠着它。

现在的样子只由点过头的变化算出来；只有写章例外：正文已经写出来的，作者还没来得及看，后面几章也得接着它写，
作者不要了再撤（见 stage_end）。写章要知道的（哪一章揭开什么、什么事不解释），由规划写进那一章的那段话，不从这里给。
怎么一路变过来的（Settings.history）只列他看得到的变化、看得到的格子，规矩同上表；已经结束的状态也在里面，不然看不出它好了。
看不到的在这里就去掉了，返回的东西里没有这些键，调用方不用、也不该再过滤。没填位置的变化不算进任何人看到的样子，
只在 AUTHOR 那里数出有几条（unplaced）。
"""

import re
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import ids, kinds, setting_changes, setting_text
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Book, Character, Entry, EntryRule, Kind, PersonItem, SettingChange
from novel_platform.storage.timeline import LATEST, Moment, Timeline, after_chapter

AUTHOR, TALK, PLAN, CHECK, WRITE = "author", "talk", "plan", "check", "write"
# 行上的格子，哪几格不给他看。备用的本来就只有页面看得到，所以 spare 这一格也只给页面
_HIDDEN_CELLS = {
    AUTHOR: set(),
    TALK: {"spare", "change_note"},
    PLAN: {"spare", "change_note"},
    CHECK: {"spare", "change_note", "later"},
    WRITE: {"spare", "change_note", "later", "hinders", "secret"},
}
_WITHHELD = "（略）"  # 写章看的文字里提到了它看不到的东西
_MARK = re.compile(rf"\[\[([a-z]+:{ids.ID_PATTERN})(?:\|([^\]]*))?\]\]")


@dataclass(frozen=True)
class Settings:
    """某个时候、某一方看到的全部设定。读出来就不再碰库。

    每样都有 ref、kind（这一类叫什么）、name；PLAN 和 AUTHOR 看到的还没点头的另有 pending: True。
    entries  条目：EntryCells 的几格，加 id、kind_id、rules: [{ref, id, text}]
    people   人物：PersonCells 的几格，加 id、items：他的各项
      一项 {ref, id, column, name, note, unit, link, value, power, grade（power 写成文字）, status, amount, good}；
      关系没有 name、note、unit、link，多一个 to
    systems  力量体系，形状见 abilities.System，另有 ref
    指着别的东西的（links、main、others、to、link）都是 {ref, name}。
    TALK、PLAN、CHECK 看到的条目、人物、小规则、一项，有没点头的变化时多一个 proposed: [{chapter_no, title, said}]：
    第几章（0 是开场）把哪一栏写成了什么。AUTHOR 看到的另有 prev、source、from_step、template_id，和 _for_author 里的几样。
    """

    entries: list[dict]
    people: list[dict]
    systems: list[dict]
    # 条目、人物怎么一路变过来的 {引用: [{chapter_id 那一章删了是 None, chapter_no 全书第几章, title 哪一栏或哪一样, said 变成什么,
    # pending 还没点头}]}，按先后，开场就有的不算，没变过的不在里面；后来没有了的那一样也在。给页面的是空的，它按变化另外读
    history: dict[str, list[dict]]

    def roster(self) -> list[dict]:
        """名单，每样一句话：[{ref, kind, name, line, pending}]，pending 是还没点头。"""
        return [
            {
                "ref": x["ref"],
                "kind": x["kind"],
                "name": x["name"],
                "line": setting_text.brief(x),
                "pending": x.get("pending", False),
            }
            for x in [*self.entries, *self.people, *self.systems]
        ]

    def full(self, refs: list[str]) -> list[dict]:
        """点名的那几样的全文，按点名的先后。看不到的、不存在的都不在返回里，两种不作区分。"""
        found = {x["ref"]: x for x in [*self.entries, *self.people, *self.systems]}
        return [found[ref] for ref in dict.fromkeys(refs) if ref in found]

    def text(self, refs: list[str] | None = None, *, history: bool = False) -> str:
        """点名的那几样写成给模型看的一段段文字；不给是全部。history：后面附上怎么变过来的。"""
        chosen = [*self.entries, *self.people, *self.systems] if refs is None else self.full(refs)
        came = {x["ref"]: setting_text.came_about(self.history.get(x["ref"], [])) if history else "" for x in chosen}
        return "\n\n".join("\n".join(filter(None, [setting_text.whole(x), came[x["ref"]]])) for x in chosen)


def _columns(model):
    """只读不改的几张表按行取，不建对象：聊天、写章每次都要读全书的，几千行时差出一倍。"""
    return select(*model.__table__.columns)


def read(
    s: Session, who: str, moment: Moment, items_of: list[str] | None = None, *, hide: Collection[str] = ()
) -> Settings:
    """who 是 AUTHOR、TALK、PLAN、CHECK、WRITE；moment 是 timeline 的 OPENING、before_chapter(章)、after_chapter(章)，
    页面另可用 LATEST（不截断）。写第 N 章用 before_chapter：那一章才出场的人和东西看得到，那一章里的变化还没发生。
    items_of 是要看哪几个人物的能力、状态、资源、关系（引用），其余人物的 items 是空的；不给是全部。书写长了，变化大半都在这里，
    只要名单、只要几个人的就别全读。hide 是另外要瞒住的几样（引用），当成没有，别处提到它的名字也去掉。"""
    if who not in _HIDDEN_CELLS:
        raise InvalidInput("不知道是给谁看的")
    if moment == LATEST and who != AUTHOR:
        raise InvalidInput("给 AI 看的设定必须说清是哪一章的")
    said, items = _columns(SettingChange), _columns(PersonItem)
    if items_of is not None:
        items = items.where(PersonItem.person_id.in_([ids.id_of(ref) for ref in items_of]))
        wanted = items.with_only_columns(PersonItem.id)
        said = said.where(or_(SettingChange.item_id.is_(None), SettingChange.item_id.in_(wanted)))
    return _Reading(s, who, moment, Timeline(s), said, items, hide).settings()


def in_hand(s: Session, order: Timeline, moment: Moment) -> dict[str, list[dict]]:
    """规划看到的，那时候各人有的能力、状态、资源、关系 {人物引用: Settings.people 里的 items}。只要这些时用它，不用读整份设定。
    order 是同一个事务里已经建好的 Timeline。"""
    of_items = SettingChange.item_id.is_not(None) | (SettingChange.field == setting_changes.BORN)
    said = _columns(SettingChange).where(of_items)
    return _Reading(s, PLAN, moment, order, said, _columns(PersonItem)).in_hand()


class _Reading:
    def __init__(self, s: Session, who: str, moment: Moment, order: Timeline, said, items, hide=()) -> None:
        """said、items 是要读哪些变化、人物的哪些项的查询。"""
        self.s, self.who, self.moment, self.order, self.items, self.hide = s, who, moment, order, items, hide
        self.deduced = self._deduced() if who == PLAN else set()
        self._sort_changes(said)

    def _deduced(self) -> set[str]:
        """推演自己带出来的条目、人物、人物的一项的 id。"""
        found = (select(m.id).where(m.from_step != "") for m in (Entry, Character, PersonItem))
        return {i for rows in found for i in self.s.scalars(rows)}

    def _sort_changes(self, said) -> None:
        until = self.order.until(self.moment)
        during = after_chapter(self.moment.chapter_id) if self.moment.chapter_id else self.moment
        appeared = self.order.until(during)
        self.changes = defaultdict(list)  # (谁的 id, 哪一栏) -> 那时候已经发生、点过头的变化，按先后
        self.waiting = defaultdict(list)  # 谁的 id -> 没点头的、没填位置的变化里他该看到的
        self.unborn = set()  # 那时候还没有的条目、小规则、人物的 id
        self.arrived = set()  # 写完的章里已经出场的
        rows = list(self.s.execute(said.order_by(SettingChange.created)))
        if self.who == AUTHOR:
            for change in rows:
                if change.state or change.place == setting_changes.UNSET:
                    self.waiting[_owner_id(change)].append(change)
        for change in setting_changes.in_order(self.order, rows):
            at = setting_changes.happened_at(self.order, change)
            if change.field == setting_changes.BORN:
                if at >= appeared:
                    self.unborn.add(_owner_id(change))
                elif at in self.order.written:
                    self.arrived.add(_owner_id(change))
            elif at < until and (not change.state or self.who == WRITE and at in self.order.written):
                self.changes[_owner_id(change), change.field].append(change)
            elif at < until and self._told(change, at):
                self.waiting[_owner_id(change)].append(change)

    def _told(self, change: SettingChange, at: tuple) -> bool:
        """没点头的变化要不要告诉聊天、规划和检查：正文已经写出来的都要；开场就有的告诉聊天，规划只看推演自己带出来的。"""
        if change.place == setting_changes.OPENING:
            return self.who == TALK or _owner_id(change) in self.deduced
        return self.who in (TALK, PLAN, CHECK) and at in self.order.written

    def settings(self) -> Settings:
        self.kinds = {k.id: k for k in self.s.scalars(select(Kind))}
        entries = self._visible(select(Entry).order_by(Entry.position))
        entries.sort(key=lambda e: self.kinds[e[0].kind_id].position)
        people = self._visible(select(Character).order_by(Character.created))
        if self.who == WRITE:
            entries = [(row, cells) for row, cells in entries if row.kind_id != kinds.SECRET]
        self._name_things([*entries, *people])
        rules, items = self._rules(), self._items()
        return Settings(
            [self._entry(row, cells, rules[row.id]) for row, cells in entries],
            [{**self._thing(row, cells), "kind": "人物", "items": items[row.id]} for row, cells in people],
            self.systems,
            {} if self.who == AUTHOR else self._history([*entries, *people], rules),
        )

    def in_hand(self) -> dict[str, list[dict]]:
        people = self._visible(select(Character).order_by(Character.created))
        self._name_things(people)
        items = self._items()
        return {fields.ref_of(row): items[row.id] for row, _ in people}

    def _name_things(self, visible: list[tuple[Entry | Character, dict]]) -> None:
        self.names = {fields.ref_of(row): cells["name"] for row, cells in visible}  # 这一方看得到的
        self.exists = {
            ids.make_ref(kind, obj_id): name
            for kind, model in ((fields.ENTRY, Entry), (fields.PERSON, Character))
            for obj_id, name in self.s.execute(select(model.id, model.name).where(model.state != fields.REJECTED))
        }
        stored = {
            ids.make_ref(fields.SYSTEM, x["id"]): x
            for x in (self.s.scalar(select(Book.abilities)) or {}).get("systems", [])
        }
        for known in (self.names, self.exists):
            known |= {ref: x["name"] for ref, x in stored.items()}
        self.systems = [{"ref": ref, "kind": "力量体系", **self._system(x)} for ref, x in stored.items()]

    def _visible(self, statement) -> list[tuple[Entry | Character, dict]]:
        """这一方看得到的行，和行上那几格。AI 改过、作者还没点头的，规划、写章和检查看到的是改之前的；
        AI 新写的他们看不到，除非正文里已经出场了，或（规划）是推演自己带出来的。"""
        out = []
        for row in self.s.scalars(statement):
            cells = {field: getattr(row, field) for field in fields.CELLS[type(row)].model_fields}
            if (
                self.who in (PLAN, WRITE, CHECK)
                and row.state == fields.PENDING
                and not (row.prev is None and (row.id in self.arrived or row.id in self.deduced))
            ):
                cells = row.prev
            hidden = row.state == fields.REJECTED or row.id in self.unborn or cells is None
            hidden = hidden or fields.ref_of(row) in self.hide
            if not hidden and (self.who == AUTHOR or not cells["spare"]):
                out.append((row, cells))
        return out

    # ---- 条目和人物 ----

    def _thing(self, row: Entry | Character, cells: dict) -> dict:
        """条目和人物都有的：行上的格子换成那时候的样子，去掉不给他看的。"""
        out = {"ref": fields.ref_of(row), "id": row.id}
        shape = fields.CELLS[type(row)].model_fields
        for field in shape.keys() - _HIDDEN_CELLS[self.who]:
            changes = self.changes[row.id, field]
            out[field] = self._shown(field, changes[-1].value if changes else cells[field])
        if row.state and (self.who in (AUTHOR, TALK) or self.who == PLAN and row.prev is None):
            out["pending"] = True
        if self.who == AUTHOR:
            out["revised"] = bool(row.state) and row.prev is not None  # 原来就有、AI 改过的：不要的话退回原样
            return out | self._for_author(row)
        return out | self._proposed(row.id, lambda c: (shape[c.field].title, self._said(c)))

    def _said(self, change: SettingChange) -> str:
        """没点头的变化把条目、人物的一格写成了什么。"""
        value = self._shown(change.field, change.value)
        if isinstance(value, dict):
            return value["name"]
        if isinstance(value, list):
            return "、".join(x["name"] if isinstance(x, dict) else x for x in value)
        return value or "空的"

    def _proposed(self, obj_id: str, say) -> dict:
        """say(变化) 是 (哪一栏, 写成了什么)。"""
        out = [
            {"chapter_no": self.order.place_of(c).chapter_no if c.chapter_id else 0, "title": title, "said": said}
            for c in self.waiting[obj_id]
            for title, said in [say(c)]
        ]
        return {"proposed": out} if out else {}

    def _shown(self, field: str, value):
        if field in ("links", "others"):  # 指着的已经没了，就不带出来
            return [x for x in self._links(value) if x["name"]]
        if field == "main":  # 势力没了，人就是未分配
            return next((x for x in self._links([value]) if x["name"]), None) if value else None
        return self._plain(value)

    def _entry(self, row: Entry, cells: dict, rules: list[EntryRule]) -> dict:
        texts = {r.id: r.text for r in rules}
        if self.who in (PLAN, WRITE, CHECK) and "rules" in cells:  # 改之前的样子里带着那时的小规则
            texts = {r["id"]: r["text"] for r in cells["rules"] if r["state"] == "" and r["id"] not in self.unborn}
        elif self.who == PLAN and not row.state:  # 他认过的条目上，AI 新加的小规则还没点头；跟着新条目一起来的看条目
            texts = {r.id: r.text for r in rules if not r.state}
        pending = {r.id for r in rules if r.state}
        shown = [self._rule(rule_id, text, rule_id in pending) for rule_id, text in texts.items()]
        kind = {"kind_id": row.kind_id, "kind": self.kinds[row.kind_id].name}
        return {**self._thing(row, cells), **kind, "rules": [r for r in shown if r]}

    def _rules(self) -> dict[str, list[EntryRule]]:
        out = defaultdict(list)
        for rule in self.s.execute(_columns(EntryRule).order_by(EntryRule.position)):
            if rule.id not in self.unborn and not (rule.state and self.who in (WRITE, CHECK)):
                out[rule.entry_id].append(rule)
        return out

    def _rule(self, rule_id: str, opening: str, pending: bool) -> dict | None:
        """这条小规则那时候的样子；已经没有了的，只有页面看得到。"""
        changes = self.changes[rule_id, setting_changes.NOW]
        now = setting_changes.standing(changes, opening)
        if now["ended"] and self.who != AUTHOR:
            return None
        out = {"ref": ids.make_ref(fields.RULE, rule_id), "id": rule_id, "text": self._plain(now["value"])}
        if pending:
            out["pending"] = True
        if self.who == AUTHOR:
            return out | self._change_marks(rule_id, changes)
        return out | self._proposed(rule_id, lambda c: ("", self._item_said(c, "")))

    # ---- 人物的各项 ----

    def _items(self) -> dict[str, list[dict]]:
        out = defaultdict(list)
        self.item_rows = self.s.execute(self.items.order_by(PersonItem.created)).all()
        for row in self.item_rows:
            if shown := self._item(row):
                out[row.person_id].append(shown)
        return out

    def _item(self, row: PersonItem) -> dict | None:
        """这一项那时候的样子；那时还没有、说的是看不到的人，是 None。"""
        changes = self.changes[row.id, setting_changes.NOW]
        now = setting_changes.standing(changes)
        # 页面不截断时全都列：一次变化都没有的，是退回 AI 的改动后剩下的，不能悄悄消失
        there = bool(changes) or self.moment == LATEST
        if self.who != AUTHOR:
            there = there and not now["ended"]
        if not there and not self.waiting[row.id]:
            return None
        out = {"ref": ids.make_ref(fields.ITEM, row.id), "id": row.id, "column": row.column}
        if row.column == fields.RELATION:
            to = self._links([ids.make_ref(fields.PERSON, row.to_person_id)])
            if not to:
                return None
            out["to"] = to[0]
        else:
            link = self._links([row.link]) if isinstance(row.link, str) else [self._power(row.link)]
            out |= {"name": row.name, "note": self._plain(row.note), "unit": row.unit, "link": next(iter(link), None)}
        del now["ended"]
        out |= {**now, "value": self._plain(now["value"]), "grade": setting_text.grade(self.systems, now["power"])}
        if row.state:
            out["pending"] = True
        if self.who == AUTHOR:
            return out | self._change_marks(row.id, changes, row.unit)
        return out | self._proposed(row.id, lambda c: ("", self._item_said(c, row.unit)))

    def _item_said(self, change: SettingChange, unit: str) -> str:
        grade = setting_text.grade(self.systems, change.power)
        return setting_text.changed_to(self._plain(change.value or ""), grade, change, unit)

    def _power(self, path: list | None) -> dict | None:
        return path and {"power": path, "name": setting_text.grade(self.systems, path)}

    def _system(self, node):
        """给 AI 的：引用标记换成名字；不给他看以后的打算的，每一项的都去掉。"""
        if isinstance(node, dict):
            return {k: self._system(v) for k, v in node.items() if k not in _HIDDEN_CELLS[self.who]}
        return [self._system(x) for x in node] if isinstance(node, list) else self._plain(node)

    # ---- 怎么变过来的 ----

    def _history(self, visible: list[tuple[Entry | Character, dict]], rules: dict) -> dict[str, list[dict]]:
        """见 Settings.history。只从他看得到的变化、看得到的格子里取。"""
        told = []  # (谁的引用, 变化, 哪一栏或哪一样, 变成什么)
        waiting = {fields.ref_of(row) for row, _ in visible if row.state}
        for row, _ in visible:
            ref, shape = fields.ref_of(row), fields.CELLS[type(row)].model_fields
            for cell in fields.CHANGING[type(row)] - _HIDDEN_CELLS[self.who]:
                told += [(ref, c, shape[cell].title, self._said(c)) for c in self.changes[row.id, cell]]
            for rule in rules.get(row.id, ()) if isinstance(row, Entry) else ():
                title = f"规矩「{setting_text.short(self._plain(rule.text))}」"
                told += [(ref, c, title, self._item_said(c, "")) for c in self.changes[rule.id, setting_changes.NOW]]
        for item in self.item_rows:
            ref = ids.make_ref(fields.PERSON, item.person_id)
            if ref not in self.names:
                continue
            title = f"{item.column}「{item.name}」"
            if item.column == fields.RELATION:
                to = self.names.get(ids.make_ref(fields.PERSON, item.to_person_id))
                if to is None:
                    continue
                title = f"和{to}的关系"
            told += [(ref, c, title, self._item_said(c, item.unit)) for c in self.changes[item.id, setting_changes.NOW]]
        out = defaultdict(list)
        for ref, change, title, said in sorted(
            told, key=lambda x: (setting_changes.happened_at(self.order, x[1]), x[1].created, x[2])
        ):
            if change.place == setting_changes.OPENING:
                continue
            where = {"chapter_id": change.chapter_id, "chapter_no": self.order.place_of(change).chapter_no}
            out[ref].append({**where, "title": title, "said": said, "pending": bool(change.state) or ref in waiting})
        return dict(out)

    # ---- 引用 ----

    def _plain(self, node):
        """文字里的引用标记 [[种类:id|当时的名字]] 换成现在的名字；页面要靠标记画成能点的，原样给。"""
        if self.who == AUTHOR:
            return node
        if isinstance(node, list):
            return [self._plain(x) for x in node]
        return _MARK.sub(self._name_of, node) if isinstance(node, str) and "[[" in node else node

    def _name_of(self, mark: re.Match) -> str:
        """写章只认它看得到的名字：看不到的、已经删了的都不能露出来，标记里存的旧名字也不行。"""
        ref = mark[1]
        if ref in self.names or self.who == WRITE:
            return self.names.get(ref, _WITHHELD)
        return self.exists.get(ref, mark[2] or "")

    def _links(self, refs: list[str]) -> list[dict]:
        """引用 -> [{ref, name}]。页面要看到指着什么已经没了（name 是空串），给 AI 的只留看得到的。"""
        if self.who == AUTHOR:
            return [{"ref": r, "name": self.exists.get(r, "")} for r in refs]
        return [{"ref": r, "name": self.names[r]} for r in refs if r in self.names]

    # ---- 页面才要的 ----

    def _for_author(self, row: Entry | Character) -> dict:
        """changed 是 {哪一栏: {times 变过几次, last 最近在全书第几章}}；prev 是 AI 改之前的样子，空＝新写的。"""
        changed = {f: self._times(c) for f in fields.CHANGING[type(row)] if (c := self.changes[row.id, f])}
        own = {k: getattr(row, k) for k in ("prev", "source", "from_step", "template_id") if hasattr(row, k)}
        return {**own, "changed": changed, **self._to_handle(row.id, self._said)}

    def _change_marks(self, obj_id: str, changes: list[SettingChange], unit: str = "") -> dict:
        """小规则和人物的一项都有的。change_id 是最近一次变化：页面上直接改现在的值、把结束了的改回来，动的就是它。"""
        last = changes[-1] if changes else None
        marks = {"change_id": last and last.id, "ended": bool(last and last.ended), "changed": self._times(changes)}
        return marks | self._to_handle(obj_id, lambda c: self._item_said(c, unit))

    def _times(self, changes: list[SettingChange]) -> dict:
        numbers = [self.order.place_of(c).chapter_no for c in changes if c.place != setting_changes.OPENING]
        return {"times": len(numbers), "last": numbers[-1] if numbers else 0}

    def _to_handle(self, obj_id: str, say) -> dict:
        """proposals 是待确认的变化，text 是 say(变化) 写成的几个字；unplaced 是有几条没填位置。"""
        mine = self.waiting[obj_id]
        proposals = [{**setting_changes.describe(self.order, c), "text": say(c)} for c in mine if c.state]
        return {"proposals": proposals, "unplaced": len(mine) - len(proposals)}


def _owner_id(change: SettingChange) -> str:
    return change.entry_id or change.rule_id or change.person_id or change.item_id
