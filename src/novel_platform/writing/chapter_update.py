"""写后更新：一章查完改完以后读一遍，写下概述，对一对打算写的事写出来没有，提出人物和设定的变化、新出场的人和东西，看这一章的步推进了哪条线，
记下正文里冒出来的插曲、伏笔、谁想要什么（storage/chapter_notes.py，不用作者点头）。

打算写的（步上登记的变化、要埋要收的伏笔）作者早就点过头：正文写到了就直接算数，没写到的还是打算；
写成了别的样子，照正文记成待确认的，在路线图那一步上留个问题。
别的都是模型新提的，存成待确认，写完一个阶段才一起问作者（见 storage/stage_end.py）；完全不问时直接收下。要么全落库，要么一条都不留。
"""

import logging
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import ENTRY_CELLS, PERSON_CELLS, parse_chapter_update
from novel_platform.planning.step_text import change_text, step_text
from novel_platform.storage import (
    chapter_notes,
    chapterstore,
    characters,
    entries,
    ids,
    issues,
    kinds,
    lines,
    novels,
    proposals,
    route,
    seeds,
    setting_changes,
    setting_edit,
    setting_text,
    stage_end,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Character, Entry, SettingChange, Step
from novel_platform.writing import mismatch
from novel_platform.writing.desk import Desk
from novel_platform.writing.facts import Facts

_BLOCK = "写后更新"
_NEW_KINDS = {"势力": kinds.FACTION, "地点": kinds.PLACE, "物品": kinds.THING}  # 正文里能新冒出来的几类设定
_SEED_CODE = "F"  # 给 AI 看的没收的伏笔编成 F1、F2……
_log = logging.getLogger(__name__)


def update_chapter(desk: Desk, chapter_id: str, dropped: list[str]) -> dict:
    """更新写完的一章，返回这次提了几条 {settings, lines}。概述写进章里，「没做完」的标记同时清掉。
    格式不合格重问最多 2 次；最后一次还有几条对不上的，只丢那几条，是哪几条写进 dropped。整份都读不了、调用失败、落库失败向上抛。"""
    body = chapterstore.read_card_chapter(*desk.at, chapter_id)["body"]
    with desk.job.saving(), novels.session(desk.root, desk.novel_id) as s:
        chapter_notes.drop(s, chapter_id)  # 补做、重做时上一次记下的先拿掉：不然模型会以为都记过了
    facts = Facts(*desk.at, chapter_id, body)
    listed = lines.list_lines(desk.root, desk.novel_id)
    open_lines = [x for x in listed if x["open"] or x["state"] in (lines.PENDING, lines.CANDIDATE)]
    line_ids, line_names = {x["name"]: x["id"] for x in open_lines}, {x["id"]: x["name"] for x in open_lines}
    with novels.session(desk.root, desk.novel_id) as s:
        planned = _planned(s, facts)
        every_seed = _seeds_left(s, chapter_id, planned)
        shown = seeds.shortened(every_seed, _seeds_at_hand(facts))
        seeds_left = {f"{_SEED_CODE}{n}": x for n, x in enumerate(shown, 1)}
        wanted, scenes = chapter_notes.wanted_before(s, chapter_id), chapter_notes.scenes_left(s, chapter_id)
    free = [x for x in facts.steps if x["line_id"] in (None, *line_names)]
    on_line = {x["n"]: line_names.get(x["line_id"], "") for x in free}
    steps = [f"第 {x['n']} 步（{_belongs(on_line[x['n']])}）{step_text(x)}" for x in free]
    # 归着完结了的线的不用再对线，不给编号；但要写出来，不然它写的事会被当成插曲再记一遍
    steps += [f"不用对线的：{step_text(x)}" for x in facts.steps if x not in free]
    names = {**facts.names, "打算": len(planned), "线": line_ids, "旧线": {x["name"] for x in listed}, "步": on_line}
    names |= {"伏笔": {code: x["id"] for code, x in seeds_left.items()}, "场景": len(scenes)}
    text = context.chapter_update_input(
        body=body,
        planned=[x["text"] for x in planned],
        steps=steps,
        lines=open_lines,
        settings=facts.settings,
        others=facts.others,
        seeds=seeds_left,
        unlisted_seeds=len(every_seed) - len(shown),
        wants={name: wanted[ref] for name, ref in names["人物"].items() if ref in wanted and facts.mentions(ref)},
        scenes=scenes,
    )
    result = ask(
        desk.model(Task.AFTER),
        "chapter_update",
        text,
        lambda reply: parse_chapter_update(reply, body, names),
        format_retries=2,
        block=_BLOCK,
        lenient=lambda reply: parse_chapter_update(reply, body, names, dropped),
    )
    with desk.job.saving(), novels.session_with_files(desk.root, desk.novel_id):
        counts = _store(desk, chapter_id, body, result, names, planned, facts, scenes)
        done = {"summary": _short(result["summary"]), "update_error": ""}
        chapterstore.update_chapter(*desk.at, chapter_id, done)
    return counts


def clear_if_gone(root: Path, novel_id: str, card_id: str, chapter_id: str) -> bool:
    """写完更新过的一章后来又改了几段：记下的变化、插曲、伏笔引的原文还在不在。都在就返回假。
    有不在的，把没问过作者的都清掉，返回真，要重新更新；作者点过头的不动，原文没了的记进问题表。"""
    body = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)["body"]
    with novels.session(root, novel_id) as s:
        placed = select(SettingChange).where(SettingChange.chapter_id == chapter_id, SettingChange.start.is_not(None))
        gone = [x for x in s.scalars(placed) if x.quote not in body]
        if not gone and all(x in body for x in route.noted_quotes(s, chapter_id)):
            return False
        for row in gone:
            row.start = row.end = None
            if not row.state and not row.auto:
                said = f"这一章记过「{'：'.join(filter(None, setting_text.told(s, row)))}」，引的原文后来改掉了，看看还算不算数"
                issues.add(s, mismatch.GONE, said, chapter_id=chapter_id, quote=row.quote)
        s.flush()
        proposals.drop_proposals(s, [chapter_id], redo=True)
    return True


