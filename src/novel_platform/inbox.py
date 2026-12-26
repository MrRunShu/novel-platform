"""待处理：等作者动手的每一件，一处算出来，页面和聊天看的是同一份、用同一种回答。

每次都从库里现算，不另存，所以处理过的、过时的下一次就不在了。形状见 _item，编号是「种类:它自己的编号」。
一种是 _SOURCES 里的一对函数：列出来，收回答。收到的回答先在现在的清单里找那一件，找不到就是已经处理过了。
"""

import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from sqlalchemy import select

from novel_platform import deduce, relay
from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.planning import chapters
from novel_platform.storage import (
    cardstore,
    changes,
    chapter_plans,
    chapterstore,
    deduction,
    issues,
    mdsections,
    novels,
    paragraphs,
    pending,
    refs,
    route,
    setting_edit,
)
from novel_platform.storage import jobs as job_store
from novel_platform.storage.models import Card, Chapter, ChapterPlan
from novel_platform.world import library
from novel_platform.world.blend import READY
from novel_platform.world.steps import BASE, SCRATCH
from novel_platform.writing import review, rework

if TYPE_CHECKING:
    from novel_platform.service import Service

_WORLD = "page:world"
_SNIPPET = 20
_AIMS = {"opening": "起点", "endpoint": "终点", "pace": "节奏"}
_GONE = "这件事已经处理过了，或刚刚又变了，请看现在的。"


@dataclass(frozen=True)
class Reply:
    """作者的回答：key 是 yes / no / own（自己写，字在 text）/ skip，或某个选项的 key。选了选项时 text 是附的一句话；
    reason 是不要的原因，picks 是批量里勾上的。后面几格只有开推卡用，steps 是推几步就停。"""

    key: str
    text: str = ""
    reason: str = ""
    picks: list[str] | None = None
    opening: str = ""
    endpoint: str = ""
    pace: str = ""
    steps: int | None = None
    mode: str = deduction.ASK


def listing(service: "Service", novel_id: str, card_id: str | None = None) -> list[dict]:
    """现在等作者动手的，要紧的在前。card_id 给了只看这张故事卡的。"""
    found = _everything(_Now(service, novel_id))
    return [x for x in found if card_id is None or x["card_id"] == card_id]


def act(service: "Service", novel_id: str, item_id: str, reply: Reply) -> dict:
    """收下作者对一件的回答，返回 {change_id} 或 {job}（要在后台接着干的），都没有是空的。同一件答第二次是 Conflict。"""
    kind, _, rest = item_id.partition(":")
    if kind == "push":
        return push(service, novel_id, rest, reply) if reply.key == "yes" else {}
    if kind == "relay":
        return _hand_over(service, novel_id, rest, reply) if reply.key == "yes" else {}
    now = _Now(service, novel_id)
    item = next((x for x in _everything(now) if x["id"] == item_id), None)
    if item is None:
        raise Conflict(_GONE)
    try:
        done = _SOURCES[kind][1](now, item, reply)
    except Conflict:
        raise
    except (InvalidInput, NotFound) as exc:
        if any(x["id"] == item_id for x in listing(service, novel_id)):
            raise
        raise Conflict(_GONE) from exc  # 另一个窗口刚抢先答了
    told = {"title": item["title"], "answer": _said(item, reply), "link": item.get("link"), **done}
    service.chat.tell(novel_id, "done", {k: v for k, v in told.items() if v and k != "job"})
    return done


def push_card(service: "Service", novel_id: str, card_id: str) -> dict:
    """作者要推演时给他看的那张卡：不在清单里，回答也走 act。"""
    aims = deduce.look(service, novel_id, card_id)["aims"]
    asked = {
        "origin": aims["opening"],
        "ending": aims["endpoint"],
        "needs_pace": not aims["pace"],
        "mode": deduction.ASK,
    }
    more = {"card_id": card_id, "push": asked, "yes": "开始", "no": "先不推"}
    return _item(f"push:{card_id}", "decision", "push", "推演", f"推演「{aims['name']}」", **more)


