"""查和改：查出毛病，AI 自己改，改完再查，最多改两轮。一章写完查一次，一个阶段写完连起来读一次，整张卡写完再查一次。

三层只是看的东西不同，改法是同一套。改不好的、非动剧情不可的，记进问题表等作者定；完全不问时照现在这样留着，写进交代。
每改一轮存一次，记在章的写章过程里（chapterstore.NEW_WORK 的 rounds），断了从下一轮接着来。
"""

import logging
from collections.abc import Callable

from novel_platform.errors import AgentOutputError
from novel_platform.llm.models import Task
from novel_platform.storage import authors, chapterstore, issues, mdsections, novels, paragraphs, refs
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer
from novel_platform.writing import bundle, check, review
from novel_platform.writing.desk import Desk
from novel_platform.writing.facts import Facts
from novel_platform.writing.revise import Revision, revise

_ROUNDS = 2
CHAPTER, STAGE, CARD = "chapter", "stage", "card"  # 查的是哪一层
_LEFT = {CHAPTER: "chapter_flaw", STAGE: "stage_flaw", CARD: "card_flaw"}  # 留给作者的问题在问题表里的种类
_log = logging.getLogger(__name__)


def polish_chapter(desk: Desk, chapter_id: str) -> list[str]:
    """刚写好的一章。返回要写进交代的话。"""
    material = desk.material(chapter_id)
    seen = material.text("settings", "roster", "previous", "story", "thought", "idea")
    before = bundle.previous(*desk.at, chapter_id)
    earlier = chapterstore.read_card_chapters(*desk.at, before_id=chapter_id)

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        body = bodies[chapter_id]
        return check.chapter_problems(
            desk.model(Task.REVIEW),
            Facts(*desk.at, chapter_id, body),
            body,
            previous=before,
            earlier=[x["summary"] for x in earlier if x["summary"]],
            end_state=material.end_state,
            seen=seen,
            offer=offer,
        )

    rounds = chapterstore.read_work(*desk.at, chapter_id)["rounds"]
    left = _polish(desk, CHAPTER, [chapter_id], look, done=len(rounds), stuck=[y for x in rounds for y in x["stuck"]])
    with desk.job.saving():
        chapterstore.update_chapter(*desk.at, chapter_id, {"work": {**_work(desk, chapter_id), "checked": True}})
        return _leave(desk, CHAPTER, [chapter_id], left)


def polish_stage(desk: Desk, stage_id: str, done: int) -> list[str]:
    """一个阶段的几章都写完了，连起来读一遍。done 是上次断掉以前已经改过几轮。"""
    chapters = [x for x in review.finished_chapters(*desk.at) if x["stage_id"] == stage_id]
    ids = [x["id"] for x in chapters]

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        return review.stage_problems(desk.model(Task.REVIEW), chapters, bodies, offer)

    left = _polish(desk, STAGE, ids, look, done=done)
    with desk.job.saving():
        return _leave(desk, STAGE, ids, left)


def polish_card(desk: Desk, done: int) -> list[str]:
    """整张卡写完了：读者会在哪里出戏、缺了什么前提、哪里可以更精彩；顺带看伏笔收了没有、谁该升档。"""
    chapters = review.finished_chapters(*desk.at)
    ids = [x["id"] for x in chapters]
    raised: list[dict] = []

    def look(bodies: dict[str, str], offer: Offer) -> list[dict]:
        nonlocal raised
        problems, raised = review.card_problems(desk.model(Task.REVIEW), *desk.at, chapters, bodies, offer)
        return problems

    left = _polish(desk, CARD, ids, look, done=done)
    with desk.job.saving():
        notes = _leave(desk, CARD, ids, left)
        return notes + review.wrap_up(*desk.at, raised, auto=desk.auto)


def _polish(
    desk: Desk,
    scope: str,
    chapter_ids: list[str],
    look: Callable[[dict[str, str], Offer], list[dict]],
    *,
    done: int = 0,
    stuck: list[dict] = (),
) -> list[dict]:
    """查一遍、改一轮，直到没有毛病、改不动了、或改满两轮；返回剩下的毛病。look 收 {章 id: 正文} 和带着的 Skill。
    done 是已经改过几轮，stuck 是以前几轮说改不了的。模型的回复怎么问都不合格时，这一层就查到这里，不挡后面的事。"""
    given_up = {bare(x["quote"]) for x in stuck}
    left: list[dict] = []
    while True:
        desk.job.progress("checking", scope=scope, round=done)
        offer = Offer(desk.service.skills)
        try:
            bodies = {i: chapterstore.read_chapter(desk.root, desk.novel_id, i)["body"] for i in chapter_ids}
            left = look(bodies, offer)
        except AgentOutputError:
            _log.warning("检查没有得到能用的回复", exc_info=True)
            return [x for x in left if bare(x["quote"]) in given_up]
        _note_checked(desk, scope, chapter_ids, offer.used)
        todo = [x for x in left if bare(x["quote"]) not in given_up or not x["quote"]]
        if not todo or done >= _ROUNDS:
            return left
        done += 1
        desk.job.progress("revising")
        changed = [_revise_one(desk, scope, i, mine, done) for i in chapter_ids if (mine := _of(todo, i))]
        given_up |= {bare(x["quote"]) for each in changed for x in each["stuck"]}
        if not any(each["edits"] for each in changed):
            return left