def _short(summary: str) -> str:
    """模型常守不住字数：超过上限就截到最近的句号，没有句号就硬截。"""
    if len(summary) <= chapterstore.CHAPTER_SUMMARY_MAX:
        return summary
    cut = summary[: chapterstore.CHAPTER_SUMMARY_MAX]
    return cut[: cut.rfind("。") + 1] or cut


# ---- 给模型看的 ----


def _belongs(line: str) -> str:
    return f"归「{line}」" if line else "还没归哪条线"


def _planned(s: Session, facts: Facts) -> list[dict]:
    """打算写在这一章的事 [{text, change 步上登记的变化和 why, step_id 哪一步的, seed 伏笔}]，change 和 seed 有其一。
    谁知道什么不在里面：它一直从步上看，没有别处要记。"""
    chapter_id = facts.chapter["id"]
    out = [
        {"text": change_text(facts.route, x), "change": {**x, "why": step["result"]}, "step_id": step["id"]}
        for step in facts.steps
        for x in step["changes"]
        if x["column"] != route.KNOWS
        and x["who"].startswith(f"{fields.PERSON}:")
        and x["chapter_id"] in (None, chapter_id)
        and not _told_in(s, x, [c for c in step["chapter_ids"] if c != chapter_id])
    ]
    for seed in seeds.planned_in(s, chapter_id):
        out.append({"text": f"{'收掉' if seed['closes'] else '埋下'}伏笔：{seed['what']}", "seed": seed})
    return out


