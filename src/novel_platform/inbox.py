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

from novel_platform import asking, deduce, relay
from novel_platform.deduce import volume_step
from novel_platform.deduce.answers import how_to_fix
from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.planning import chapters, promote, stages, volume_plan
from novel_platform.storage import (
    card_names,
    cardstore,
    changes,
    chapter_plans,
    chapterstore,
    deduction,
    ids,
    issues,
    mdsections,
    novels,
    paragraphs,
    pending,
    refs,
    reworks,
    route,
    tiers,
)
from novel_platform.storage import jobs as job_store
from novel_platform.storage.models import Card, Chapter, ChapterPlan
from novel_platform.storage.timeline import Timeline
from novel_platform.world import library
from novel_platform.world.blend import READY
from novel_platform.world.steps import BASE, CAN_CHANGE, SCRATCH
from novel_platform.writing import mismatch, rework, write_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service

_WORLD = "page:world"
_SNIPPET = 20
_REST = [{"key": "rest", "text": "后面都你来"}]
SKIPPED = "跳过，由 AI 来定"
_GONE = "这件事已经处理过了，或刚刚又变了，请看现在的。"


@dataclass(frozen=True)
class Reply:
    """作者的回答：key 是 yes / no / own（自己写，字在 text）/ skip，或某个选项的 key。选了选项时 text 是附的一句话；
    reason 是不要的原因，picks 是批量里勾上的，held 是他写了意见、交给 AI 去改的，先不定。后面几格只有开推卡用，steps 是推几步就停，stop_at 是推到哪件事就停。"""

    key: str
    text: str = ""
    reason: str = ""
    picks: list[str] | None = None
    held: list[str] = field(default_factory=list)
    opening: str = ""
    endpoint: str = ""
    pace: str = ""
    steps: int | None = None
    stop_at: str = ""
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
    after = done.pop("after", None)
    told = {"title": _recorded(now, item), "answer": _said(item, reply), "link": item.get("link"), **done}
    told["declined"] = reply.key == "no"
    service.chat.tell(novel_id, "done", {k: v for k, v in told.items() if v and k != "job"})
    if after:
        service.chat.tell(novel_id, "report", after)
    return done


def _recorded(now: "_Now", item: dict) -> str:
    """留在对话里的标题。问题带上是哪张卡、停在第几步：过后只看「他怎么办？」认不出是哪一回。"""
    if item["type"] != "question" or not item["card_id"]:
        return item["title"]
    asked = (x["detail"].get("question") or {} for x in now.jobs)
    place = next((q["place"] for q in asked if q.get("id") == _own_id(item)), "")
    where = "" if place and place in item["title"] else place
    return f"{card_names.mark(item['card_id'])}{where}：{item['title']}"


def push_card(service: "Service", novel_id: str, card_id: str) -> dict:
    """作者要推演时给他看的那张卡：不在清单里，回答也走 act。"""
    with novels.session(service.root, novel_id) as s:
        aims, name = deduction.starting_aims(s, card_id), card_names.name_of(s, card_id)
    asked = {
        "origin": aims["opening"],
        "ending": aims["endpoint"],
        "needs_pace": not aims["pace"],
        "mode": deduction.ASK,
    }
    more = {"card_id": card_id, "push": asked, "yes": "开始", "no": "先不推"}
    return _item(f"push:{card_id}", "decision", "push", "推演", f"推演「{name}」", **more)


