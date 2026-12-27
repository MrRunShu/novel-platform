"""写章的活：在后台按顺序一章一章地写，写完一个阶段、写完整张卡再连起来看一遍。页面从这本书的事件流里看进度和逐字输出（见 jobs.py）。

每一章的步子（落在活的 step 上）：
  preparing 重对停在哪、拼材料 → thinking 想这章怎么写 → writing 流式出正文 → checking 查 ⇄ revising 改，最多两轮 → updating 写后更新
阶段、整张卡的检查也是 checking、revising，scope 说在查哪一层。
每一章从开写到更新做完算一次改动（changes.recording），断在哪一步都能整个撤掉；阶段、整张卡的修改各算一次。
没干完的活用 resume_writing 接着来：接着写、重新写还是只做剩下的，按停下的那一章的现状定。

活的 detail：
  todo 是还要做的 [{mode, chapter_id, idea}]，头一项是正在做的；rest 是做完它们还接不接着写剩下的；auto 是完全不问；relay 是写完接不接着往下做
  chapter_id、position、mode、target_words 是正在写的那一章；thought、looked、skills、skills_taken 是它动笔前想好的、用上的 Skill；
  scope、round 是在查哪一层、改过几轮
  wrote / total 是写完几章、一共几章；notes 是要告诉作者的话
  done 是写完的每一章 [{chapter_id, position, title, chars, change_id, proposed, summary, over_limit}]
  停止、出错时另有 chars（这一章已写的字数）、change_id（记过改动才有）
"""

import logging
import time
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from novel_platform.errors import AgentOutputError, InvalidInput, NovelPlatformError
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.next_step import NO_PLANNED_CHAPTERS
from novel_platform.planning.chapters import needs_story
from novel_platform.stopping import Stopped
from novel_platform.storage import cardstore, changelog, changes, chapterstore, mdsections, novels, refs, stage_end
from novel_platform.storage import jobs as store
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills import chosen
from novel_platform.writing import polish, review
from novel_platform.writing.chapter_update import clear_if_gone, update_chapter
from novel_platform.writing.check import HARD_LIMIT, han_count
from novel_platform.writing.desk import Desk
from novel_platform.writing.draft import UNFINISHED, Order, Pace, write_draft

if TYPE_CHECKING:
    from novel_platform.service import Service

MODES = ("new", "continue", "rewrite")
KIND = "write"  # 这种活在 jobs 表里的名字
UPDATE = "update"  # 只补写完以后的更新，detail 有 result（同 done 的一项）
FINISH = "finish"  # 正文已经落笔、只做剩下的：只由 resume_writing 排进来，不是作者能点的
_VERBS = {"new": "写", "continue": "续写", "rewrite": "重写", FINISH: "检查"}
_SCOPES = {polish.STAGE: "写完的阶段", polish.CARD: "整张卡"}
_AFTER_LANDING = ("checking", "revising", "updating")
_UNKNOWN_ERROR = "更新失败，请稍后重试"
_NOTHING = {"settings": 0, "lines": 0}
_log = logging.getLogger(__name__)


def _order(service: "Service", novel_id: str, card_id: str, item: dict) -> Order:
    """认出要写的是哪一章并校验。开始一件活之前调一次（无效的请求不占位），轮到每一章时再调一次（章表可能变了）。"""
    mode, chapter_id = item["mode"], item.get("chapter_id")
    if mode not in (*MODES, FINISH):
        raise InvalidInput(f"mode 必须是 {' / '.join(MODES)}：{mode!r}")
    at = service.root, novel_id, card_id
    chapters = chapterstore.read_card_chapters(*at, statuses=chapterstore.CHAPTER_STATUSES)
    if chapter_id is not None:
        chapterstore.check_chapter_id(chapter_id)
    if mode == "new":
        # 目标是"下一个要写的章"：待写的就写它；写到一半的接着写（比如双击"写这一章"，旧任务刚把它存成半成品）
        chapter = chapterstore.next_to_write(chapters)
        if chapter is None:
            raise InvalidInput(NO_PLANNED_CHAPTERS)
        if chapter_id not in (None, chapter["id"]):
            raise InvalidInput("这一章不是下一个要写的章，请先写前面的章")
        if chapter["status"] == chapterstore.PARTIAL:
            mode = "continue"
        else:
            needs_story(service, novel_id, card_id, chapter["id"])  # 写不出那段话的当场报错；要写的动笔前再写
    else:
        if chapter_id is None:
            raise InvalidInput(f"{mode} 要给 chapter_id")
        chapter = chapterstore.read_card_chapter(*at, chapter_id)
        if chapter["status"] == chapterstore.PLANNED:
            raise InvalidInput("这一章还没写，请用写这一章，不是续写或重写")
        if mode == "continue" and chapter["status"] != chapterstore.PARTIAL:
            raise InvalidInput("这一章已经写完，不能接着写")
    thinking = {key: item[key] for key in ("thought", "looked", "skills_taken") if item.get(key)}
    return Order(mode, chapter, (item.get("idea") or "").strip(), **thinking)


