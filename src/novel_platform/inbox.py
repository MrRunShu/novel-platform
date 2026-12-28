"""待处理：等作者动手的每一件，一处算出来，页面和聊天看的是同一份、用同一种回答。

每次都从库里现算，不另存，所以处理过的、过时的下一次就不在了。形状见 _item，编号是「种类:它自己的编号」。
一种是 _SOURCES 里的一对函数：列出来，收回答。收到的回答先在现在的清单里找那一件，找不到就是已经处理过了。
"""

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from sqlalchemy import select

from novel_platform import asking, deduce, outline
from novel_platform.deduce import volume_step
from novel_platform.deduce.answers import how_to_fix
from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.outline import newcomers
from novel_platform.planning import promote, volume_plan
from novel_platform.storage import (
    card_names,
    cardstore,
    changes,
    chapterstore,
    deduction,
    drafts,
    ids,
    issues,
    mdsections,
    novels,
    page_edits,
    paragraphs,
    pending,
    refs,
    reviews,
    reworks,
    route,
    tiers,
)
from novel_platform.storage import jobs as job_store
from novel_platform.storage.changelog import ByHand
from novel_platform.storage.models import Card, Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.world import library
from novel_platform.world.blend import READY
from novel_platform.world.steps import BASE, CAN_CHANGE, SCRATCH, to_go_through
from novel_platform.writing import ending, mismatch, reviewing, rework, route_ideas, write_chapter
from novel_platform.writing.draft import GO_ON, UNFINISHED

if TYPE_CHECKING:
    from novel_platform.service import Service

_WORLD = "page:world"
_SNIPPET = 20
_TITLE_MAX = 40
_REST = [{"key": "rest", "text": "后面都你来"}]
SKIPPED = "跳过，由 AI 来定"
REVISE = "revise"
_GONE = "这件事已经处理过了，或刚刚又变了，请看现在的。"


@dataclass(frozen=True)
class Reply:
    """作者的回答：key 是 yes / no / own（自己写，字在 text）/ skip，或某个选项的 key。选了选项时 text 是附的一句话；
    revise 是照 text 改这一条意见，改完还是等他定，只有带 can_revise 的几件能用；
    reason 是不要的原因，picks 是批量里勾上的，held 是他写了意见、交给 AI 去改的，先不定。
    body、keep 只有 AI 起草的那几种用：改过的格子、挑的几条，和换一批时留着的几条，见 _tell_idea。
    后面几格只有开推卡用，steps 是推几步就停，stop_at 是推到哪件事就停。"""

    key: str
    text: str = ""
    reason: str = ""
    picks: list[str] | None = None
    held: list[str] = field(default_factory=list)
    body: dict = field(default_factory=dict)
    keep: list[dict] = field(default_factory=list)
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
    now = _Now(service, novel_id)
    item = next((x for x in _everything(now) if x["id"] == item_id), None)
    if item is None:
        if kind == "map":
            with now.session() as s, suppress(NotFound):
                route_ideas.find(s, rest)  # 收掉了的，它说得清为什么
        raise Conflict(_GONE)
    try:
        done = _SOURCES[kind][1](now, item, reply)
    except Conflict:
        raise
    except (InvalidInput, NotFound) as exc:
        if any(x["id"] == item_id for x in listing(service, novel_id)):
            raise
        raise Conflict(_GONE) from exc  # 另一个窗口刚抢先答了
    if reply.key == REVISE:  # 这一件还没定，不留「已处理」
        return done
    if item.get("review") and kind != "job":
        with now.session() as s:
            page_edits.decide(s, uuid.uuid4().hex, ids.make_ref(page_edits.REVIEW, item["review"]))
    after, said = done.pop("after", None), done.pop("said", None) or _said(item, reply)
    told = {"title": _recorded(now, item), "answer": said, "link": item.get("link"), **done}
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


