"""审核这件活：什么时候起、起不成怎么办、停、接着审，和作者对一条意见说一句话让 AI 改、几章先合成一章给他看。

它不占着卡，占的是另一个位（owner），所以作者照样能定下一章、接着写。写章、点阶段结束顺带起它的地方都只调 start_due：
起不成（已经在审、没连模型）就什么都不做，写好的章不会因此变成出错；这次审完会再问一次该不该审，漏不掉。

活的 detail：
  review_id、card_id、why、chapter_ids 审的是哪一次；auto 是完全不问
  round 改过几轮（最多 polish.REVIEW_ROUNDS），at 正在改哪一章；step 是 checking 通读、revising 改、updating 重新记变化
  told 要作者定的已经存下了，dropped 回复里丢掉了几条，again 还要重新记变化的章，marked 停下时标在章上的，change_ids 它记进了哪几次改动，notes 要写进交代的话
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import count, groupby
from typing import TYPE_CHECKING

from novel_platform.errors import Conflict, InvalidInput, NotFound, NovelPlatformError
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Numbers
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import NonEmptyStr, read_reply
from novel_platform.storage import changes, chapterstore, ids, issues, novels, refs, reviews
from novel_platform.storage import jobs as store
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import polish, route_ideas, unrecorded
from novel_platform.writing.chapter_update import clear_if_gone, update_chapter
from novel_platform.writing.check import BLOCK
from novel_platform.writing.desk import Desk
from novel_platform.writing.draft import UNFINISHED

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND, OPINION, MERGE = "review", "opinion", "merge"  # 这几种活在 jobs 表里的名字：审核、改一条意见、几章合成一章
KINDS = (KIND, OPINION, MERGE)
_FAILED = "更新失败，请稍后重试"
_log = logging.getLogger(__name__)


def owner(card_id: str) -> str:
    """审核占的位。"""
    return f"review:{card_id}"


# ---- 起 ----


def start_due(service: "Service", novel_id: str, card_id: str, *, auto: bool = False) -> dict | None:
    """该审就在后台审，返回这件活；不用审、现在起不成是 None，不报错。"""
    try:
        with novels.session(service.root, novel_id) as s:
            span = reviews.due(s, card_id)
        return span and _start(service, novel_id, card_id, span, auto=auto, check=True)
    except Exception:  # noqa: BLE001 调它的是写章那件活：什么错都不能让写好的章变成出错
        _log.info("这一段先不审", exc_info=True)
        return None


def start_asked(service: "Service", novel_id: str, card_id: str, stage_id: str | None = None) -> dict:
    """作者让现在审一次，给了阶段就审那个阶段。没有写完的章、已经在审，当场报错。"""
    with novels.session(service.root, novel_id) as s:
        chapter_ids = reviews.asked(s, card_id, stage_id)
    if not chapter_ids:
        raise InvalidInput("这个阶段还没有写完的章" if stage_id else "还没有写完的章可以审")
    return _start(service, novel_id, card_id, {"why": reviews.ASKED, "chapter_ids": chapter_ids})


def _start(
    service: "Service", novel_id: str, card_id: str, span: dict, *, auto: bool = False, check: bool = False
) -> dict:
    """check：占住位以后再对一次该不该审，两处同时来问只起一次。"""
    with novels.session(service.root, novel_id) as s:
        review_id = ids.new_id(s)

    same = _superseded(service, novel_id, card_id, span["chapter_ids"])

    def accept(given: dict) -> None:
        with novels.session(service.root, novel_id) as s:
            if check and reviews.due(s, card_id) != span:
                raise Conflict("这一段刚审过")
            reviews.add(s, card_id, span["chapter_ids"], span["why"], review_id)
        given["again"] = [i for job in same for i in _debts(service, novel_id, job) if i in span["chapter_ids"]]

    detail = {"review_id": review_id, "card_id": card_id, **span, "auto": auto, "round": 0, "told": False, "dropped": 0}
    made = _launch(service, novel_id, card_id, detail, accept)
    for job in same:
        service.jobs.dismiss(novel_id, job["id"])
    return made


def _superseded(service: "Service", novel_id: str, card_id: str, chapter_ids: list[str]) -> list[dict]:
    """以前断掉、停下的审核里，审的几章这一次全都会再审的：新的开始就收掉，不然报错一件件攒着。"""
    there = {x["id"] for x in chapterstore.read_card_chapters(service.root, novel_id, card_id)}
    return [
        x
        for x in service.jobs.snapshot(novel_id)["jobs"]
        if x["owner_id"] == owner(card_id)
        and x["kind"] == KIND
        and x["state"] in store.UNFINISHED
        and there.intersection(x["detail"]["chapter_ids"]) <= {*chapter_ids}
    ]


def _launch(service: "Service", novel_id: str, card_id: str, detail: dict, accept: Callable[[dict], None]) -> dict:
    """accept 收这件活的 detail，和占位同一个事务，能往里补。"""
    for task in (Task.WRITING, Task.REVIEW, Task.AFTER):  # 审到一半才发现有一家没连上，就白审了
        service.models.get(task)
    told = _told(service, novel_id, card_id, detail["chapter_ids"])
    label, call = f"审核{told}", trace.Job(f"审核_{told.replace(' ', '')}")

    def work(job: Job) -> None:
        _work(Desk(job, service, card_id, call, detail["auto"]), given)

    given = {"again": [], "change_ids": [], **detail, "at": None, "notes": []}
    return service.jobs.start(
        novel_id, owner(card_id), KIND, label, work, given, accept=lambda: accept(given), keep=KIND
    )


def _told(service: "Service", novel_id: str, card_id: str, chapter_ids: list[str]) -> str:
    """第几章到第几章，全书的号，不连着的分开写；都没了是空串。"""
    chapters = chapterstore.read_card_chapters(service.root, novel_id, card_id)
    with novels.session(service.root, novel_id) as s:
        order = Timeline(s)
        numbers = [order.shown(x) for x in chapters if x["id"] in chapter_ids]
    if not numbers:
        return ""
    counter = count()
    runs = [list(run) for _, run in groupby(numbers, key=lambda n: n - next(counter))]
    return f"第 {'、'.join(f'{x[0]}～{x[-1]}' if len(x) > 1 else str(x[0]) for x in runs)} 章"


def looked_at(service: "Service", novel_id: str, review: dict) -> str:
    """这一次真看过的是第几章到第几章，按现在的号；审着时重写了的不算。"""
    seen = [i for i in review["chapter_ids"] if i not in review["skipped"]]
    return _told(service, novel_id, review["card_id"], seen)


# ---- 审 ----


def _work(desk: Desk, detail: dict) -> None:
    label = desk.job.label.removeprefix("审核")
    record = changes.recording(
        desk.root,
        desk.novel_id,
        who="ai",
        kind=changes.WRITE,
        summary=f"AI 审了{label}",
        target=refs.card_ref(desk.card_id),
    )
    with novels.session(desk.root, desk.novel_id) as s:
        drafts = reviews.drafts_now(s, detail["chapter_ids"])
        reviews.put(s, detail["review_id"], drafts=drafts)
    span = polish.Span(detail["review_id"], drafts, detail["round"])
    act = polish.polish_card if detail["why"] == reviews.CARD else polish.polish_span
    with record as change:
        desk.job.progress(change_ids=[*detail["change_ids"], change.id])
        try:
            notes = act(desk, span)
            again = _owed(desk, span, detail.get("again", []))
            for chapter_id in again:
                notes += _record_again(desk, span, chapter_id)
                again = [x for x in again if x != chapter_id]
                desk.job.progress(again=again)
        except Exception:
            _leave_marks(desk, span)
            raise
    with desk.job.saving(notes=notes, at=None), novels.session(desk.root, desk.novel_id) as s:
        now = reviews.drafts_now(s, list(drafts))
        rows = {i: s.get(Chapter, i) for i in drafts}
        rewritten = [i for i, x in rows.items() if x and (x.status != chapterstore.DONE or now[i] != drafts[i])]
        reviews.put(s, span.review_id, skipped=rewritten, done=True)


def _owed(desk: Desk, span: polish.Span, before: list[str]) -> list[str]:
    """改过的章里，记下的变化引的原文没有了的，要照现在的正文重新记。先记在活上，不借章上的 update_error：
    那是「变化没记上」，会挡着定下一章。"""
    there = [x["id"] for x in span.chapters(desk)]
    with desk.job.saving() as detail:
        again = [
            i for i in there if (_edited(desk.at, span.review_id, i) and clear_if_gone(*desk.at, i)) or i in before
        ]
        detail["again"] = again
    return again


def _edited(at: tuple, review_id: str, chapter_id: str) -> bool:
    rounds = chapterstore.read_work(*at, chapter_id)["rounds"]
    return any(x.get("review_id") == review_id and x["edits"] for x in rounds)


def _record_again(desk: Desk, span: polish.Span, chapter_id: str) -> list[str]:
    """返回要告诉作者的话。没记成才标在章上，由待处理里的「重试」接着；这时已经重写、删掉的不用管。"""
    if not any(x["id"] == chapter_id for x in span.chapters(desk)):
        return []
    desk.job.progress("updating", at=chapter_id)
    dropped: list[str] = []
    try:
        update_chapter(desk, chapter_id, dropped)
    except NovelPlatformError:
        _log.warning("审核以后重新记变化失败", exc_info=True)
        _mark(desk, [chapter_id], _FAILED)
    with novels.session(desk.root, desk.novel_id) as s:
        return unrecorded.told(dropped, Timeline(s).number(chapter_id))


def _leave_marks(desk: Desk, span: polish.Span) -> None:
    """停了、出错了：改过的章变化还没重新记的，标在章上，作者看得到、也接得上。"""
    try:
        _mark(desk, _owed(desk, span, desk.job.detail().get("again", [])), UNFINISHED)
    except Exception:  # noqa: BLE001 活已经被收走、章没了：不能盖过正在传的那个错误
        _log.warning("标上还没记变化的章失败", exc_info=True)


def _mark(desk: Desk, chapter_ids: list[str], error: str) -> None:
    with desk.job.saving(again=[], marked=chapter_ids if error == UNFINISHED else []):
        for chapter_id in chapter_ids:
            chapterstore.update_chapter(*desk.at, chapter_id, {"update_error": error})


# ---- 停、接着来 ----


def under_way(service: "Service", novel_id: str, chapter_ids: set[str] | None = None) -> list[dict]:
    """正在审（正在照他的话改意见、正在合成）这几章里哪一章的活；不给是全书的。"""
    rows = [service.jobs.read(novel_id, x.id) for x in service.jobs.running(novel_id)]
    return [
        x
        for x in rows
        if x and x["kind"] in KINDS and (chapter_ids is None or chapter_ids.intersection(x["detail"]["chapter_ids"]))
    ]


@contextmanager
def paused(service: "Service", novel_id: str, chapter_ids: set[str] | None = None) -> Iterator[None]:
    """里面要撤销、退回，会动到这几章（不给是全书）：先停掉正在审它们的，做完自己接着审。
    撤掉的就是这次审核自己改的，不接：接着审会把他刚撤的又改一遍。"""
    held = under_way(service, novel_id, chapter_ids)
    for job in held:
        service.jobs.stop_and_wait(novel_id, job["owner_id"])
    held = [x for job in held if (x := service.jobs.read(novel_id, job["id"])) and x["state"] == store.STOPPED]
    before = [_undone(service, novel_id, x) for x in held]
    try:
        yield
    finally:
        for job, was in zip(held, before):
            if _undone(service, novel_id, job) == was:
                _pick_up(service, novel_id, job)


def _undone(service: "Service", novel_id: str, job: dict) -> dict[str, bool]:
    return changes.undone_among(service.root, novel_id, job["detail"].get("change_ids", []))


def _pick_up(service: "Service", novel_id: str, job: dict) -> None:
    card_id = job["owner_id"].removeprefix(owner(""))
    try:
        if job["kind"] == KIND and not _told(service, novel_id, card_id, job["detail"]["chapter_ids"]):
            service.jobs.dismiss(novel_id, job["id"])  # 审的几章都撤没了：这一次没有东西可审，也没有东西可看
            with novels.session(service.root, novel_id) as s:
                reviews.drop(s, job["detail"]["review_id"])
            return
        resume(service, novel_id, job)
    except NovelPlatformError as exc:  # 接不上就停在那里，页面上能点「接着审」
        _log.info("审核没接上：%s", exc)


def resume(service: "Service", novel_id: str, job: dict) -> dict:
    """接着一件停了、出错、中断的，返回新的那件活。审核的轮数接着数，已经改过的不重做。"""
    if job["state"] not in store.UNFINISHED:
        raise InvalidInput("这一次已经审完了")
    card_id, detail = job["owner_id"].removeprefix(owner("")), job["detail"]
    if job["kind"] == OPINION:
        return revise(service, novel_id, card_id, detail["item"], detail["text"])
    if job["kind"] == MERGE:
        return merge(service, novel_id, _idea(service, novel_id, detail["item"]))
    if not _told(service, novel_id, card_id, detail["chapter_ids"]):
        raise InvalidInput("这一次审的几章都没有了")
    with novels.session(service.root, novel_id) as s:
        rows = [s.get(Chapter, i) for i in detail.get("marked", [])]
        marked = [x.id for x in rows if x and x.update_error == UNFINISHED]  # 他已经自己点过「接着做」的不用再记

    def accept(_: dict) -> None:
        with novels.session(service.root, novel_id) as s:
            for chapter_id in marked:
                s.get_one(Chapter, chapter_id).update_error = ""

    detail = {**detail, "again": [*detail.get("again", []), *marked], "marked": []}
    made = _launch(service, novel_id, card_id, detail, accept)
    service.jobs.dismiss(novel_id, job["id"])
    return made


def give_up(service: "Service", novel_id: str, job: dict) -> None:
    """作者说断掉的那一次不用接了。还没重新记变化的章标上，不能悄悄少记。"""
    at = service.root, novel_id, job["owner_id"].removeprefix(owner(""))
    with novels.session_with_files(service.root, novel_id):
        for chapter_id in _debts(service, novel_id, job):
            chapterstore.update_chapter(*at, chapter_id, {"update_error": UNFINISHED})


def _debts(service: "Service", novel_id: str, job: dict) -> list[str]:
    """断掉的这一次改过、还没重新记变化的章：软件突然关掉时来不及标。在调用方的事务里调。"""
    at, detail = (service.root, novel_id, job["owner_id"].removeprefix(owner(""))), job["detail"]
    chapters = chapterstore.read_card_chapters(*at, statuses=(chapterstore.DONE,))
    edited = [x["id"] for x in chapters if not x["update_error"] and _edited(at, detail["review_id"], x["id"])]
    return [i for i in edited if clear_if_gone(*at, i) or i in detail.get("again", [])]


def go_on(service: "Service", novel_id: str, review_id: str) -> dict:
    """接着审停下的那一次。"""
    with novels.session(service.root, novel_id) as s:
        reviews.read(s, review_id)
    job = job_of(service.jobs.snapshot(novel_id)["jobs"], review_id)
    if job is None:
        raise InvalidInput("这一次已经审完了")
    return resume(service, novel_id, job)


def job_of(jobs: list[dict], review_id: str) -> dict | None:
    """做这一次审核的那件活；早就审完、记录清掉了的是 None。"""
    return next((x for x in reversed(jobs) if x["kind"] == KIND and x["detail"]["review_id"] == review_id), None)


# ---- 一条意见，照作者的一句话重写 ----


class _Again(route_ideas.Said):
    fix: NonEmptyStr = route_ideas.Field(alias="怎么改")
    moves: Numbers = route_ideas.Field([], alias="会动哪几章")
    clash: str = route_ideas.Field("", alias="对不上")


def _idea(service: "Service", novel_id: str, item: str) -> dict:
    with novels.session(service.root, novel_id) as s:
        return route_ideas.find(s, ids.id_of(item))


def revise(service: "Service", novel_id: str, card_id: str, item: str, text: str) -> dict:
    """在后台照 text 改这一条，返回这件活。item 是 issue:<问题 id> 或 map:<提议 id>，和待处理里的编号一样；改完还是这一条。"""
    if not text.strip():
        raise InvalidInput("写一句想怎么改")
    look = _look_idea if item.startswith("map:") else _look_issue
    about = look(service, novel_id, item)[0]  # 定过了的当场报错
    label = "照你的话改这条意见"

    def work(job: Job) -> None:
        _unless_gone(service, novel_id, card_id, lambda: rewrite(job))

    def rewrite(job: Job) -> None:
        desk = Desk(job, service, card_id, trace.Job(label))
        chapter_id, told, op, put = look(service, novel_id, item)
        numbers = route_ideas.numbers_of(*desk.at)
        chapter = chapterstore.read_card_chapter(*desk.at, chapter_id)
        number = next((n for n, i in numbers.items() if i == chapter_id), chapter["position"])
        titles = "\n".join(f"第 {n} 章" for n in numbers)
        user = joined(
            section("原来的意见", told({i: n for n, i in numbers.items()})),
            section("这张卡写完的章", titles),
            section(f"第 {number} 章的正文", chapter["body"].strip()),
            section("作者的想法", text.strip()),
        )

        def parse(reply: str) -> tuple[_Again, dict | None]:
            said = read_reply(_Again, reply, "这一条意见")
            return said, route_ideas.read(op, said, chapter_id, numbers) if op else None

        said, cells = ask(desk.model(Task.REVIEW), "opinion_revise", user, parse, 1, block=BLOCK, offer=desk.offer())
        how = "\n".join(filter(None, [said.fix, said.clash and f"会对不上的：{said.clash}"]))
        record = changes.recording(
            desk.root, novel_id, who="ai", summary="照你的话改了一条意见", target=refs.card_ref(card_id)
        )
        with record, job.saving():
            put(how, [numbers[n] for n in said.moves if n in numbers], cells)

    detail = {"item": item, "text": text, "chapter_ids": [about]}
    return service.jobs.start(novel_id, owner(card_id), OPINION, label, work, detail, keep=KIND)


def _unless_gone(service: "Service", novel_id: str, card_id: str, act: Callable[[], None]) -> None:
    """AI 想的这段时间里，那一条已经定掉、收掉了：不算出错，在对话里说清为什么。留成「没做完」他也接不上。"""
    try:
        act()
    except (Conflict, NotFound, InvalidInput) as exc:
        told = {"kind": OPINION, "title": "这一条已经收掉了", "body": str(exc), "link": f"inbox:{card_id}"}
        service.chat.tell(novel_id, "report", told)


def _look_issue(service: "Service", novel_id: str, item: str) -> tuple:
    """这一条：(说的是哪一章, 写给模型看的样子, 是哪一种改图, 改好了怎么存)。"""
    with novels.session(service.root, novel_id) as s:
        issue = issues.open_one(s, ids.id_of(item))
        mine = reviews.opinions(s).get(issue.id)
        if mine is None or issue.chapter_id is None:
            raise InvalidInput("这一条不是审出来的意见，不能这样改")
        issue_id, chapter_id, text, how, quote = issue.id, issue.chapter_id, issue.text, issue.suggestion, issue.quote

    def told(numbers: dict[str, int]) -> str:
        where = f"第 {numbers[chapter_id]} 章" if chapter_id in numbers else ""
        lines = (where, f"毛病：{text}", quote and f"原句：{quote}", how and f"怎么改：{how}")
        return "\n".join(filter(None, lines))

    def put(new: str, moves: list[str], cells: None) -> None:
        with novels.session(service.root, novel_id) as s:
            issues.open_one(s, issue_id).suggestion = new
            reviews.change_opinion(s, issue_id, revised=True, chapters=moves or mine["chapters"], failed="")

    return chapter_id, told, "", put


def _look_idea(service: "Service", novel_id: str, item: str) -> tuple:
    """同 _look_issue，说的是一条改图的提议。"""
    idea = _idea(service, novel_id, item)

    def told(numbers: dict[str, int]) -> str:
        cells = route_ideas.written(idea, numbers)
        shown = {"第几章": numbers.get(idea["chapter_id"], ""), "毛病": idea["text"], "怎么改": idea["how"], **cells}
        return "\n".join(f"{k}：{'、'.join(map(str, v)) if isinstance(v, list) else v}" for k, v in shown.items() if v)

    def put(new: str, moves: list[str], cells: dict) -> None:
        with novels.session(service.root, novel_id) as s:
            now = route_ideas.find(s, idea["id"])
            more = {"affects": moves} if moves else {}
            route_ideas.change(s, now, **cells, **more, how=new, revised=True, merged=None)

    return idea["chapter_id"], told, route_ideas.NAMES[idea["op"]], put


# ---- 几章合成一章，先合好给他看 ----


def merge(service: "Service", novel_id: str, idea: dict) -> dict:
    """在后台写出合好的一章，存在那条提议上等他点头，返回这件活。"""
    label, item = "合成一章", f"map:{idea['id']}"

    def work(job: Job) -> None:
        _unless_gone(service, novel_id, idea["card_id"], lambda: write(job))

    def write(job: Job) -> None:
        desk = Desk(job, service, idea["card_id"], trace.Job(label))
        merged = route_ideas.merge(desk, idea)
        with job.saving(), novels.session(desk.root, novel_id) as s:
            route_ideas.change(s, route_ideas.find(s, idea["id"]), merged=merged)

    detail = {"item": item, "chapter_ids": idea["chapter_ids"]}
    return service.jobs.start(novel_id, owner(idea["card_id"]), MERGE, label, work, detail, keep=KIND)
