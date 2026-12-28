"""把一张故事卡升级为卷：只问作者一件「写到什么算完」，别的由 AI 从这张卡反推，最后一次写进书。

在后台一件活里做，占着这张卡。问模型、等作者的时候书一点没变；停了、出错了用 resume 接着，问过、答过的不重来（记在活的 detail 里）。
撤销升级用 shelf.demote。
"""

from typing import TYPE_CHECKING

from novel_platform.errors import InvalidInput
from novel_platform.jobs import Ask, Job
from novel_platform.llm.models import Task
from novel_platform.planning import volume_ai, volume_plan
from novel_platform.storage import (
    card_names,
    cardstore,
    changes,
    checks,
    deduction,
    ids,
    novels,
    shelf,
    volumes,
    volumestore,
)
from novel_platform.storage import jobs as store
from novel_platform.storage.timeline import Timeline

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "promote"
ASK, AUTO, PLAIN = MODES = ("ask", "auto", "plain")  # plain：先升级，卷纲以后用到时再写
_LABEL = "升级为卷"
_QUESTION = "这一卷写到什么算完？"
_EMPTY = {"cells": {k: {"text": "", "by": "", "stale": False} for k in volumes.CELLS}, "debts": []}


def preview(service: "Service", novel_id: str, card_id: str) -> dict:
    """确认的时候给作者看：{name, changes 会多出什么, keeps 不动什么}。升级不了就报错说明。"""
    card = _check(service, novel_id, card_id)
    return {
        "name": card["title"],
        "changes": ["新建一卷，这张故事卡是里面的第一张", "AI 照这张卡先写一份卷纲，每一格你都能改"],
        "keeps": ["写好的章", "剧情路线图和阶段卡", "故事线、伏笔、人物和设定"],
    }


def _check(service: "Service", novel_id: str, card_id: str) -> dict:
    card = cardstore.read_card(service.root, novel_id, card_id)
    if card["volume_id"] is not None:
        raise InvalidInput("这张故事卡已经在一卷里了")
    if card["pending"] != cardstore.NO_PENDING:
        raise InvalidInput("这张故事卡还没采纳，先采纳再升级")
    return card


def start(service: "Service", novel_id: str, card_id: str, *, name: str = "", mode: str = ASK) -> dict:
    if mode not in MODES:
        raise InvalidInput("没有这种升级方式")
    _check(service, novel_id, card_id)
    name = checks.check_name(name, "卷名", volumestore.NAME_MAX)
    return _run(service, novel_id, card_id, {"name": name, "mode": mode, "options": [], "ending": None})


def resume(service: "Service", novel_id: str, card_id: str, *, mode: str | None = None) -> dict:
    """接着停了、出错的那一次。mode 给 plain 就是不等 AI 了，先升级。"""
    held = service.jobs.latest(novel_id, card_id)
    if held is None or held["kind"] != KIND or held["state"] == store.DONE:
        raise InvalidInput("没有做到一半的升级")
    _check(service, novel_id, card_id)
    kept = {k: held["detail"][k] for k in ("name", "mode", "options", "ending")}
    return _run(service, novel_id, card_id, kept | ({"mode": mode} if mode else {}))


def answer(service: "Service", novel_id: str, card_id: str, question_id: str, key: str, text: str = "") -> dict:
    """答「写到什么算完」：key 是某个选项的，own 自己写（字在 text），skip 你来定。"""
    job = service.jobs.holder(novel_id, card_id)
    if job is None or job["kind"] != KIND:
        raise InvalidInput("升级没有在等回答")
    told = dict(enumerate(job["detail"]["options"], 1))
    said = text.strip() if key == "own" else told.get(int(key[1:]), "") if key[1:].isdigit() else ""
    if not said and key != "skip":
        raise InvalidInput("请点一个选项，或写下来")
    ending = checks.check_text(said, "完结条件", volumes.CELLS["ending"].limit)

    def accept() -> None:
        store.change(service.root, novel_id, job["id"], store.WAITING, detail={"ending": ending})

    return service.jobs.answer(novel_id, job["id"], question_id, _work(service, card_id), accept)


def _run(service: "Service", novel_id: str, card_id: str, detail: dict) -> dict:
    return service.jobs.start(novel_id, card_id, KIND, _LABEL, _work(service, card_id), detail)


def _work(service: "Service", card_id: str):
    def work(job: Job) -> Ask | None:
        root, novel_id = service.root, job.novel_id
        now = service.jobs.read(novel_id, job.id)["detail"]
        if now["mode"] == PLAIN:
            _put(job, service, card_id, now, None)
            return None
        model = service.model_for(novel_id, Task.PLOT, _LABEL)
        with novels.session(root, novel_id) as s:
            before, aims = Timeline(s).approved_before(card_id), deduction.aims(s, card_id)
            volume = _with_ending(now["ending"])
            text = volume_ai.material(s, volume, before, card_id)
        if now["mode"] == ASK and now["ending"] is None:
            options = now["options"]
            if not options:
                job.progress("thinking")
                options = volume_ai.options(model, text, [(_QUESTION, [], [])], service.book_skills.offer(novel_id))[0]
                job.progress(options=options)
            shown = [{"key": f"o{n}", "text": x, "effect": ""} for n, x in enumerate(options, 1)]
            question = {"type": "question", "about": "ending", "title": _QUESTION, "body": "", "options": shown}
            link = ids.make_ref("card", card_id)
            return Ask("卷纲", {**question, "free_text": True, "skippable": True, "note": False, "link": link})
        job.progress("writing")
        keys = [k for k in volume_ai.ASKED if not volume["cells"][k]["text"]]
        offer = service.book_skills.offer(novel_id)
        made = volume_ai.fill(model, text, keys, offer, not_this=aims["endpoint"], unnamed=not now["name"])
        job.check()
        _put(job, service, card_id, now, made)
        return None

    return work


def _with_ending(ending: str | None) -> dict:
    said = {"text": ending, "by": volumes.USER, "stale": False}
    return {**_EMPTY, "cells": {**_EMPTY["cells"], **({"ending": said} if ending else {})}}


def _put(job: Job, service: "Service", card_id: str, now: dict, made: dict | None) -> None:
    """建卷、写卷纲，一次改动、一个事务。made 是空的就只抄一份梗概，别的等用到时再写。"""
    root, novel_id = service.root, job.novel_id
    card = _check(service, novel_id, card_id)
    record = changes.recording(root, novel_id, who="ai", summary=f"{card_names.mark(card_id)}升级为卷")
    with record as change, job.saving() as detail:
        volume_id = shelf.promote(root, novel_id, card_id, now["name"] or (made or {}).get("name", ""))
        change.target = ids.make_ref("volume", volume_id)
        with novels.session(root, novel_id) as s:
            if now["ending"]:
                volumes.write_cells(s, volume_id, {"ending": now["ending"]}, volumes.USER)
            if made:
                volume_plan.put(s, volume_id, made)
            else:
                aims = deduction.aims(s, card_id)
                premise = aims["recap"] or aims["outline"] or card["title"]
                volumes.write_cells(s, volume_id, {"premise": premise[: volumes.CELLS["premise"].limit]}, volumes.AI)
        detail |= {"volume_id": volume_id, "change_id": change.id, "told": made["told"] if made else ""}
