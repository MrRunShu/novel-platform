"""最近的改动：作者在页面上直接动手改过什么，AI 读到了没有。

一次改动算不算、算哪一种，由写入口明说（changes.recording 的 by_hand）：told 会影响 AI 后面怎么想、怎么写；
direct 改的是成品本身或只是整理，AI 写到时自己会从书里读到最新的，不算「没读」；decided 他定了 AI 摆出来的一批，不列在清单里。
about 是动的哪样东西：「种类:id」，只动其中一格、要单算一处的再加「#格子」。种类见 _THINGS。

页面和 AI 看到的「一处」可能是几次改动：同一样东西没读之前连着改的合成一处，加了又删的两下抵消。怎么合、怎么说只在这里。
"""

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import cached_property
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform.storage import card_names, mdsections, novels, setting_text, volumes
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.changelog import DECIDED, DIRECT, TOLD, ByHand
from novel_platform.storage.files import stamp
from novel_platform.storage.models import PageEdit
from novel_platform.storage.route_cells import StageCells, StepCells
from novel_platform.storage.timeline import Timeline

ADD, EDIT, DEL = "add", "edit", "del"
SETTINGS = "settings"  # decided 的 about：定了一批待确认的设定
REFUSED = "refused"  # about 是「refused:<编号>」：在页面上删掉的、AI 写好还等他点头的一样，编号见 pending
REVIEW = "review"  # decided 的 about：「review:<审核 id>」
LISTED = 200  # 清单最多列这么多
_TOLD_MOST = 30  # 一次最多讲给 AI 这么多处
_SHOWN = 500  # 清单里一处最多写这么多字
_CLIP = 200  # 讲给 AI 时一处最多写这么多字
_SURE = 4  # 发出去的内容里有这么长的一样的字，才信是真读到了
_PLACE, _BODY = "place", "body"
_ARRANGED = {_PLACE, "stages"}  # 只是挪了次序、换了归属：没有哪一格的字变了也算改


def told(about: str = "") -> ByHand:
    return ByHand(TOLD, about)


def direct(about: str = "") -> ByHand:
    return ByHand(DIRECT, about)


def decided(about: str) -> ByHand:
    return ByHand(DECIDED, about)


# ---- 每样东西有哪些格子 ----


def _titles(shape, *without: str) -> dict[str, str]:
    return {k: x.title for k, x in shape.model_fields.items() if k not in without}


# 表 -> {作者看得懂的格子: 叫什么}。别的格子（次序、程序自己记的）变了不算改动
_CELLS = {
    "author_notes": {"rule": "", "words": ""},
    "entries": _titles(fields.EntryCells),
    "entry_rules": {"text": "规则"},
    "characters": _titles(fields.PersonCells),
    "person_items": {"name": "", "note": "", "unit": "单位"},
    "setting_changes": {"value": "", "delta": "数量", "status": "状态", "good": "有利", "ended": "没有了"},
    "kinds": {"name": "名字", "purpose": "装什么"},
    "books": {"title": "书名", "tags": "流派和基调"},
    "lines": {"name": "名字", "role": "", "color": "颜色", "end_step_id": "完结", "used_in": "用在哪里"},
    "seeds": {
        "what": "", "plan_close": "打算在哪收", "chapter_id": "埋在哪一章", "line_id": "归哪条线",
        "closed_chapter_id": "收在哪一章", "close_chapter_id": "打算收在哪一章", "closed_text": "怎么收的",
    },
    "stages": _titles(StageCells, "lead_in_step_id", "lead_in_ask"),
    "steps": _titles(StepCells, "event_short", "choice_by", "noted", "options"),
    "step_lines": {"line_id": "碰上的线"},
    "step_chapters": {"step_id": "写哪几步"},
    "cards": {"body": "", "scenes": "", "settings": "相关设定", "volume_id": "在哪一卷"},
    "chapters": {"title": "章名", "story": "章纲"},
    "volumes": {"name": "卷名"},
    "volume_cells": {"text": ""},
}  # fmt: skip
_MAIN_CELL = {"entries": "intro", "characters": "intro", "steps": "event", "stages": "goal"}  # 不写叫什么也看得懂的一格
_JSON = {"tags", "links", "main", "others", "value", "turns", "refs", "kinds", "recalls", "scenes", "settings"}
# 指着别的东西的格子：写的是编号，只说改了
_POINTS = {
    "line_id", "links", "main", "others", "refs", "recalls", "settings", "end_step_id", "used_in", "volume_id",
    "chapter_id", "closed_chapter_id", "close_chapter_id", "step_id",
}  # fmt: skip

_SAYS_NO = {"done", "good", "situation_good"}  # 是、否、没说是三样，「否」也算说了
_YES_NO = {"spare", "hinders", "ended", "natural_ok", "aside", "turning", "advance", *_SAYS_NO}
_NAMES = {"名字", "阶段名称", "章名", "卷名", "书名"}  # 这几格写的就是名字，前面不再写叫什么


@dataclass(frozen=True)
class _Thing:
    """一种能单独算一处的东西。parts 是跟着它一起改的表。"""

    table: str
    where: str
    page: str = "page:world"  # 它没了以后看哪一页
    name: str = "name"  # 哪一列是名字；空＝没有名字
    parts: tuple[str, ...] = ()


