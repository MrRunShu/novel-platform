"""一卷的卷纲怎么来：建卷以后问作者三件事，别的由 AI 写好、讲给他听一遍；不想答就全由 AI 写。

begin 开始问（或完全不问），answer、said 收他的回答，resume 接着停了、出错的；都返回 look 的样子。问什么、问几次由格子账（asking）管。
要等模型的都在后台一件活里做，占着的是这一卷。write_missing 是用卷纲之前补一次：缺的写上，AI 写的里旧了的重写，作者写的一格不动。
"""

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.asking import Option, Slot
from novel_platform.errors import InvalidInput
from novel_platform.jobs import Job
from novel_platform.llm.models import Task
from novel_platform.planning import volume_ai, volume_text
from novel_platform.storage import changes, forms, ids, novels, shelf, volumes, volumestore
from novel_platform.storage.changelog import ByHand
from novel_platform.storage.models import Form, Volume
from novel_platform.storage.timeline import Timeline

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "volume"
ASK, AUTO = "ask", "auto"
_LABEL = "写卷纲"
_FORM = "卷纲"
# 只问这三件；要多问一件，在这里加一行
_SLOTS = (
    Slot("ending", "这一卷写到什么算完？", "换个问法：最后看到哪一幕，读者就知道这一卷讲完了？"),
    Slot("pull", "读者一路盼着看什么在变？", "换个问法：追这一卷的人，每次点开最想看到什么又往前动了一点？"),
    Slot("result", "到卷末，他做成了没有？", "换个问法：这一卷走完，他和开头比，有什么不一样了？"),
)


# ---- 建、改 ----


def create(
    service: "Service",
    novel_id: str,
    cells: dict,
    *,
    name: str = "",
    before_id: str | None = None,
    mode: str = ASK,
    by_hand: ByHand | None = None,
) -> dict:
    """建一卷，接着问作者那三件里他还没说的（或全由 AI 写）。cells 是他已经说了的几格，要有 premise。返回 {id, change_id} 加 look 的样子。by_hand 是作者在页面上建的（见 changes.recording），哪一卷由这里填。"""
    if not cells.get("premise", "").strip():
        raise InvalidInput("本卷梗概不能空着")
    root = service.root
    record = changes.recording(root, novel_id, who="user", summary="新建了一卷", by_hand=by_hand)
    with record as change, novels.session_with_files(root, novel_id) as (s, _):
        volume_id = shelf.create_volume(root, novel_id, name, before_id=before_id)
        change.target = _scope(volume_id)
        if by_hand:
            by_hand.about = change.target
        volumes.write_cells(s, volume_id, cells, volumes.USER)
    return {"id": volume_id, "change_id": change.id, **begin(service, novel_id, volume_id, mode)}


def edit(
    service: "Service",
    novel_id: str,
    volume_id: str,
    cells: dict,
    by: str = volumes.USER,
    *,
    by_hand: ByHand | None = None,
) -> str:
    """改卷名（name）和卷纲的几格，返回改动的 id。by 是 AI 时作者写过的格子不动，起过的卷名不许换。"""
    root, texts = service.root, dict(cells)
    who = "user" if by == volumes.USER else "ai"
    target = _scope(volume_id)
    record = changes.recording(root, novel_id, who=who, summary="改了卷纲", target=target, by_hand=by_hand)
    with record as change, novels.session_with_files(root, novel_id) as (s, _):
        if "name" in texts:
            if by == volumes.AI and volumestore.volume_row(s, volume_id).name:
                raise InvalidInput("这一卷已经有名字了，他说了要换才能换")
            volumestore.set_volume_name(root, novel_id, volume_id, texts.pop("name"))
        volumes.write_cells(s, volume_id, texts, by)
    return change.id


# ---- 问作者 ----


