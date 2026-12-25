"""写完后更新：模型读刚写完的一章，提出线上的记录、人物和设定的变化、新线候选，校验后一律以待确认（pending）落库，
作者在线库页、世界观页采纳或拒绝才算数。仿 annotate.py：拼输入、调模型、写盘都在 propose_updates 一处。

propose_for_chapter 是对外的一个入口：写完一章和章页上的"重试"都走它；失败不挡写章，原因记在章上（chapters.update_error）。
propose_updates 自己保证"要么全落库、要么一条都不留"。
"""

import logging
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from itertools import chain, count
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from sqlalchemy.orm import Session

from novel_platform.errors import NovelPlatformError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import ENTRY_CELLS, ITEM_COLUMNS, PERSON_CELLS, parse_line_update
from novel_platform.planning.step_text import change_text, step_text
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    card_proposals,
    cardstore,
    chapterstore,
    characters,
    ids,
    kinds,
    ledger,
    lines,
    novels,
    route,
    seeds,
    setting_changes,
    setting_text,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Seed

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "写后更新"
_UNKNOWN_ERROR = "更新失败，请稍后重试"
_NOTHING = {"records": 0, "settings": 0, "lines": 0}
Saving = Callable[[], AbstractContextManager]  # 包着写库的那一段；不在后台活里就什么都不包
_MARKS = ("is_main", "is_long", "main_impact", "planned_clash", "people_note")  # 新线候选另带的几格，采纳时一起生效
_RECORD_TEXT_SHOWN = 60  # 线库里每条记录的原文给模型看多少字
_log = logging.getLogger(__name__)


def _span(body: str, text: str) -> tuple[int | None, int | None]:
    """原文在正文里第一次出现的位置（正文不含标题行）；找不到就没有位置，记录照存。"""
    start = body.find(text)
    return (start, start + len(text)) if start >= 0 else (None, None)


def _candidate_ids(root: Path, novel_id: str, specs: list[dict]) -> tuple[dict[str, str], int]:
    """新线候选 -> ({线名: 线 id}, 新建了几条)。全书里已有同名的待确认线（聊天里提的、上一次没确认的提议）就复用，不重复建。"""
    pending = {x["name"]: x["id"] for x in lines.list_lines(root, novel_id) if x["state"] == lines.PENDING}
    ids, created = {}, 0
    for spec in specs:
        if spec["name"] not in pending:
            made = lines.create_line(
                root,
                novel_id,
                spec["name"],
                spec["role"],
                state=lines.PENDING,
                **{k: spec[k] for k in _MARKS if k in spec},
            )
            created += 1
            pending[spec["name"]] = made["id"]
        ids[spec["name"]] = pending[spec["name"]]
    return ids, created


def _by_text(records: list[dict]) -> list[list[dict]]:
    """同一段原文推进了几条线，落成一条记录加多个 entry（汇流）：按原文分组，保持先后；同一条线在同一段原文上只留先写的。"""
    groups: dict[str, list[dict]] = {}
    for r in records:
        group = groups.setdefault(r["text"], [])
        if all(g["line"] != r["line"] for g in group):
            group.append(r)
    return list(groups.values())


def _mark_planted_seeds(root: Path, novel_id: str, chapter_id: str, result: dict, names: dict, made: dict) -> None:
    """伏笔对照里"写出来了"的计划伏笔标成已埋（位置取这一章）。对照的原文和这次某条候选记录的原文相同时，
    伏笔指向那条记录（成为它「埋下了什么」；made 是 {原文: 记录 id}）；对不上就不指。一个事务，要放在所有记录落库之后。"""
    plant = names["伏笔"]["plant"]
    with novels.session(root, novel_id) as s:
        for item in result["seed_check"]:
            if not item["written"]:
                continue
            for seed_id in plant[item["what"]]:
                seeds.mark_planted(s, s.get(Seed, seed_id), chapter_id, made.get(item["text"]))


