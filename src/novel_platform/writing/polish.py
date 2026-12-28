"""查和改：查出毛病，AI 自己改，改完再查。一章写完查一次，最多改两轮；写完一段、写完整张卡回头审一次，最多改三轮。

几层只是看的东西不同，改法是同一套。改不好的、非动剧情不可的，记进问题表等作者定；完全不问时照现在这样留着，写进交代。
每改一轮存一次，记在章的写章过程里（chapterstore.NEW_WORK 的 rounds），断了从下一轮接着来。
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from sqlalchemy.orm import Session

from novel_platform import recall
from novel_platform.errors import AgentOutputError, LLMError, NotFound
from novel_platform.llm.models import Task
from novel_platform.storage import authors, chapterstore, issues, mdsections, novels, paragraphs, refs, reviews
from novel_platform.storage.mdsections import bare
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills.offer import Offer
from novel_platform.writing import bundle, check, recall_ask, review, route_ideas
from novel_platform.writing.desk import Desk
from novel_platform.writing.facts import Facts
from novel_platform.writing.revise import Revision, revise

_ROUNDS = 2  # 每章那一档最多改几轮
REVIEW_ROUNDS = 3  # 审核最多改几轮
CHAPTER, STAGE, CARD = "chapter", "stage", "card"  # 查的是哪一层
_LEFT = {CHAPTER: "chapter_flaw", STAGE: "stage_flaw", CARD: "card_flaw"}  # 留给作者的问题在问题表里的种类
_log = logging.getLogger(__name__)


def polish_chapter(desk: Desk, chapter_id: str) -> list[str]:
    """刚写好的一章。返回要写进交代的话。"""
    material = desk.material(chapter_id)
    seen = material.text("settings", "roster", "recalled", "previous", "story", "thought", "idea")
    before = bundle.previous(desk.root, desk.novel_id, chapter_id)
    written = chapterstore.read_card_chapter(*desk.at, chapter_id)["body"]
    asked = recall_ask.questions(desk, material, written)
    recalled = recall.find(desk.root, desk.novel_id, chapter_id, asked)  # 改几轮都用这一份：改的只是几句话
    earlier = chapterstore.read_card_chapters(*desk.at, before_id=chapter_id)

    rounds = [x for x in chapterstore.read_work(*desk.at, chapter_id)["rounds"] if x["scope"] == CHAPTER]
    seen_so_far, looked = [y for x in rounds for y in x["problems"]], bool(rounds)

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        nonlocal looked
        body = bodies[chapter_id]
        found = check.chapter_problems(
            desk.model(Task.REVIEW),
            Facts(*desk.at, chapter_id, body),
            body,
            recalled=recalled,
            previous=before,
            earlier=[x["summary"] for x in earlier if x["summary"]],
            end_state=material.end_state,
            seen=seen,
            offer=offer,
        )
        looked = True
        seen_so_far.extend(found)
        return found

    left = _polish(desk, CHAPTER, [chapter_id], look, done=len(rounds), stuck=[y for x in rounds for y in x["stuck"]])
    checks = check.tally(seen_so_far, left, looked=looked, has_stop=bool(material.end_state))
    with desk.job.saving():
        done = {**_work(desk, chapter_id), "checked": True, "checks": checks}
        chapterstore.update_chapter(*desk.at, chapter_id, {"work": done})
        return _leave(desk, CHAPTER, [chapter_id], left)


@dataclass
class Span:
    """一次审核要看的几章。drafts 是开审时各章是哪一稿 {章 id: 写它的那次改动}：审到一半重写了、删了的，就不再碰。done 是断掉以前改过几轮。"""

    review_id: str
    drafts: dict[str, str | None]
    done: int = 0

    def chapters(self, desk: Desk) -> list[dict]:
        """还能审的：还在，写完了，变化没有等着记的，还是开审时那一稿。形状见 review.finished_chapters。"""
        found = [x for x in review.finished_chapters(*desk.at) if x["id"] in self.drafts and not x["update_error"]]
        with novels.session(desk.root, desk.novel_id) as s:
            now = reviews.drafts_now(s, [x["id"] for x in found])
        return [x for x in found if now[x["id"]] == self.drafts[x["id"]]]


def polish_span(desk: Desk, span: Span) -> list[str]:
    """审一段。要作者定的几条只取头一遍看出来的，看完就存：后面几轮只改字，剧情没变，再提只会多出差不多的。"""

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        chapters = [x for x in review.finished_chapters(*desk.at) if x["id"] in bodies]
        found = review.span_problems(desk.model(Task.REVIEW), *desk.at, chapters, bodies, offer)
        if not desk.job.detail().get("told"):
            with desk.job.saving(told=True, dropped=found.dropped), novels.session(desk.root, desk.novel_id) as s:
                alive = {x["id"] for x in span.chapters(desk)}  # 它想的这段时间里删了、重写了的不算
                about = [(x, {x["chapter_id"], *(x["idea"] or {}).get("chapter_ids", ())}) for x in found.opinions]
                _keep_opinions(s, span.review_id, [x for x, where in about if where <= alive])
        return found.flaws

    left = _polish(desk, STAGE, list(span.drafts), look, span=span)
    with desk.job.saving():
        left = [x for x in left if _touchable(desk, span, x["chapter_id"])]
        return _leave(desk, STAGE, list(span.drafts), left, span.review_id)


def _keep_opinions(s: Session, review_id: str, found: list[dict]) -> None:
    """能画成图的四种存成改图的提议，别的记进问题表。已经有一样的、作者不要过的不再记。"""
    known = reviews.opinions(s)
    for x in found:
        if (idea := x["idea"]) and (
            idea["op"] != route_ideas.TURN
            or route_ideas.main_step(s, reviews.read(s, review_id)["card_id"], idea["chapter_id"])
        ):
            route_ideas.put(s, review_id, idea["chapter_id"], x["text"], x["how"], x["affects"], idea)
            continue
        issue_id = issues.add(s, reviews.OPINION, x["text"], chapter_id=x["chapter_id"], suggestion=x["how"])
        if issue_id and issue_id not in known:
            one = {"issue_id": issue_id, "chapters": [x["chapter_id"]], "affects": x["affects"], "revised": False}
            known[issue_id] = one
            reviews.put(s, review_id, opinions=[*reviews.read(s, review_id)["opinions"], one])


def polish_card(desk: Desk, span: Span) -> list[str]:
    """整张卡写完了：读者会在哪里出戏、缺了什么前提、哪里可以更精彩；顺带看伏笔收了没有、谁该升档。"""
    raised: list[dict] = []

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        nonlocal raised
        chapters = [x for x in review.finished_chapters(*desk.at) if x["id"] in bodies]
        problems, raised = review.card_problems(desk.model(Task.REVIEW), *desk.at, chapters, bodies, offer)
        return problems

    left = _polish(desk, CARD, list(span.drafts), look, span=span)
    with desk.job.saving():
        left = [x for x in left if _touchable(desk, span, x["chapter_id"])]
        notes = _leave(desk, CARD, list(span.drafts), left, span.review_id)
        return notes + review.wrap_up(*desk.at, raised, auto=desk.auto)


def _polish(
    desk: Desk,
    scope: str,
    chapter_ids: list[str],
    look: Callable[[dict[str, str], Offer], list[dict]],
    *,
    done: int = 0,
    stuck: list[dict] = (),
    span: Span | None = None,
) -> list[dict]:
    """查一遍、改一轮，直到没有毛病、改不动了、或改满几轮；返回剩下的毛病。look 收 {章 id: 正文} 和带着的 Skill。
    done 是已经改过几轮，stuck 是以前几轮说改不了的。模型的回复怎么问都不合格时，这一层就查到这里，不挡后面的事。
    span 是审核才给：它不占着卡，每一轮、每次存之前都重新看一遍哪几章还能碰。"""
    done, most = (span.done, REVIEW_ROUNDS) if span else (done, _ROUNDS)
    given_up = {bare(x["quote"]) for x in stuck}
    left: list[dict] = []
    looked = False
    while True:
        desk.job.progress("checking", scope=scope, round=done)
        if span:
            bodies = {x["id"]: x["body"] for x in span.chapters(desk)}
        else:
            bodies = {i: chapterstore.read_chapter(desk.root, desk.novel_id, i)["body"] for i in chapter_ids}
        if not bodies:
            return []
        offer = desk.offer()
        try:
            left = look(bodies, offer)
            looked = True
        except AgentOutputError:
            _log.warning("检查没有得到能用的回复", exc_info=True)
            if span and not looked:  # 一遍都没看成，不能算审过了
                raise LLMError("AI 这次的回复读不出来，没有审成，请重试") from None
            return [x for x in left if bare(x["quote"]) in given_up]
        _note_checked(desk, scope, chapter_ids, offer.used, span)
        todo = [x for x in left if bare(x["quote"]) not in given_up or not x["quote"]]
        if not todo or done >= most:
            return left
        done += 1
        desk.job.progress("revising")
        changed = [_revise_one(desk, scope, i, mine, done, span) for i in bodies if (mine := _of(todo, i))]
        given_up |= {bare(x["quote"]) for each in changed for x in each["stuck"]}
        if not any(each["edits"] for each in changed):
            return left


def _note_checked(desk: Desk, scope: str, chapter_ids: list[str], used: list[str], span: Span | None) -> None:
    """检查用上了哪几个 Skill，查完马上记在看过的每一章上：没查出毛病的不会有 rounds，等改完再记就漏了。"""
    if not used:
        return
    if span:
        _note_skills(desk, span, used)
    with desk.job.saving():
        still = [x["id"] for x in span.chapters(desk)] if span else chapter_ids  # 查的这段时间里删了、重写了的不记
        for chapter_id in still:
            work = _work(desk, chapter_id)
            before = work["check_skills"].get(scope, [])
            noted = {**work["check_skills"], scope: list(dict.fromkeys([*before, *used]))}
            chapterstore.update_chapter(*desk.at, chapter_id, {"work": {**work, "check_skills": noted}})


def _note_skills(desk: Desk, span: Span, used: list[str]) -> None:
    with desk.job.saving(), novels.session(desk.root, desk.novel_id) as s:
        before = reviews.read(s, span.review_id)["skills"]
        reviews.put(s, span.review_id, skills=list(dict.fromkeys([*before, *used])))


def _of(problems: list[dict], chapter_id: str) -> list[dict]:
    return [x for x in problems if x["chapter_id"] == chapter_id]


_NOTHING = {"edits": [], "stuck": []}


def _revise_one(desk: Desk, scope: str, chapter_id: str, problems: list[dict], done: int, span: Span | None) -> dict:
    """改一章里的几处，存盘，记一笔。返回记下的这一轮；审核时这一章已经碰不得了，什么都不记。"""
    if span:
        desk.job.progress(at=chapter_id)
        if not _touchable(desk, span, chapter_id):
            return _NOTHING
    chapter = chapterstore.read_chapter(desk.root, desk.novel_id, chapter_id)
    who = paragraphs.written_by(desk.root, desk.novel_id, chapter)
    allowed = {i for i, x in enumerate(who) if x == "ai"}
    rewrite = partial(revise, more="review_revise") if span and scope == STAGE else revise
    try:
        given = {"allowed": allowed, "offer": desk.offer()}
        found = rewrite(desk.model(Task.WRITING), desk.material(chapter_id), chapter["body"], problems, **given)
    except NotFound:
        if span and not _touchable(desk, span, chapter_id):  # 正好这时候删了
            return _NOTHING
        raise
    except AgentOutputError:
        _log.warning("改稿没有得到能用的回复", exc_info=True)
        found = Revision()
    if span and found.user_skills:
        _note_skills(desk, span, found.user_skills)
    kept = ("kind", "wrong", "quote", "text", "against")
    with desk.job.saving(round=done):
        if span and not _touchable(desk, span, chapter_id):
            return _NOTHING
        edits = _apply(desk, chapter_id, found.edits)
        this = {
            "scope": scope,
            "thought": found.thought,
            "skills": found.skills,
            "user_skills": found.user_skills,
            "problems": [{key: x[key] for key in kept} for x in problems],
            "edits": edits,
            "stuck": [{"quote": problems[n - 1]["quote"], "why": why} for n, why in found.stuck.items()],
        } | ({"review_id": span.review_id} if span else {})
        work = _work(desk, chapter_id)
        chapterstore.update_chapter(*desk.at, chapter_id, {"work": {**work, "rounds": [*work["rounds"], this]}})
    return this


def _touchable(desk: Desk, span: Span, chapter_id: str) -> bool:
    return any(x["id"] == chapter_id for x in span.chapters(desk))


def _apply(desk: Desk, chapter_id: str, edits: list[dict]) -> list[dict]:
    """写进正文，返回真的写进去的几处。模型想的这段时间里作者可能手改过：他动过的段落以他的为准。"""
    chapter = chapterstore.read_chapter(desk.root, desk.novel_id, chapter_id)
    now, who = paragraphs.split(chapter["body"]), paragraphs.written_by(desk.root, desk.novel_id, chapter)
    found = [{**x, "index": paragraphs.locate(now, x["index"], x["before"])} for x in edits]
    edits = [x for x in found if x["index"] is not None and who[x["index"]] == "ai"]
    if edits:
        for x in edits:
            if not x["after"]:  # 整段删掉的，换回来时要知道放在哪一段后面
                x["beside"] = now[x["index"] - 1] if x["index"] else ""
        body = paragraphs.swap(chapter["body"], edits)
        chapterstore.finish_chapter(*desk.at, chapter_id, chapter["title"], body)
        text = mdsections.chapter_text(chapter["title"], body)
        authors.mark(desk.root, desk.novel_id, refs.chapter_ref(chapter_id), text, "ai")
    return edits


def _work(desk: Desk, chapter_id: str) -> dict:
    return chapterstore.read_work(*desk.at, chapter_id)


def _leave(desk: Desk, scope: str, chapter_ids: list[str], left: list[dict], review_id: str = "") -> list[str]:
    """没改好的记进问题表，这几章上一次同一层留下的先了结。完全不问时不留问题，返回要写进交代的话。
    套话多用了几次不算作者要管的事。照作者的话改过的意见不了结，同一段也不另记一件。"""
    left = [x for x in left if x["kind"] != check.CLICHE]
    kind = _LEFT[scope]
    with novels.session(desk.root, desk.novel_id) as s:
        order = Timeline(s)
        numbers = {x["id"]: order.shown(x) for x in chapterstore.read_card_chapters(*desk.at)}
        left = [x for x in left if x["chapter_id"] in numbers]
        blocks = {
            i: paragraphs.split(chapterstore.read_chapter(*desk.at[:2], i)["body"])
            for i in {x["chapter_id"] for x in left}
        }
        # 同一段，前一层查的时候已经留过问题：换成这一回说的，不摆两件差不多的给他
        again = [
            (x["chapter_id"], next((p for p in blocks[x["chapter_id"]] if x["quote"] and x["quote"] in p), ""))
            for x in left
        ]
        revised, held = {i for i, x in reviews.opinions(s).items() if x["revised"]}, set()
        for old in issues.unsolved(s, desk.card_id):
            same = {
                n for n, (i, p) in enumerate(again) if i == old["chapter_id"] and old["quote"] and old["quote"] in p
            }
            if old["id"] in revised:
                held |= same
            elif old["chapter_id"] in chapter_ids and (old["kind"] == kind or (old["kind"] in _LEFT.values() and same)):
                issues.solve(s, old["id"])
        kept = [
            issues.add(
                s,
                kind,
                " ".join(filter(None, [x["text"], x["against"]])),
                chapter_id=x["chapter_id"],
                weak=not x["wrong"],
                quote=x["quote"],
            )
            for n, x in enumerate(left)
            if not desk.auto and n not in held
        ]
        if review_id and (new := [i for i in dict.fromkeys(kept) if i and i not in reviews.opinions(s)]):
            where = {x["id"]: x["chapter_id"] for x in issues.unsolved(s, desk.card_id)}
            more = [{"issue_id": i, "chapters": [where[i]], "affects": [], "revised": False} for i in new]
            reviews.put(s, review_id, opinions=[*reviews.read(s, review_id)["opinions"], *more])
    return [
        f"第 {numbers[x['chapter_id']]} 章{f'「{quote}」' if (quote := x['quote'][:30]) else ''}：{x['text']}"
        "没有改好，先照现在这样留着。"
        for x in (left if desk.auto else ())
    ]
