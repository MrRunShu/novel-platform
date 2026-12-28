"""作者对写好的正文提意见：只改他点了名的那几段，给他看改前改后，要不要由他定；顺带列出别处因此对不上的。

结果放在活的 detail.result，有改好的另存一份到 storage/reworks，等他定，这张卡接着干别的活也不会丢：
  edits  [{chapter_id, index, before, after, why}] 改好、还没写进正文的
  others [{chapter_id, index, before, text}] 别处对不上的；作者勾了的，当意见再交一次
  stuck  [{chapter_id, index, why}] 改不了的
  skills 改的时候用上了作者装的哪几个 Skill，check_skills 是看别处对不对得上时用上的
活的 detail 另有 places：要改哪几处、改到哪了 [{chapter_id, index, before, what 改什么, state: waiting | doing | done | stuck}]；
again 是对哪一份不满意、照他又说的一句重来的（storage/reworks 的 id），改成了才换掉那一份。
采用以后别处还有对不上的，另存一份只有 others 的等他定。
"""

import logging
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import Field

from novel_platform.asking.quote import original
from novel_platform.errors import AgentOutputError, Conflict, InvalidInput
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many, Number
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.storage import changes, chapterstore, mdsections, novels, paragraphs, refs, reviews, reworks
from novel_platform.storage.changelog import ByHand
from novel_platform.userskills.offer import Offer
from novel_platform.writing import review
from novel_platform.writing.check import BLOCK
from novel_platform.writing.desk import Desk
from novel_platform.writing.revise import revise

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "rework"  # 这种活在 jobs 表里的名字
WAITING, DOING, DONE, STUCK = "waiting", "doing", "done", "stuck"  # 一处改到哪了
_PLACES_MOST = 8  # 一条意见最多挑这么多段
_log = logging.getLogger(__name__)
_LABEL = "按意见改正文"


class _Place(Reply):
    at: Number = Field(alias="第几段")
    what: NonEmptyStr = Field(alias="改什么")


class _Places(Reply):
    places: Many[_Place] = Field([], alias="要改")


def start(service: "Service", novel_id: str, card_id: str, notes: list[dict], *, again: str = "") -> dict:
    """在后台照意见改，马上返回这件活。notes 每项 {chapter_id, index 第几段, before 那一段的原文, text 意见}；原文对不上抛 Conflict。
    说不出是哪一段的意见，index 是 None：由 AI 挑这一章里改哪几段，作者写过的段不动。
    又说了一句重来的，note 另有 last：上次改成了什么 [{index, after}]，again 见文件开头。"""
    for chapter_id, mine in _by_chapter(notes):
        _swapped(
            service.root,
            novel_id,
            card_id,
            chapter_id,
            [{**x, "after": x["before"]} for x in mine if x["index"] is not None],
        )

    def work(job: Job) -> None:
        _work(Desk(job, service, card_id, trace.Job(_LABEL)), notes, again)

    detail = {"notes": notes, "result": None, "places": [], "again": again}
    return service.jobs.start(novel_id, card_id, KIND, _LABEL, work, detail)


def redo(service: "Service", novel_id: str, found: dict, wish: str) -> dict:
    """改好的那一份 found（storage/reworks 的一项）他还不满意，又说了一句：照原来的意见和这一句重新改。正文还没动过。"""
    if not wish.strip():
        raise InvalidInput("写一句哪里不满意")
    edits, notes = found["result"]["edits"], []
    for x in found["notes"]:
        last = [
            {"index": y["index"], "after": y["after"]}
            for y in edits
            if y["chapter_id"] == x["chapter_id"] and x["index"] in (None, y["index"])
        ]
        notes.append({**x, "text": f"{x['text']}\n{wish.strip()}", "last": last})
    return start(service, novel_id, found["card_id"], notes, again=found["id"])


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