def _store(root: Path, novel_id: str, card_id: str, chapter_id: str, body: str, result: dict, names: dict) -> dict:
    """校验过的提议落库，全部是待确认（计划伏笔写出来了只是把伏笔标成已埋，见 _mark_planted_seeds）。
    返回 {records, settings, lines} 各提了几条（lines 只数这次新建的）。"""
    made: dict[str, str] = {}
    close_ids = names.get("伏笔", {}).get("close", {})
    candidates, created = _candidate_ids(root, novel_id, result["new_lines"])
    groups = _by_text(result["records"])
    for group in groups:
        first = group[0]
        start, end = _span(body, first["text"])
        line_ids = [
            names["线"].get(r["line"]) or names["待批线"].get(r["line"]) or candidates[r["line"]] for r in group
        ]
        record = lines.add_record(
            root,
            novel_id,
            line_ids[0],
            first["text"],
            first["note"],
            card_id=card_id,
            chapter_id=chapter_id,
            start=start,
            end=end,
            state=lines.PENDING,
            closes_seed_id=close_ids.get(first["closes_seed"]),
            closes_line=first["closes_line"],
        )
        made.setdefault(first["text"], record["id"])
        if len(group) > 1:
            lines.set_entries(
                root,
                novel_id,
                record["id"],
                [(i, lines.KEEP, close_ids.get(r["closes_seed"]), r["closes_line"]) for i, r in zip(line_ids, group)],
            )
    with novels.session(root, novel_id) as s:
        said = sum(_record_change(s, c, chapter_id, names, _span(body, c["quote"])) for c in result["changes"])
    if result.get("seed_check") and names.get("伏笔"):
        _mark_planted_seeds(root, novel_id, chapter_id, result, names, made)
    if written := [c for c in result["knowing_check"] if c["written"]]:
        with novels.session(root, novel_id) as s:
            ledger.mark_done(s, chapter_id, written)
    return {"records": len(groups), "settings": said, "lines": created}


def _record_change(s: Session, c: dict, chapter_id: str, names: dict, span: tuple) -> bool:
    """模型提的一次变化记成待确认的；这一章已经记过一样的就不记，返回假（重写一章，点过头的变化还在）。"""
    why = {"why": c["why"], "quote": c["quote"], "span": span}
    column, person = c["column"], names["人物"].get(c["who"], "")
    if column in ITEM_COLUMNS:
        name = ids.id_of(names["人物"][c["name"]]) if column == fields.RELATION else c["name"]
        said = {"value": c["to"] or None, "delta": c["delta"], "good": c["good"], "ended": c["ended"] or None}
        said = {cell: x for cell, x in said.items() if x is not None}
        change_id = characters.record(s, ids.id_of(person), column, name, chapter_id, pending=True, **said, **why)
    else:
        ref, cell = (
            (names["设定"][c["who"]], ENTRY_CELLS[column]) if column in ENTRY_CELLS else (person, PERSON_CELLS[column])
        )
        value = names["势力"][c["to"]] if cell == "main" else c["to"]
        change_id = setting_changes.add(s, ref, cell, chapter_id, pending=True, value=value, **why)
    same, others = setting_changes.in_same_chapter(s, change_id)
    if same:
        setting_changes.delete(s, change_id)
        return False
    if others:
        before = "、".join(setting_text.told(s, x)[2] for x in others)
        setting_changes.note(s, change_id, f"这一章已经记过：{before}")
    return True


def _labels(things: list[dict]) -> dict[str, str]:
    """{引用: 材料里的叫法}：平常就是名字；重名的后面写明是哪一类、哪一方的，还一样就再编号。模型按叫法点名才不会指错。"""
    counts = Counter(x["name"] for x in things)
    out, used = {}, set(counts)
    for x in things:
        label = x["name"]
        if counts[label] > 1:
            side = x["main"]["name"] if x.get("main") else x["kind"]
            tries = (f"{x['name']}（{side}{n}）" for n in chain([""], count(2)))
            label = next(said for said in tries if said not in used)
            used.add(label)
        out[x["ref"]] = label
    return out