_THINGS = {
    "requirement": _Thing("author_notes", "世界观 · 我的要求", name=""),
    "entry": _Thing("entries", "世界观", parts=("entry_rules", "setting_changes")),
    "person": _Thing("characters", "世界观 · 人物", parts=("person_items", "setting_changes")),
    "system": _Thing("books", "世界观 · 力量体系"),
    "kind": _Thing("kinds", "世界观 · 种类"),
    "book": _Thing("books", "书名", page="page:overview", name=""),
    "line": _Thing("lines", "故事线", page="page:lines"),
    "seed": _Thing("seeds", "伏笔", page="page:lines", name=""),
    "step": _Thing("steps", "路线图", name="", parts=("step_lines",)),
    "stage": _Thing("stages", "阶段"),
    "card": _Thing("cards", "卡纲", page="page:overview", name=""),
    "chapter": _Thing("chapters", "章纲", page="page:overview", name="title", parts=("step_chapters",)),
    "volume": _Thing("volumes", "卷纲", page="page:overview", parts=("volume_cells",)),
}
_FACETS = {
    "book#title": "书名", "book#tags": "世界观 · 流派和基调", "card#title": "卡名", "card#scenes": "想看的场景",
    "card#settings": "相关设定", "card#body": "正文", "card#place": "先后次序", "card#stages": "阶段怎么分", "volume#place": "先后次序", "volume#title": "卷名",
    "entry#place": "先后次序", "chapter#title": "章名", "chapter#body": "正文", "line#color": "故事线 · 颜色", "step#line": "归哪条线",
    "seed#line": "归哪条线",
}  # fmt: skip


def _table_of(kind: str) -> str:
    return _THINGS[kind].table if kind in _THINGS else ""


def _split(about: str) -> tuple[str, str, str]:
    """「种类:id#格子」-> (种类, id, 格子)。"""
    ref, _, facet = about.partition("#")
    kind, _, obj_id = ref.partition(":")
    return kind, obj_id, facet


def _plain(literal: str | None):
    """记录里的一格（SQL 字面量）-> Python 的值。"""
    if not literal or literal == "NULL":
        return None
    if literal.startswith("'"):
        return literal[1:-1].replace("''", "'")
    return float(literal) if "." in literal or "e" in literal else int(literal)


def _value(column: str, literal: str | None):
    value = _plain(literal)
    if column in _JSON and isinstance(value, str) and value:
        return json.loads(value)
    return value


def _words(column: str, value) -> str | None:
    """这一格写成给人看的字，空的是空串；写不成字（指着别的东西、真假）是 None。"""
    if column in _YES_NO:
        return "" if value is None or (value == 0 and column not in _SAYS_NO) else None
    if value in (None, "", [], {}):
        return ""
    if column in _POINTS:
        return None
    if column == "body":  # 卡纲存成一节一节的，节名「核心」作者没见过
        kept = (x for x in value.split("\n") if x.strip("# \r") != "核心")
        return "\n".join(x.lstrip("# ") for x in kept).strip()
    if isinstance(value, dict):
        return "、".join(filter(None, map(str, value.values())))
    if isinstance(value, list):
        return "；".join(x["text"] if isinstance(x, dict) else str(x) for x in value)
    return f"{value:g}" if isinstance(value, float) else str(value)


@dataclass(frozen=True)
class _Piece:
    """一格从什么变成什么；写不成字的两边都是 None。"""

    table: str
    title: str
    before: str | None
    after: str | None
    by_ai: bool = False  # 原来是 AI 写的；只有人物的一项说得出

    def said(self, text: str | None) -> str:
        if text is None:
            return f"{self.title}改了"
        return f"{self.title}：{text}" if self.title and text else text


def _changed_lines(before: str, after: str) -> tuple[str, str]:
    """两段文字里不一样的几行 (原来的, 现在的)。"""
    old, new = ([x for x in t.split("\n") if x.strip()] for t in (before, after))
    gone, came = [], []
    for op, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op != "equal":
            gone += old[a:b]
            came += new[c:d]
    return "\n".join(gone), "\n".join(came)


def _middle(before: str, after: str) -> tuple[str, str]:
    """去掉头尾一样的几行，中间那一截 (原来的, 现在的)。只为认出两次改的是不是同一段，要快。"""
    old, new = before.split("\n"), after.split("\n")
    most, head, tail = min(len(old), len(new)), 0, 0
    while head < most and old[head] == new[head]:
        head += 1
    while tail < most - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    return "\n".join(old[head : len(old) - tail]), "\n".join(new[head : len(new) - tail])


# ---- 合成一处 ----


