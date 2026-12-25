"""查打架：设定改过以后，哪几条不能同时成立，怎么改。"""

import secrets
from pathlib import Path
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import changes, checks, lines, novels
from novel_platform.storage.setting_fields import Name
from novel_platform.world import sheet
from novel_platform.world.build import BLOCK
from novel_platform.world.sheet import Op, Reply, Sheet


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
        if any(not link["name"] for link in x["links"]):
            clues.append(f"{no} 的关联里有已经没了的条目")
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


def put_open(s: Session, novel_id: str, found: list[dict]) -> None:
    """留给作者一条条定，接在还没定的后面。存的是 find 返回的样子加一个 id。"""
    book = novels.get_book(s, novel_id)
    book.world_clashes = [*open_ones(s, novel_id), *({"id": secrets.token_hex(6), **x} for x in found)]


def open_ones(s: Session, novel_id: str) -> list[dict]:
    """还没定的。说的那几条有一条已经没了（撤了、删了），这处打架也就没了。"""
    here = set(sheet.refs_by_name(s).values())
    return [x for x in novels.get_book(s, novel_id).world_clashes if here.issuperset(x["refs"])]


def settle(root: Path, novel_id: str, clash_id: str, fix: int | None) -> list[dict]:
    """作者定了一处：fix 是第几种改法，None 是保留不改。改动是待确认的，能撤。返回还没定的。"""
    with novels.session(root, novel_id) as s:
        left = open_ones(s, novel_id)
    clash = next((x for x in left if x["id"] == clash_id), None)
    if clash is None or (fix is not None and not 0 <= fix < len(clash["fixes"])):
        raise InvalidInput("这一处已经定了，或没有这种改法")
    left.remove(clash)
    with novels.session_with_files(root, novel_id):
        if fix is not None:
            with (
                changes.recording(root, novel_id, who="ai", summary="改了对不上的设定"),
                novels.session(root, novel_id) as s,
            ):
                sheet.apply(s, clash["fixes"][fix]["ops"])
        with novels.session(root, novel_id) as s:
            novels.get_book(s, novel_id).world_clashes = left
    return left


def _listed(rows: list[str]) -> str:
    return "\n".join(f"- {row}" for row in rows) or "没有"