# ---- 一章 ----


def _shown(root: Path, novel_id: str, chapter: dict) -> int:
    with novels.session(root, novel_id) as s:
        return Timeline(s).shown(chapter)


def _write_one(desk: Desk, order: Order, pace: Pace) -> dict:
    """写一章，整个算一次改动，返回这一章的结果（见文件开头 detail 的 done）。写不成抛出：被叫停是 Stopped，别的是出错。"""
    position, ref = _shown(desk.root, desk.novel_id, order.chapter), refs.chapter_ref(order.chapter_id)
    if order.mode == FINISH:
        writing = same_change(desk.root, desk.novel_id, order.chapter_id)
    else:
        summary = f"AI {_VERBS[order.mode]}了第 {position} 章"
        writing = changes.recording(desk.root, desk.novel_id, who="ai", kind=changes.WRITE, summary=summary, target=ref)
    written = "" if order.mode in ("new", "rewrite") else order.chapter["body"]
    with writing as change:
        desk.job.live(chapter_id=order.chapter_id, title=order.chapter["title"], text=written)
        desk.job.progress(
            "preparing",
            chapter_id=order.chapter_id,
            position=position,
            mode=order.mode,
            target_words=None,
            scope=polish.CHAPTER,
            round=0,
            thought=order.thought,
            looked=list(order.looked),
            skills=[x["name"] for x in order.skills_taken],
            skills_taken=list(order.skills_taken),
            chars=len(written) if order.mode == FINISH else 0,
            change_id=change.id if order.mode == FINISH else None,
        )
        if order.mode != FINISH:
            write_draft(desk, order, change, pace)
            desk.job.check()  # 落笔之前就被叫停了：到此为止，没做的事章上标着
        after = after_landing(desk, order.chapter_id)
        return {**after, "change_id": change.id}


def after_landing(desk: Desk, chapter_id: str) -> dict:
    """一章落笔以后的事：查和改，然后写后更新。做过的不重做，所以断掉以后再调一次就是补齐（章页的"重试"走这里）。
    返回这一章的结果，另有 error、notes。失败不抛：原因记在章的 update_error 上，都做完才清空。被叫停抛 Stopped。"""
    proposed, error, notes, dropped = dict(_NOTHING), "", [], []
    chapter = chapterstore.read_card_chapter(*desk.at, chapter_id)
    if chapter["update_error"]:
        try:
            if not chapterstore.read_work(*desk.at, chapter_id)["checked"]:
                notes = polish.polish_chapter(desk, chapter_id)
            desk.job.progress("updating")
            with desk.job.saving(), novels.session(desk.root, desk.novel_id) as s:
                stage_end.end_with(s, chapter_id)  # 更新时要先知道阶段写完了：变了又变回去的才不拿去问作者
            proposed = update_chapter(desk, chapter_id, dropped)
        except Stopped:
            raise
        except Exception as exc:
            _log.warning("写完后的检查或更新失败", exc_info=True)
            # 不合格的回复，原因是说给模型听的；别的异常的文字可能带内部细节：都不给作者看
            known = isinstance(exc, NovelPlatformError) and not isinstance(exc, AgentOutputError)
            error = str(exc) if known and str(exc) else _UNKNOWN_ERROR
            _note_error(desk, chapter_id, error)
        chapter = chapterstore.read_card_chapter(*desk.at, chapter_id)
    position = _shown(desk.root, desk.novel_id, chapter)
    if dropped and not error:
        notes = [
            *notes,
            f"第 {position} 章有几样没记上，AI 说的和正文、名单对不上：{'、'.join(dropped)}。要紧的请自己补上",
        ]
    return {
        "chapter_id": chapter_id,
        "position": position,
        "title": chapter["title"],
        "chars": mdsections.count_chars(chapter["body"]),
        "over_limit": han_count(chapter["body"]) > HARD_LIMIT,
        "summary": chapter["summary"],
        "proposed": proposed,
        "error": error,
        "notes": notes,
    }


