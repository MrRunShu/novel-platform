"""查打架：设定改过以后，哪几条不能同时成立，怎么改。"""

import secrets
from pathlib import Path
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import changes, checks, lines, novels
from novel_platform.storage.models import ChangeRecord
from novel_platform.storage.setting_fields import Name
from novel_platform.world import sheet
from novel_platform.world.build import BLOCK
from novel_platform.world.sheet import Op, Reply, Sheet

KEEP, KEPT = "keep", "保留，我是故意的"  # 两条都不动，也是一种定法


class _Fix(Reply):
    text: str = Field(min_length=1)
    effect: str = ""
    ops: list[Op] = Field(min_length=1)


class _Line(Reply):
    name: Name | Literal[""] = ""
    role: str = Field("", max_length=checks.TEXT_MAX)


class _Clash(Reply):
    ids: list[str] = Field(min_length=1)
    what: str = Field(min_length=1)
    fixes: list[_Fix] = Field(min_length=1)
    line: _Line = _Line()


class _Clashes(Reply):
    clashes: list[_Clash]


def find(
    model: BaseChatModel,
    background: str,
    now: Sheet,
    changed: list[dict],
    said: list[str] = (),
    *,
    hints: list[str] = (),
) -> list[dict]:
    """changed 是刚改过的几条（sheet.apply 的返回；只有 ref 也行），said 是作者对某处打架亲口说的改法，
    hints 是另外已经知道可能对不上的地方。
    返回 [{what, refs, fixes: [{text, effect, ops}], line: {name, role} 或 None}]：fixes 推荐的在前，选定一种把它的 ops 交给
    sheet.apply；只有一种的不用问作者。line 是这处打架能长成的故事线。"""

    def parse(reply: str) -> list[dict]:
        return [_resolved(x, now) for x in validate(_Clashes, extract_json(reply), "查打架的回复").clashes]

    parts = [
        background,
        f"## 全部设定\n{now.text()}",
        f"## 类别\n{'、'.join(now.kinds)}",
        "## 刚改过的\n" + _listed([_changed(x, now) for x in changed]),
        "## 程序看到的\n" + _listed([*_clues(now, changed), *hints]),
    ]
    if said:
        parts.append("## 作者定了要这样改，照着改\n" + _listed(said))
    return ask(model, "world_check", "\n\n".join(parts), parse, format_retries=1, block=BLOCK)


def _resolved(clash: _Clash, now: Sheet) -> dict:
    if unknown := [no for no in clash.ids if no not in now.entries]:
        raise AgentOutputError(f"没有编号：{'、'.join(unknown)}")
    return {
        "what": now.named(clash.what),
        "refs": [now.entries[no]["ref"] for no in clash.ids],
        "fixes": [
            {"text": now.named(f.text), "effect": now.named(f.effect), "ops": now.resolve(f.ops)} for f in clash.fixes
        ],
        "line": clash.line.model_dump() if clash.line.name else None,
    }


def _changed(x: dict, now: Sheet) -> str:
    no = now.number_of(x["ref"])
    return f"{no}：{x.get('note') or '新换进来的'}"


def _clues(now: Sheet, changed: list[dict]) -> list[str]:
    """不用模型就看得出的：重名、关联指空了、别处还写着改掉的旧名字。"""
    clues, names = [], {}
    for no, x in now.entries.items():
        if other := names.get(x["name"]):
            clues.append(f"{other} 和 {no} 重名：{x['name']}")
        names[x["name"]] = no
    gone = {x["was"] for x in changed if x.get("was")} - {x["name"] for x in now.entries.values() if not x["spare"]}
    for no, x in now.entries.items():
        text = x["intro"] + "".join(r["text"] for r in x["rules"])
        clues += [f"{no} 里还写着「{name}」" for name in sorted(gone) if name in text and name != x["name"]]
    return clues


# ---- 查完以后 ----


def keep_lines(s: Session, novel_id: str, found: list[dict]) -> list[str]:
    """能长成故事线的存成候选，返回存下的名字。"""
    kept = []
    for line in (x["line"] for x in found if x["line"]):
        try:
            lines.new_line(s, novel_id, line["name"], line["role"], state=lines.CANDIDATE)
        except InvalidInput:  # 重名的线已经有了
            continue
        kept.append(line["name"])
    return kept


def put_open(s: Session, novel_id: str, found: list[dict], cause: str) -> None:
    """留给作者一条条定，接在还没定的后面。存的是 find 返回的样子，加 id、answer（他定的是第几种改法或 KEEP，没定是空串）、
    change_id（照着改的那次改动）、cause（换上设定、惹出它的那次改动）。"""
    book = novels.get_book(s, novel_id)
    fresh = [{"id": secrets.token_hex(6), **x, "answer": "", "change_id": "", "cause": cause} for x in found]
    book.world_clashes = [*(x for x in book.world_clashes if not x["answer"]), *fresh]


def listed(s: Session, novel_id: str) -> list[dict]:
    """给作者定的，定过的也在内。惹出它的那次改动撤了，或说的那几条有一条已经没了，这处打架也就没了。"""
    here = set(sheet.refs_by_name(s).values())
    undone = set(s.scalars(select(ChangeRecord.id).where(ChangeRecord.undone_by != "")))
    clashes = novels.get_book(s, novel_id).world_clashes
    return [x for x in clashes if x["cause"] not in undone and here.issuperset(x["refs"])]


def settle(root: Path, novel_id: str, clash_id: str, answer: str) -> str:
    """作者定一处：answer 是第几种改法（"0"、"1"……）、KEEP 保留不改，或空串：重选，上次照着改的先退回去。
    改动是待确认的。返回这次改动的 id，没改设定是空串。"""
    with novels.session(root, novel_id) as s:
        clash = next((x for x in listed(s, novel_id) if x["id"] == clash_id), None)
    if clash is None or answer not in ("", KEEP, *map(str, range(len(clash["fixes"])))):
        raise InvalidInput("这一处已经没有了，或没有这种改法")
    before = clash["change_id"]
    if before and not changes.undone_among(root, novel_id, [before]).get(before, True):
        if not changes.undo(root, novel_id, before)["done"]:
            raise InvalidInput("照这种改法改过的设定，后来又动过，不能重选。请直接改那几条。")
    with novels.session_with_files(root, novel_id):
        change_id = ""
        if answer not in ("", KEEP):
            with changes.editing(root, novel_id, by_author=False, summary="改了对不上的设定") as (s, change):
                sheet.apply(s, clash["fixes"][int(answer)]["ops"])
            change_id = change.id
        with novels.session(root, novel_id) as s:
            book, now = novels.get_book(s, novel_id), {"answer": answer, "change_id": change_id}
            book.world_clashes = [{**x, **now} if x["id"] == clash_id else x for x in book.world_clashes]
    return change_id


def _listed(rows: list[str]) -> str:
    return "\n".join(f"- {row}" for row in rows) or "没有"
