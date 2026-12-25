"""写完后更新：模型读刚写完的一章，提出线上的记录、资源变化、新线候选，校验后一律以待确认（pending）落库，
作者在线库页、人物页采纳或拒绝才算数。仿 annotate.py：拼输入、调模型、写盘都在 propose_updates 一处。

propose_for_chapter 是对外的一个入口：写完一章和章页上的"重试"都走它；失败不挡写章，原因记在章上（chapters.update_error）。
propose_updates 自己保证"要么全落库、要么一条都不留"：落库中途出错就把这一章已经提出的待确认项清掉再抛出。
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import NotFound, NovelPlatformError
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_line_update
from novel_platform.planning import plan_card
from novel_platform.stopping import Stopped
from novel_platform.storage import cardplan, chapterstore, ledger, lines, novels, resources, seeds
from novel_platform.storage.models import Seed

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "写后更新"
_UNKNOWN_ERROR = "更新失败，请稍后重试"
_NOTHING = {"records": 0, "resources": 0, "lines": 0}
Saving = Callable[[], AbstractContextManager]  # 包着写库的那一段；不在后台活里就什么都不包
_log = logging.getLogger(__name__)


def _span(body: str, text: str) -> tuple[int | None, int | None]:
    """原文在正文里第一次出现的位置（正文不含标题行）；找不到就没有位置，记录照存。"""
    start = body.find(text)
    return (start, start + len(text)) if start >= 0 else (None, None)


def _candidate_ids(root: Path, novel_id: str, specs: list[dict], created: list[str]) -> dict[str, str]:
    """新线候选 -> {线名: 线 id}。全书里已有同名的待确认线（别的卡的规划候选、上一次没确认的提议）就复用，不重复建；
    这次新建的线 id 追加进 created，落库失败时按它清理。"""
    pending = {x["name"]: x["id"] for x in lines.list_lines(root, novel_id) if x["state"] == lines.PENDING}
    ids = {}
    for spec in specs:
        if spec["name"] not in pending:
            made = lines.create_line(
                root, novel_id, spec["name"], spec["role"], state=lines.PENDING, **cardplan.candidate_marks(spec)
            )
            created.append(made["id"])
            pending[spec["name"]] = made["id"]
        ids[spec["name"]] = pending[spec["name"]]
    return ids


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
    返回 {records, resources, lines} 各提了几条（lines 只数这次新建的）。"""
    created: list[str] = []
    ensured: list[str] = []
    made: dict[str, str] = {}
    close_ids = names.get("伏笔", {}).get("close", {})
    try:
        candidates = _candidate_ids(root, novel_id, result["new_lines"], created)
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
                    [
                        (i, lines.KEEP, close_ids.get(r["closes_seed"]), r["closes_line"])
                        for i, r in zip(line_ids, group)
                    ],
                )
        for c in result["resource_changes"]:
            person_id = names["人物"][c["person"]].partition(":")[2]
            resource_id = resources.ensure_resource(root, novel_id, person_id, c["resource"])
            ensured.append(resource_id)
            resources.add_change(
                root,
                novel_id,
                resource_id,
                c["kind"],
                result=c["result"],
                card_id=card_id,
                chapter_id=chapter_id,
                note=c["note"],
                state=lines.PENDING,
            )
        if result.get("seed_check") and names.get("伏笔"):
            _mark_planted_seeds(root, novel_id, chapter_id, result, names, made)
        # 放在最后一步：前面任何一步失败时它还没做，所以账本不用回滚；对照只改 done 标记，不影响正文和线记录
        if written := [c for c in result["knowing_check"] if c["written"]]:
            with novels.session(root, novel_id) as s:
                ledger.mark_done(s, chapter_id, written)
    except Exception:
        resources.clear_chapter_proposals(root, novel_id, chapter_id, also_resources=ensured)
        for line_id in created:  # 没挂上记录的候选线清理不到，按这次新建的名单删
            try:
                lines.reject(root, novel_id, line_id)
            except NotFound:
                pass  # 已随记录一起清掉
        raise
    return {"records": len(groups), "resources": len(result["resource_changes"]), "lines": len(created)}


def propose_updates(
    root: Path,
    novel_id: str,
    card_id: str,
    chapter_id: str,
    body: str,
    model: BaseChatModel,
    categories: dict[str, str],
    saving: Saving = nullcontext,
) -> dict:
    """让模型读这一章正文，提出线记录、资源变化、新线候选并以待确认落库，返回 {records, resources, lines} 条数。
    body 是正文（不含标题行），记录的位置按它算。输入由程序从库里拼：本章计划的线和资源变化、线库、人物名单。
    saving 包着落库那一段（后台活传 job.saving：活已经被收走就写不进）。
    格式不合格重问最多 2 次（沿用 ask）；调用失败、落库失败向上抛，调用方只记日志。"""
    book = plan_card.roster(root, novel_id, categories)
    library, confirmed = plan_card.line_library(root, novel_id, for_update=True)  # 参照线不写进正文，不给模型看
    chapter_seeds = seeds.seeds_of_chapter(root, novel_id, chapter_id)
    line_names = {line_id: name for name, line_id in confirmed.items()}
    planned_lines = [
        {"name": line_names[u["line_id"]], "note": u["note"]}
        for u in chapterstore.read_chapter(root, novel_id, chapter_id)["lines"]
        if u["line_id"] in line_names
    ]
    planned_resources = resources.chapter_resources(
        root, novel_id, cardplan.planned_resources_of(root, novel_id, card_id, chapter_id)
    )
    pending = cardplan.pending_candidate_lines(root, novel_id, card_id)
    planned_knowings = ledger.planned_for_chapter(
        root, novel_id, chapter_id
    )  # None：书里没有参照线，账本不启用，输入没有这一段，模型写的「知情对照」也不采用
    names = {
        "人物": {e["label"]: e["ref"] for e in book["people"]},
        "待批线": {x["name"]: x["id"] for x in pending},
        "资源": {e["label"]: [r["name"] for r in e["resources"]] for e in book["people"]},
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
        planned_resources=planned_resources,
        library=library,
        people=book["people"],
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
    with saving():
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
    """对一章做写完后更新并把结果记在章上，返回 ({records, resources, lines}, 失败原因)；成功时原因是空串。
    不抛错：失败的原因存进 update_error，章页据此显示"更新失败"和重试（成功时清掉）。
    人话只取 NovelPlatformError 自己的文案（模型调用失败、格式重问用尽等），别的异常的 str 可能带内部细节，一律用固定一句。"""
    try:
        counts = propose_updates(service.root, novel_id, card_id, chapter_id, body, model, service.categories, saving)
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
