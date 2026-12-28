"""阶段卡上作者自己做的事：调分界、拆、合、归成一张、改字，写一段梗概让 AI 展开成草稿，两个阶段之间写了一件事。

调完分界，步变了的那几张由 AI 重写名称和介绍，是后台一件小活，不占着这张卡；写进的是作者那一次改动，撤那一次就一起撤。
采纳草稿、重推一个阶段是推演的事，在 deduce.by_stage。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform import deduce
from novel_platform.deduce import stages as naming
from novel_platform.deduce.material import Material, numbered
from novel_platform.deduce.next_action import Progress
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.jobs import Job
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import NonEmptyStr, read_reply
from novel_platform.storage import changes, ids, lines, novels, page_edits, route, route_drafts
from novel_platform.storage.changelog import ByHand
from novel_platform.storage.mdsections import bare
from novel_platform.storage.models import Stage
from novel_platform.storage.route import AI, USER, Route

if TYPE_CHECKING:
    from novel_platform.service import Service

DESCRIBE, EXPAND = "describe", "expand"  # 两种活在 jobs 表里的名字
STEP, REPUSH, NOTE = "step", "repush", "note"
_log = logging.getLogger(__name__)


# ---- 调分界 ----


def adjust(service: "Service", novel_id: str, card_id: str, summary: str, act: Callable[[Session], object]) -> dict:
    """act 是 route 里的 group、split、merge、set_range 之一，马上生效；名称和介绍随后由 AI 重写。
    返回 {change_id, job}：job 是重写的那件小活，没有要写的、模型没连上是 None。"""
    service.ensure_card_free(novel_id, card_id)
    by_hand = page_edits.direct(f"card:{card_id}#stages")
    with _editing(service, novel_id, card_id, summary, by_hand) as (s, change):
        act(s)
    return {"change_id": change.id, "job": _describe_later(service, novel_id, card_id, change.id)}


def _editing(service: "Service", novel_id: str, card_id: str, summary: str, by_hand: ByHand | None = None):
    target = ids.make_ref("card", card_id)
    return changes.editing(service.root, novel_id, by_author=True, summary=summary, target=target, by_hand=by_hand)


def names_owner(card_id: str) -> str:
    """重写名称这件小活占着谁：不是卡自己，作者可以接着调。"""
    return f"stages:{card_id}"


def describe(service: "Service", novel_id: str, owner_id: str, change_id: str) -> dict | None:
    """出错、停了以后再写一次。"""
    return _describe_later(service, novel_id, owner_id.partition(":")[2], change_id)


def _describe_later(service: "Service", novel_id: str, card_id: str, change_id: str) -> dict | None:
    root, owner = service.root, names_owner(card_id)
    service.jobs.stop_and_wait(novel_id, owner)  # 作者连着拖了几次：前一次写的已经作废，只写最后的样子
    with novels.session(root, novel_id) as s:
        if not route.look(s, card_id).undescribed():
            return None
    try:
        model = service.model_for(novel_id, Task.PLOT, "写阶段介绍")
    except (InvalidInput, LLMError):  # 分界已经调好了，名称欠着，下次推演、调分界时再写
        _log.warning("没有能用的模型，阶段的名称和介绍先不重写", exc_info=True)
        return None

    def work(job: Job) -> None:
        with novels.session(root, novel_id) as s:
            found = route.look(s, card_id)
        told = naming.describe(model, found)
        if changes.undone_among(root, novel_id, [change_id]).get(change_id) is not False:
            return  # 等模型的时候他撤了，分界已经回去了
        with (
            changes.continuing(root, novel_id, change_id),
            job.saving(),
            novels.session(root, novel_id) as s,
        ):
            naming.write(s, found, told, confirmed=False)

    return service.jobs.start(novel_id, owner, DESCRIBE, "写阶段介绍", work, {"change_id": change_id})


# ---- 改字、两个阶段之间的事 ----


def edit(service: "Service", novel_id: str, stage_id: str, cells: dict, *, by_hand: ByHand | None = None) -> str:
    """作者改名称、介绍、中间的事、预计章数、梗概，草稿的也行；返回改动的 id。
    中间写的事先在步里找，找得到就记下是哪一步；找不到的等他说怎么办（见 questions）。"""
    with _of(service, novel_id, stage_id, "改了阶段卡", by_hand) as (s, change):
        route.edit_stage(s, stage_id, cells, USER)
        if "lead_in" in cells and not s.get_one(Stage, stage_id).draft_of:
            _look_for(s, stage_id)
    return change.id


def confirm(service: "Service", novel_id: str, stage_id: str) -> str:
    """作者认下 AI 重写的名称、介绍。"""
    with _of(service, novel_id, stage_id, "确认了阶段卡") as (s, change):
        route.confirm_stage(s, stage_id)
    return change.id


def _of(service: "Service", novel_id: str, stage_id: str, summary: str, by_hand: ByHand | None = None):
    with novels.session(service.root, novel_id) as s:
        card_id = route.stage_card(s, stage_id)
    return _editing(service, novel_id, card_id, summary, by_hand)


def _look_for(s: Session, stage_id: str) -> None:
    """「中间的事」说的是不是前一个阶段最后两步、或这个阶段里的哪一步。只比字：换了说法的会多问一句，不为它调模型。"""
    found = route.look(s, route.stage_card(s, stage_id))
    stage = next(x for x in found.stages if x["id"] == stage_id)
    said, mine = bare(stage["lead_in"]), found.steps_in(stage_id)
    if not said or not mine:
        route.link_lead_in(s, stage_id, "")
        return
    first = mine[0]["n"]
    near = [*reversed(mine), *found.steps[max(0, first - 3) : first - 1]]
    same = [
        x
        for x in near
        if said in bare(x["event"] + x["choice"] + x["result"]) or (x["event"] and bare(x["event"]) in said)
    ]
    route.link_lead_in(s, stage_id, same[-1]["id"] if same else "", ask="" if same else "asking")


def questions(s: Session) -> list[dict]:
    """两个阶段之间写了一件步里没有的事，等作者说怎么办的。回答用 settle；跳过就是只记着。"""
    out = []
    for stage in s.scalars(select(Stage).where(Stage.lead_in_ask == "asking").order_by(Stage.position)):
        options = [
            {"key": STEP, "text": "加成一步", "effect": "推出他怎么办、结果怎样，再接上后面"},
            {"key": REPUSH, "text": "从它开始重推这个阶段", "effect": f"「{stage.name or '这个阶段'}」的步都重新推"},
            {"key": NOTE, "text": "只记着", "effect": "步不动，写章时会带上"},
        ]
        shown = {
            "title": "剧情里还没有这件事，怎么办？",
            "body": stage.lead_in,
            "link": ids.make_ref("stage", stage.id),
        }
        out.append({"id": stage.id, "card_id": stage.card_id, **shown, "options": options})
    return out


def drafts(s: Session) -> list[dict]:
    """展开好、等作者看的草稿 [{stage_id 写梗概的那一张, card_id, premise, stages: [{id, name, intro, steps: [一步一句]}]}]。"""
    out = []
    homes = select(Stage.draft_of).where(Stage.draft_of.is_not(None))
    for home in s.scalars(select(Stage).where(Stage.id.in_(homes)).order_by(Stage.position)):
        found = route.read_drafts(s, home.card_id)
        told = [
            {
                **{k: x[k] for k in ("id", "name", "intro")},
                "steps": [numbered(y) for y in found["steps"] if y["stage_id"] == x["id"]],
            }
            for x in found["stages"]
            if x["draft_of"] == home.id
        ]
        out.append({"stage_id": home.id, "card_id": home.card_id, "premise": home.premise, "stages": told})
    return out


def rewritten(s: Session) -> dict[str, list[dict]]:
    """{卡 id: AI 重写了名称、介绍，等作者认的阶段 [{id, name, intro}]}。"""
    out: dict[str, list[dict]] = {}
    for x in s.scalars(select(Stage).where(Stage.draft_of.is_(None)).order_by(Stage.position)):
        if x.unconfirmed:
            out.setdefault(x.card_id, []).append({"id": x.id, "name": x.name, "intro": x.intro})
    return out


def settle(service: "Service", novel_id: str, stage_id: str, key: str, *, mode: str) -> dict:
    """返回 {job}，只记着的是 {change_id}。"""
    if key == STEP:
        return {"job": deduce.add_lead_in(service, novel_id, stage_id, mode=mode)}
    if key == REPUSH:
        return {"job": deduce.repush_stage(service, novel_id, stage_id, mode=mode)}
    with _of(service, novel_id, stage_id, "记着阶段之间的一件事") as (s, change):
        route.link_lead_in(s, stage_id, "", ask="noted")
    return {"change_id": change.id}


# ---- 一段梗概展开成草稿 ----


class _Step(BaseModel):
    event: str = Field("", alias="变故")
    event_short: str = Field("", alias="短句")
    choice: NonEmptyStr = Field(alias="怎么办")
    done: StrictBool = Field(alias="办成")
    result: NonEmptyStr = Field(alias="结果")
    situation: str = Field("", alias="新情况")
    good: StrictBool | None = Field(None, alias="有利")
    line: str = Field("", alias="线")


class _Stage(BaseModel):
    name: NonEmptyStr = Field(alias="名称", max_length=20)
    intro: NonEmptyStr = Field(alias="介绍")
    lead_in: str = Field("", alias="中间的事")
    est_chapters: int | None = Field(None, alias="预计章数", ge=1, le=100)
    steps: list[_Step] = Field(alias="步", min_length=1)


class _Expanded(BaseModel):
    stages: list[_Stage] = Field(alias="阶段", min_length=1)


def expand(
    service: "Service", novel_id: str, card_id: str, *, premise: str = "", stage_id: str = "", wish: str = ""
) -> dict:
    """在后台把一段梗概展开成草稿，返回这件活。premise 是新写的一段；stage_id 是已经存着的，再展开一次换掉旧草稿，wish 是这次的要求。
    做成了才写进去：停了、出错的话，新写的那段只在活的 detail 里，旧草稿不动。"""
    premise = premise.strip()
    if not premise and not stage_id:
        raise InvalidInput("还没有写梗概")
    if stage_id:
        with novels.session(service.root, novel_id) as s:
            saved = s.get_one(Stage, stage_id) if route.stage_card(s, stage_id) == card_id else None
            premise = premise or (saved.premise if saved else "")
    model = service.model_for(novel_id, Task.PLOT, "展开梗概")

    def work(job: Job) -> None:
        root = service.root
        job.progress("event")
        listed = lines.list_lines(root, novel_id)
        with novels.session(root, novel_id) as s:
            m = Material(s, card_id, Progress(), [], listed)
            old = route.read_drafts(s, card_id) if stage_id else {"stages": [], "steps": []}
        text = _material(m, premise, stage_id, old, wish)
        given = {"format_retries": 2, "block": "展开梗概", "offer": service.book_skills.offer(novel_id)}
        made = ask(model, "stage_expand", text, lambda x: _parse(x, m.lines), **given)
        job.check()
        record = changes.recording(
            root, novel_id, who="ai", summary="展开了一段梗概", target=ids.make_ref("card", card_id)
        )
        with record as change, job.saving() as detail, novels.session(root, novel_id) as s:
            home = stage_id or route.add_stage(s, card_id, {"premise": premise}, USER)
            route_drafts.put(s, home, made)
            detail |= {"stage_id": home, "change_id": change.id}

    detail = {"stage_id": stage_id, "premise": premise, "wish": wish}
    return service.jobs.start(novel_id, card_id, EXPAND, "展开梗概", work, detail)


def _material(m: Material, premise: str, stage_id: str, old: dict, wish: str) -> str:
    found: Route = m.route
    order = [x["id"] for x in found.stages]
    before = set(order[: order.index(stage_id)] if stage_id in order else order)
    upto = sum(x["stage_id"] in before for x in found.steps)
    mine = {x["id"]: x for x in old["stages"] if x.get("draft_of") == stage_id}
    draft = [f"{'（作者改过）' if x['touched'] else ''}{numbered(x)}" for x in old["steps"] if x["stage_id"] in mine]
    heads = [f"「{x['name']}」{'（作者改过）' if x['touched'] else ''}：{x['intro']}" for x in mine.values()]
    return joined(
        m.story(upto=upto),
        m.now(after=upto),
        section("后面已经定好的步", "\n".join(map(numbered, found.steps[upto:]))),
        section("上一版草稿，作者想重来；他改过的字留着", "\n".join([*heads, *draft])),
        section("作者写的接下来的一段", premise),
        section("作者这次的要求", wish),
    )


def _parse(reply: str, line_ids: dict[str, str]) -> list[dict]:
    """route_drafts.put 要的样子。"""
    out = []
    for stage in read_reply(_Expanded, reply, "展开梗概").stages:
        cells = stage.model_dump(include={"name", "intro", "lead_in", "est_chapters"})
        steps = []
        for x in stage.steps:
            if x.line and x.line not in line_ids:
                raise AgentOutputError(f"没有「{x.line}」这条故事线，照抄材料里的线名，或者空着")
            if x.situation and x.good is None:
                raise AgentOutputError(f"「{x.situation}」对主角是好是坏，要写「有利」")
            step = x.model_dump(include={"event", "event_short", "choice", "done", "result", "situation"})
            good = x.good if x.situation else None
            steps.append({**step, "choice_by": AI, "situation_good": good, "line_id": line_ids.get(x.line)})
        out.append({**cells, "steps": steps})
    return out


def save_premise(service: "Service", novel_id: str, card_id: str, premise: str) -> dict:
    """只存下这段梗概，不展开。"""
    if not premise.strip():
        raise InvalidInput("还没有写梗概")
    by_hand = page_edits.told()
    with _editing(service, novel_id, card_id, "加了一段梗概", by_hand) as (s, change):
        stage_id = route.add_stage(s, card_id, {"premise": premise}, USER)
        by_hand.about = f"stage:{stage_id}"
    return {"id": stage_id, "change_id": change.id}


def drop_draft(service: "Service", novel_id: str, stage_id: str) -> str:
    """不要这份草稿，梗概留着。"""
    with _of(service, novel_id, stage_id, "没要一份草稿") as (s, change):
        route_drafts.drop(s, stage_id)
    return change.id


def remove(service: "Service", novel_id: str, stage_id: str) -> str:
    """删一张还没有步的阶段卡（只写了梗概的），它的草稿一起删。"""
    with _of(service, novel_id, stage_id, "删了一张阶段卡", page_edits.told(f"stage:{stage_id}")) as (s, change):
        route.delete_stage(s, stage_id)
    return change.id