def swap_card(service: "Service", novel_id: str, card_id: str, reply: Reply) -> dict | None:
    """聊天 AI 要开推，可是会换掉卡上已经写好的起点、终点、节奏：先给他看原来的和要换成的，他点了才换、才推。
    只是补空着的格就不用，返回 None。"""
    with novels.session(service.root, novel_id) as s:
        now = deduction.starting_aims(s, card_id)
    given = {"opening": reply.opening, "endpoint": reply.endpoint, "pace": reply.pace}
    swapped = [
        f"{deduction.AIMS[k]}原来是「{now[k]}」，换成「{v}」" for k, v in given.items() if v and now[k] and v != now[k]
    ]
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
    return shown | {
        "body": "；".join(swapped),
        "push": {**asked, "mode": reply.mode, "steps": reply.steps, "stop_at": reply.stop_at},
    }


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
    """onward 是推完接着往下做时中途问不问，空着是推完就停。他只要推一段的，也是推完就停。"""
    if reply.steps or reply.stop_at.strip():
        onward = ""
    given = {"opening": reply.opening, "endpoint": reply.endpoint, "pace": reply.pace}
    now = deduce.look(service, novel_id, card_id)["aims"]
    aims = {k: v for k, v in given.items() if v and v != now[k]}  # 没改的不算作者定过
    far = {"steps": reply.steps, "until": reply.stop_at.strip()}
    return {"job": deduce.start(service, novel_id, card_id, mode=reply.mode, aims=aims, relay=onward, **far)}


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
        """照意见改好了、等他定的正文。"""
        with self.session() as s:
            return reworks.waiting(s)

    def still_there(self, places: list[dict]) -> list[dict]:
        """这几段里正文没再动过的，每项多一格 no 第几章；章删了、那一段改了，照着旧样子得来的结果就用不上了。"""
        with self.session() as s:
            wanted = select(Chapter.id, Chapter.position).where(Chapter.id.in_({x["chapter_id"] for x in places}))
            order = Timeline(s)
            number = {i: order.shown({"id": i, "position": at}) for i, at in s.execute(wanted)}
        root, novel_id = self.service.root, self.novel_id
        text = {i: paragraphs.split(chapterstore.read_chapter(root, novel_id, i)["body"]) for i in number}
        return [
            {**x, "no": number[x["chapter_id"]]}
            for x in places
            if text.get(x["chapter_id"], [])[x["index"] : x["index"] + 1] == [x["before"].strip()]
        ]

    def revised(self, found: dict) -> list[dict]:
        """found 是 reworks 的一份：改好、还等他点头的几段；有一段对不上了，整份就过时了。"""
        edits = found["result"]["edits"]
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
        "skip": SKIPPED,
        "rest": "后面都你来",
    }
    words |= {x["key"]: x["text"] for x in item.get("options", [])}
    return "，".join(dict.fromkeys(filter(None, [words.get(reply.key), reply.text, reply.reason])))


def _own_id(item: dict) -> str:
    return ids.id_of(item["id"])


def _lines(*parts: str | None) -> str:
    return "\n".join(filter(None, parts))


