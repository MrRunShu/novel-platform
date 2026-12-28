"""作者对写好的正文提意见：只改他点了名的那几段，给他看改前改后，要不要由他定；顺带列出别处因此对不上的。

结果放在活的 detail.result，有改好的另存一份到 storage/reworks，等他定，这张卡接着干别的活也不会丢：
  edits  [{chapter_id, index, before, after, why}] 改好、还没写进正文的
  others [{chapter_id, index, before, text}] 别处对不上的；作者勾了的，当意见再交一次
  stuck  [{chapter_id, index, why}] 改不了的
  skills 改的时候用上了作者装的哪几个 Skill，check_skills 是看别处对不对得上时用上的
采用以后别处还有对不上的，另存一份只有 others 的等他定。
"""

from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

from novel_platform.asking.quote import original
from novel_platform.errors import Conflict, InvalidInput
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.llm.models import Task
from novel_platform.storage import changes, chapterstore, mdsections, novels, paragraphs, refs, reviews, reworks
from novel_platform.storage.changelog import ByHand
from novel_platform.userskills.offer import Offer
from novel_platform.writing import review
from novel_platform.writing.desk import Desk
from novel_platform.writing.revise import revise

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "rework"  # 这种活在 jobs 表里的名字
_LABEL = "按意见改正文"


def start(service: "Service", novel_id: str, card_id: str, notes: list[dict]) -> dict:
    """在后台照意见改，马上返回这件活。notes 每项 {chapter_id, index 第几段, before 那一段的原文, text 意见}；原文对不上抛 Conflict。
    说不出是哪一段的意见，index 是 None：由 AI 挑这一章里改哪几段，作者写过的段不动。"""
    for chapter_id, mine in _by_chapter(notes):
        _swapped(
            service.root,
            novel_id,
            card_id,
            chapter_id,
            [{**x, "after": x["before"]} for x in mine if x["index"] is not None],
        )

    def work(job: Job) -> None:
        _work(Desk(job, service, card_id, trace.Job(_LABEL)), notes)

    return service.jobs.start(novel_id, card_id, KIND, _LABEL, work, {"notes": notes, "result": None})


def note_on(root: Path, novel_id: str, chapter_id: str, sentence: str, text: str) -> dict:
    """对正文里某一句的意见 -> start 收的一项。sentence 是照抄的一句，标点不一样也认得。"""
    blocks = paragraphs.split(chapterstore.read_chapter(root, novel_id, chapter_id)["body"])
    index = next((n for n, block in enumerate(blocks) if original(sentence, block)), None)
    if index is None:
        raise InvalidInput(f"正文里找不到「{sentence}」这一句，可能已经改过了")
    return {"chapter_id": chapter_id, "index": index, "before": blocks[index], "text": text}


def _by_chapter(items: list[dict]) -> list[tuple[str, list[dict]]]:
    ordered = sorted(items, key=lambda x: x["chapter_id"])
    return [(chapter_id, list(mine)) for chapter_id, mine in groupby(ordered, key=lambda x: x["chapter_id"])]