def _record_place(rec: dict) -> str:
    if not rec["label"]:
        return "（没记位置）"  # 手动加的、没挂在卡和章上的记录
    place = rec["label"] + ("（章已删）" if rec["chapter_gone"] else "")
    return place + (f"，原文位置 {rec['start']}–{rec['end']}" if rec["start"] is not None else "")


def _line_library(root: Path, novel_id: str) -> tuple[list[dict], dict[str, str]]:
    """(线库里没完的线和它们的记录，形状见 context._library_lines, {已确认的线名: id})。只看已确认的。
    参照线不写进正文，不会在正文里推进，两样里都没有它。"""
    confirmed = [x for x in lines.list_lines(root, novel_id) if x["state"] == "" and not x["is_reference"]]
    shown = ("name", "role", "is_main", "is_long", "main_impact", "planned_clash", "people_note")
    library = [
        {
            **{k: line[k] for k in (*shown, "absent_chapters", "absent_notice")},
            "records": [
                {
                    "id": r["id"],
                    "marks": lines.node_note(r),
                    "where": _record_place(r),
                    "text": r["text"][:_RECORD_TEXT_SHOWN],
                }
                for r in lines.read_line(root, novel_id, line["id"])["records"]
                if r["state"] == ""
            ],
        }
        for line in confirmed
        if line["open"]
    ]
    return library, {line["name"]: line["id"] for line in confirmed}


def _material(root: Path, novel_id: str, card_id: str, needs: list[str], chapter_id: str, body: str) -> dict:
    """这一章开始之前的设定：{settings 提到的几样的全文, others 其余的名字, names 名字对引用的几张表}。
    正文里出现了名字的、这一章要用的（needs）、这张卡上的人都算提到。"""
    people = cardstore.read_card(root, novel_id, card_id)["people"]
    asked = {*needs, *(ids.make_ref(fields.PERSON, p) for p in people)}
    with novels.session(root, novel_id) as s:
        view = setting_view.read(s, setting_view.CHECK, timeline.before_chapter(chapter_id))
    named = _labels([*view.entries, *view.people])
    things = {x["ref"]: x for x in [*view.entries, *view.people]}
    told = [ref for ref, x in things.items() if ref in asked or x["name"] in body]
    return {
        "settings": "\n\n".join(
            context.called(named[ref], things[ref]["name"], view.text([ref])) for ref in things if ref in told
        ),
        "others": [label for ref, label in named.items() if ref not in told],
        "names": {
            "人物": {named[p["ref"]]: p["ref"] for p in view.people},
            "设定": {named[e["ref"]]: e["ref"] for e in view.entries},
            "势力": {named[e["ref"]]: e["ref"] for e in view.entries if e["kind_id"] == kinds.FACTION},
            "各项": {named[p["ref"]]: _items_of(p, named) for p in view.people},
        },
    }


def _items_of(person: dict, named: dict[str, str]) -> dict[str, list[str]]:
    out = {column: [] for column in ITEM_COLUMNS}
    for item in person["items"]:
        out[item["column"]].append(named[item["to"]["ref"]] if "to" in item else item["name"])
    return out


def _planned(found: route.Route, chapter_id: str, line_names: dict[str, str]) -> tuple[list[dict], list[str]]:
    """这一章的步打算的事：(属于哪几条线 [{name, note}], 带来的变化，一句一条)。"""
    chapter = next(x for x in found.chapters if x["id"] == chapter_id)
    steps = [found.step(x) for x in chapter["step_ids"]]
    planned = [{"name": line_names[x["line_id"]], "note": step_text(x)} for x in steps if x["line_id"] in line_names]
    return planned, [change_text(found, c) for x in steps for c in x["changes"]]