def begin(service: "Service", novel_id: str, volume_id: str, mode: str = ASK) -> dict:
    if mode not in (ASK, AUTO):
        raise InvalidInput("没有这种问法")
    with novels.session(service.root, novel_id) as s:
        turn = _turn(s, volume_id)
        if mode == AUTO and turn and turn["question"]:  # 问到一半说后面都你来：答过的留着
            asking.answer(s, turn["form_id"], turn["question"]["ask_id"], leave="rest")
        cells = volumes.read(s, volume_id)["cells"]
        slots = [x for x in _SLOTS if cells[x.key]["by"] != volumes.USER]
        if mode == ASK and slots:
            asking.open_form(s, _FORM, "定这一卷的卷纲", slots, scope=_scope(volume_id))
    if mode == ASK and slots:
        return look(service, novel_id, volume_id)
    return _work_on(service, novel_id, volume_id)


def answer(
    service: "Service", novel_id: str, volume_id: str, ask_id: str, *, option: str = "", text: str = "", leave: str = ""
) -> dict:
    """在卡上答。leave：this 这一件你来，rest 后面都你来。"""
    with novels.session(service.root, novel_id) as s:
        turn = asking.answer(s, _form(s, volume_id)["form_id"], ask_id, option=option, text=text, leave=leave)
    return _go_on(service, novel_id, volume_id, turn)


def said(service: "Service", novel_id: str, volume_id: str, text: str, last_reply: str = "") -> dict:
    """作者在聊天里打了一句。返回的多一样 heard：asking.brief 用它告诉聊天 AI 这句话记到了哪。"""
    with novels.session(service.root, novel_id) as s:
        form_id = _form(s, volume_id)["form_id"]
    model = service.model_for(novel_id, Task.CHAT, "读作者的话")
    turn = asking.said(service.root, novel_id, form_id, text, model, last_reply=last_reply)
    return _go_on(service, novel_id, volume_id, turn) | {"heard": turn}


def questions(s: Session) -> list[dict]:
    """正在问作者的，一卷一件 [{volume_id, name 卷名, 加 look 的 question 的几格}]。"""
    out = []
    for form in s.scalars(select(Form).where(Form.name == _FORM).order_by(Form.created)):
        question, volume_id = asking.look(s, form.id)["question"], ids.id_of(form.scope)
        if question:
            out.append({"volume_id": volume_id, "name": volumestore.volume_row(s, volume_id).name, **question})
    return out


def outdated(s: Session) -> list[dict]:
    """AI 写的里有过时的卷 [{volume_id, name, cells: [格子的叫法]}]。推这一卷的卡之前会自己重写，作者也可以现在就要。"""
    out = []
    for volume in s.scalars(select(Volume).order_by(Volume.position)):
        cells = volumes.read(s, volume.id)["cells"]
        stale = [volumes.CELLS[k].title for k, x in cells.items() if x["stale"]]
        if stale:
            out.append({"volume_id": volume.id, "name": volume.name, "cells": stale})
    return out


def resume(service: "Service", novel_id: str, volume_id: str) -> dict:
    """停了、出错了接着做。"""
    return _work_on(service, novel_id, volume_id)


def look(service: "Service", novel_id: str, volume_id: str) -> dict:
    """{question, job}。question 是正问着的那一件（asking 的 {ask_id, title, options, …}），没有是 None；
    job 是这一卷现在或上一次的活，写完时 detail 有 told（讲给作者听的几句）和 change_id。"""
    held = service.jobs.latest(novel_id, volume_id)
    with novels.session(service.root, novel_id) as s:
        turn = _turn(s, volume_id)
    return {"question": turn and turn["question"], "job": held}


def _scope(volume_id: str) -> str:
    return ids.make_ref("volume", volume_id)


def _turn(s: Session, volume_id: str) -> dict | None:
    form_id = s.scalar(select(Form.id).where(Form.scope == _scope(volume_id), Form.name == _FORM))
    return form_id and asking.look(s, form_id)


def _form(s: Session, volume_id: str) -> dict:
    turn = _turn(s, volume_id)
    if turn is None:
        raise InvalidInput("这一卷没有在等你回答的事")
    return turn


def _go_on(service: "Service", novel_id: str, volume_id: str, turn: dict) -> dict:
    if turn["move"] in ("suggest", "done") or turn["mode"] == AUTO:
        return _work_on(service, novel_id, volume_id)
    return look(service, novel_id, volume_id)


# ---- 后台 ----