def _work(desk: Desk, notes: list[dict]) -> None:
    edits, stuck, skills = [], [], []
    for chapter_id, mine in _by_chapter(notes):
        desk.job.progress("revising", chapter_id=chapter_id)
        chapter = chapterstore.read_card_chapter(*desk.at, chapter_id)
        body = chapter["body"]
        # 作者说了哪里不好、要怎样，照办就是，不另外搜技巧
        problems = [
            {"index": x["index"] or 0, "wrong": True, "quote": x["before"][:20], "text": x["text"]} for x in mine
        ]
        allowed = {x["index"] for x in mine} - {None}
        if any(x["index"] is None for x in mine):
            who = paragraphs.written_by(desk.root, desk.novel_id, chapter)
            allowed |= {n for n, author in enumerate(who) if author == "ai"}
        given = {"allowed": allowed, "shelf": desk.service.skills}
        found = revise(desk.model(Task.WRITING), desk.material(chapter_id), body, problems, **given)
        skills += [x for x in found.user_skills if x not in skills]
        edits += [{"chapter_id": chapter_id, **x} for x in found.edits]
        stuck += [
            {"chapter_id": chapter_id, "index": problems[n - 1]["index"], "why": why} for n, why in found.stuck.items()
        ]
    desk.job.progress("checking")
    offer = Offer(desk.service.skills)
    others = review.knock_on(desk.model(Task.REVIEW), *desk.at, edits, offer) if edits else []
    checked = offer.used if edits else []
    result = {"edits": edits, "others": others, "stuck": stuck, "skills": skills, "check_skills": checked}
    with desk.job.saving(result=result), novels.session(desk.root, desk.novel_id) as s:
        if edits:
            reworks.keep(s, desk.job.id, desk.card_id, notes, result)
        for issue_id in {x["issue_id"] for x in notes if x.get("issue_id")}:
            about = {x["chapter_id"] for x in notes if x.get("issue_id") == issue_id}
            done = any(x["chapter_id"] in about for x in edits)
            why = next((x["why"] for x in stuck if x["chapter_id"] in about), "AI 没有改出来，可以写一句想怎么改")
            reviews.change_opinion(s, issue_id, failed="" if done else why)


def put_paragraphs(root: Path, novel_id: str, card_id: str, edits: list[dict], *, by_hand: ByHand | None = None) -> str:
    """作者改正文的几段，或者收下 AI 改好的，返回这次改动的 id。edits 每项 {chapter_id, index, before, value}。
    一段对不上就都不改。他点过头的段落算他写的，AI 以后不再动。by_hand 见 changes.recording，收下 AI 改的不给。"""
    target = (
        refs.card_ref(card_id)
        if len({x["chapter_id"] for x in edits}) > 1
        else refs.chapter_ref(edits[0]["chapter_id"])
    )
    summary = f"改了正文的 {len(edits)} 段"
    with changes.recording(root, novel_id, who="user", summary=summary, target=target, by_hand=by_hand) as change:
        with novels.session_with_files(root, novel_id):
            for chapter_id, mine in _by_chapter(edits):
                text = _swapped(root, novel_id, card_id, chapter_id, [{**x, "after": x["value"]} for x in mine])
                changes.apply_write(root, novel_id, refs.chapter_ref(chapter_id), text, "user")
    return change.id


def put_back(root: Path, novel_id: str, card_id: str, chapter_id: str, edit: dict) -> str:
    """把 AI 改过的一处换回改前的样子，返回这次改动的 id，能撤。edit 是 rounds 里 edits 的一项。
    那一处后来又改过、找不到了，抛 Conflict。"""
    blocks = paragraphs.split(chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)["body"])
    now = paragraphs.split(edit["after"])  # 一段可能改成了几段；整段删掉的是空的
    if now:
        at = next((n for n in range(len(blocks)) if blocks[n : n + len(now)] == now), None)
        values = [edit["before"], *[""] * (len(now) - 1)]
    else:
        beside = edit.get("beside", "")
        at = next((n for n, x in enumerate(blocks) if x == beside), None) if beside else 0
        values = [f"{beside}\n\n{edit['before']}" if beside else f"{edit['before']}\n\n{blocks[0]}"]
    if at is None or (not now and blocks[at + 1 if beside else 0 :][:1] == [edit["before"]]):  # 没有了，或已经换回来了
        raise Conflict("这一处后来又改过，换不回来了。请打开那一章自己改")
    where = [
        {"chapter_id": chapter_id, "index": at + n, "before": blocks[at + n], "value": x} for n, x in enumerate(values)
    ]
    return put_paragraphs(root, novel_id, card_id, where)


def _swapped(root: Path, novel_id: str, card_id: str, chapter_id: str, edits: list[dict]) -> str:
    """换掉几段以后这一章的全文（带章名那一行）。"""
    chapter = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)
    if chapter["status"] != chapterstore.DONE:
        raise InvalidInput("这一章还没写完，请先接着写或重写")
    return mdsections.chapter_text(chapter["title"], paragraphs.swap(chapter["body"], edits))