@dataclass
class _Edit:
    """合好的一处。rows 是 {(表, 主键): [最早的样子, 最后的样子]}，没有这一行是 None，值还是 SQL 字面量。"""

    about: str
    direct: bool
    read_at: str
    batch: str
    changes: list[str] = field(default_factory=list)  # 旧的在前
    time: str = ""
    summary: str = ""
    rows: dict[tuple[str, str], list[dict | None]] = field(default_factory=dict)
    people: dict[str, str] = field(default_factory=dict)  # 人物现在叫什么 {id: 名字}：关系说的是谁
    off: "Settled | None" = None  # 只有 REFUSED 的有：删掉的是什么
    body: tuple[str, str] | None = None  # 改的是正文：那一段 (原来的, 现在的)

    @property
    def id(self) -> str:
        return self.changes[0]

    @property
    def read(self) -> bool:
        return self.direct or bool(self.read_at)

    @cached_property
    def _at(self) -> tuple[str, str, str]:
        return _split(self.about)

    def take(self, row: tuple, logged: list[tuple], wrote: tuple[str, str] | None) -> None:
        change_id, created, summary = row
        self.changes.append(change_id)
        self.time, self.summary = created, summary
        if wrote:
            self.body = (self.body[0] if self.body else wrote[0], wrote[1])
        for table, op, key, old, new in logged:
            if op == "f":
                continue
            before, after = (json.loads(x) if x else None for x in (old, new))
            slot = self.rows.setdefault((table, key), [before, None])
            if op == "u" and slot[0] is not None:
                slot[0] = {**before, **slot[0]}  # 没变的大格子头一次不记，后来变了才看得到原来的
            slot[1] = {**(slot[1] or {}), **after} if after else None

    def main(self) -> list[dict | None] | None:
        """它自己那一行 [原来的, 现在的]；这一处没动那一行是 None。"""
        kind, obj_id, facet = self._at
        thing = _THINGS.get(kind)
        if thing is None:
            return None
        if kind == "system":
            slots = [slot for (table, _), slot in self.rows.items() if table == "books"]
            return [_system(x, obj_id) for x in slots[0]] if slots else None
        if kind == "volume" and facet in volumes.CELLS:
            slots = (x for (table, key), x in self.rows.items() if table == "volume_cells" and f"'{facet}'" in key)
            return next(slots, None)
        return next((x for (table, key), x in self.rows.items() if table == thing.table and obj_id in key), None)

    @cached_property
    def kind(self) -> str:
        """加、改、删；加了又删、改了又改回去是空串。"""
        if self.off:
            return DEL if self.off.dropped else ""
        slot = self.main()
        before, after = (True, True) if slot is None else map(self._there, slot)
        if before and after:
            return EDIT if self.pieces or self._at[2] in _ARRANGED else ""
        return ADD if after else DEL if before else ""

    def _there(self, row: dict | None) -> bool:
        if row is None:
            return False
        state = _plain(row.get("state")) if isinstance(row.get("state"), str) else ""
        return not (state == "old" and self._at[0] == "requirement") and state != fields.REJECTED

    @property
    def was_pending(self) -> bool:
        """他动的时候，这一条是 AI 写的、还等他点头。"""
        slot = self.main()
        return self.off is not None or bool(
            slot and slot[0] and self._at[0] in ("entry", "person") and _plain(slot[0]["state"]) == "pending"
        )

    @cached_property
    def pieces(self) -> list[_Piece]:
        """这几次改动里变了的每一格，它自己的在前。"""
        if self.body:
            said = _changed_lines(*self.body)
            return [_Piece("chapters", "", *said)] if any(said) else []
        kind, _, _ = self._at
        if kind == "system":
            before, after = (
                setting_text.whole({"ref": "system:", **x}) if x else "" for x in self.main() or [None, None]
            )
            gone, came = _changed_lines(before, after)
            return [_Piece("books", "", gone, came)] if gone or came else []
        mine, out = self.main(), []
        for (table, _), slot in self.rows.items():
            if slot == [None, None]:  # 这几次里加了又删的
                continue
            # 拿掉的要求、不要的设定只是改了个记号，那一行还在：当没有了
            both = [x if x and self._there(x) else None for x in slot] if slot is mine else slot
            if table != "person_items" and not (table == "setting_changes" and self._of_item(slot)):
                out += _pieces(table, *both)
        out += _items(self.rows, self.people)
        thing = _THINGS.get(kind)
        return sorted(out, key=lambda x: thing is not None and x.table != thing.table)

    def _of_item(self, slot: list[dict | None]) -> bool:
        """说的是这几次也动过的人物的一项：和那一项写在一起。"""
        item_id = _plain((slot[1] or slot[0])["item_id"])
        return any(table == "person_items" and f"'{item_id}'" in key for table, key in self.rows)

    @cached_property
    def by_ai(self) -> bool:
        """它原来是 AI 写的。看不出是谁写的（故事线、种类）当是作者写的。"""
        if self.off:
            return True
        row = (self.main() or [None])[0]
        kind = self._at[0]
        if row is None:
            return False
        if kind == "system":
            return not row["mine"]
        told = {"entry": "source", "person": "source", "step": "choice_by", "volume": "by", "card": "source"}.get(kind)
        if kind == "seed":
            return bool(_plain(row["noted"]) or _plain(row["quote"]))
        return bool(told and told in row) and _plain(row[told]) == "ai"

    @cached_property
    def refused(self) -> list[str]:
        """他否掉的、AI 写的：整样删掉，或去掉它的一项、一条小规则、清空一格。每样写清叫什么、原来写着什么。"""
        kind = self._at[0]
        if self.off:
            return self.off.dropped
        if self.kind == DEL:
            name = _plain((self.main()[0] or {}).get("name")) if kind in ("entry", "person") else ""
            said = "；".join(x.said(x.before) for x in self.pieces if x.before and x.before != name)
            return (
                ["：".join(filter(None, [name and f"「{name}」", said]))]
                if self.by_ai and kind in ("entry", "person", "system")
                else []
            )
        if kind not in ("entry", "person"):
            return []
        gone = [x for x in self.pieces if x.before and x.after == ""]
        return [x.said(x.before) for x in gone if (x.by_ai if x.table == "person_items" else self.by_ai)]

    def words(self) -> tuple[list[str], bool]:
        """(改成了的每一段字, 是不是每一格都写得成字)。"""
        now = [x.after for x in self.pieces]
        texts = [x.after for x in self.pieces if x.after and x.table != "person_items"]
        for x in self.pieces:
            if x.table == "person_items" and x.after:  # 名字和内容在材料里不一定这样连着写
                texts += re.split(r"[「」：，]", x.after)
        return [x for x in texts if x], all(now)