def _seeds_left(s: Session, chapter_id: str, planned: list[dict]) -> list[dict]:
    """没收的伏笔。打算就在这一章收的由 _planned 列；后面的章已经收了的不列，免得写成在这里又收一次。"""
    closing = {x["seed"]["id"] for x in planned if "seed" in x and x["seed"]["closes"]}
    left = seeds.open_until(s, timeline.after_chapter(chapter_id))
    return [x for x in left if x["id"] not in closing and not x["closed_later"]]


def _seeds_at_hand(facts: Facts) -> set[str]:
    """这一章多半会碰到的伏笔（id），再早埋的也要列：它的点提到的，和它在的阶段引用的。"""
    refs = [ref for x in facts.route.stages if x["id"] in {y["stage_id"] for y in facts.steps} for ref in x["refs"]]
    return seeds.referred(refs) | {seed["id"] for x in facts.steps for seed in x["recalls"]}


def _told_in(s: Session, change: dict, chapter_ids: list[str]) -> bool:
    """一步跨几章时，这样变化是不是已经写在别的那几章里了。"""
    item = characters.find_item(s, *_item_key(change))
    if item is None:
        return False
    told = SettingChange.item_id == item.id, SettingChange.chapter_id.in_(chapter_ids), SettingChange.state == ""
    return s.scalar(select(SettingChange.id).where(*told).limit(1)) is not None


def _item_key(change: dict) -> tuple[str, str, str]:
    """步上登记的一样变化说的是谁的哪一样：(人物 id, 哪一栏, 名字；关系是对方的 id)。"""
    return ids.id_of(change["who"]), change["column"], ids.id_of(change["to"]) if change["to"] else change["name"]


# ---- 落库 ----


def _store(
    desk: Desk,
    chapter_id: str,
    body: str,
    result: dict,
    names: dict,
    planned: list[dict],
    facts: Facts,
    scenes: list[str],
) -> dict:
    with novels.session(desk.root, desk.novel_id) as s:
        _solve_old(s, chapter_id)
        told, missed = set(), {}  # 打算有的变化：正文写到了的，没照着写的。对不上丢掉了的两边都不算
        for check in result["planned"]:
            item, span = planned[check["number"] - 1], _span(body, check["quote"])
            if "seed" in item:
                seeds.check_off(s, chapter_id, item["seed"], check["written"], check["quote"])
            elif check["written"]:
                _settle(s, chapter_id, item["change"], check, span)
                told.add(_item_key(item["change"]))
            else:
                missed[_item_key(item["change"])] = item
        said = [x for x in result["changes"] if _named_key(x, names) not in told]
        settings = sum(_record_change(s, x, chapter_id, names, _span(body, x["quote"])) for x in said)
        for x in said:
            if plan := missed.pop(_named_key(x, names), None):
                text = f"打算里是{plan['text']}，正文写成了别的样子：{x['why'] or x['quote']}"
                where = {"step_id": plan["step_id"], "chapter_id": chapter_id}
                issues.add(s, mismatch.OTHERWISE, text, quote=x["quote"], **where)
        _tell_untold(s, chapter_id, missed.values(), facts)
        agreed = _agreed_names(s, chapter_id)
        settings += sum(_arrive(s, chapter_id, x, agreed) for x in result["arrived"])
        _put_on_lines(s, desk.novel_id, result, names["线"], {x["n"]: x["id"] for x in facts.steps})
        chapter_notes.keep(
            s,
            chapter_id,
            body,
            result=result["result"],
            asides=result["asides"],
            planted=result["planted"],
            closed={names["伏笔"][x["code"]]: x["how"] for x in result["closed"]},
            wants={ref: x["what"] for x in result["wants"] if (ref := _person(s, x["who"], names))},
            scenes=[scenes[n - 1] for n in result["scenes"]],
        )
        lines.use_on_steps(s, desk.card_id)
        if not desk.auto:
            stage_end.let_pass(s, desk.card_id)
    if desk.auto:
        _accept_all(desk, chapter_id)
    return {"settings": settings, "lines": len(result["new_lines"])}