def swap_card(service: "Service", novel_id: str, card_id: str, reply: Reply) -> dict | None:
    """聊天 AI 要开推，可是会换掉卡上已经写好的起点、终点、节奏：先给他看原来的和要换成的，他点了才换、才推。
    只是补空着的格就不用，返回 None。"""
    with novels.session(service.root, novel_id) as s:
        now = deduction.aims(s, card_id)
    given = {"opening": reply.opening, "endpoint": reply.endpoint, "pace": reply.pace}
    swapped = [f"{_AIMS[k]}原来是「{now[k]}」，换成「{v}」" for k, v in given.items() if v and now[k] and v != now[k]]
    if not swapped:
        return None
    shown = push_card(service, novel_id, card_id)
    want = {k: given[k] or now[k] for k in given}
    asked = {
        "origin": want["opening"],
        "ending": want["endpoint"],
        "pace": want["pace"],
        "needs_pace": not want["pace"],
    }
    return shown | {"body": "；".join(swapped), "push": {**asked, "mode": reply.mode, "steps": reply.steps}}


def relay_card(service: "Service", novel_id: str, card_id: str) -> dict | None:
    """「交给 AI」开始前的确认：会做到哪、大约写几章。从推演开始的，同时是一张开推卡。现在接不了是 None。"""
    if (ahead := relay.plan(service, novel_id, card_id)) is None:
        return None
    first, text = ahead
    more = {"card_id": card_id, "body": text, "yes": "开始", "no": "先不用"}
    if first == deduce.KIND:
        more["push"] = push_card(service, novel_id, card_id)["push"]
    card_type = "push" if first == deduce.KIND else "confirm"
    return _item(f"relay:{card_id}", "decision", card_type, "交给 AI", "一路写到写完", **more)


def _hand_over(service: "Service", novel_id: str, card_id: str, reply: Reply) -> dict:
    ahead = relay.plan(service, novel_id, card_id)
    if ahead is None:
        raise Conflict(_GONE)
    if ahead[0] == deduce.KIND:
        return push(service, novel_id, card_id, reply, onward=reply.mode)
    return {"job": relay.go(service, novel_id, card_id, ahead[0], reply.mode)}


def push(service: "Service", novel_id: str, card_id: str, reply: Reply, onward: str = "") -> dict:
    """onward 是推完接着往下做时中途问不问，空着是推完就停。"""
    if onward and reply.steps:
        raise InvalidInput("要一路写到写完，就不能只推几步")
    given = {"opening": reply.opening, "endpoint": reply.endpoint, "pace": reply.pace}
    now = deduce.look(service, novel_id, card_id)["aims"]
    aims = {k: v for k, v in given.items() if v and v != now[k]}  # 没改的不算作者定过
    return {
        "job": deduce.start(service, novel_id, card_id, mode=reply.mode, steps=reply.steps, aims=aims, relay=onward)
    }


# ---- 公用的 ----