def start_update(service: "Service", novel_id: str, card_id: str, chapter_id: str) -> dict:
    """在后台补齐一章落笔之后没做完的，正文不重写，返回这件活。又失败了不算活出错：原因照样记在章上，待处理里还摆着。"""
    chapter = chapterstore.read_card_chapter(service.root, novel_id, card_id, chapter_id)
    if chapter["status"] != chapterstore.DONE or not chapter["update_error"]:
        raise InvalidInput("这一章没有失败的更新可以重试")
    position = _shown(service.root, novel_id, chapter)
    call = trace.Job(f"重试写后更新_第{chapter['position']}章", chapter=chapter_id)

    def work(job: Job) -> None:
        with same_change(service.root, novel_id, chapter_id):
            job.progress(result=after_landing(Desk(job, service, card_id, call), chapter_id))

    detail = {"chapter_id": chapter_id, "position": position, "result": None}
    return service.jobs.start(novel_id, card_id, UPDATE, f"更新第 {position} 章的记录", work, detail)


def skip_update(service: "Service", novel_id: str, card_id: str, chapter_id: str) -> str:
    """作者说这一章的变化不记了，接着往下：去掉没做完的标记，返回这次改动的 id，能撤。他说过写完这一章阶段就完了的，照样算完。
    只差这一步的那件写章活也就没有什么可接着做的了，拿掉；后面还有别的章、连读要做的留着。"""
    service.ensure_card_free(novel_id, card_id)
    no = _shown(service.root, novel_id, chapterstore.read_card_chapter(service.root, novel_id, card_id, chapter_id))
    summary, target = f"第 {no} 章的变化没记上，不记了", refs.chapter_ref(chapter_id)
    with changes.editing(service.root, novel_id, by_author=True, summary=summary, target=target) as (s, change):
        s.get_one(Chapter, chapter_id).update_error = ""
        stage_end.end_with(s, chapter_id)
        stage_end.let_pass(s, card_id)
        left = store.broken(s, card_id, KIND)
    detail = left["detail"] if left else {}
    if detail.get("chapter_id") == chapter_id and len(detail["todo"]) <= 1 and not detail["rest"]:
        service.jobs.dismiss(novel_id, left["id"])
    return change.id


def _note_error(desk: Desk, chapter_id: str, error: str) -> None:
    try:
        with desk.job.saving():
            fields = {"update_error": error[: chapterstore.UPDATE_ERROR_MAX]}
            chapterstore.update_chapter(*desk.at, chapter_id, fields)
    except NovelPlatformError:  # 更新途中章被删了：没有地方可记
        _log.warning("记录写完后更新的结果失败", exc_info=True)


def same_change(root: Path, novel_id: str, chapter_id: str) -> AbstractContextManager[changelog.Change]:
    """补做一章剩下的事时用：记进写这一章的那次改动，撤那一次就连后来改的、提的一起撤。那次的记录已经清掉了，就另记一次。"""
    ref = refs.chapter_ref(chapter_id)
    change_id = changes.last_done(root, novel_id, changes.WRITE, ref)
    if change_id:
        return changes.continuing(root, novel_id, change_id)
    return changes.recording(root, novel_id, who="ai", kind=changes.WRITE, summary="补做了写完后的更新", target=ref)


# ---- 一个阶段、整张卡 ----


def _reviews_after(desk: Desk, item: dict, chapter_id: str) -> list[dict]:
    """写完这一章以后要排进来的检查。重写的不排：那个阶段、那张卡早就写完过。"""
    if "rewrite" in (item["mode"], item.get("was")):
        return []
    stage_id, whole = review.due(*desk.at, chapter_id)
    stage = [{"mode": polish.STAGE, "stage_id": stage_id}] if stage_id else []
    return stage + ([{"mode": polish.CARD}] if whole else [])