def _tell_untold(s: Session, chapter_id: str, missed: Iterable[dict], facts: Facts) -> None:
    """资源的增减正文一句没写：记成一条提醒。那一步后面还有章要写的先不说，也许下一章就写到了。"""
    done = {x["id"] for x in facts.route.chapters if x["status"] == chapterstore.DONE} | {chapter_id}
    lost = [
        x["text"]
        for x in missed
        if x["change"]["column"] == fields.RESOURCE
        and x["change"]["delta"]
        and done >= {*facts.route.step(x["step_id"])["chapter_ids"]}
    ]
    if lost:
        text = f"正文没写到：{'；'.join(lost)}。后面写到它时，只当不知道还剩多少"
        issues.add(s, mismatch.UNTOLD, text, chapter_id=chapter_id, weak=True, suggestion="想让它算数，在正文里提一句")


def _span(body: str, text: str) -> tuple[int | None, int | None]:
    """原文在正文里第一次出现的位置（正文不含标题行）；找不到就没有位置，记录照存。"""
    start = body.find(text)
    return (start, start + len(text)) if text and start >= 0 else (None, None)


def _solve_old(s: Session, chapter_id: str) -> None:
    """上一次更新这一章时留下的问题，这一次重新看。"""
    for old in issues.unsolved(s):
        if old["kind"] in (mismatch.OTHERWISE, mismatch.UNTOLD) and old["chapter_id"] == chapter_id:
            issues.solve(s, old["id"])


def _settle(s: Session, chapter_id: str, change: dict, check: dict, span: tuple) -> None:
    """步上登记的一样变化，正文写到了，就算真的。先当待确认的记，再收下：数量不够这类收不下的，留给作者看。
    上一稿写到时自动收下的那一次，重写时已经清掉了（proposals.drop_proposals）；还在的是作者点过头的，以他的为准。"""
    person_id, column, name = _item_key(change)
    cells = {cell: change[cell] for cell in setting_changes.ItemContent.model_fields}
    said = {cell: x for cell, x in cells.items() if x not in (None, "") and (cell, x) != ("ended", False)}
    if column in (fields.STATE, fields.ABILITY) and not {"value", "power", "ended"} & said.keys():
        said["value"] = name  # 登记时只写了是什么、有利不利
    why = {"why": change["why"], "quote": check["quote"], "span": span}
    change_id = characters.record(
        s, person_id, column, name, chapter_id, unit=change["unit"], pending=True, **said, **why
    )
    same, others = setting_changes.in_same_chapter(s, change_id)
    if any(not x.state and not x.auto for x in [*same, *others]):
        _new_here(s, change_id)
        return
    with suppress(InvalidInput), s.begin_nested():
        setting_edit.accept(s, change_id, by_author=False)


def _named_key(c: dict, names: dict) -> tuple[str, str, str] | None:
    """模型提的一次变化说的是谁的哪一样，形状同 _item_key；不是人物的某一样是 None。"""
    if c["column"] not in fields.ITEM_COLUMNS:
        return None
    name = ids.id_of(names["人物"][c["name"]]) if c["column"] == fields.RELATION else c["name"]
    return ids.id_of(names["人物"][c["who"]]), c["column"], name


def _record_change(s: Session, c: dict, chapter_id: str, names: dict, span: tuple) -> bool:
    """模型提的一次变化记成待确认的；没有重复才返回真（重写一章，点过头的变化还在）。"""
    why = {"why": c["why"], "quote": c["quote"], "span": span}
    if key := _named_key(c, names):
        said = {"value": c["to"] or None, "delta": c["delta"], "good": c["good"], "ended": c["ended"] or None}
        said = {cell: x for cell, x in said.items() if x is not None}
        change_id = characters.record(s, *key, chapter_id, pending=True, **said, **why)
    else:
        entry = c["column"] in ENTRY_CELLS
        ref, cell = names["设定" if entry else "人物"][c["who"]], (ENTRY_CELLS if entry else PERSON_CELLS)[c["column"]]
        value = names["势力"][c["to"]] if cell == "main" else c["to"]
        change_id = setting_changes.add(s, ref, cell, chapter_id, pending=True, value=value, **why)
    return _new_here(s, change_id)