def push(service: "Service", novel_id: str, card_id: str, reply: Reply) -> dict:
    """旧页面上的开推卡：不在清单里，回答也走 act。"""
    given = {"opening": reply.opening, "endpoint": reply.endpoint, "pace": reply.pace}
    now = deduce.look(service, novel_id, card_id)["aims"]
    aims = {k: v for k, v in given.items() if v and v != now[k]}  # 没改的不算作者定过
    far = {"steps": reply.steps, "until": reply.stop_at.strip()}
    return {"job": deduce.start(service, novel_id, card_id, mode=reply.mode, aims=aims, **far)}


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

    @cached_property
    def opinions(self) -> dict[str, dict]:
        """审出来的意见 {问题 id: {review_id, chapters, affects, revised}}。"""
        with self.session() as s:
            return reviews.opinions(s)

    def being_revised(self, item_id: str) -> str:
        """正在照他的话改、或正在合成一章的这一件，在干什么；没有是空串。"""
        mine = (x for x in self.jobs if x["kind"] in (reviewing.OPINION, reviewing.MERGE))
        return next(
            (x["label"] for x in mine if x["state"] == job_store.RUNNING and x["detail"]["item"] == item_id), ""
        )

    def still_there(self, places: list[dict]) -> list[dict]:
        """这几段里正文没再动过的，每项多一格 no 第几章；章删了、那一段改了，照着旧样子得来的结果就用不上了。"""
        with self.session() as s:
            wanted = select(Chapter.id, Chapter.position).where(Chapter.id.in_({x["chapter_id"] for x in places}))
            order = Timeline(s)
            number = {i: order.shown({"id": i, "position": at}) for i, at in s.execute(wanted)}
        root, novel_id = self.service.root, self.novel_id
        text = {}
        for i in number:
            with suppress(NotFound):  # 正好这时候删了
                text[i] = paragraphs.split(chapterstore.read_chapter(root, novel_id, i)["body"])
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

    def deciding(self, summary: str, by_hand: ByHand | None = None):
        """作者点头或不要，算他的一次改动。"""
        return changes.recording(self.service.root, self.novel_id, who="user", summary=summary, by_hand=by_hand)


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
        "redo": "重来",
        "turn": "换一个转折点",
        "end": "这个阶段到这里结束",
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


def _broken(now: _Now) -> Iterator[dict]:
    for job in now.jobs:
        if job["state"] not in job_store.BROKE or job["kind"] == write_chapter.UPDATE:  # 补更新断了的，见 _not_recorded
            continue
        card_id, link = _whose(now, job)
        more = {
            "body": job["error"] or "软件关掉时还没做完，做好的都在。",
            "link": link,
            "yes": "从中断处继续",
            "more": [{"key": "no", "text": "不用了"}],
            "review": job["detail"]["review_id"] if job["kind"] == reviewing.KIND else "",
        }
        yield _item(f"job:{job['id']}", "error", "error", "没做完", job["label"], card_id=card_id, **more)


def _whose(now: _Now, job: dict) -> tuple[str, str]:
    """这件活是哪张故事卡的（不是卡的为空）和点开去哪。"""
    # 不占着卡的活在卡 id 前面加了一截：重写阶段名称是「stages:」，审核是「review:」
    owner_id = job["owner_id"].rpartition(":")[2]
    if owner_id == now.novel_id:
        return "", _WORLD
    if job["kind"] == volume_plan.KIND:
        return "", refs.volume_ref(owner_id)
    return owner_id, refs.card_ref(owner_id)


def _mend(now: _Now, item: dict, reply: Reply) -> dict:
    if reply.key == "yes":
        return {"job": now.service.resume_job(now.novel_id, _own_id(item))}
    job = now.service.jobs.read(now.novel_id, _own_id(item))
    if job and job["kind"] == reviewing.KIND:
        reviewing.give_up(now.service, now.novel_id, job)
    now.service.jobs.dismiss(now.novel_id, _own_id(item))
    return {}