def _system(row: dict | None, system_id: str) -> dict | None:
    systems = (json.loads(_plain((row or {}).get("abilities")) or "null") or {}).get("systems", [])
    return next((x for x in systems if x["id"] == system_id), None)


def _pieces(table: str, before: dict | None, after: dict | None) -> list[_Piece]:
    cells, out = _CELLS.get(table, {}), []
    if table == "author_notes":
        texts = [_plain(x["rule"]) or _plain(x["words"]) if x else "" for x in (before, after)]
        return [_Piece(table, "", *texts)] if texts[0] != texts[1] else []
    for column, title in cells.items():
        old, new = (_value(column, (x or {}).get(column)) for x in (before, after))
        if old == new:
            continue
        said = _words(column, old), _words(column, new)
        if said == ("", ""):
            continue
        if table == "cards" and column == _BODY:
            said = tuple("\n".join(x.lstrip("# ") for x in t.split("\n")) for t in _changed_lines(*said))
        elif None in said:
            said = (None, None)
        title = "" if column == _MAIN_CELL.get(table) else title
        if table == "volume_cells":
            title = volumes.CELLS[_plain((after or before)["key"])].title
        out.append(_Piece(table, title, *said))
    return out


def _items(rows: dict[tuple[str, str], list[dict | None]], people: dict[str, str]) -> list[_Piece]:
    """人物的每一项（能力、状态、资源、关系）从什么变成什么：它自己的名字和它的变化写成一句。"""
    out = []
    for (table, key), slot in rows.items():
        if table != "person_items":
            continue
        item_id = _plain(json.loads(key)["id"])
        said = []
        for n, row in enumerate(slot):
            if row is None:
                said.append("")
                continue
            told = [x[n] for (t, _), x in rows.items() if t == "setting_changes" and x[n]]
            mine = [_change_text(x, _plain(row["unit"])) for x in told if _plain(x["item_id"]) == item_id]
            to = _plain(row["to_person_id"])
            name = (
                f"和{people.get(to) or '另一个人'}的关系" if to else f"{_plain(row['column'])}「{_plain(row['name'])}」"
            )
            about = "，".join(dict.fromkeys(filter(None, [*mine, _plain(row["note"])])))
            said.append(f"{name}：{about}" if about and about != _plain(row["name"]) else name)
        if said[0] != said[1]:
            by_ai = slot[0] is not None and not _plain(slot[0]["mine"])  # 点头收下的不算他写的
            out.append(_Piece(table, "", *said, by_ai=by_ai))
    return out


def _change_text(row: dict, unit: str | None) -> str:
    """一次变化写成的几个字。"""
    delta = _plain(row["delta"])
    amount = f"{delta:g} {unit or ''}".strip() if delta is not None else ""
    return "，".join(filter(None, [_words("text", _value("value", row.get("value"))), amount, _plain(row["status"])]))


def _load(s: Session, kinds: tuple[str, ...] = (TOLD, DIRECT)) -> list[_Edit]:
    """合好的每一处，旧的在前；抵消了的、那样东西没留记录就没了的（删卡、删章）不在内。"""
    conn = novels.raw_connection(s)
    marks = ", ".join("?" * len(kinds))
    mine = (
        f"FROM page_edits AS p JOIN changes AS c ON c.id = p.change_id WHERE c.undone_by = '' AND p.kind IN ({marks})"
    )
    logged: dict[str, list[tuple]] = {}
    log = f"SELECT change_id, tbl, op, key, old, new FROM change_log WHERE change_id IN (SELECT p.change_id {mine})"
    for change_id, *entry in conn.execute(f"{log} ORDER BY seq", kinds):
        logged.setdefault(change_id, []).append(entry)
    found: dict[tuple, _Edit] = {}
    people = dict(conn.execute("SELECT id, name FROM characters")) if logged else {}
    bodies: dict[str, tuple] = {}  # 每一章的正文最近改的是哪一处
    cells = f"SELECT p.change_id, c.created, c.summary, p.kind, p.about, p.read_at, p.batch {mine}"
    for change_id, created, summary, kind, about, read_at, batch in conn.execute(
        f"{cells} ORDER BY c.created, c.rowid", kinds
    ):
        entries = logged.get(change_id)
        if not entries:  # 存的和原来一字不差
            continue
        key, wrote = (about, kind, batch), None
        if about.endswith(f"#{_BODY}"):
            # 正文：紧接着改同一段才合。撤的时候整个文件一起退，隔着别的改动合起来，撤一处会带走别处
            wrote = _wrote(entries)
            last = found.get(bodies.get(about))
            if last and wrote[0] and last.body and last.body[1] == wrote[0]:
                key = bodies[about]
            else:
                key = bodies[about] = (*key, change_id)
        edit = found.setdefault(key, _Edit(about, kind == DIRECT, read_at, batch, people=people))
        edit.take((change_id, created, summary), entries, wrote)
    for x in found.values():
        if x.about.startswith(f"{REFUSED}:"):
            x.off = settled(s, x.changes)
    there = _Still(s)
    out = [x for x in found.values() if x.kind and (x.kind == DEL or there.has(x.about))]
    return sorted(out, key=lambda x: x.time)


def _wrote(entries: list[tuple]) -> tuple[str, str]:
    """这一次改的那一段正文 (原来的, 现在的)；一次动了几章的接在一起。"""
    both = [_middle(*(json.loads(x or "null") or "" for x in e[3:])) for e in entries if e[1] == "f"]
    return "\n".join(x for x, _ in both), "\n".join(x for _, x in both)