def _review(desk: Desk, item: dict) -> list[str]:
    done, target = item.get("round", 0), refs.card_ref(desk.card_id)
    summary = f"AI 连起来读了一遍{_SCOPES[item['mode']]}"
    desk.job.progress(scope=item["mode"], round=done, chapter_id=None, change_id=None)
    with changes.recording(desk.root, desk.novel_id, who="ai", kind=changes.WRITE, summary=summary, target=target):
        if item["mode"] == polish.STAGE:
            notes = polish.polish_stage(desk, item["stage_id"], done)
        else:
            notes = polish.polish_card(desk, done)
        for chapter in review.finished_chapters(*desk.at):
            if any(
                x["edits"]
                for x in chapterstore.read_work(*desk.at, chapter["id"])["rounds"]
                if x["scope"] == item["mode"]
            ):
                notes += _update_again(desk, chapter["id"])
        return notes


def _update_again(desk: Desk, chapter_id: str) -> list[str]:
    """返回要告诉作者的话。连读改过的一章，记下的变化引的原文没有了，就照现在的正文重新更新。先标上没做完：断在哪里都补得回来。"""
    with desk.job.saving():
        if clear_if_gone(desk, chapter_id):
            chapterstore.update_chapter(*desk.at, chapter_id, {"update_error": UNFINISHED})
    return after_landing(desk, chapter_id)["notes"]


# ---- 开始、接着来 ----