def _mark(what) -> str:
    """内容的短记号：内容一变就不是同一件，作者答的一定是他看到的那一份。"""
    return hashlib.sha1(json.dumps(what, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def _grouped(things: list[dict]) -> list[dict]:
    """批量卡里按设定、人物、线分组；同一个人、同一条的几格自成一组，of 是他的名字。"""
    cells = ("id", "name", "text", "link")
    groups = {}
    for x in things:
        groups.setdefault((x["kind"], x.get("of", "")), []).append({k: x[k] for k in cells})
    return [{"kind": kind, "of": of, "items": items} for (kind, of), items in groups.items()]


# ---- 出错、中断，能接着来的 ----


_BROKE = (job_store.FAILED, job_store.INTERRUPTED)


def _broken(now: _Now) -> Iterator[dict]:
    for job in now.jobs:
        if job["state"] not in _BROKE or job["kind"] == write_chapter.UPDATE:  # 补更新断了的，见 _not_recorded
            continue
        card_id, link = _whose(now, job)
        more = {
            "body": job["error"] or "软件关掉时还没做完，做好的都在。",
            "link": link,
            "yes": "从中断处继续",
            "more": [{"key": "no", "text": "不用了"}],
        }
        yield _item(f"job:{job['id']}", "error", "error", "没做完", job["label"], card_id=card_id, **more)


def _whose(now: _Now, job: dict) -> tuple[str, str]:
    """这件活是哪张故事卡的（不是卡的为空）和点开去哪。"""
    owner_id = job["owner_id"].rpartition(":")[2]  # 重写阶段名称的那件小活写成「stages:卡 id」
    if owner_id == now.novel_id:
        return "", _WORLD
    if job["kind"] == volume_plan.KIND:
        return "", refs.volume_ref(owner_id)
    return owner_id, refs.card_ref(owner_id)


def _mend(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key == "yes":
        return {"job": now.service.resume_job(now.novel_id, _own_id(item))}
    now.service.jobs.dismiss(now.novel_id, _own_id(item))
    return {}


def _not_recorded(now: _Now) -> Iterator[dict]:
    """写完了、可是人物和设定的变化没记上的章。"""
    resumable = {
        x["detail"].get("chapter_id") for x in now.jobs if x["kind"] == write_chapter.KIND and x["state"] in _BROKE
    }
    busy = {x["owner_id"] for x in now.jobs if x["state"] in (job_store.RUNNING, job_store.WAITING)}
    with now.session() as s:
        cells = select(Chapter).where(Chapter.status == chapterstore.DONE, Chapter.update_error != "")
        found = [x for x in s.scalars(cells.order_by(Chapter.position)) if x.id not in resumable]
        order = Timeline(s) if found else None
        for x in found:
            if x.card_id in busy:
                continue
            no = order.shown({"id": x.id, "position": x.position})
            more = {
                "body": _lines(
                    "正文写好了，可是这一章里人物、设定的变化还没有记下来，后面的章会不知道。", x.update_error
                ),
                "link": refs.chapter_ref(x.id),
                "yes": "重试",
            }
            title = f"第 {no} 章的变化没记上"
            yield _item(f"update:{x.id}", "error", "error", "没做完", title, card_id=x.card_id, **more)


def _record_again(now: _Now, item: dict, reply: Reply) -> dict:
    return {"job": now.service.retry_chapter_update(now.novel_id, item["card_id"], _own_id(item))}


# ---- 推演、升级停下来问的 ----

_ABOUT = {
    "way": ("decision", "选择走向"),
    "new": ("decision", "新东西"),
    "issue": ("issue", "问题"),
    "ending": ("decision", "卷纲"),  # 升级为卷只问这一件
}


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


def _tell_asked(now: _Now, item: dict, reply: Reply) -> dict:
    card_id, ask_id = item["card_id"], _own_id(item)
    if now.service.jobs.holder(now.novel_id, card_id)["kind"] == promote.KIND:
        return {"job": promote.answer(now.service, now.novel_id, card_id, ask_id, reply.key, reply.text)}
    given = deduce.Answer(reply.key, reply.text, reply.reason, reply.picks)
    return {"job": deduce.answer(now.service, now.novel_id, card_id, ask_id, given)}


# ---- 开书问的 ----


def _opening_asks(now: _Now) -> Iterator[dict]:
    question = now.opening_form and now.opening_form["question"]
    if now.opening["fresh"]:
        yield _which_world("start")
    elif question and question["slot"] == BASE and question["options"][0]["id"].startswith("g:"):
        yield _which_world(question["ask_id"])
    elif question:
        more = {
            "options": asking.choices(question),
            "free_text": True,
            "skippable": True,
            "link": now.opening["about"],
            "more": _REST,
        }
        yield _item(f"open:{question['ask_id']}", "decision", "question", "开书", question["title"], **more)


def _which_world(ask_id: str) -> dict:
    """从模板库里挑一份，或从零开始。"""
    more = {"link": "template:", "yes": "用这份模板", "no": "从零开始"}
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
    step, slot = now.opening["step"], now.opening_form and now.opening_form["question"]["slot"]
    if ask_id == "start":
        ask_id = opening.start(novel_id)["question"]["question"]["ask_id"]
    opening.answer(novel_id, ask_id, **asking.picked(key, reply.text))
    return {"reask": slot} if step in CAN_CHANGE and slot else {}  # 以后还能回到这一问重选


# ---- 卷纲：建卷以后问的三件，过时了的几格 ----


def _volume_asks(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        found = volume_plan.questions(s)
    for x in found:
        if now.service.jobs.holder(now.novel_id, x["volume_id"]):
            continue
        shown = {"options": asking.choices(x), "free_text": True, "skippable": True, "more": _REST}
        more = {**shown, "link": refs.volume_ref(x["volume_id"])}
        yield _item(f"volume:{x['ask_id']}", "decision", "question", "卷纲", x["title"], **more)


def _tell_volume(now: _Now, item: dict, reply: Reply) -> dict:
    given = asking.picked(reply.key, reply.text)
    done = volume_plan.answer(now.service, now.novel_id, ids.id_of(item["link"]), _own_id(item), **given)
    return {"job": done["job"]} if done["job"] and done["job"]["state"] == job_store.RUNNING else {}


def _outdated(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        found = volume_plan.outdated(s)
    for x in found:
        if now.service.jobs.holder(now.novel_id, x["volume_id"]):
            continue
        body = f"{'、'.join(x['cells'])}。推这一卷的故事之前 AI 会自己重写，你写的不动。"
        title = f"{mdsections.volume_label(x['name'])}：卷纲有 {len(x['cells'])} 处过时了"
        more = {"body": body, "link": refs.volume_ref(x["volume_id"]), "yes": "现在重写", "no": "先放着"}
        yield _item(f"outdated:{x['volume_id']}", "tip", "confirm", "卷纲", title, **more)


def _tell_outdated(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key != "yes":
        return {}
    return {"job": volume_plan.resume(now.service, now.novel_id, _own_id(item))["job"]}


# ---- 阶段卡：展开好的草稿，阶段之间多出来的一件事，AI 重写过的名称和介绍 ----


def _drafts(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        found = stages.drafts(s)
    for x in found:
        if now.service.jobs.holder(now.novel_id, x["card_id"]):
            continue
        more = {
            "card_id": x["card_id"],
            "link": ids.make_ref("stage", x["stage_id"]),
            "body": x["premise"],
            "work": True,
            "details": [
                {"label": y["name"], "text": "\n".join(filter(None, [y["intro"], *y["steps"]]))} for y in x["stages"]
            ],
            "yes": "采纳",
        }
        title = f"梗概展开成了 {len(x['stages'])} 个阶段"
        yield _item(f"draft:{_mark(x['stages'])}", "decision", "proposal", "剧情草稿", title, **more)


def _tell_draft(now: _Now, item: dict, reply: Reply) -> dict:
    service, novel_id, stage_id = now.service, now.novel_id, ids.id_of(item["link"])
    if reply.key == "yes":
        return {"job": deduce.adopt(service, novel_id, stage_id, mode=reply.mode)}
    if reply.key == "own":  # 补一句，重来
        return {"job": stages.expand(service, novel_id, item["card_id"], stage_id=stage_id, wish=reply.text)}
    return {"change_id": stages.drop_draft(service, novel_id, stage_id)}


def _between(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        found = stages.questions(s)
    for x in found:
        if now.service.jobs.holder(now.novel_id, x["card_id"]):
            continue
        more = {k: x[k] for k in ("body", "link", "options", "card_id")}
        more |= {"skippable": True, "work": True}
        yield _item(f"between:{x['id']}", "decision", "question", "阶段之间", x["title"], **more)


def _tell_between(now: _Now, item: dict, reply: Reply) -> dict:
    key = stages.NOTE if reply.key == "skip" else reply.key
    if key not in (stages.STEP, stages.REPUSH, stages.NOTE):
        raise InvalidInput("请点一个选项")
    return stages.settle(now.service, now.novel_id, _own_id(item), key, mode=reply.mode)


def _rewritten(now: _Now) -> Iterator[dict]:
    with now.session() as s:
        found = stages.rewritten(s)
    for card_id, mine in found.items():
        things = [
            {"id": x["id"], "kind": "stage", "name": x["name"], "text": x["intro"], "link": f"stage:{x['id']}"}
            for x in mine
        ]
        more = {
            "card_id": card_id,
            "link": refs.card_ref(card_id),
            "groups": _grouped(things),
            "work": True,
            "yes": "就这样",
            "no": "先放着",
        }
        title = f"AI 重写了 {len(mine)} 张阶段卡的名称和介绍"
        yield _item(f"stages:{_mark(things)}", "tip", "batch", "阶段卡", title, **more)


def _tell_rewritten(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key != "yes":
        return {}
    listed = [x["id"] for group in item["groups"] for x in group["items"]]
    with now.deciding("确认了阶段卡") as change:
        for stage_id in listed:
            if reply.picks is None or stage_id in reply.picks:
                stages.confirm(now.service, now.novel_id, stage_id)
    return {"change_id": change.id}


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
    with now.deciding(f"{'采纳' if taken else '没要'}了故事卡{card_names.mark(item['card_id'])}") as change:
        if taken:
            cardstore.accept_card(now.service.root, now.novel_id, item["card_id"])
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
            "yes": "采纳",
            "talk": True,
        }
        mark = _mark([(x["id"], x["text"]) for x in mine])
        what = "改动" if all(x["revised"] for x in mine) else "新内容"
        yield _item(f"pending:{mark}", "new", "batch", "等你点头", f"{len(mine)} 样{what}，采纳吗？", **more)


def _tell_waiting(now: _Now, item: dict, reply: Reply) -> dict:
    listed = [x["id"] for group in item["groups"] for x in group["items"]]
    chosen = [x for x in listed if x not in reply.held and (reply.picks is None or x in reply.picks)]
    if not (chosen or reply.held) or reply.key not in ("yes", "no"):
        raise InvalidInput("请勾上要采纳的，或全部忽略")
    taken = reply.key == "yes"
    refused = (
        [x for x in listed if x not in [*chosen, *reply.held]] if taken else chosen
    )  # 没勾的就是不要，不再问第二遍
    after = _still_told(pending.written_on(now.service.root, now.novel_id, refused))
    with now.deciding(f"{'采纳了' if taken else '没要'} {len(chosen)} 样新内容") as change:
        if taken:
            pending.decide(now.service.root, now.novel_id, "accept", chosen)
        pending.decide(now.service.root, now.novel_id, "reject", refused)
    return {"change_id": change.id, "after": after}


def _still_told(chapters: list[tuple[int, str, str]]) -> dict | None:
    """不要的那几样，正文里已经写了：说出是哪几章，改不改由他。"""
    if not chapters:
        return None
    rows = [{"text": f"第 {no} 章，写到了{name}", "link": f"read:{chapter_id}"} for no, chapter_id, name in chapters]
    body = "设定已经照你说的退回去了，正文没有动。不对的地方，打开那一章写条意见，AI 就去改那一段。"
    title = f"有 {len(rows)} 章可能是照不要的内容写的"
    return {"kind": "waiting", "title": title, "body": body, "sections": [{"kind": "kept", "rows": rows}]}


# ---- 照意见改好的正文 ----


def _revised(now: _Now) -> Iterator[dict]:
    for found in now.reworks:
        result = found["result"]
        if not (edits := now.revised(found)):
            continue
        diff = [{"name": f"第 {x['no']} 章：{x['why']}", "before": x["before"], "after": x["after"]} for x in edits]
        more = {
            "card_id": found["card_id"],
            "link": refs.chapter_ref(result["edits"][0]["chapter_id"]),
            "body": _lines(*(f"有一处没改：{x['why']}" for x in result["stuck"])),
            "diff": diff,
            "work": True,
            "yes": "采用",
        }
        yield _item(f"rework:{found['id']}", "decision", "proposal", "改正文", f"照意见改好了 {len(diff)} 段", **more)


def _tell_revised(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key != "yes":
        return _let_go(now, item)
    service, novel_id, rework_id = now.service, now.novel_id, _own_id(item)
    service.ensure_card_free(novel_id, item["card_id"])
    found = next(x for x in now.reworks if x["id"] == rework_id)
    edits = [{**x, "value": x["after"]} for x in found["result"]["edits"]]
    changed = {(x["chapter_id"], x["index"]) for x in edits}
    with now.deciding(f"照意见改了正文的 {len(edits)} 段") as change:
        rework.put_paragraphs(service.root, novel_id, item["card_id"], edits)
        with now.session() as s:
            waiting = {x["id"] for x in issues.unsolved(s, item["card_id"])}
            for note in found["notes"]:
                if note.get("issue_id") in waiting and (note["chapter_id"], note["index"]) in changed:
                    issues.solve(s, note["issue_id"])
            reworks.drop(s, rework_id)  # 算在这次改动里：撤销采用，改好的这几段就又等他定
            if found["result"]["others"]:  # 别处对不上的还要他看
                left = {"edits": [], "others": found["result"]["others"], "stuck": []}
                reworks.keep(s, ids.new_id(s), item["card_id"], [], left)
    return {"change_id": change.id}


def _let_go(now: _Now, item: dict) -> dict:
    """他不要了，或定完了。能撤，撤了就又摆出来。"""
    with (
        now.deciding("没要改好的正文" if item["type"] == "proposal" else "别处的正文不跟着改") as change,
        now.session() as s,
    ):
        reworks.drop(s, _own_id(item))
    now.service.jobs.dismiss(now.novel_id, _own_id(item))
    return {"change_id": change.id}


def _disagreeing(now: _Now) -> Iterator[dict]:
    """改过那几段以后，别处因此对不上的。先定了那几段要不要，才轮到这些。"""
    for found in now.reworks:
        if found["result"]["edits"]:
            continue
        others = now.still_there(found["result"]["others"])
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
        card_id = found["card_id"]
        more = {"card_id": card_id, "groups": _grouped(places), "yes": "跟着改", "no": "不用改"}
        title = f"改了那几段以后，别处有 {len(places)} 段对不上"
        yield _item(f"others:{found['id']}", "new", "batch", "改正文", title, link=refs.card_ref(card_id), **more)


def _tell_disagreeing(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key != "yes":
        return _let_go(now, item)
    others = next(x["result"]["others"] for x in now.reworks if x["id"] == _own_id(item))
    chosen = [x for x in others if reply.picks is None or f"{x['chapter_id']}:{x['index']}" in reply.picks]
    if not chosen:
        raise InvalidInput("请勾上要跟着改的，或选不用改")
    job = rework.start(now.service, now.novel_id, item["card_id"], chosen)
    with now.session() as s:
        reworks.drop(s, _own_id(item))
    return {"job": job}


# ---- 查出的问题、建议 ----


_IGNORE = {"key": "ignore", "text": "忽略", "effect": "以后不再提"}
_OTHERS = [{"key": "line", "text": "留作悬念", "effect": "有意留着的谜才选它：放进线库，以后再揭开"}, _IGNORE]
_TITLES = {
    tiers.RAISE: "有人该升档了",
    tiers.DETAILS: "把他的细节补上",
    volume_step.LOOSE_START: "和前面可能接不上",
    mismatch.OTHERWISE: "没照打算写",
    mismatch.GONE: "记过的一处，原文改掉了",
    mismatch.UNTOLD: "有数目没写到",
}


def _issues(now: _Now) -> Iterator[dict]:
    running = [x["detail"] for x in now.jobs if x["kind"] == rework.KIND and x["state"] == job_store.RUNNING]
    in_hand = {
        note.get("issue_id") for x in (*running, *filter(now.revised, now.reworks)) for note in x["notes"]
    }  # 正在改的、改好了等他定的，不再摆一遍
    with now.session() as s:
        order, found = Timeline(s), issues.unsolved(s)
        number = route.step_numbers(s, list({x["card_id"] for x in found if x["step_id"]}))
        for x in found:
            card_id = x["card_id"] or ""
            if card_id in now.pushing or x["id"] in in_hand:
                continue
            place, link = "", refs.card_ref(card_id) if card_id else ""
            if x["step_id"]:
                place, link = f"第 {number[x['step_id']]} 步", f"step:{x['step_id']}"
            elif x["chapter_id"]:
                at = {"id": x["chapter_id"], "position": s.get(Chapter, x["chapter_id"]).position}
                place, link = f"第 {order.shown(at)} 章", refs.chapter_ref(x["chapter_id"])
            others = _OTHERS
            if x["kind"] == mismatch.OTHERWISE:
                fix = [
                    {"key": "fix", "text": "照正文改剧情", "effect": f"{place}改成正文写的那样，正文不动"},
                    {"key": "text", "text": "照剧情改正文", "effect": "只改这一段，改好先给你看"},
                ]
                others = [_IGNORE]
            elif x["kind"] == mismatch.GONE:
                fix = [{"key": "fix", "text": "不算了", "effect": "去掉这一处记录，后面的章不再照着它"}]
                others = [{"key": "ignore", "text": "还算数", "effect": "记录留着，以后不再提"}]
            elif x["kind"] == mismatch.UNTOLD:
                fix, others = [], [_IGNORE]
            elif x["step_id"]:
                text, effect = how_to_fix(place, x["suggestion"])
                fix = [{"key": "fix", "text": text, "effect": effect}]
            elif x["chapter_id"] and x["quote"]:
                fix = [{"key": "fix", "text": "解决", "effect": "只改这一段，改好先给你看"}]
            elif x["kind"] == tiers.RAISE:
                fix = [{"key": "raise", "text": f"升为{x['suggestion']}", "effect": "升完会提醒你把他的细节补上"}]
            else:
                fix = []
            said = x["suggestion"]
            if x["kind"] in (tiers.RAISE, tiers.DETAILS):
                place, link, said, others = "", x["about"][0], "", [_IGNORE]  # 留不成故事线
            kind, label, title = ("tip", "建议", "可以更好") if x["weak"] else ("issue", "问题", "有个问题")
            title = _TITLES.get(x["kind"], title)
            more = {
                "body": _lines(x["text"], x["quote"] and f"原文：「{x['quote']}」", said),
                "link": link,
                "options": [*fix, *others],
                "note": True,
            }
            yield _item(f"issue:{x['id']}", kind, "question", label, f"{place}{title}", card_id=card_id, **more)


def _tell_issue(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key not in [x["key"] for x in item["options"]]:
        raise InvalidInput("请点一个选项，想说的写在后面")
    service, novel_id, issue_id = now.service, now.novel_id, _own_id(item)
    if reply.key == "fix":
        return _fix_issue(service, novel_id, issue_id, mode=reply.mode, wish=reply.text)
    if reply.key == "text":
        return {"job": _fix_text(service, novel_id, issue_id, reply.text)}
    return {"change_id": deduce.settle_issue(service.root, novel_id, issue_id, reply.key, reply.text)}


def _fix_issue(service: "Service", novel_id: str, issue_id: str, *, mode: str, wish: str = "") -> dict:
    """作者点了「解决」，返回 {job} 或 {change_id}。剧情的毛病重推那一步，正文的毛病改那一段；
    正文没照打算写的，默认照正文改剧情；记录引的原文没了的，去掉那处记录。"""
    with novels.session(service.root, novel_id) as s:
        issue = issues.open_one(s, issue_id)
        kind, step_id, card_id = issue.kind, issue.step_id, issue.card_id
    if kind in mismatch.SETTLE:
        service.ensure_card_free(novel_id, card_id)
        return {"change_id": mismatch.settle(service.root, novel_id, issue_id)}
    if step_id:
        return {"job": deduce.solve(service, novel_id, issue_id, mode=mode, wish=wish)}
    return {"job": _fix_text(service, novel_id, issue_id, wish)}


def _fix_text(service: "Service", novel_id: str, issue_id: str, wish: str) -> dict:
    with novels.session(service.root, novel_id) as s:
        issue = issues.open_one(s, issue_id)
        card_id, chapter_id, quote, said = issue.card_id, issue.chapter_id, issue.quote, issue.text
        wish = _lines(said, issue.suggestion, wish)
    if not chapter_id or not quote:
        raise InvalidInput("这个问题说不出是哪一段，没法直接改")
    note = rework.note_on(service.root, novel_id, chapter_id, quote, wish)
    return rework.start(service, novel_id, card_id, [note | {"issue_id": issue_id}])


# 先后就是给作者看的先后：出错 → 等回答的 → 等点头的 → 问题
_SOURCES: dict[str, tuple[Callable, Callable]] = {
    "job": (_broken, _mend),
    "update": (_not_recorded, _record_again),
    "ask": (_asked, _tell_asked),
    "open": (_opening_asks, _tell_opening),
    "volume": (_volume_asks, _tell_volume),
    "between": (_between, _tell_between),
    "draft": (_drafts, _tell_draft),
    "blend": (_blended, _tell_blend),
    "plan": (_plans, _tell_plan),
    "card": (_cards, _tell_card),
    "rework": (_revised, _tell_revised),
    "pending": (_waiting, _tell_waiting),
    "others": (_disagreeing, _tell_disagreeing),
    "issue": (_issues, _tell_issue),
    "stages": (_rewritten, _tell_rewritten),
    "outdated": (_outdated, _tell_outdated),
}