@dataclass
class _Now:
    """算清单时要看的现状。"""

    service: "Service"
    novel_id: str
    jobs: list[dict] = field(init=False)

    def __post_init__(self) -> None:
        self.jobs = self.service.jobs.snapshot(self.novel_id)["jobs"]

    @cached_property
    def pushing(self) -> dict[str, str]:
        """正在推、或停着等作者的故事卡 {卡 id: 推演 id}：推演自己会来问的，不在别处再摆一遍。"""
        on = (job_store.RUNNING, job_store.WAITING)
        return {
            x["owner_id"]: x["detail"]["run_id"] for x in self.jobs if x["kind"] == deduce.KIND and x["state"] in on
        }

    @cached_property
    def reworks(self) -> list[dict]:
        """在照意见改正文的、改好了等他看的。"""
        return [x for x in self.jobs if x["kind"] == rework.KIND and x["state"] in (job_store.RUNNING, job_store.DONE)]

    def still_there(self, places: list[dict]) -> list[dict]:
        """这几段里正文没再动过的，每项多一格 no 第几章；章删了、那一段改了，照着旧样子得来的结果就用不上了。"""
        with self.session() as s:
            wanted = select(Chapter.id, Chapter.position).where(Chapter.id.in_({x["chapter_id"] for x in places}))
            number = dict(s.execute(wanted).all())
        root, novel_id = self.service.root, self.novel_id
        text = {i: paragraphs.split(chapterstore.read_chapter(root, novel_id, i)["body"]) for i in number}
        return [
            {**x, "no": number[x["chapter_id"]]}
            for x in places
            if text.get(x["chapter_id"], [])[x["index"] : x["index"] + 1] == [x["before"].strip()]
        ]

    def revised(self, job: dict) -> list[dict]:
        """照意见改好、还等他点头的几段；有一段对不上了，整件就过时了。"""
        edits = job["detail"]["result"]["edits"] if job["state"] == job_store.DONE else []
        there = self.still_there(edits) if edits else []
        return there if len(there) == len(edits) else []

    @cached_property
    def opening(self) -> dict:
        return self.service.opening.look(self.novel_id)

    @property
    def opening_form(self) -> dict | None:
        """开书正摆着的那张表单；停着的不算。"""
        form = self.opening["question"]
        return None if form is None or form["paused"] else form

    def session(self):
        return novels.session(self.service.root, self.novel_id)

    def deciding(self, summary: str):
        """作者点头或不要，算他的一次改动。"""
        return changes.recording(self.service.root, self.novel_id, who="user", summary=summary)


def _item(item_id: str, kind: str, card_type: str, label: str, title: str, *, card_id: str = "", **more) -> dict:
    """一件。kind 是哪一类（decision / issue / new / error / tip），card_type 是聊天里画哪种卡；各种卡另有的几格见《接线对照》0.3。"""
    shown = {"id": item_id, "kind": kind, "type": card_type, "label": label, "title": title, "card_id": card_id}
    return shown | {k: v for k, v in more.items() if v not in (None, False, "", [])}


def _everything(now: _Now) -> list[dict]:
    found = [x for source, _ in _SOURCES.values() for x in source(now)]
    return sorted(found, key=lambda x: x["kind"] == "tip")


def _said(item: dict, reply: Reply) -> str:
    """作者的回答写成一句，留在对话里。"""
    words = {
        "yes": item.get("yes", "好"),
        "no": item.get("no", "不要"),
        "own": "",
        "skip": "你来定",
        "rest": "后面都你来",
    }
    words |= {x["key"]: x["text"] for x in item.get("options", [])}
    return "，".join(dict.fromkeys(filter(None, [words.get(reply.key), reply.text, reply.reason])))


def _own_id(item: dict) -> str:
    return item["id"].partition(":")[2]


def _lines(*parts: str | None) -> str:
    return "\n".join(filter(None, parts))