def _find(desk: Desk, chapter: dict, note: dict, who: list[str]) -> list[dict]:
    """说的是整章的一条意见，该改哪几段 [{index, text}]。认不出、问不成的是空的：照旧让改的那一次自己挑。"""
    blocks = paragraphs.split(chapter["body"])
    shown = [f"［{n}］{'' if a == 'ai' else '（不能动）'}{x}" for n, (x, a) in enumerate(zip(blocks, who), 1)]
    text = joined(section("正文", "\n\n".join(shown)), section("作者的意见", _asked(note)))

    def parse(reply: str) -> list[dict]:
        found = {x.at - 1: x.what for x in read_loose(_Places, reply, "要改的地方", []).places}
        return [{"index": n, "text": what} for n, what in sorted(found.items()) if n < len(who) and who[n] == "ai"]

    try:
        return ask(desk.model(Task.REVIEW), "opinion_places", text, parse, 1, block=BLOCK)[:_PLACES_MOST]
    except AgentOutputError:
        _log.warning("没认出要改哪几处", exc_info=True)
        return []


def _asked(note: dict) -> str:
    """这条意见怎么说给模型听：又说了一句的，带上他不满意的那一稿。"""
    last = "\n".join(x["after"] or "（删掉）" for x in note.get("last", []))
    return note["text"] + (f"\n上次改成了下面这样，他还不满意：\n{last}" if last else "")


def _work(desk: Desk, notes: list[dict], again: str) -> None:
    edits, stuck, skills, places = [], [], [], []

    def tell(step: str) -> None:
        desk.job.progress(step, places=[dict(x) for x in places])

    for chapter_id, mine in _by_chapter(notes):
        desk.job.progress(chapter_id=chapter_id)
        chapter = chapterstore.read_card_chapter(*desk.at, chapter_id)
        body, blocks = chapter["body"], paragraphs.split(chapter["body"])
        who = paragraphs.written_by(desk.root, desk.novel_id, chapter)
        asked = []  # 每条意见落到哪几处
        for x in mine:
            if x["index"] is None and not x.get("issue_id"):
                tell("finding")
                found = _find(desk, chapter, x, who)
                asked += [
                    {**x, **y, "text": f"{y['text']}（作者的意见：{_asked(x)}）", "what": y["text"]} for y in found
                ]
                if found:
                    continue
            asked.append({**x, "text": _asked(x), "what": x["text"]})
        # 作者说了哪里不好、要怎样，照办就是，不另外搜技巧
        problems = [
            {
                "index": x["index"] or 0,
                "wrong": True,
                "quote": "" if x["index"] is None else blocks[x["index"]][:20],
                "text": x["text"],
            }
            for x in asked
        ]
        allowed = {x["index"] for x in asked} - {None}
        if any(x["index"] is None for x in mine):
            allowed |= {n for n, author in enumerate(who) if author == "ai"}
        here = [
            {"chapter_id": chapter_id, "index": n, "before": blocks[n], "what": what, "state": WAITING}
            for n, what in {x["index"]: x["what"] for x in asked if x["index"] is not None}.items()
        ]
        places += here
        tell("revising")

        def heard(written: list[int], here: list[dict] = here) -> None:
            """边写边说改到哪一处了。"""
            now = [
                DONE if x["index"] in written[:-1] else DOING if x["index"] in written[-1:] else WAITING for x in here
            ]
            if now != [x["state"] for x in here]:
                for x, state in zip(here, now):
                    x["state"] = state
                tell("revising")

        given = {"allowed": allowed, "shelf": desk.service.skills, "heard": heard}
        found = revise(desk.model(Task.WRITING), desk.material(chapter_id), body, problems, **given)
        skills += [x for x in found.user_skills if x not in skills]
        edits += [{"chapter_id": chapter_id, **x} for x in found.edits]
        stuck += [
            {"chapter_id": chapter_id, "index": problems[n - 1]["index"], "why": why} for n, why in found.stuck.items()
        ]
        changed = {x["index"] for x in found.edits}
        for x in here:
            x["state"] = DONE if x["index"] in changed else STUCK
        listed = {x["index"] for x in here}
        places += [
            {"chapter_id": chapter_id, "index": x["index"], "before": x["before"], "what": x["why"], "state": DONE}
            for x in found.edits
            if x["index"] not in listed
        ]
    tell("checking")
    offer = Offer(desk.service.skills)
    others = review.knock_on(desk.model(Task.REVIEW), *desk.at, edits, offer) if edits else []
    checked = offer.used if edits else []
    result = {"edits": edits, "others": others, "stuck": stuck, "skills": skills, "check_skills": checked}
    with desk.job.saving(result=result), novels.session(desk.root, desk.novel_id) as s:
        if edits:
            reworks.drop(s, again)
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