def _work_on(service: "Service", novel_id: str, volume_id: str) -> dict:
    model = service.model_for(novel_id, Task.PLOT, _LABEL)

    def work(job: Job) -> None:
        with novels.session(service.root, novel_id) as s:
            turn = _turn(s, volume_id)
        while turn and turn["move"] == "suggest" and turn["mode"] != AUTO:
            job.progress("thinking")
            with novels.session(service.root, novel_id) as s:
                text = _material(s, volume_id)
            need = turn["need"]
            found = volume_ai.options(
                model,
                text,
                [(x["title"], x["halves"], x["refused"]) for x in need],
                service.book_skills.offer(novel_id),
            )
            job.check()
            with job.saving(), novels.session(service.root, novel_id) as s:
                offered = {x["key"]: [Option(t) for t in each] for x, each in zip(need, found, strict=True)}
                turn = asking.offer(s, turn["form_id"], offered)
        if turn and turn["move"] != "done" and turn["mode"] != AUTO:
            return
        job.progress("writing")
        with changes.recording(service.root, novel_id, who="ai", target=_scope(volume_id)) as change:
            change.summary = "写了卷纲"
            if turn:
                with job.saving(), novels.session(service.root, novel_id) as s:
                    _take_answers(s, volume_id, turn["slots"])
            told = write_missing(service, novel_id, volume_id, job)
            with job.saving(told=told, change_id=change.id), novels.session(service.root, novel_id) as s:
                forms.drop(s, _scope(volume_id))

    service.jobs.start(novel_id, volume_id, KIND, _LABEL, work)
    return look(service, novel_id, volume_id)


def _take_answers(s: Session, volume_id: str, slots: list[dict]) -> None:
    for by, mine in ((volumes.USER, ("author", "picked")), (volumes.AI, ("ai",))):
        volumes.write_cells(s, volume_id, {x["key"]: x["value"] for x in slots if x["by"] in mine}, by)


def _material(s: Session, volume_id: str) -> str:
    before = volume_text.cards_before(s, volume_id, Timeline(s).approved)
    return volume_ai.material(s, volumes.read(s, volume_id), before)


# ---- 用之前补一次 ----


def write_missing(service: "Service", novel_id: str, volume_id: str, job: Job | None = None) -> str:
    """缺的写上，旧了的重写，返回讲给作者听的几句；没有要写的就不调模型，是空串。
    没有别的改动包着时自己算一次改动，推演撤了它不跟着撤：卷纲是整卷的。"""
    with novels.session(service.root, novel_id) as s:
        volume = volumes.read(s, volume_id)
        keys = _wanted(volume)
        if not keys:
            return ""
        text = _material(s, volume_id)
    made = volume_ai.fill(
        service.model_for(novel_id, Task.PLOT, _LABEL), text, keys, service.book_skills.offer(novel_id)
    )
    if job:
        job.check()
    label, target = "补上了卷纲里空着的、过时的几格", _scope(volume_id)
    with (
        changes.recording(service.root, novel_id, who="ai", summary=label, target=target, detached=job is None),
        novels.session(service.root, novel_id) as s,
    ):
        put(s, volume_id, made)
    return made["told"]


def _wanted(volume: dict) -> list[str]:
    cells = volume["cells"]
    keys = [
        k
        for k, x in cells.items()
        if k != "deep" and x["by"] != volumes.USER and (x["stale"] or (not x["text"] and k != "turn"))
    ]
    # 转折是从走势里读出来的，没有拐弯就空着：只跟着走势一起写
    return [*keys, "turn"] if "shape" in keys and "turn" not in keys and cells["turn"]["by"] != volumes.USER else keys


def put(s: Session, volume_id: str, made: dict) -> None:
    """volume_ai.fill 写的存进去。读者盼着的事只在没有、或旧了的时候换。"""
    volumestore.volume_row(s, volume_id)
    volumes.write_cells(s, volume_id, made["cells"], volumes.AI, shape=made["shape"])
    debts = volumes.read(s, volume_id)["debts"]
    if not debts or any(x["stale"] for x in debts):
        volumes.set_debts(s, volume_id, made["debts"], volumes.AI)