def propose_updates(
    root: Path,
    novel_id: str,
    card_id: str,
    chapter_id: str,
    body: str,
    model: BaseChatModel,
    saving: Saving = nullcontext,
) -> dict:
    """让模型读这一章正文，提出线记录、人物和设定的变化、新线候选并以待确认落库，返回 {records, settings, lines} 条数。
    body 是正文（不含标题行），记录的位置按它算。输入由程序从库里拼：本章的步属于的线和带来的变化、线库、这一章提到的人物和设定。
    saving 包着落库那一段（后台活传 job.saving：活已经被收走就写不进）。
    格式不合格重问最多 2 次（沿用 ask）；调用失败、落库失败向上抛，调用方只记日志。"""
    with novels.session(root, novel_id) as s:
        found = route.read(s, card_id)
    material = _material(root, novel_id, card_id, found.needs(chapter_id), chapter_id, body)
    library, confirmed = _line_library(root, novel_id)
    chapter_seeds = seeds.seeds_of_chapter(root, novel_id, chapter_id)
    planned_lines, planned_changes = _planned(found, chapter_id, {i: name for name, i in confirmed.items()})
    pending = [x for x in card_proposals.pending_lines(root, novel_id, card_id) if x["attached"]]
    planned_knowings = ledger.planned_for_chapter(
        root, novel_id, chapter_id
    )  # None：书里没有参照线，账本不启用，输入没有这一段，模型写的「知情对照」也不采用
    names = {
        **material["names"],
        "待批线": {x["name"]: x["id"] for x in pending},
        "线": confirmed,
        "伏笔": {
            "plant": {
                x["what"]: [y["id"] for y in chapter_seeds["plant"] if y["what"] == x["what"]]
                for x in chapter_seeds["plant"]
            },
            # 只有已经埋下的才能收；这一章自己计划埋的不在其中
            "close": {x["what"]: x["id"] for x in chapter_seeds["close"] if x["planted"]},
        },
    }
    if planned_knowings is not None:
        names["知情"] = [(k["fact"], k["who"]) for k in planned_knowings]
    text = context.line_update_input(
        body=body,
        planned_lines=planned_lines,
        planned_changes=planned_changes,
        library=library,
        settings=material["settings"],
        others=material["others"],
        pending_lines=pending,
        planned_seeds={
            "plant": chapter_seeds["plant"],
            "close": [{"what": w} for w in names["伏笔"]["close"]],
        },
        planned_knowings=planned_knowings,
    )
    result = ask(
        model,
        "line_update",
        text,
        lambda reply: parse_line_update(reply, body, names),
        format_retries=2,
        block=_BLOCK,
    )
    with saving(), novels.session_with_files(root, novel_id):  # 要么全落库，要么一条都不留
        return _store(root, novel_id, card_id, chapter_id, body, result, names)


def propose_for_chapter(
    service: "Service",
    novel_id: str,
    card_id: str,
    chapter_id: str,
    body: str,
    model: BaseChatModel,
    saving: Saving = nullcontext,
) -> tuple[dict, str]:
    """对一章做写完后更新并把结果记在章上，返回 ({records, settings, lines}, 失败原因)；成功时原因是空串。
    不抛错：失败的原因存进 update_error，章页据此显示"更新失败"和重试（成功时清掉）。
    人话只取 NovelPlatformError 自己的文案（模型调用失败、格式重问用尽等），别的异常的 str 可能带内部细节，一律用固定一句。"""
    try:
        counts = propose_updates(service.root, novel_id, card_id, chapter_id, body, model, saving)
        error = ""
    except Stopped:  # 被叫停不是失败：章上原来的标记留着，之后还能补做
        raise
    except Exception as exc:
        _log.warning("写完后更新失败", exc_info=True)
        counts = dict(_NOTHING)
        error = str(exc) if isinstance(exc, NovelPlatformError) and str(exc) else _UNKNOWN_ERROR
    try:
        with saving():
            chapterstore.update_chapter(
                service.root, novel_id, card_id, chapter_id, {"update_error": error[: chapterstore.UPDATE_ERROR_MAX]}
            )
    except NovelPlatformError:  # 更新途中章被删了：没有地方可记
        _log.warning("记录写完后更新的结果失败", exc_info=True)
    return counts, error