def start_writing(
    service: "Service",
    novel_id: str,
    card_id: str,
    items: list[dict],
    *,
    rest: bool = False,
    auto: bool = False,
    relay: str = "",
    before: dict | None = None,
    autosave_every: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """在后台开始写章，马上返回这件活（jobs 表的一行）。校验和占位在返回之前做完：请求不合法、这张卡正有别的活，
    都当场报错，不留下一件注定失败的活。
    items 是按顺序要写的章 [{mode, chapter_id, idea}]：new 写下一个要写的章（chapter_id 可以不给），
    continue 接着写未写完的那一章，rewrite 重写它。rest 为真：items 写完后接着把这张卡没写的章一章章写完。
    auto 是完全不问：提出来的东西直接入库，改不好的地方 AI 自己定。relay 见 relay.py，在接力时每写完一章在聊天里留一行。
    before 是接着的那一件的 detail：它写完的几章、要说的话都算进这一件。"""
    if not items and not rest:
        raise InvalidInput("没有要写的章")
    todo = [dict(x) for x in items] or [{"mode": "new"}]
    writes = [x for x in todo if x["mode"] not in _SCOPES]
    at = service.root, novel_id, card_id
    positions = []
    for n, item in enumerate(writes):  # 后面几章只先认一下在不在；轮到它时再细查
        if n == 0:
            chapter = _order(service, novel_id, card_id, item).chapter
            item["chapter_id"] = chapter["id"]
        elif not item.get("chapter_id"):
            raise InvalidInput("一次写几章时，每一章都要给 chapter_id")
        else:
            chapter = chapterstore.read_card_chapter(*at, item["chapter_id"])
        positions.append(_shown(service.root, novel_id, chapter))
    chapters = chapterstore.read_card_chapters(*at, statuses=chapterstore.CHAPTER_STATUSES)
    named = {x["chapter_id"] for x in writes}
    unwritten = [x for x in chapters if x["status"] != chapterstore.DONE and x["id"] not in named]
    done, notes = (before["done"], before["notes"]) if before else ([], [])
    turn = changelog.current()  # 这次请求是聊天里哪一句话起的头：写入记在那一句头上，能跟着退回

    def work(job: Job) -> None:
        with changelog.scope(turn):
            with job.saving():
                cardstore.accept_card(service.root, novel_id, card_id)  # 开始写就是认可；被拒绝的请求到不了这里
            _work_through(job, service, card_id, todo, rest, auto, bool(relay), Pace(autosave_every, clock))

    detail = {
        "wrote": len(done),
        "total": len(done) + len(writes) + (len(unwritten) if rest else 0),
        "done": done,
        "notes": notes,
        "rest": rest,
        "auto": auto,
        "relay": relay,
        "todo": todo,
    }
    return service.jobs.start(novel_id, card_id, KIND, _label(writes, positions, rest), work, detail)


def _label(writes: list[dict], positions: list[int], rest: bool) -> str:
    if rest:
        return "连续写章"
    if not writes:
        return "检查写完的章"
    return f"{_VERBS[writes[0]['mode']]}第 {'、'.join(map(str, positions))} 章"


def _work_through(
    job: Job, service: "Service", card_id: str, todo: list[dict], rest: bool, auto: bool, tell: bool, pace: Pace
) -> None:
    detail = service.jobs.read(job.novel_id, job.id)["detail"]  # 接着上一件的，已经带着那一件写完的几章
    done, notes = detail["done"], detail["notes"]
    at = service.root, job.novel_id, card_id
    while True:
        job.check()
        if not todo and rest:
            chapters = chapterstore.read_card_chapters(*at, statuses=chapterstore.CHAPTER_STATUSES)
            left = chapterstore.next_to_write(chapters)
            todo = [{"mode": "new", "chapter_id": left["id"]}] if left else []
        if not todo:
            return
        item, *later = todo
        job.progress(todo=todo)
        if item["mode"] in _SCOPES:
            desk = Desk(job, service, card_id, trace.Job(f"连读{_SCOPES[item['mode']]}"), auto)
            with chosen.scope(None):  # 作者指定的是写那几章用的，连读只给名单
                notes += _review(desk, item)
        else:
            order = _order(service, job.novel_id, card_id, item)
            if done and done[-1]["chapter_id"] == order.chapter_id:  # 刚写完的章还算没写完：再写只会重复
                raise RuntimeError("章表没有更新，先停在这里")
            name = f"{_VERBS[order.mode]}_第{order.chapter['position']}章"
            desk = Desk(job, service, card_id, trace.Job(name, chapter=order.chapter_id), auto)
            result = _write_one(desk, order, pace)
            notes = service.jobs.read(job.novel_id, job.id)["detail"]["notes"] + result.pop("notes")  # 写的途中也会记
            done.append(result)
            if tell:
                service.chat.chapter_written(job.novel_id, result)
            later = [*_reviews_after(desk, item, order.chapter_id), *later]
        todo = later
        job.progress(wrote=len(done), done=done, notes=notes, todo=todo, round=0)


def needs_chosen(service: "Service", novel_id: str, job: dict) -> bool:
    """接着做这件写章的活，剩下的里还有没有要用作者指定的 Skill 的：连读、写后更新不用它。"""
    detail = job["detail"]
    if detail["rest"]:
        return True
    for n, item in enumerate(x for x in detail["todo"] if x["mode"] not in _SCOPES):
        landed = item["mode"] == FINISH or job["step"] in _AFTER_LANDING
        if n or not landed or detail.get("chapter_id") != item.get("chapter_id"):
            return True
        if not chapterstore.read_work(service.root, novel_id, job["owner_id"], item["chapter_id"])["checked"]:
            return True
    return False


def resume_writing(service: "Service", novel_id: str, job_id: str) -> dict:
    """接着一件停了、出错、中断的写章，返回新的那件活。停下的那一项按现状决定做什么：正文已经落笔的只做剩下的，
    写到一半的接着写，还没落过笔的带着想好的打算重来，连读到一半的从下一轮接着。后面没做的照旧。
    was 是只做剩下的那一章原来怎么写的。"""
    job = service.jobs.read(novel_id, job_id)
    if job is None or job["kind"] != KIND or job["state"] not in (store.STOPPED, store.FAILED, store.INTERRUPTED):
        raise InvalidInput("没有可以接着写的，请重新开始")
    detail, card_id = job["detail"], job["owner_id"]
    now, *later = detail["todo"] or [None]
    if now and now["mode"] in _SCOPES:
        now = {**now, "round": detail.get("round", 0)}
    elif now and detail.get("chapter_id") == now.get("chapter_id"):
        chapter = chapterstore.read_card_chapter(service.root, novel_id, card_id, now["chapter_id"])
        if job["step"] in _AFTER_LANDING:
            now = {"mode": FINISH, "was": now.get("was", now["mode"]), "chapter_id": chapter["id"]}
        elif chapter["status"] == chapterstore.PARTIAL:
            now = {**now, "mode": "continue"}
        elif chapter["story_synced"] and not chapter["out_of_date"]:
            thinking = {"thought": "", "looked": [], "skills_taken": []}
            now |= {key: detail.get(key, empty) for key, empty in thinking.items()}
    todo = [now, *later] if now else []
    same = {"rest": detail["rest"], "auto": detail["auto"], "relay": detail.get("relay", "")}
    return start_writing(service, novel_id, card_id, todo, **same, before=detail)