def _new_here(s: Session, change_id: str) -> bool:
    """这一章已经记过一样的，就去掉这一次，返回假；记过别的，附一句，让作者看着定。"""
    same, others = setting_changes.in_same_chapter(s, change_id)
    if same:
        setting_changes.delete(s, change_id)
        return False
    if others:
        before = "、".join(setting_text.told(s, x)[2] for x in others)
        setting_changes.note(s, change_id, f"这一章已经记过：{before}")
    return True


def _agreed_names(s: Session, chapter_id: str) -> Callable[[str], bool]:
    """开写以前他点过头的名字：写在他定的那段话里的。不是他定的那段话（以前的、自动分的章）不算。"""
    row = s.get_one(Chapter, chapter_id)
    story = row.story if "story" in row.touched else ""
    listed = {x["name"] for x in (row.work or {}).get("names", [])}
    return lambda name: name in listed or (len(name) > 1 and name in story)


def _arrive(s: Session, chapter_id: str, x: dict, agreed: Callable[[str], bool]) -> bool:
    """正文里新出场的人和东西，从这一章起才有。已经有同名的（推演带出来的、作者不要过的都算）就不提，返回假。
    开写前他点过头的名字直接入库，不再问一遍，也返回假；他没见过的等他点头。"""
    if any(s.scalar(select(m.id).where(m.name == x["name"]).limit(1)) for m in (Character, Entry)):
        return False
    known = agreed(x["name"])
    new = {"source": "ai", "born": chapter_id, "pending": not known, "intro": x["intro"]}
    if x["kind"] == "人物":
        characters.create(s, x["name"], tier=x["tier"], **new)
    else:
        entries.create(s, _NEW_KINDS[x["kind"]], x["name"], **new)
    return not known


def _person(s: Session, name: str, names: dict) -> str | None:
    """材料里的叫法、或这一章新出场的人 -> 引用；作者不要过的人是 None。"""
    if name in names["人物"]:
        return names["人物"][name]
    known = select(Character).where(Character.name == name, Character.state != fields.REJECTED)
    row = s.scalar(known.order_by(Character.created.desc()).limit(1))
    return row and fields.ref_of(row)


def _put_on_lines(s: Session, novel_id: str, result: dict, line_ids: dict[str, str], step_ids: dict[int, str]) -> None:
    """还没归线的步归上，有了结果的线记上完在哪一步。新开的线等作者点头；作者定过不归哪条线的步不动。"""
    made = {
        x["name"]: lines.new_line(s, novel_id, x["name"], x["role"], state=lines.PENDING).id
        for x in result["new_lines"]
    }
    for x in result["on_lines"]:
        step_id, line_id = step_ids[x["number"]], (line_ids | made)[x["line"]]
        route.edit_step(s, step_id, {"line_id": line_id}, route.AI)
        if x["ended"] and s.get_one(Step, step_id).line_id == line_id:
            lines.end(s, line_id, step_id)


def _accept_all(desk: Desk, chapter_id: str) -> None:
    """完全不问：这一章提的全部收下。收不下的（例：数量会变成负的）留着待确认。"""
    with novels.session(desk.root, desk.novel_id) as s:
        waiting = proposals.pending_items(s, [chapter_id])
    for item in waiting:
        try:
            if item["kind"] == "setting":  # 不是作者点的头，不能算他动过
                with novels.session(desk.root, desk.novel_id) as s:
                    setting_edit.accept(s, item["id"], by_author=False)
            else:
                lines.accept(desk.root, desk.novel_id, item["id"])
        except InvalidInput:
            _log.warning("有一条变化收不下，留给作者看", exc_info=True)