def _note_checked(desk: Desk, scope: str, chapter_ids: list[str], used: list[str]) -> None:
    """检查用上了哪几个 Skill，查完马上记在看过的每一章上：没查出毛病的不会有 rounds，等改完再记就漏了。"""
    if not used:
        return
    with desk.job.saving():
        for chapter_id in chapter_ids:
            work = _work(desk, chapter_id)
            before = work["check_skills"].get(scope, [])
            noted = {**work["check_skills"], scope: list(dict.fromkeys([*before, *used]))}
            chapterstore.update_chapter(*desk.at, chapter_id, {"work": {**work, "check_skills": noted}})


def _of(problems: list[dict], chapter_id: str) -> list[dict]:
    return [x for x in problems if x["chapter_id"] == chapter_id]


def _revise_one(desk: Desk, scope: str, chapter_id: str, problems: list[dict], done: int) -> dict:
    """改一章里的几处，存盘，记一笔。返回记下的这一轮。"""
    chapter = chapterstore.read_chapter(desk.root, desk.novel_id, chapter_id)
    who = paragraphs.written_by(desk.root, desk.novel_id, chapter)
    allowed = {i for i, x in enumerate(who) if x == "ai"}
    try:
        given = {"allowed": allowed, "shelf": desk.service.skills}
        found = revise(desk.model(Task.WRITING), desk.material(chapter_id), chapter["body"], problems, **given)
    except AgentOutputError:
        _log.warning("改稿没有得到能用的回复", exc_info=True)
        found = Revision()
    kept = ("kind", "wrong", "quote", "text", "against")
    with desk.job.saving(round=done):
        edits = _apply(desk, chapter_id, found.edits)
        this = {
            "scope": scope,
            "thought": found.thought,
            "skills": found.skills,
            "user_skills": found.user_skills,
            "problems": [{key: x[key] for key in kept} for x in problems],
            "edits": edits,
            "stuck": [{"quote": problems[n - 1]["quote"], "why": why} for n, why in found.stuck.items()],
        }
        work = _work(desk, chapter_id)
        chapterstore.update_chapter(*desk.at, chapter_id, {"work": {**work, "rounds": [*work["rounds"], this]}})
    return this


def _apply(desk: Desk, chapter_id: str, edits: list[dict]) -> list[dict]:
    """写进正文，返回真的写进去的几处。模型想的这段时间里作者可能手改过：他动过的段落以他的为准。"""
    chapter = chapterstore.read_chapter(desk.root, desk.novel_id, chapter_id)
    now, who = paragraphs.split(chapter["body"]), paragraphs.written_by(desk.root, desk.novel_id, chapter)
    found = [{**x, "index": paragraphs.locate(now, x["index"], x["before"])} for x in edits]
    edits = [x for x in found if x["index"] is not None and who[x["index"]] == "ai"]
    if edits:
        body = paragraphs.swap(chapter["body"], edits)
        chapterstore.finish_chapter(*desk.at, chapter_id, chapter["title"], body)
        text = mdsections.chapter_text(chapter["title"], body)
        authors.mark(desk.root, desk.novel_id, refs.chapter_ref(chapter_id), text, "ai")
    return edits


def _work(desk: Desk, chapter_id: str) -> dict:
    return chapterstore.read_work(*desk.at, chapter_id)


def _leave(desk: Desk, scope: str, chapter_ids: list[str], left: list[dict]) -> list[str]:
    """没改好的记进问题表，这几章上一次同一层留下的先了结。完全不问时不留问题，返回要写进交代的话。
    套话多用了几次不算作者要管的事。"""
    left = [x for x in left if x["kind"] != check.CLICHE]
    kind = _LEFT[scope]
    blocks = {
        i: paragraphs.split(chapterstore.read_chapter(*desk.at[:2], i)["body"]) for i in {x["chapter_id"] for x in left}
    }
    # 同一段，前一层查的时候已经留过问题：换成这一回说的，不摆两件差不多的给他
    again = [
        (x["chapter_id"], next((p for p in blocks[x["chapter_id"]] if x["quote"] and x["quote"] in p), ""))
        for x in left
    ]
    with novels.session(desk.root, desk.novel_id) as s:
        for old in issues.unsolved(s, desk.card_id):
            same = any(i == old["chapter_id"] and old["quote"] and old["quote"] in p for i, p in again)
            if old["chapter_id"] in chapter_ids and (old["kind"] == kind or (old["kind"] in _LEFT.values() and same)):
                issues.solve(s, old["id"])
        for x in left if not desk.auto else ():
            text = " ".join(filter(None, [x["text"], x["against"]]))
            issues.add(s, kind, text, chapter_id=x["chapter_id"], weak=not x["wrong"], quote=x["quote"])
    numbers = {x["id"]: x["position"] for x in chapterstore.read_card_chapters(*desk.at)}
    return [
        f"第 {numbers[x['chapter_id']]} 章{f'「{quote}」' if (quote := x['quote'][:30]) else ''}：{x['text']}"
        "没有改好，先照现在这样留着。"
        for x in (left if desk.auto else ())
    ]