class _Still:
    """现在书里还有哪些东西。"""

    def __init__(self, s: Session) -> None:
        self.s = s
        self.known: dict[str, set[str]] = {}

    def has(self, about: str) -> bool:
        kind, obj_id, _ = _split(about)
        if kind == "book" or kind not in _THINGS:
            return True
        if kind not in self.known:
            conn = novels.raw_connection(self.s)
            if kind == "system":
                row = conn.execute("SELECT abilities FROM books").fetchone()
                self.known[kind] = {x["id"] for x in (json.loads(row[0] or "null") or {}).get("systems", [])}
            else:
                self.known[kind] = {i for (i,) in conn.execute(f"SELECT id FROM {_THINGS[kind].table}")}
        return obj_id in self.known[kind]


# ---- 说给人看 ----


class _Teller:
    """一处改动在哪里、叫什么、去哪看。"""

    def __init__(self, s: Session) -> None:
        self.s = s
        self.conn = novels.raw_connection(s)

    @cached_property
    def order(self) -> Timeline:
        return Timeline(self.s)

    def cell(self, edit: _Edit, table: str, obj_id: str, column: str):
        """这一格现在是什么；那一行没了，就看记录里最后的样子。"""
        found = self.conn.execute(f'SELECT "{column}" FROM {table} WHERE id = ?', (obj_id,)).fetchone()
        if found:
            return found[0]
        slots = (x for (t, key), x in edit.rows.items() if t == table and obj_id in key)
        return next((_plain((x[1] or x[0] or {}).get(column)) for x in slots), None)

    def card(self, card_id: str | None) -> str:
        return f"故事卡「{card_names.name_of(self.s, card_id)}」" if card_id else "故事卡"

    def place(self, edit: _Edit) -> tuple[str, str]:
        """(在哪里, 去哪看)。"""
        if edit.off:
            return self._refused_place(next(iter(edit.off.about), ""))
        kind, obj_id, facet = _split(edit.about)
        thing, gone = _THINGS.get(kind), edit.kind == DEL and not facet
        if thing is None:
            return "", ""
        where, ref = _FACETS.get(f"{kind}#{facet}", thing.where), f"{kind}:{obj_id}"
        if kind == "requirement":
            return where, ref
        if kind == "book":
            return where, "page:world" if facet == "tags" else thing.page
        if kind == "entry":
            kind_id = self.cell(edit, "entries", obj_id, "kind_id")
            named = self.conn.execute("SELECT name FROM kinds WHERE id = ?", (kind_id,)).fetchone()
            where = f"世界观 · {named[0]}" if named else where
            return where, (f"kind:{kind_id}" if named else thing.page) if gone else ref
        if kind in ("step", "stage", "chapter"):
            card_id = self.cell(edit, thing.table, obj_id, "card_id")
            if kind == "chapter":
                where = f"第 {self.order.number(obj_id) or self.order.next_no(card_id)} 章 · {where}"
            return f"{self.card(card_id)} · {where}", f"card:{card_id}" if gone else ref
        if kind == "card":
            return f"{self.card(obj_id)} · {where}", ref
        if kind == "volume":
            name = self.conn.execute("SELECT name FROM volumes WHERE id = ?", (obj_id,)).fetchone()
            title = volumes.CELLS[facet].title if facet in volumes.CELLS else where
            return f"卷「{mdsections.volume_label(name[0] if name else '')}」 · {title}", ref
        return where, thing.page if gone else ref

    def _refused_place(self, ref: str) -> tuple[str, str]:
        """ref 是删掉的那一样说的是谁：它自己还在就去看它，没了去看它那一类；力量体系的提议说不出是谁。"""
        kind, _, obj_id = ref.partition(":")
        if kind == "line":
            return _THINGS[kind].where, _THINGS[kind].page
        if kind not in ("entry", "person"):
            return _THINGS["system"].where, "page:world"
        table = _THINGS[kind].table
        cells = '"kind_id", state' if kind == "entry" else "'', state"
        row = self.conn.execute(f"SELECT {cells} FROM {table} WHERE id = ?", (obj_id,)).fetchone()
        gone = row is None or row[1] == fields.REJECTED
        if kind == "person":
            return _THINGS[kind].where, "page:world" if gone else ref
        named = row and self.conn.execute("SELECT name FROM kinds WHERE id = ?", (row[0],)).fetchone()
        where = f"世界观 · {named[0]}" if named else "世界观"
        return where, ref if not gone else f"kind:{row[0]}" if named else "page:world"

    def name(self, edit: _Edit) -> str:
        kind, obj_id, facet = _split(edit.about)
        thing = _THINGS.get(kind)
        if kind == "system":
            slot = edit.main() or [None, None]
            return (slot[1] or slot[0] or {}).get("name", "")
        if kind == "card" and facet == _PLACE:
            return card_names.name_of(self.s, obj_id)
        if kind == "volume" and facet == _PLACE:
            return mdsections.volume_label(self.cell(edit, "volumes", obj_id, "name") or "")
        if thing is None or not thing.name or facet in ("title", _BODY, *volumes.CELLS):
            return ""
        return self.cell(edit, thing.table, obj_id, thing.name) or ""

    def said(self, edit: _Edit) -> tuple[str, str]:
        """(作者认得出的那几个字, 原来的)。删的写原文，后一样是空的。"""
        if edit.off:
            return "；".join(edit.off.dropped), ""
        name, kind = self.name(edit), edit.kind
        pieces = [x for x in edit.pieces if self._own(edit, x)]
        if kind != EDIT:  # 名字单写在前面
            side = "after" if kind == ADD else "before"
            told = [(x, getattr(x, side)) for x in pieces if not (x.title in _NAMES and name)]
            in_cell = _split(edit.about)[2] in volumes.CELLS  # 是哪一格已经写在「在哪里」了
            text = "；".join(text if in_cell else x.said(text) for x, text in told if text)
            if edit.about.startswith("system:"):
                return text, ""
            return "：".join(filter(None, [name, text])) or card_names.shown(self.s, edit.summary), ""
        if edit.about.endswith(f"#{_PLACE}"):
            return name, ""
        kind, _, facet = _split(edit.about)
        named = f"{kind}#{facet}" in _FACETS or facet in volumes.CELLS  # 是哪一格已经写在「在哪里」了
        if len(pieces) == 1 and pieces[0].table == _table_of(kind) and None not in (pieces[0].before, pieces[0].after):
            [x] = pieces
            title = "" if x.title in _NAMES or named else x.title
            head = " · ".join(filter(None, [name if x.after != name else "", title]))
            after = x.after or "（清空了）"
            return f"{head}：{after}" if head else after, x.before
        gone = [x for x in pieces if x.after == "" and x.before and x.table != _table_of(kind)]  # 整条去掉的
        now = "；".join(
            f"去掉了{x.said(x.before)}" if x in gone else x.said(x.after) if x.after != "" else f"{x.title}清空了"
            for x in pieces
        )
        was = "；".join(x.said(x.before) for x in pieces if x.before and x not in gone)
        if all(x.after is None for x in pieces):
            now = card_names.shown(self.s, edit.summary)
        return "：".join(filter(None, [name if name not in now else "", now])), was

    @staticmethod
    def _own(edit: _Edit, piece: _Piece) -> bool:
        thing = _THINGS.get(_split(edit.about)[0])
        return thing is None or edit.body is not None or piece.table in (thing.table, *thing.parts)


