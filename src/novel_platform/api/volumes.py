"""卷的路由：建、看、改、删，问卷纲那三件事，升级和撤销升级。

页面只看得到卷名、本卷梗概、完结条件；别的几格是给 AI 用的，不返回。
"""

from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from novel_platform.api.common import NonBlank, Svc
from novel_platform.planning import promote, volume_plan
from novel_platform.storage import (
    changes,
    deduction,
    ids,
    mdsections,
    novels,
    route,
    seeds,
    shelf,
    volumes,
    volumestore,
)
from novel_platform.storage.models import Card, Line
from novel_platform.storage.timeline import Timeline

router = APIRouter(prefix="/api/novels/{novel_id}")
_VOLUME = "/volumes/{volume_id}"
_PROMOTE = "/cards/{card_id}/promote"
_TEXT_MAX = 2000


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VolumeIn(_Body):
    premise: NonBlank = Field(max_length=_TEXT_MAX)
    name: str = ""
    before_id: str | None = None  # 排在书下那一列的哪一项前面（卡或卷的 id）；不给排最后
    mode: Literal["ask", "auto"] = "ask"  # auto：一件不问，全由 AI 写


class VolumeEditIn(_Body):
    """没给的不动。"""

    name: str | None = None
    premise: str | None = None
    ending: str | None = None  # 可以清空


class AnswerIn(_Body):
    ask_id: str
    option: str = ""
    text: str = Field("", max_length=_TEXT_MAX)
    leave: Literal["", "this", "rest"] = ""  # 这一件你来 / 后面都你来


class DemoteIn(_Body):
    confirm: bool = False  # 作者看过会丢掉什么、确定要撤销


class PromoteIn(_Body):
    name: str = ""
    mode: Literal["ask", "auto", "plain"] = "ask"  # plain：先升级，卷纲以后再写


class PromoteAnswerIn(_Body):
    question_id: str
    key: str
    text: str = Field("", max_length=_TEXT_MAX)


# ---- 看 ----


@router.get(_VOLUME)
def read_volume(novel_id: str, volume_id: str, svc: Svc):
    """卷纲页：{id, name, premise, ending, opening, can_demote, lines, cards, plan}。cards 每张带整张图的 stages、steps、chapters，
    和 GET /cards/{卡}/route 里的一样；plan 是问作者的那件事和写卷纲的活（volume_plan.look）。"""
    plan = volume_plan.look(svc, novel_id, volume_id)
    with novels.session(svc.root, novel_id) as s:
        found, theirs = volumes.read(s, volume_id), seeds.of_lines(s)
        cards = [_card(s, x) for x in route.volume_routes(s, volume_id)]
        used = {x["line_id"] for card in cards for x in card["steps"]}
        rows = [x for x in s.query(Line).order_by(Line.serial) if x.id in used]
        cells = {k: {c: found["cells"][k][c] for c in ("text", "by")} for k in ("premise", "ending")}
        return {
            **{k: found[k] for k in ("id", "name", "can_demote")},
            **cells,
            "opening": deduction.aims(s, cards[0]["id"])["opening"] if cards else "",
            "lines": [
                {
                    **{k: getattr(x, k) for k in ("id", "name", "serial", "color")},
                    "intro": x.role,
                    "seeds": theirs.get(x.id, []),
                }
                for x in rows
            ],
            "cards": cards,
            "plan": plan,
        }


def _card(s, found: dict) -> dict:
    body = s.get(Card, found["card_id"]).body
    order = Timeline(s)
    numbers = [n for x in found["chapters"] if (n := order.number(x["id"]))]
    done = sum(x["status"] == "done" for x in found["chapters"])
    span = None
    if numbers:
        span = {"first": min(numbers), "last": max(numbers), "done": done, "total": len(found["chapters"])}
    told = {"id": found["card_id"], "name": mdsections.card_title(body), "premise": mdsections.core_text(body)}
    return {**told, "chapters": span, **{k: found[k] for k in ("stages", "steps")}}


# ---- 建、改、删 ----


@contextmanager
def _editing(svc, novel_id: str, summary: str, target: str = ""):
    """作者的一次改动，里面调的几个函数同一个事务。"""
    record = changes.recording(svc.root, novel_id, who="user", summary=summary, target=target)
    with record as change, novels.session_with_files(svc.root, novel_id) as (s, _):
        yield s, change


@router.post("/volumes")
def create_volume(novel_id: str, body: VolumeIn, svc: Svc):
    """建好以后问三件事（mode=ask），别的由 AI 写。返回 {id, change_id, question, job}。"""
    with _editing(svc, novel_id, "新建了一卷") as (s, change):
        volume_id = shelf.create_volume(svc.root, novel_id, body.name, before_id=body.before_id)
        change.target = ids.make_ref("volume", volume_id)
        volumes.write_cells(s, volume_id, {"premise": body.premise}, volumes.USER)
    return {"id": volume_id, "change_id": change.id, **volume_plan.begin(svc, novel_id, volume_id, body.mode)}


@router.put(_VOLUME)
def edit_volume(novel_id: str, volume_id: str, body: VolumeEditIn, svc: Svc):
    given = body.model_dump(exclude_none=True)
    with _editing(svc, novel_id, "改了卷纲", ids.make_ref("volume", volume_id)) as (s, change):
        if "name" in given:
            volumestore.set_volume_name(svc.root, novel_id, volume_id, given.pop("name"))
        volumes.write_cells(s, volume_id, given, volumes.USER)
    return {"change_id": change.id}


@router.delete(_VOLUME)
def delete_volume(novel_id: str, volume_id: str, svc: Svc):
    """删一卷，连它的故事卡、章和正文；人物、线、设定留着。不能撤销。"""
    svc.delete_volume(novel_id, volume_id)
    return {"ok": True}


# ---- 卷纲那三件事 ----


@router.post(_VOLUME + "/plan/answer")
def answer(novel_id: str, volume_id: str, body: AnswerIn, svc: Svc):
    given = body.model_dump(exclude={"ask_id"})
    return volume_plan.answer(svc, novel_id, volume_id, body.ask_id, **given)


@router.post(_VOLUME + "/plan/resume")
def resume(novel_id: str, volume_id: str, svc: Svc):
    return volume_plan.resume(svc, novel_id, volume_id)


# ---- 升级、撤销升级 ----


@router.get(_PROMOTE)
def preview_promote(novel_id: str, card_id: str, svc: Svc):
    """确认框里写什么：{name, changes, keeps}。"""
    return promote.preview(svc, novel_id, card_id)


@router.post(_PROMOTE)
def start_promote(novel_id: str, card_id: str, body: PromoteIn, svc: Svc):
    return {"job": promote.start(svc, novel_id, card_id, name=body.name, mode=body.mode)}


@router.post(_PROMOTE + "/answer")
def answer_promote(novel_id: str, card_id: str, body: PromoteAnswerIn, svc: Svc):
    return {"job": promote.answer(svc, novel_id, card_id, body.question_id, body.key, body.text)}


@router.post(_VOLUME + "/demote")
def demote(novel_id: str, volume_id: str, svc: Svc, body: DemoteIn | None = None):
    """撤销升级：卡回到书下、占卷原来的位置，卷和卷纲删掉。作者写过卷纲的，不带 confirm 回 400，说明会丢什么。"""
    target = ids.make_ref("volume", volume_id)
    with changes.recording(svc.root, novel_id, who="user", summary="撤销升级", target=target) as change:
        card_id = svc.demote_volume(novel_id, volume_id, confirm=bool(body and body.confirm))
    return {"card_id": card_id, "change_id": change.id}