def _mark(what) -> str:
    """内容的短记号：内容一变就不是同一件，作者答的一定是他看到的那一份。"""
    return hashlib.sha1(json.dumps(what, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def _grouped(things: list[dict]) -> list[dict]:
    """批量卡里按设定、人物、线分组。"""
    cells = ("id", "name", "text", "link")
    return [
        {"kind": kind, "items": [{k: x[k] for k in cells} for x in things if x["kind"] == kind]}
        for kind in dict.fromkeys(x["kind"] for x in things)
    ]


# ---- 出错、中断，能接着来的 ----


def _broken(now: _Now) -> Iterator[dict]:
    for job in now.jobs:
        if job["state"] not in (job_store.FAILED, job_store.INTERRUPTED):
            continue
        what = "出错" if job["state"] == job_store.FAILED else "中断"
        card_id = "" if job["owner_id"] == now.novel_id else job["owner_id"]
        more = {
            "body": job["error"] or "软件关掉时还没做完，做好的都在。",
            "link": refs.card_ref(card_id) if card_id else _WORLD,
            "yes": "从中断处继续",
            "more": [{"key": "no", "text": "不用了"}],
        }
        yield _item(f"job:{job['id']}", "error", "error", what, f"{job['label']}{what}了", card_id=card_id, **more)


def _mend(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key == "yes":
        return {"job": now.service.resume_job(now.novel_id, _own_id(item))}
    now.service.jobs.dismiss(now.novel_id, _own_id(item))
    return {}


# ---- 推演停下来问的 ----

_ABOUT = {"way": ("decision", "选择走向"), "new": ("decision", "新东西"), "issue": ("issue", "问题")}


def _asked(now: _Now) -> Iterator[dict]:
    for job in now.jobs:
        if job["state"] != job_store.WAITING:
            continue
        q, card_id = job["detail"]["question"], job["owner_id"]
        same = {"card_id": card_id, "link": q.get("link") or refs.card_ref(card_id)}
        if q["about"] == "ingest":
            things = [{**x, "id": x["ref"], "kind": _group(x["ref"]), "link": x["ref"]} for x in q["items"]]
            yes, no = (x["text"] for x in q["options"])
            yield _item(
                f"ask:{q['id']}", "new", "batch", "新设定", q["title"], groups=_grouped(things), yes=yes, no=no, **same
            )
            continue
        kind, label = _ABOUT[q["about"]]
        adds = [f"会加上{x['kind']}「{x['name']}」：{x['text']}" for x in q.get("adds", ())]
        quote = q.get("quote") and f"原文：「{q['quote']}」"
        more = {k: q.get(k) for k in ("options", "free_text", "skippable", "note")}
        more["body"] = _lines(q["body"], q.get("why"), *adds, quote, q.get("suggestion"))
        yield _item(f"ask:{q['id']}", kind, "question", label, q["title"], work=True, **same, **more)


def _group(ref: str) -> str:
    return {"person": "person", "line": "line"}.get(ref.partition(":")[0], "setting")


def _tell_push(now: _Now, item: dict, reply: Reply) -> dict:
    given = deduce.Answer(reply.key, reply.text, reply.reason, reply.picks)
    return {"job": deduce.answer(now.service, now.novel_id, item["card_id"], _own_id(item), given)}


# ---- 开书问的 ----


def _opening_asks(now: _Now) -> Iterator[dict]:
    question = now.opening_form and now.opening_form["question"]
    if now.opening["fresh"]:
        yield _which_world("start")
    elif question and question["slot"] == BASE and question["options"][0]["id"].startswith("g:"):
        yield _which_world(question["ask_id"])
    elif question:
        options = [{"key": x["id"], "text": x["text"], "effect": x["effect"]} for x in question["options"]]
        more = {"options": options, "free_text": True, "skippable": True, "link": _WORLD}
        yield _item(f"open:{question['ask_id']}", "decision", "question", "开书", question["title"], **more)


def _which_world(ask_id: str) -> dict:
    """从模板库里挑一份，或从零开始。"""
    more = {"link": _WORLD, "yes": "用这份模板", "no": "从零开始"}
    return _item(f"open:{ask_id}", "decision", "template", "开书", "想写什么样的世界？", **more)


def _tell_opening(now: _Now, item: dict, reply: Reply) -> dict:
    opening, novel_id, ask_id, key = now.service.opening, now.novel_id, _own_id(item), reply.key
    if item["type"] == "template" and key == "yes":
        if not reply.picks:
            raise InvalidInput("请选一份模板")
        opening.use(novel_id, reply.picks[0])
        return {}
    if item["type"] == "template" and key == "no":
        key = SCRATCH
    if ask_id == "start":
        ask_id = opening.start(novel_id)["question"]["question"]["ask_id"]
    say = {"own": {"text": reply.text}, "skip": {"leave": "this"}, "rest": {"leave": "rest"}}
    opening.answer(novel_id, ask_id, **say.get(key, {"option": key}))
    return {}


# ---- 融合方案 ----


def _blended(now: _Now) -> Iterator[dict]:
    look = now.service.blending.look(now.novel_id)
    if look["state"] != READY:
        return
    plan, names = look["plan"], {t.id: t.name for t in library.templates(now.service.root)}
    title = " ＋ ".join(filter(None, [names.get(plan["main"]), "、".join(names.get(x, "") for x in plan["aux"])]))
    more = {"work": True, "link": "blend:", "yes": "采纳", "no": "不要了"}
    yield _item(f"blend:{_mark(plan)}", "decision", "blend", "融合方案", title, **more)


def _tell_blend(now: _Now, item: dict, reply: Reply) -> dict:
    blending = now.service.blending
    if reply.key == "yes":
        return {"job": blending.adopt(now.novel_id)["job"]}
    if reply.key == "own":
        return {"job": blending.redo(now.novel_id, reply.text)["job"]}
    blending.drop(now.novel_id)
    return {}


# ---- 分章方案 ----


def _plans(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        ready = select(ChapterPlan.id, ChapterPlan.card_id).where(ChapterPlan.state == chapter_plans.READY)
        for plan_id, card_id in s.execute(ready).all():
            plan = chapter_plans.look(s, card_id)
            title = f"重新分章：{len(plan['replaced'])} 章换成 {len(plan['chapters'])} 章"
            kept = "、".join(str(x["no"]) for x in plan["kept"])
            more = {
                "body": _lines(kept and f"第 {kept} 章不动", *plan["notes"]),
                "link": refs.card_ref(card_id),
                "details": [
                    {"label": f"{x['title']}（第 {x['first']}～{x['last']} 步）", "text": x["story"]}
                    for x in plan["chapters"]
                ],
                "yes": "采用",
            }
            if plan["stale"]:
                title, more["yes"], more["stale"] = "分好章以后剧情又改过，对不上了", "重新分章", True
            yield _item(f"plan:{plan_id}", "decision", "proposal", "分章", title, card_id=card_id, **more)


def _tell_plan(now: _Now, item: dict, reply: Reply) -> dict:
    service, novel_id, card_id = now.service, now.novel_id, item["card_id"]
    if reply.key == "yes" and item.get("stale"):
        return {"job": chapters.start(service, novel_id, card_id)}
    if reply.key == "yes":
        return {"change_id": chapters.adopt(service, novel_id, card_id)}
    service.ensure_card_free(novel_id, card_id)
    with now.session() as s:
        chapter_plans.drop(s, card_id, reply.reason)
    return {}


# ---- AI 提的故事卡 ----


def _cards(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        for card in s.scalars(select(Card).where(Card.pending == cardstore.PENDING_NEW).order_by(Card.created)):
            title, link = mdsections.card_title(card.body), refs.card_ref(card.id)
            more = {"body": mdsections.core_preview(card.body), "work": True, "link": link, "yes": "采纳"}
            yield _item(f"card:{card.id}", "new", "proposal", "故事卡", title, card_id=card.id, **more)


def _tell_card(now: _Now, item: dict, reply: Reply) -> dict:
    taken = reply.key == "yes"
    with now.deciding(f"{'采纳' if taken else '没要'}了故事卡「{item['title']}」") as change:
        if taken:
            now.service.accept(now.novel_id, item["card_id"])
        else:
            cardstore.reject_card(now.service.root, now.novel_id, item["card_id"])
    return {"change_id": change.id}


# ---- 等点头的设定、新线、变化 ----


def _waiting(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        in_push = {x for run_id in now.pushing.values() for x in deduction.row(s, run_id).progress.get("lines", [])}
        found = [x for x in pending.waiting(s) if x["card_id"] not in now.pushing and x["id"] not in in_push]
    # 开书最后会问「整套这样定可以吗」，走到那之前不先一条条摆出来
    if now.opening["step"] and (now.opening_form or now.service.jobs.holder(now.novel_id, now.novel_id)):
        found = [x for x in found if x["card_id"]]
    for card_id in dict.fromkeys(x["card_id"] for x in found):
        mine = [x for x in found if x["card_id"] == card_id]
        more = {
            "card_id": card_id,
            "link": refs.card_ref(card_id) if card_id else _WORLD,
            "groups": _grouped(mine),
            "yes": "收下",
        }
        mark = _mark([(x["id"], x["text"]) for x in mine])
        yield _item(f"pending:{mark}", "new", "batch", "等你点头", f"{len(mine)} 样新内容，收下吗？", **more)


def _tell_waiting(now: _Now, item: dict, reply: Reply) -> dict:
    listed = [x["id"] for group in item["groups"] for x in group["items"]]
    chosen = [x for x in listed if reply.picks is None or x in reply.picks]
    if not chosen or reply.key not in ("yes", "no"):
        raise InvalidInput("请勾上要收下的，或选不要")
    taken = reply.key == "yes"
    with now.deciding(f"{'收下了' if taken else '没要'} {len(chosen)} 样新内容") as change:
        pending.decide(now.service.root, now.novel_id, "accept" if taken else "reject", chosen)
    return {"change_id": change.id}


# ---- 照意见改好的正文 ----


def _revised(now: _Now) -> Iterator[dict]:
    for job in now.reworks:
        result = job["detail"]["result"]
        if not (edits := now.revised(job)):
            continue
        diff = [{"name": f"第 {x['no']} 章：{x['why']}", "before": x["before"], "after": x["after"]} for x in edits]
        more = {
            "card_id": job["owner_id"],
            "link": refs.chapter_ref(result["edits"][0]["chapter_id"]),
            "body": _lines(*(f"有一处没改：{x['why']}" for x in result["stuck"])),
            "diff": diff,
            "work": True,
            "yes": "采用",
        }
        yield _item(f"rework:{job['id']}", "decision", "proposal", "改正文", f"照意见改好了 {len(diff)} 段", **more)


def _tell_revised(now: _Now, item: dict, reply: Reply) -> dict:
    service, novel_id, job_id = now.service, now.novel_id, _own_id(item)
    if reply.key != "yes":
        service.jobs.dismiss(novel_id, job_id)
        return {}
    service.ensure_card_free(novel_id, item["card_id"])
    detail = next(x["detail"] for x in now.reworks if x["id"] == job_id)
    edits = [{**x, "value": x["after"]} for x in detail["result"]["edits"]]
    changed = {(x["chapter_id"], x["index"]) for x in edits}
    with now.deciding(f"照意见改了正文的 {len(edits)} 段") as change:
        rework.put_paragraphs(service.root, novel_id, item["card_id"], edits)
        with now.session() as s:
            waiting = {x["id"] for x in issues.unsolved(s, item["card_id"])}
            for note in detail["notes"]:
                if note.get("issue_id") in waiting and (note["chapter_id"], note["index"]) in changed:
                    issues.solve(s, note["issue_id"])
    service.jobs.put_result(
        novel_id, job_id, {**detail["result"], "edits": [], "adopted": change.id}
    )  # 别处对不上的还要他看
    return {"change_id": change.id}


def _disagreeing(now: _Now) -> Iterator[dict]:
    """改过那几段以后，别处因此对不上的。先定了那几段要不要，才轮到这些。"""
    for job in now.reworks:
        result = job["detail"]["result"]
        if job["state"] != job_store.DONE or result["edits"] or not result["others"]:
            continue
        adopted = result.get("adopted", "")
        if changes.undone_among(now.service.root, now.novel_id, [adopted]).get(adopted, True):
            continue  # 采用的那次撤了，别处就没有对不上了
        others = now.still_there(result["others"])
        if not others:
            continue
        places = [
            {
                "id": f"{x['chapter_id']}:{x['index']}",
                "kind": "paragraph",
                "name": f"第 {x['no']} 章：{x['before'][:_SNIPPET]}",
                "text": x["text"],
                "link": refs.chapter_ref(x["chapter_id"]),
            }
            for x in others
        ]
        more = {"card_id": job["owner_id"], "groups": _grouped(places), "yes": "跟着改", "no": "不用改"}
        title = f"改了那几段以后，别处有 {len(places)} 段对不上"
        yield _item(f"others:{job['id']}", "new", "batch", "改正文", title, link=refs.card_ref(job["owner_id"]), **more)


def _tell_disagreeing(now: _Now, item: dict, reply: Reply) -> dict:
    job_id = _own_id(item)
    if reply.key != "yes":
        now.service.jobs.dismiss(now.novel_id, job_id)
        return {}
    others = next(x["detail"]["result"]["others"] for x in now.reworks if x["id"] == job_id)
    chosen = [x for x in others if reply.picks is None or f"{x['chapter_id']}:{x['index']}" in reply.picks]
    if not chosen:
        raise InvalidInput("请勾上要跟着改的，或选不用改")
    return {"job": rework.start(now.service, now.novel_id, item["card_id"], chosen)}


# ---- 查出的问题、建议 ----


def _issues(now: _Now) -> Iterator[dict]:
    in_hand = {
        note.get("issue_id")
        for job in now.reworks
        if job["state"] == job_store.RUNNING or now.revised(job)
        for note in job["detail"]["notes"]
    }
    with now.session() as s:
        numbers: dict[str, dict[str, int]] = {}  # 卡 -> {步: 第几步}
        for x in issues.unsolved(s):
            card_id = x["card_id"] or ""
            if card_id in now.pushing or x["id"] in in_hand:
                continue
            place, link = "", refs.card_ref(card_id) if card_id else ""
            if x["step_id"]:
                if card_id not in numbers:
                    numbers[card_id] = {step["id"]: step["n"] for step in route.read(s, card_id).steps}
                place, link = f"第 {numbers[card_id][x['step_id']]} 步", f"step:{x['step_id']}"
            elif x["chapter_id"]:
                place, link = f"第 {s.get(Chapter, x['chapter_id']).position} 章", refs.chapter_ref(x["chapter_id"])
            if x["step_id"]:
                fix = [{"key": "fix", "text": "解决", "effect": f"重新推演{place}，再接回后面"}]
            elif x["chapter_id"] and x["quote"]:
                fix = [{"key": "fix", "text": "解决", "effect": "只改这一段，改好先给你看"}]
            elif x["kind"] == review.PROMOTE:
                fix = [{"key": "fix", "text": x["suggestion"], "effect": ""}]
            else:
                fix = []
            kind, label, title = ("tip", "建议", "可以更好") if x["weak"] else ("issue", "问题", "有个问题")
            more = {
                "body": _lines(x["text"], x["quote"] and f"原文：「{x['quote']}」", x["suggestion"]),
                "link": link,
                "options": [
                    *fix,
                    {"key": "line", "text": "留作故事线", "effect": "线库里多一条候选"},
                    {"key": "ignore", "text": "忽略", "effect": "以后不再提"},
                ],
                "note": True,
            }
            yield _item(f"issue:{x['id']}", kind, "question", label, f"{place}{title}", card_id=card_id, **more)


def _tell_issue(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key not in [x["key"] for x in item["options"]]:
        raise InvalidInput("请点一个选项，想说的写在后面")
    service, novel_id, issue_id = now.service, now.novel_id, _own_id(item)
    if reply.key != "fix":
        return {"change_id": deduce.settle_issue(service.root, novel_id, issue_id, reply.key, reply.text)}
    with now.session() as s:
        issue = next(x for x in issues.unsolved(s) if x["id"] == issue_id)
    if issue["step_id"]:
        return {"job": deduce.solve(service, novel_id, issue_id, mode=reply.mode, wish=reply.text)}
    if issue["kind"] == review.PROMOTE:
        with now.deciding(issue["text"]) as change, now.session() as s:
            setting_edit.edit(s, issue["about"][0], {"tier": issue["suggestion"].removeprefix("升为")})
            issues.solve(s, issue_id)
        return {"change_id": change.id}
    wish = _lines(issue["text"], issue["suggestion"], reply.text)
    note = rework.note_on(service.root, novel_id, issue["chapter_id"], issue["quote"], wish)
    return {"job": rework.start(service, novel_id, item["card_id"], [note | {"issue_id": issue_id}])}


# 先后就是给作者看的先后：出错 → 等回答的 → 等点头的 → 问题
_SOURCES: dict[str, tuple[Callable, Callable]] = {
    "job": (_broken, _mend),
    "ask": (_asked, _tell_push),
    "open": (_opening_asks, _tell_opening),
    "blend": (_blended, _tell_blend),
    "plan": (_plans, _tell_plan),
    "card": (_cards, _tell_card),
    "pending": (_waiting, _tell_waiting),
    "rework": (_revised, _tell_revised),
    "others": (_disagreeing, _tell_disagreeing),
    "issue": (_issues, _tell_issue),
}