def _clipped(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most] + "…"


def listing(root: Path, novel_id: str) -> dict:
    """清单：{unread 没读的有几处, total 一共几处, last_batch 最近一次一起读的是哪几处, items 新的在前，最多 LISTED 条}。形状见 api/edits.py。"""
    with novels.session(root, novel_id) as s:
        found = _load(s)[::-1]
        last = max((x for x in found if x.read_at), key=lambda x: x.read_at, default=None)
        teller = _Teller(s)
        return {
            "unread": sum(not x.read for x in found),
            "total": len(found),
            "last_batch": [x.id for x in found if last and x.batch == last.batch],
            "items": [_item(teller, x) for x in found[:LISTED]],
        }


def _item(teller: _Teller, edit: _Edit) -> dict:
    text, before = teller.said(edit)
    where, ref = teller.place(edit)
    return {
        "id": edit.id,
        "kind": edit.kind,
        "text": _clipped(" ".join(text.split()), _SHOWN),
        "before": _clipped(" ".join(before.split()), _SHOWN),
        "where": where,
        "ref": ref,
        "read": edit.read,
        "direct": edit.direct,
        "by_ai": edit.kind == DEL and edit.by_ai,
        "changes": edit.changes,
        "time": edit.time,
    }


def changes_of(root: Path, novel_id: str, edit_id: str) -> list[str]:
    """这一处合着的几次改动，新的在前；没有这一处是空的。"""
    with novels.session(root, novel_id) as s:
        return next((x.changes[::-1] for x in _load(s) if x.id == edit_id), [])


# ---- 讲给 AI ----


@dataclass(frozen=True)
class Unread:
    """一处没读的，写给 AI 看。"""

    about: str
    kind: str
    line: str
    changes: tuple[str, ...]
    was_pending: bool
    refs: tuple[str, ...]  # 说的是哪几样东西（引用）
    refused: tuple[str, ...]  # 他否掉的、AI 写的几样，见 _Edit.refused