def _not_recorded(now: _Now) -> Iterator[dict]:
    """写完了、可是人物和设定的变化没记上的章。作者自己按了停的，不算出错。"""
    resumable = {
        x["detail"].get("chapter_id")
        for x in now.jobs
        if x["kind"] == write_chapter.KIND and x["state"] in job_store.BROKE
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
            stopped = x.update_error == UNFINISHED
            skip = "不记也行，只是后面的章不知道这一章变了什么，要紧的得你自己补上。"
            more = {
                "card_id": x.card_id,
                "body": skip if stopped else _lines(f"正文写好了，没记上的原因：{x.update_error}", skip),
                "link": refs.chapter_ref(x.id),
                "yes": GO_ON if stopped else "重试",
                "no": "不记了，接着往下",
            }
            if stopped:
                title = f"第 {no} 章停下了，还差记变化"
                yield _item(f"update:{x.id}", "decision", "confirm", "停下了", title, **more)
            else:
                yield _item(f"update:{x.id}", "error", "error", "没做完", f"第 {no} 章的变化没记上", **more)


def _record_again(now: _Now, item: dict, reply: Reply) -> dict:
    """yes 再记一次；no 是不记了：去掉没做完的标记，好接着往下定。"""
    if reply.key == "no":
        return {"change_id": write_chapter.skip_update(now.service, now.novel_id, item["card_id"], _own_id(item))}
    if reply.key != "yes":
        raise InvalidInput("这一件只能接着做，或不记了")
    stopped = (x for x in now.jobs if x["kind"] == write_chapter.KIND and x["state"] == job_store.STOPPED)
    if job := next((x for x in stopped if x["detail"].get("chapter_id") == _own_id(item)), None):
        return {"job": now.service.resume_job(now.novel_id, job["id"])}  # 后面还有要连读的、要写的，一起接上
    return {"job": now.service.retry_chapter_update(now.novel_id, item["card_id"], _own_id(item))}


# ---- 升级停下来问的；处理问题要重推一步的、旧页面开的推演也会来问 ----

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


# ---- AI 起草、等他定的：阶段卡、这一章写什么、转折点、开写前先给看的那段话 ----


_IDEAS = {  # 草稿的种类 -> (画哪种卡, 标签, 点头的按钮)
    drafts.STAGE: ("stage_card", "阶段卡", "就这样定"),
    drafts.CHAPTER: ("chapter_ideas", "定这一章", "下一步"),
    drafts.TURN: ("turning_point", "转折点", "下一步"),
    drafts.BRIEF: ("chapter_brief", "定这一章", "开始写"),
}


def _ideas(now: _Now) -> Iterator[dict]:
    """draft 是这份草稿的全部，形状见 outline.shown；stale 是写好以后它的材料又改过。卡上正干着活时照样摆着，busy 是在干什么：这时答不了，要等它做完或先停掉。"""
    with now.session() as s:
        found = [(x["card_id"], outline.shown(s, x)) for x in drafts.waiting(s)]
    for card_id, draft in found:
        card_type, label, yes = _IDEAS[draft["kind"]]
        held = now.service.jobs.holder(now.novel_id, card_id)
        more = {"card_id": card_id, "link": refs.card_ref(card_id), "draft": draft, "yes": yes, "no": "先不定"}
        more["busy"] = held["label"] if held else ""
        if what := draft.pop("stale"):
            more["stale"] = {"what": what, "text": f"{'、'.join(what)}改过了，这一份是照旧的写的"}
        yield _item(f"idea:{draft['id']}", "decision", card_type, label, _idea_title(draft), **more)


def _idea_title(draft: dict) -> str:
    if draft["kind"] == drafts.CHAPTER:
        return f"第 {draft['no']} 章写什么？"
    if draft["kind"] == drafts.TURN:
        return f"第 {draft['no']} 章写到转折点，怎么选？"
    if draft["kind"] == drafts.BRIEF:
        return f"第 {draft['no']} 章这样写，行吗？"
    if draft["stage"]:
        return f"给「{draft['stage']['name'] or '这个阶段'}」加一个转折点"
    return f"第 {draft['no']} 个阶段这样写，行吗？"


def _tell_idea(now: _Now, item: dict, reply: Reply) -> dict:
    """yes 定下（body 是他改过的格子、挑的几条，形状见 outline.settle）；redo 照 text 重来，keep 是留着的几条；redo、turn 的 body 是他改过、还没提交的，text 空着是照现在的重写；
    turn 只换阶段卡上的转折点；end 是这个阶段到这里结束；no 是丢掉，退回到上一步。"""
    service, novel_id, card_id, draft = now.service, now.novel_id, item["card_id"], item["draft"]
    service.ensure_card_free(novel_id, card_id)
    if reply.key == "yes":
        return outline.settle(service, novel_id, draft["id"], reply.body)
    if reply.key == "redo":
        with outline.same_skills(service, novel_id, draft["id"]):
            return {"job": outline.draft(service, novel_id, card_id, draft["kind"], reply.text, reply.keep, reply.body)}
    if reply.key == "turn" and draft["kind"] == drafts.STAGE:
        with outline.same_skills(service, novel_id, draft["id"]):
            job = outline.another_turn(service, novel_id, draft_id=draft["id"], wish=reply.text, edits=reply.body)
        return {"job": job}
    if reply.key == "end" and draft["stage"]:
        return ending.end_stage(service, novel_id, draft["stage"]["id"])
    if reply.key != "no":
        raise InvalidInput("这张卡上没有这个选项")
    outline.drop(service, novel_id, draft["id"])
    return {}


# ---- 故事里写到、书里还没有的人和东西 ----


def _newcomers(now: _Now) -> Iterator[dict]:
    """things 是等他定的几样，形状见 storage/newcomers；factions 是归属能挑的势力；parked 是他说过先放着的。"""
    with now.session() as s:
        found = newcomers.shown(s)
    for x in found:
        card_id, things = x["card_id"], x["things"]
        places = list(dict.fromkeys(y["from"] for y in things))
        title = f"{places[0] if len(places) == 1 else '故事'}里有 {len(things)} 样书里还没有的"
        more = {"things": things, "factions": x["factions"], "parked": x["parked"], "yes": "就这样", "no": "先放着"}
        yield _item(
            f"new:{card_id}",
            "decision",
            "newcomers",
            "新内容",
            title,
            card_id=card_id,
            link=refs.card_ref(card_id),
            **more,
        )


def _tell_newcomers(now: _Now, item: dict, reply: Reply) -> dict:
    """yes 定下（body.things 每样是建、先记名字还是这次不用，没写进来的算不用）；no 先放着。头一张阶段卡接着起草。"""
    card_id = item["card_id"]
    if reply.key == "no":
        return newcomers.put_off(now.service, now.novel_id, card_id)
    if reply.key != "yes":
        raise InvalidInput("这张卡上没有这个选项")
    with now.deciding("建了故事里的新内容") as change:
        with now.session() as s:
            made = newcomers.settle(s, card_id, reply.body)
        change.summary = f"建了{'、'.join(made)}" if made else "故事里的新内容，这次都不用"
    done = {"change_id": change.id} if made else {}
    return done | {"said": change.summary} | newcomers.go_on(now.service, now.novel_id, card_id)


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
        slowly = to_go_through(s) if found else set()
    if _opening_goes_on(now):  # 开书最后会问「整套这样定可以吗」，走到那之前不先一条条摆出来
        found = [x for x in found if x["card_id"]]
    for card_id in dict.fromkeys(x["card_id"] for x in found):
        mine = [x for x in found if x["card_id"] == card_id]
        more = {
            "card_id": card_id,
            "link": refs.card_ref(card_id) if card_id else _WORLD,
            "groups": _grouped(mine),
            "yes": "采纳",
            "talk": True,
            # 有他说过要逐条确认的：别主动摆出来让他一点就全收下
            "one_by_one": any(i in slowly for x in mine for i in x["id"].partition(".")[0].split("+")),
        }
        mark = _mark([(x["id"], x["text"]) for x in mine])
        what = "改动" if all(x["revised"] for x in mine) else "新内容"
        yield _item(f"pending:{mark}", "new", "batch", "等你点头", f"{len(mine)} 样{what}，采纳吗？", **more)


def opening_goes_on(service: "Service", novel_id: str) -> bool:
    """开书自己会接着往下问、往下做。"""
    return _opening_goes_on(_Now(service, novel_id))


def _opening_goes_on(now: _Now) -> bool:
    """开书没走完，也没停下。一件活刚做完、下一件还没接上的那一瞬间也算：不然新设定会冒出来又收回去。"""
    form, job = now.opening["question"], now.opening["job"]
    if not now.opening["step"] or (form and form["paused"]):
        return False
    return bool(form) or (job is not None and job["state"] not in job_store.UNFINISHED)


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
    by_hand = page_edits.decided(page_edits.SETTINGS)
    with now.deciding(f"{'采纳了' if taken else '没要'} {len(chosen)} 样新内容", by_hand) as change:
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
        numbers = {x["chapter_id"]: x["no"] for x in edits}
        more = {
            "edits": [{"id": _place_id(x), **x} for x in edits],
            "stuck": [{**x, "no": numbers.get(x["chapter_id"], 0)} for x in result["stuck"]],
            "opinions": [{k: x[k] for k in ("chapter_id", "index", "text")} for x in found["notes"]],
            "busy": _redoing(now, found["id"]),
            "card_id": found["card_id"],
            "link": refs.chapter_ref(result["edits"][0]["chapter_id"]),
            "body": _lines(*(f"有一处没改：{x['why']}" for x in result["stuck"])),
            "diff": diff,
            "work": True,
            "review": next((o["review_id"] for n in found["notes"] if (o := now.opinions.get(n.get("issue_id")))), ""),
            "yes": "采用",
            "no": "保留原文",
        }
        yield _item(f"rework:{found['id']}", "decision", "proposal", "改正文", f"照意见改好了 {len(diff)} 段", **more)


def _place_id(edit: dict) -> str:
    return f"{edit['chapter_id']}:{edit['index']}"


def _redoing(now: _Now, rework_id: str) -> str:
    """他对这一份又说了一句，正在重新改；没有是空串。"""
    mine = (x for x in now.jobs if x["kind"] == rework.KIND and x["state"] == job_store.RUNNING)
    return next((x["label"] for x in mine if x["detail"].get("again") == rework_id), "")


def _tell_revised(now: _Now, item: dict, reply: Reply) -> dict:
    """yes 采用勾上的几处（picks，不给是全部）；redo 照 text 重新改，改好以前这一份还在；no 保留原文。"""
    _not_busy(item)
    service, novel_id, rework_id = now.service, now.novel_id, _own_id(item)
    found = next(x for x in now.reworks if x["id"] == rework_id)
    if reply.key == "redo":
        return {"job": rework.redo(service, novel_id, found, reply.text)}
    if reply.key != "yes":
        return _let_go(now, item)
    service.ensure_card_free(novel_id, item["card_id"])
    chosen = [x for x in found["result"]["edits"] if reply.picks is None or _place_id(x) in reply.picks]
    if not chosen:
        raise InvalidInput("请勾上要采用的，一处都不要就点「保留原文」")
    edits = [{**x, "value": x["after"]} for x in chosen]
    changed = {(x["chapter_id"], x["index"]) for x in edits}
    with now.deciding(f"照意见改了正文的 {len(edits)} 段") as change:
        rework.put_paragraphs(service.root, novel_id, item["card_id"], edits)
        with now.session() as s:
            waiting = {x["id"] for x in issues.unsolved(s, item["card_id"])}
            for note in found["notes"]:
                done = note["index"] is None or (note["chapter_id"], note["index"]) in changed
                if note.get("issue_id") in waiting and done:
                    issues.solve(s, note["issue_id"])
                    waiting.discard(note["issue_id"])  # 一条意见可能动了几章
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
_OTHERS = [{"key": "line", "text": "留作故事线", "effect": "有意留着的谜才选它：放进线库，以后再揭开"}, _IGNORE]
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
        order, found, opinions = Timeline(s), issues.unsolved(s), reviews.opinions(s)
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
            others, mine = _OTHERS, opinions.get(x["id"])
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
            elif x["chapter_id"] and mine:
                told = "、".join(str(y["no"]) for y in _numbered(s, order, mine["chapters"]))
                fix = (
                    [{"key": "fix", "text": "解决", "effect": f"会改第 {told} 章里的几段，改好先给你看"}]
                    if told
                    else []
                )
            elif x["kind"] == tiers.RAISE:
                fix = [{"key": "raise", "text": f"升为{x['suggestion']}", "effect": "升完会提醒你把他的细节补上"}]
            else:
                fix = []
            said = x["suggestion"]
            if x["kind"] in (tiers.RAISE, tiers.DETAILS):
                place, link, said, others = "", x["about"][0], "", [_IGNORE]  # 留不成故事线
            kind, label = ("tip", "建议") if x["weak"] else ("issue", "问题")
            if x["kind"] in _TITLES:
                title, text = f"{place}{_TITLES[x['kind']]}", x["text"]
            else:  # 标题就是那句话；放得下的，下面不再说一遍
                title = "：".join(filter(None, [place, _shortened(x["text"])]))
                text = "" if title.endswith(x["text"]) else x["text"]
            more = {
                "titled": not text,  # 真：哪里不对已经写在标题里，body 从原文、改法写起
                "body": _lines(text, x["quote"] and f"原文：「{x['quote']}」", said),
                "link": link,
                "options": [*fix, *others],
                "note": True,
            }
            if mine:
                more |= {"review": mine["review_id"], "can_revise": True, "revised": mine["revised"]}
                more["failed"] = mine.get("failed", "")
                more |= {"affects": _numbered(s, order, mine["affects"]), "busy": now.being_revised(f"issue:{x['id']}")}
            yield _item(f"issue:{x['id']}", kind, "question", label, title, card_id=card_id, **more)


def _shortened(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _TITLE_MAX else f"{line[:_TITLE_MAX]}……"


def _numbered(s, order: Timeline, chapter_ids: list[str]) -> list[dict]:
    """[{chapter_id, no 第几章, title}]，删掉了的不在内。"""
    rows = [row for i in chapter_ids if (row := s.get(Chapter, i))]
    return [
        {"chapter_id": x.id, "no": order.shown({"id": x.id, "position": x.position}), "title": x.title} for x in rows
    ]


def _revise(now: _Now, item: dict, reply: Reply) -> dict:
    if not item.get("can_revise"):
        raise InvalidInput("这一件不能这样改")
    return {"job": reviewing.revise(now.service, now.novel_id, item["card_id"], item["id"], reply.text)}


def _not_busy(item: dict) -> None:
    if item.get("busy"):
        raise InvalidInput(f"正在{item['busy']}，等它做完再定")


def _tell_issue(now: _Now, item: dict, reply: Reply) -> dict:
    _not_busy(item)
    if reply.key == REVISE:
        return _revise(now, item, reply)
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
        wish, mine = _lines(said, issue.suggestion, wish), reviews.opinions(s).get(issue_id)
        chapters = [i for i in mine["chapters"] if s.get(Chapter, i)] if mine else []
    if not quote and chapters:  # 说的是一整章：改哪几段由 AI 挑
        blank = {"index": None, "before": "", "text": wish, "issue_id": issue_id}
        return rework.start(service, novel_id, card_id, [{"chapter_id": i, **blank} for i in chapters])
    if not chapter_id or not quote:
        raise InvalidInput("这个问题说不出是哪一段，没法直接改")
    note = rework.note_on(service.root, novel_id, chapter_id, quote, wish)
    return rework.start(service, novel_id, card_id, [note | {"issue_id": issue_id}])


# ---- 审核提议改图的 ----


_FOREVER = "删除后无法恢复"


def _route_ideas(now: _Now) -> Iterator[dict]:
    """idea 是怎么改图，给图上画虚线用；warn 是采纳前要让他看到的，不能撤的写明。"""
    with now.session() as s:
        order = Timeline(s)
        for x in route_ideas.waiting(s):
            about = _numbered(s, order, x["chapter_ids"] or [x["chapter_id"]])
            names = "、".join(str(y["no"]) for y in about)
            title, effect, warn = {
                route_ideas.ADD: (f"第 {names} 章后面加一章：{x['what']}", "加上以后，下一步就是先写这一章", ""),
                route_ideas.DROP: (f"删掉第 {names} 章「{about[0]['title']}」", "这一章连正文一起删掉", _FOREVER),
                route_ideas.MERGE: (
                    f"第 {names} 章合成一章",
                    "换上合好的这一章" if x["merged"] else "先写出合好的一章给你看，这时书还没动",
                    f"换上以后，原来的 {len(about)} 章就没了，{_FOREVER}",
                ),
                route_ideas.TURN: (f"第 {names} 章立一个转折点：{x['choice']}", "图上改，正文要重写这一章才跟着变", ""),
            }[x["op"]]
            text = "换成这一章" if x["merged"] else "采纳"
            cells = ("op", "what", "kinds", "choice", "effect")
            merged = {k: x["merged"][k] for k in ("title", "body")} if x["merged"] else None
            item_id, affects = f"map:{x['id']}", _numbered(s, order, x["affects"])
            more = {
                "body": _lines(x["text"], x["how"]),
                "link": refs.chapter_ref(about[0]["chapter_id"]),
                "options": [{"key": "yes", "text": text, "effect": effect}, _IGNORE],
                "idea": {**{k: x[k] for k in cells}, "chapters": about, "merged": merged},
                "affects": affects,
                "warn": _lines(warn, affects and f"会影响第 {'、'.join(str(y['no']) for y in affects)} 章"),
                "review": x["review_id"],
                "can_revise": True,
                "revised": x["revised"],
                "busy": now.being_revised(item_id),
            }
            yield _item(item_id, "tip", "question", "建议", title, card_id=x["card_id"], **more)


def _tell_route_idea(now: _Now, item: dict, reply: Reply) -> dict:
    """yes 采纳；几章合成一章的头一次 yes 是先合好给他看，还没定。"""
    _not_busy(item)
    if reply.key == REVISE:
        return _revise(now, item, reply)
    with now.session() as s:
        idea = route_ideas.find(s, _own_id(item))
    if reply.key == "ignore":
        with now.session() as s:
            route_ideas.change(s, idea, state=route_ideas.IGNORED)
        return {}
    if reply.key != "yes":
        raise InvalidInput("请点采纳或忽略")
    if idea["op"] == route_ideas.MERGE and not idea["merged"]:
        return {"job": reviewing.merge(now.service, now.novel_id, idea), "said": "先合好给我看"}
    return route_ideas.take(now.service, now.novel_id, idea)


# 先后就是给作者看的先后：出错 → 等回答的 → 等点头的 → 问题
_SOURCES: dict[str, tuple[Callable, Callable]] = {
    "job": (_broken, _mend),
    "update": (_not_recorded, _record_again),
    "ask": (_asked, _tell_asked),
    "open": (_opening_asks, _tell_opening),
    "volume": (_volume_asks, _tell_volume),
    "new": (_newcomers, _tell_newcomers),
    "idea": (_ideas, _tell_idea),
    "blend": (_blended, _tell_blend),
    "card": (_cards, _tell_card),
    "rework": (_revised, _tell_revised),
    "pending": (_waiting, _tell_waiting),
    "others": (_disagreeing, _tell_disagreeing),
    "issue": (_issues, _tell_issue),
    "map": (_route_ideas, _tell_route_idea),
    "outdated": (_outdated, _tell_outdated),
}