def unread(s: Session) -> list[Unread]:
    """要告诉 AI、它还没读的每一处，旧的在前。"""
    teller, out = _Teller(s), []
    for x in _load(s, (TOLD,)):
        if x.read:
            continue
        text, before = teller.said(x)
        words, was = _clipped(text, _CLIP), _clipped(before, _CLIP // 2)
        line = {
            ADD: f"加了（{teller.place(x)[0]}）：{words}",
            EDIT: f"改了（{teller.place(x)[0]}）：{words}" + (f"。原来是：{was}" if was else ""),
            DEL: f"他删掉了（{teller.place(x)[0]}），原来写的是：{words}",
        }[x.kind]
        refs = tuple(x.off.about) if x.off else (x.about.partition("#")[0],)
        out.append(
            Unread(x.about, x.kind, " ".join(line.split()), tuple(x.changes), x.was_pending, refs, tuple(x.refused))
        )
    return out


def note(found: list[Unread]) -> tuple[str, list[str]]:
    """随一句话带给 AI 的一段，和写进去了的是哪几次改动；没有是空串。太多时只写最近的。"""
    if not found:
        return "", []
    shown = found[-_TOLD_MOST:]
    rows = [f"- {x.line}" for x in shown]
    if more := len(found) - len(shown):
        rows.append(f"- 还有 {more} 处更早的，这次没写在这里")
    return "他刚才在左边改了：\n" + "\n".join(rows), [i for x in shown for i in x.changes]


def body_edits(s: Session, chapter_ids: Iterable[str], since: str) -> list[tuple[str, str, str]]:
    """since 以后他自己动手改过这几章的正文 [(章 id, 原来的, 现在的)]。"""
    wanted = {f"chapter:{i}#{_BODY}": i for i in chapter_ids}
    found = (x for x in _load(s, (DIRECT,)) if x.about in wanted and x.time > since)
    return [(wanted[x.about], *_changed_lines(*x.body)) for x in found if x.body]


# ---- 记 ----


def add(s: Session, change_id: str, by_hand: ByHand) -> None:
    """记下这次改动是作者在页面上直接动手的；什么都没写进去的不记。"""
    if changed_nothing(s, change_id):
        return
    s.merge(PageEdit(change_id=change_id, kind=by_hand.kind, about=by_hand.about, read_at="", batch=""))


def changed_nothing(s: Session, change_id: str) -> bool:
    conn = novels.raw_connection(s)
    return conn.execute("SELECT 1 FROM change_log WHERE change_id = ? LIMIT 1", (change_id,)).fetchone() is None


def decide(s: Session, mark: str, about: str) -> None:
    """他定了审核里的一条：不一定有改动记录，mark 是现编的编号。"""
    s.add(PageEdit(change_id=mark, kind=DECIDED, about=about, read_at="", batch=""))


def untold(s: Session, about: str) -> list[tuple[str, str]]:
    """他定过、AI 还没听说的 [(编号, about)]，about 是开头；撤掉了的不在内。"""
    rows = novels.raw_connection(s).execute(
        "SELECT p.change_id, p.about FROM page_edits AS p LEFT JOIN changes AS c ON c.id = p.change_id "
        "WHERE p.kind = ? AND p.read_at = '' AND coalesce(c.undone_by, '') = '' ORDER BY p.rowid",
        (DECIDED,),
    )
    return [(i, at) for i, at in rows if at.startswith(about)]


def mark_read(root: Path, novel_id: str, change_ids: Iterable[str], batch: str) -> bool:
    """这几次改动 AI 读到了。返回有没有真的从没读变成读过的。"""
    wanted = json.dumps(list(change_ids))
    with novels.session(root, novel_id) as s:
        done = novels.raw_connection(s).execute(
            "UPDATE page_edits SET read_at = ?, batch = ? WHERE read_at = '' AND kind <> ? "
            "AND change_id IN (SELECT value FROM json_each(?))",
            (stamp(), batch, DIRECT, wanted),
        )
        return done.rowcount > 0


def forget_reading(s: Session, batches: Iterable[str]) -> None:
    """那几句话退回了，AI 不再记得：随它们读到的又算没读。他定过的几批不算回来，免得又主动回一次。"""
    novels.raw_connection(s).execute(
        "UPDATE page_edits SET read_at = '', batch = '' WHERE kind = ? AND batch IN (SELECT value FROM json_each(?))",
        (TOLD, json.dumps(list(batches))),
    )


# ---- 大活读到了哪些 ----


def shown_in(root: Path, novel_id: str, sent: str, built: str) -> list[str]:
    """没读的里面，哪几次改动在这次真的发给模型的内容 sent 里；拿不准的不算。built 是从什么时候起拼的这份内容。
    加的、改的：改成的每一段字都在里面。删的：删了以后才拼的，里面没有它，却有和它同一类的别的几样。"""
    with novels.session(root, novel_id) as s:
        found = [x for x in _load(s, (TOLD,)) if not x.read]
        if not found:
            return []
        text = mdsections.bare(sent)
        return [i for x in found if _is_in(s, x, text, built) for i in x.changes]


def _is_in(s: Session, edit: _Edit, sent: str, built: str) -> bool:
    if edit.kind == DEL:
        row = (edit.main() or [None])[0] or {}
        name = row.get("name") or ""
        name = name if edit.about.startswith("system:") else _plain(name) or ""
        was = [mdsections.bare(x) for x in ([name] if name else [x.before for x in edit.pieces if x.before])]
        if edit.time > built or not any(was) or any(x in sent for x in was if x):
            return False
        return any(len(x) >= _SURE and x in sent for x in map(mdsections.bare, _alike(s, edit)))
    words, all_words = edit.words()
    now = [mdsections.bare(x) for text in words for x in re.split(r"[\n；]", text)]
    return all_words and max(map(len, now), default=0) >= _SURE and all(x in sent for x in now)


# 和它同一类、还在的别的几样写着什么
_ALIKE = {
    "requirement": "SELECT CASE rule WHEN '' THEN words ELSE rule END FROM author_notes WHERE state = 'on'",
    "entry": "SELECT intro FROM entries WHERE state = '' AND NOT spare",
    "person": "SELECT intro FROM characters WHERE state = '' AND NOT spare",
    "line": "SELECT role FROM lines WHERE state = ''",
    "seed": "SELECT what FROM seeds WHERE planted",
}
_ALIKE_ON_CARD = {
    "step": "SELECT event FROM steps WHERE card_id = ?1 UNION SELECT choice FROM steps WHERE card_id = ?1",
    "stage": "SELECT goal FROM stages WHERE card_id = ?1 UNION SELECT intro FROM stages WHERE card_id = ?1",
}


def _alike(s: Session, edit: _Edit) -> list[str]:
    kind, obj_id, facet = _split(edit.about)
    conn = novels.raw_connection(s)
    if kind in _ALIKE:
        return [x or "" for (x,) in conn.execute(_ALIKE[kind])]
    if kind in _ALIKE_ON_CARD:
        card_id = _plain(edit.main()[0]["card_id"])
        return [x or "" for (x,) in conn.execute(_ALIKE_ON_CARD[kind], (card_id,))]
    if kind == "volume" and facet in volumes.CELLS:
        return [x for (x,) in conn.execute("SELECT text FROM volume_cells WHERE volume_id = ?", (obj_id,))]
    return []


# ---- 他定了一批待确认的设定 ----


@dataclass
class Settled:
    """他留下的、不要的，每样一句，写清叫什么、写着什么；about 是动到的条目和人物（引用）。"""

    kept: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    about: list[str] = field(default_factory=list)


def settled(s: Session, change_ids: list[str]) -> Settled:
    """这几次里他怎么定的。"""
    conn, out = novels.raw_connection(s), Settled()
    people = dict(conn.execute("SELECT id, name FROM characters"))
    found = _Edit("", False, "", "", people=people)
    given = json.dumps(change_ids)
    cells = "FROM change_log WHERE change_id IN (SELECT value FROM json_each(?)) ORDER BY seq"
    found.take(("", "", ""), list(conn.execute(f"SELECT tbl, op, key, old, new {cells}", (given,))), None)
    for (table, key), slot in found.rows.items():
        old, new = slot
        obj_id = _plain(json.loads(key).get("id"))
        if table == "books":
            _settled_systems(old, new, out)
        elif table in ("entries", "characters") and old:
            _settled_whole(table, old, new, out)
            out.about.append(f"{'entry' if table == 'entries' else 'person'}:{obj_id}")
        elif table == "entry_rules" and old and (new is None or _plain(old["state"]) == fields.PENDING):
            entry_id = _plain(old["entry_id"])
            named = conn.execute("SELECT name FROM entries WHERE id = ?", (entry_id,)).fetchone()
            line = f"{named[0] if named else ''} · 规则：{_plain(old['text'])}"
            (out.dropped if new is None else out.kept).append(line)
            out.about.append(f"entry:{entry_id}")
        elif table == "lines" and old and _plain(old["state"]) == fields.PENDING:
            line = f"故事线「{_plain(old['name'])}」：{_plain(old['role'])}"
            out.about.append(f"line:{obj_id}")
            (out.dropped if new is None else out.kept).append(line)
        elif table == "setting_changes" and old and _plain(old["state"]) == fields.PENDING:
            _settled_change(conn, old, new, found, out)
    out.about = list(dict.fromkeys(out.about))
    out.kept, out.dropped = (list(dict.fromkeys(filter(None, x))) for x in (out.kept, out.dropped))
    return out


def _settled_whole(table: str, old: dict, new: dict | None, out: Settled) -> None:
    """一条设定、一个人。他能只要其中几格：没要的那几格，AI 写的字已经从上面拿掉了。"""
    if _plain(old["state"]) != fields.PENDING:
        return
    name, pieces = _plain(old["name"]), _pieces(table, old, new)
    if new is None or _plain(new["state"]) == fields.REJECTED:
        cells = [x.said(x.before) for x in _pieces(table, old, None) if x.title != "名字" and x.before]
        out.dropped.append("：".join(filter(None, [f"「{name}」", "；".join(cells)])))
        return
    out.dropped += [f"{name} · {x.said(x.before) or x.title}" for x in pieces if x.before]
    if _plain(new["state"]) == fields.PENDING:  # 还有几格没定
        before, after = (_value("tags", x.get("prev")) or {} for x in (old, new))
        titles = _CELLS[table]
        out.kept += [
            f"{name} · {titles[c]}" for c in titles if c in after and before.get(c, "") != after[c] and after[c]
        ]
    elif pieces:
        out.kept.append(f"{name}的其余几格")
    else:
        out.kept.append("：".join(filter(None, [name, _plain(old["intro"])])))


def _settled_change(conn: sqlite3.Connection, old: dict, new: dict | None, found: _Edit, out: Settled) -> None:
    """没点头的一次变化，说的是谁的哪一样。"""
    item_id, people = _plain(old["item_id"]), found.people
    whose, what, unit = _plain(old["person_id"]), _CELLS["characters"].get(_plain(old["field"]), ""), ""
    if item_id:
        columns = 'person_id, "column", name, unit, to_person_id'
        row = conn.execute(f"SELECT {columns} FROM person_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:  # 那一项也跟着没了，照记录里的说
            slots = (x for (t, key), x in found.rows.items() if t == "person_items" and item_id in key)
            gone = next(slots, [{}])[0] or {}
            row = [_plain(gone.get(c)) for c in ("person_id", "column", "name", "unit", "to_person_id")]
        whose, column, name, unit, to = row
        what = f"和{people.get(to) or '另一个人'}的关系" if to else f"{column}「{name}」"
    text = _change_text(old, unit)
    line = f"{people.get(whose, '')} · {what}" + (f"：{text}" if text else "")
    if entry_id := _plain(old["entry_id"]):
        named = conn.execute("SELECT name FROM entries WHERE id = ?", (entry_id,)).fetchone()
        line = f"{named[0] if named else ''} · {_CELLS['entries'].get(_plain(old['field']), '')}：{text}"
        out.about.append(f"entry:{entry_id}")
    elif whose:
        out.about.append(f"person:{whose}")
    if _plain(old["field"]) != fields.BORN:
        (out.dropped if new is None else out.kept).append(line)


def _settled_systems(old: dict, new: dict | None, out: Settled) -> None:
    before, after = (json.loads(_plain((x or {}).get("ability_proposals")) or "[]") for x in (old, new))
    left = {x["id"] for x in after}
    for x in before:
        if x["id"] not in left and "ability_proposals" in (new or {}):
            line = f"力量体系「{x['system']['name']}」：{x['summary']}"
            (out.kept if "abilities" in new else out.dropped).append(line)
