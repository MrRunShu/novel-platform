"""写章：在后台一章一章地写，页面从这本书的事件流里看进度和逐字输出（见 jobs.py）。

一件写章的活可以写一章，也可以按顺序写几章，或者把这张卡没写的章全写完。每一章的步子（落在活的 step 上）：
  prepare 作者改过章纲就重对停在哪，拼写章组件 → writing 流式出正文，隔几秒自动存成半成品 → compressing（超过硬上限才有，压缩一次）
  → after 概述、章末检查、写完后更新
正文一齐就落笔并记改动，中间不再调模型，活同时换到 after 这一步；这之后被叫停、出错、软件被关，章都是写完的、撤得掉的，
没做完的概述和写完后更新由章上的 update_error 标着，章页的"重试"补齐（finish_after）。
正文还没齐时被叫停或出错：已写的存成半成品；还没出首字就原样不动。
每一章从开写到更新做完算一次改动（changes.recording），自动存盘、以后补的更新都在里面：断在哪一步都能整个撤掉。
没干完的活用 resume_writing 接着来：该接着写、重新写还是只补更新，按停下的那一章的现状定。
活的 detail：items 是按顺序要写的章，rest 是写完它们还接不接着写剩下的；
chapter_id、position、mode、target_words 是正在写的那一章；wrote / total 是写完几章、一共几章；
done 是写完的每一章 [{chapter_id, position, title, chars, change_id, check, proposed, over_limit, summary, compressed}]；
停止、出错时另有 chars（这一章已写的字数）、change_id（记过改动才有）。
"""

import logging
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from novel_platform.errors import InvalidInput, NovelPlatformError
from novel_platform.jobs import Job
from novel_platform.llm import context, trace
from novel_platform.llm.client import ask, load_prompt, stream_text
from novel_platform.llm.models import Task
from novel_platform.llm.usage import block_tag
from novel_platform.next_step import NO_PLANNED_CHAPTERS
from novel_platform.planning.chapters import sync_outline
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    authors,
    cardstore,
    changelog,
    changes,
    chapterstore,
    mdsections,
    novels,
    proposals,
    refs,
)
from novel_platform.storage import jobs as store
from novel_platform.writing import bundle as bundle_mod
from novel_platform.writing.chapter_check import HARD_LIMIT, check_chapter, compress_if_over, han_count
from novel_platform.writing.lines_update import propose_for_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service

MODES = ("new", "continue", "rewrite")
KIND = "write"  # 这种活在 jobs 表里的名字
FINISH = "finish"  # 正文已经落笔、只补更新：只由 resume_writing 排进来，不是作者能点的
AFTER = "after"  # 正文落笔之后那一步的名字
UPDATE_PENDING = "写完后的更新还没做完。"  # 落笔时先记在章上，更新做完才清掉
_BLOCK = "写章"
_JOB_NAMES = {"new": "写章", "continue": "续写", "rewrite": "重写", FINISH: "补更新"}  # 排查轨迹的文件名
_VERBS = {"new": "写", "continue": "续写", "rewrite": "重写", FINISH: "补更新"}
_TITLE_BODY_CHARS = 600  # 补章名时只给模型正文的开头：起个章名不需要整章
_TITLE_MAX = 12  # 回复超过这个字数就当没起成（模型多半是在解释，不是在给章名）
_TITLE_SYSTEM = (
    "你是小说编辑。用户会给你一章小说的“章纲”和这一章正文的开头，请给这一章起一个章名。"
    "只回答章名本身：4 到 10 个字，不要“#”，不要引号、书名号、句号，不要解释，不要换行。"
)

_log = logging.getLogger(__name__)


# ---- 把"# 标题"行从流里分出来 ----


class _TitleSplitter:
    """模型输出的第一行是"# 标题"：标题一完整就发 title，其后只发正文；第一行不是标题就全当正文。"""

    def __init__(self) -> None:
        self._head = ""
        self._decided = False
        self._lead = False  # 标题后的空行不算正文，要吃掉

    def _body(self, text: str) -> list[tuple[str, str]]:
        if self._lead:
            text = text.lstrip("\n")
            self._lead = not text
        return [("token", text)] if text else []

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if self._decided:
            return self._body(chunk)
        self._head += chunk
        head = self._head
        if len(head) < 2 and "# ".startswith(head):
            return []  # 还看不出第一行是不是标题
        if not head.startswith("# "):
            self._decided = True
            return [("token", head)]
        newline = head.find("\n")
        if newline < 0:
            return []
        self._decided, self._lead = True, True
        return [("title", head[2:newline].strip())] + self._body(head[newline + 1 :])

    def flush(self) -> list[tuple[str, str]]:
        """流结束时还没凑出完整第一行：整段输出只有标题，或只有一两个字。"""
        if self._decided or not self._head:
            return []
        self._decided = True
        if self._head.startswith("# "):
            return [("title", self._head[2:].strip())]
        return [("token", self._head)]


# ---- 一次写章 ----


@dataclass
class _Run:
    service: "Service"
    novel_id: str
    card_id: str
    mode: str  # MODES 之一或 FINISH，是实际的模式：new 碰上写到一半的章时已经按 continue 处理
    existing: dict  # 要写的那一章（new 时是待写章）
    chapter_id: str
    target_no: int  # 它是本卡第几章（含待写章）
    idea: str

    @property
    def ref(self) -> str:
        return refs.chapter_ref(self.chapter_id)

    @property
    def where(self) -> dict:
        """事件里标明是哪一章：id 给程序用，position（第几章）给界面显示。"""
        return {"chapter_id": self.chapter_id, "position": self.target_no}


def _prepare(service: "Service", novel_id: str, card_id: str, mode: str, chapter_id: Optional[str], idea: str) -> _Run:
    """认出要写的是哪一章并校验。开始一件活之前调一次（无效的请求不占位），轮到每一章时再调一次（章表可能变了）。"""
    if mode not in (*MODES, FINISH):
        raise InvalidInput(f"mode 必须是 {' / '.join(MODES)}：{mode!r}")
    if service.chapter_task is None:
        raise InvalidInput("未配置规划指导文件")
    root = service.root
    chapters = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=chapterstore.CHAPTER_STATUSES)
    if chapter_id is not None:
        chapterstore.check_chapter_id(chapter_id)
    if mode == "new":
        # 目标是"下一个要写的章"：待写的就写它；写到一半的接着写（比如双击"写这一章"，旧任务刚把它存成半成品）
        existing = chapterstore.next_to_write(chapters)
        if existing is None:
            raise InvalidInput(NO_PLANNED_CHAPTERS)
        if chapter_id not in (None, existing["id"]):
            raise InvalidInput("这一章不是下一个要写的章，请先写前面的章")
        if existing["status"] == chapterstore.PARTIAL:
            mode = "continue"
        elif not existing["story"]:
            raise InvalidInput("这一章还没有写要讲什么，请先写一段，或先分章")
        elif existing["out_of_date"]:
            raise InvalidInput(
                f"剧情改过，第 {existing['position']} 章的章纲跟不上了，先不写。请重新分章；"
                "这一章要是你改过的，重新分章不会动它，请自己改一下章纲"
            )
    else:
        if chapter_id is None:
            raise InvalidInput(f"{mode} 要给 chapter_id")
        existing = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)
        if mode == FINISH:
            return _Run(service, novel_id, card_id, mode, existing, chapter_id, existing["position"], "")
        if existing["status"] == chapterstore.PLANNED:
            raise InvalidInput("这一章还没写，请用写这一章，不是续写或重写")
        if mode == "continue" and not existing["partial"]:
            raise InvalidInput("这一章已经写完，不能接着写")
    return _Run(service, novel_id, card_id, mode, existing, existing["id"], existing["position"], idea.strip())


class _Draft:
    """正在写的这一章：模型到目前为止输出的原文，和由它拼出的标题、正文。"""

    def __init__(self, job: Job, run: _Run) -> None:
        self._job = job
        self._run = run
        self.raw = ""
        self._stored = False
        self.new_snapshot: dict | None = None  # 这次要存的写章组件快照；沿用原来的（续写）就没有

    def parts(self) -> tuple[str, str]:
        if self._run.mode == "continue":  # 输出没有标题，直接接在已写的正文后面
            return self._run.existing["title"], self._run.existing["body"] + self.raw
        title, body = mdsections.parse_chapter_text(self.raw)
        return self._run.existing["title"] or title.strip(), body

    def save(self) -> None:
        """自动存盘，停止、出错时补存。"""
        with self._job.saving():
            self.store()

    def store(self) -> None:
        """把到目前为止写的存成半成品。只在 job.saving 里调。"""
        run = self._run
        if not self._stored:
            self._replace_old()
            self._stored = True
        title, body = self.parts()
        at = (run.service.root, run.novel_id, run.card_id)
        chapterstore.write_chapter_partial(*at, title, body, chapter_id=run.chapter_id)
        self.mark_ai()  # 停止后再接着写：这些段落得已经是 ai，否则写完时会被当成"没标记的旧内容"算作者的

    def mark_ai(self) -> None:
        run = self._run
        text = refs.read_ref(run.service.root, run.novel_id, run.ref)
        authors.mark(run.service.root, run.novel_id, run.ref, text, "ai")

    def _replace_old(self) -> None:
        """第一次存盘，旧正文从这时起才不算数：没等到首字就停下的话，原章和跟着它的东西都原样不动。"""
        run = self._run
        fields = {"update_error": ""}
        if run.mode == "rewrite":  # 换成新写的正文了，不再是跟不上剧情的那一份
            fields["out_of_date"] = False
        if self.new_snapshot is not None:  # 快照记的是开写那一刻发出去的内容
            fields["bundle"] = self.new_snapshot
        chapterstore.update_chapter(run.service.root, run.novel_id, run.card_id, run.chapter_id, fields)
        if run.mode != "new":  # 旧正文的待确认提议作废，已确认记录的位置也对不上新正文了
            with novels.session(run.service.root, run.novel_id) as s:
                proposals.drop_proposals(s, [run.chapter_id], clear_positions=True)


def _with_idea(snapshot: dict, fresh_sections: list[dict]) -> dict:
    idea = [s for s in fresh_sections if s["key"] == "idea"]
    return {**snapshot, "sections": [s for s in snapshot["sections"] if s["key"] != "idea"] + idea}


def _clean_summary(reply: str) -> str:
    """模型常守不住字数：超过上限就截到最近的句号，没有句号就硬截。"""
    text = reply.strip()
    if len(text) <= chapterstore.CHAPTER_SUMMARY_MAX:
        return text
    cut = text[: chapterstore.CHAPTER_SUMMARY_MAX]
    end = cut.rfind("。")
    return cut[: end + 1] if end >= 0 else cut


def _emit(job: Job, draft: _Draft, splitter: Optional[_TitleSplitter], text: str, *, final: bool = False) -> None:
    pieces = [("token", text)] if splitter is None else (splitter.flush() if final else splitter.feed(text))
    for name, piece in pieces:
        if name == "title":
            job.live(title=draft.parts()[0])
        else:
            job.token(piece)


def _write_one(job: Job, run: _Run, autosave_every: float, clock: Callable[[], float]) -> dict:
    """写一章，整个算一次改动，返回这一章的结果（见文件开头 detail 的 done）。写不成抛出：被叫停是 Stopped，别的是出错。"""
    summary = f"AI {_VERBS[run.mode]}了第 {run.target_no} 章"
    writing = changes.recording(
        run.service.root, run.novel_id, who="ai", kind=changes.WRITE, summary=summary, target=run.ref
    )
    with writing as change:
        return _write(job, run, change, autosave_every, clock)


def _write(job: Job, run: _Run, change: changelog.Change, autosave_every: float, clock: Callable[[], float]) -> dict:
    service = run.service
    root = service.root
    draft = _Draft(job, run)
    landed = False  # 正文已经落笔：之后不能再把半成品存回去
    written = run.existing["body"] if run.mode == "continue" else ""
    job.live(chapter_id=run.chapter_id, title=run.existing["title"], text=written)
    job.progress("prepare", **run.where, mode=run.mode, target_words=None, chars=0, change_id=None)
    try:
        guide = service.chapter_task
        call = _call(run)
        model = service.model_for(run.novel_id, Task.WRITING, call)
        checkers = after_models(service, run.novel_id, call)  # 现在就取：不能写完了才发现审核用的那家没连上
        sync_outline(job, service, run.card_id, run.chapter_id, call)
        old_bundle = chapterstore.read_bundle(root, run.novel_id, run.card_id, run.chapter_id)
        bundle = bundle_mod.assemble_bundle(
            root,
            run.novel_id,
            run.card_id,
            run.chapter_id,
            guide=guide,
            idea=run.idea,
        )
        # 续写沿用开写时的快照（检查对照它）；模型这次收到的是现拼的组件加上已写出的部分。
        # 作者这次续写时新给了要求的话，快照里的"作者的要求"换成新的，章页看到的才是模型实际收到的
        snapshot = old_bundle if run.mode == "continue" and old_bundle else bundle
        if snapshot is old_bundle and run.idea:
            snapshot = _with_idea(old_bundle, bundle["sections"])
        if snapshot is not old_bundle:
            draft.new_snapshot = snapshot
        sections = bundle["sections"]
        if run.mode == "continue":
            sections = [*sections, context.partial_section(run.existing["body"])]
        user = context.chapter_bundle(sections)
        job.progress("writing", target_words=guide.get("target_words"))

        messages = [SystemMessage(load_prompt("plan_chapter_draft")), HumanMessage(user)]
        splitter = None if run.mode == "continue" else _TitleSplitter()
        last_save = clock()
        for text in stream_text(model, messages, tags=[block_tag(_BLOCK)], role="plan_chapter_draft"):
            draft.raw += text
            _emit(job, draft, splitter, text)
            now = clock()
            if now - last_save >= autosave_every:
                draft.save()
                last_save = now
        _emit(job, draft, splitter, "", final=True)

        title, body = draft.parts()
        body = body.strip()
        compressed = None
        try:  # 正文已经齐了。这时被叫停：章照样落笔，只是不再为章名、压缩去调模型
            if run.mode != "continue" and not title:  # 续写的输出没有标题行，不处理
                title = _fill_title(run, model, body)
            before = han_count(body)
            if before > HARD_LIMIT:
                job.progress("compressing", han_chars=before, limit=HARD_LIMIT)
                new_title, new_body, _ = compress_if_over(model, title, body, block=_BLOCK)
                if new_body != body:
                    title, body = run.existing["title"] or new_title, new_body
                    compressed = {"before": before, "after": han_count(body)}
        except Stopped:
            pass
        if run.mode != "continue" and not title:
            title = f"第 {run.target_no} 章"
        with job.saving(AFTER, chars=len(body), change_id=change.id):
            draft.store()  # finish_chapter 只覆盖已有的章；写得太快还没自动存过盘时，先让这一章存在
            chapterstore.update_chapter(  # 清掉旧稿的概述和检查，标上更新没做完
                root,
                run.novel_id,
                run.card_id,
                run.chapter_id,
                {"summary": "", "check": None, "update_error": UPDATE_PENDING},
            )
            chapterstore.finish_chapter(root, run.novel_id, run.card_id, run.chapter_id, title, body)
            draft.mark_ai()  # 压缩过、补过章名的，和刚才存的半成品不一样
            if added := _add_people(run, body):
                change.summary += f"，出场人物加了{'、'.join(added)}"
        landed = True
    except Exception as exc:  # 被叫停也到这里
        if not landed:
            _give_up(job, run, draft, change)
        if isinstance(exc, (Stopped, NovelPlatformError)):
            raise
        raise RuntimeError(f"写章出错: {exc}") from exc  # 自动存盘的 OSError 等：给作者看的话前面说明是写章

    job.check()  # 落笔之前就被叫停了：到此为止，没做的事章上标着
    return _after(job, run, checkers, title, body, change_id=change.id, compressed=compressed)


def _finish_one(job: Job, run: _Run) -> dict:
    """正文早就落笔的一章：只把更新补齐。返回值同 _write_one。"""
    title, body = run.existing["title"], run.existing["body"]
    job.live(chapter_id=run.chapter_id, title=title, text=body)
    with same_change(run.service.root, run.novel_id, run.chapter_id) as change:
        job.progress(AFTER, **run.where, mode=run.mode, target_words=None, chars=len(body), change_id=change.id)
        models = after_models(run.service, run.novel_id, _call(run), checked=run.existing["check"] is not None)
        return _after(job, run, models, title, body, change_id=change.id, compressed=None)


def same_change(root: Path, novel_id: str, chapter_id: str) -> AbstractContextManager[changelog.Change]:
    """补做一章的更新时用：记进写这一章的那次改动，撤那一次就连更新提的东西一起撤。那次的记录已经清掉了，就另记一次。"""
    ref = refs.chapter_ref(chapter_id)
    change_id = changes.last_done(root, novel_id, changes.WRITE, ref)
    if change_id:
        return changes.continuing(root, novel_id, change_id)
    return changes.recording(root, novel_id, who="ai", kind=changes.WRITE, summary="补做了写完后的更新", target=ref)


def _after(job: Job, run: _Run, models: dict[Task, BaseChatModel], title: str, body: str, **landed) -> dict:
    after = finish_after(job, run.service, run.novel_id, run.card_id, run.chapter_id, models)
    return {
        **run.where,
        "title": title,
        "chars": len(body),
        "over_limit": han_count(body) > HARD_LIMIT,
        **landed,
        **{key: after[key] for key in ("summary", "check", "proposed")},
    }


def _call(run: _Run) -> trace.Job:
    """写一章的全部调用记在同一个轨迹文件里。"""
    return trace.Job(f"{_JOB_NAMES[run.mode]}_第{run.target_no}章", chapter=run.chapter_id)


def after_models(
    service: "Service", novel_id: str, call: trace.Job, *, checked: bool = False
) -> dict[Task, BaseChatModel]:
    """finish_after 要用的模型。checked 是这一章的章末检查已经做过；做过、或检查关着，就不要审核的模型。"""
    review = [] if checked or not service.check_chapter_end else [Task.REVIEW]
    return {task: service.model_for(novel_id, task, call) for task in (Task.AFTER, *review)}


def finish_after(
    job: Job, service: "Service", novel_id: str, card_id: str, chapter_id: str, models: dict[Task, BaseChatModel]
) -> dict:
    """一章落笔之后的事：概述、章末检查、写完后更新。章上已经有的不重做，所以中途断掉以后再调一次就是补齐
    （章页的"重试"走这里）。返回 {summary, check, proposed, error}；失败不抛：原因记在章的 update_error 上，做完才清空。
    被叫停抛 Stopped，update_error 留着。"""
    root = service.root
    chapter = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)
    summary, check = chapter["summary"], chapter["check"]
    if not summary:
        ref = refs.chapter_ref(chapter_id)
        summary = _summarize(models[Task.AFTER], refs.read_ref(root, novel_id, ref))
        with job.saving():
            chapterstore.update_chapter(root, novel_id, card_id, chapter_id, {"summary": summary})
    if check is None:
        snapshot = chapterstore.read_bundle(root, novel_id, card_id, chapter_id)
        check = check_chapter(
            models.get(Task.REVIEW) if snapshot else None,
            text=chapter["body"],
            bundle=snapshot or {"withheld": []},
            plan_end=bundle_mod.plan_end(snapshot) if snapshot else "",
            block=_BLOCK,
        )
        with job.saving():
            chapterstore.update_chapter(root, novel_id, card_id, chapter_id, {"check": check})
    proposed, error = propose_for_chapter(
        service, novel_id, card_id, chapter_id, chapter["body"], models[Task.AFTER], job.saving
    )
    return {"summary": summary, "check": check, "proposed": proposed, "error": error}


def _give_up(job: Job, run: _Run, draft: _Draft, change: changelog.Change) -> None:
    """写不下去了（停止、出错）：把已写的存成半成品，把下场记到活上。
    记不上（活已经被收走、书没了）只记日志：不能盖过正在传的那个错误。"""
    try:
        if draft.raw:
            draft.save()
            change.summary += "（中途停止）"
        covered = draft.raw and run.mode == "rewrite"  # 原章被半成品盖住了，要给作者一个回得去的按钮
        job.progress(chars=len(draft.parts()[1]), change_id=change.id if covered else None)
    except Exception:
        _log.warning("补存写到一半的章失败", exc_info=True)


def _summarize(model, chapter_text: str) -> str:
    """失败不影响这一章：概述留空。"""
    try:
        return ask(model, "chapter_summary", chapter_text, _clean_summary, block=_BLOCK)
    except NovelPlatformError:
        _log.warning("生成章概述失败", exc_info=True)
        return ""


def _clean_title(reply: str) -> str:
    """回复里只留章名：取第一行，去掉“# ”、引号、书名号、句号；超过 _TITLE_MAX 个字返回空（当没起成）。"""
    lines = reply.strip().splitlines()
    title = lines[0].strip().lstrip("#").strip(" \t\"'“”‘’《》「」『』。.") if lines else ""
    return title if len(title) <= _TITLE_MAX else ""


def _fill_title(run: _Run, model, body: str) -> str:
    """没有章名、模型也没写时补一个：再问一次模型，起不成就用“第 N 章”。失败只记日志，不能让写好的章变成“写章出错”。"""
    user = f"章纲：{run.existing['story']}\n\n正文开头：\n{body[:_TITLE_BODY_CHARS]}"
    try:
        title = ask(model, "chapter_title", user, _clean_title, block=_BLOCK, system=_TITLE_SYSTEM)
    except Stopped:
        raise
    except Exception:
        _log.warning("补章名失败，改用“第 %d 章”", run.target_no, exc_info=True)
        title = ""
    if not title:
        _log.warning("补章名没有得到可用的章名，改用“第 %d 章”", run.target_no)
        title = f"第 {run.target_no} 章"
    return title


def _add_people(run: _Run, body: str) -> list[str]:
    """写完后把正文里出现的人物并进这张卡的"对应的人物"，返回新加了谁。失败只记日志：不能让写好的章变成"写章出错"。"""
    try:
        return cardstore.add_people_named_in(run.service.root, run.novel_id, run.card_id, body)
    except Exception:
        _log.warning("写章后更新出场人物失败", exc_info=True)
        return []


def _label(items: list[dict], positions: list[int], rest: bool) -> str:
    if rest:
        return "连续写章"
    if len(items) == 1:
        return f"{_VERBS[items[0]['mode']]}第 {positions[0]} 章"
    return f"{_VERBS[items[0]['mode']]}第 {'、'.join(map(str, positions))} 章"


def start_writing(
    service: "Service",
    novel_id: str,
    card_id: str,
    items: list[dict],
    *,
    rest: bool = False,
    autosave_every: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """在后台开始写章，马上返回这件活（jobs 表的一行）。校验和占位在返回之前做完：请求不合法、这张卡正有别的活，
    都当场报错，不留下一件注定失败的活。
    items 是按顺序要写的章 [{mode, chapter_id, idea}]：new 写下一个要写的章（chapter_id 可以不给），
    continue 接着写未写完的那一章，rewrite 重写它。rest 为真：items 写完后接着把这张卡没写的章一章章写完。"""
    if not items and not rest:
        raise InvalidInput("没有要写的章")
    queue = [{"mode": i["mode"], "chapter_id": i.get("chapter_id"), "idea": i.get("idea") or ""} for i in items]
    first = queue[0] if queue else {"mode": "new", "chapter_id": None, "idea": ""}
    first_run = _prepare(service, novel_id, card_id, **first)
    positions = [first_run.target_no]
    for item in queue[1:]:  # 后面几章只先认一下在不在；轮到它时再细查
        if item["chapter_id"] is None:
            raise InvalidInput("一次写几章时，每一章都要给 chapter_id")
        positions.append(
            chapterstore.read_card_chapter(service.root, novel_id, card_id, item["chapter_id"])["position"]
        )
    if queue:
        queue[0] = {**first, "chapter_id": first_run.chapter_id}
    chapters = chapterstore.read_card_chapters(service.root, novel_id, card_id, statuses=chapterstore.CHAPTER_STATUSES)
    named = {item["chapter_id"] for item in queue}
    unwritten = [c["id"] for c in chapters if c["status"] != chapterstore.DONE and c["id"] not in named]
    turn = changelog.current()  # 这次请求是聊天里哪一句话起的头：写入记在那一句头上，能跟着退回

    def work(job: Job) -> None:
        with changelog.scope(turn):
            with job.saving():
                service.mark_accepted(novel_id, card_id)  # 开始写就是认可；被拒绝的请求到不了这里
            _write_all(job, service, novel_id, card_id, queue, rest, autosave_every, clock)

    detail = {
        "wrote": 0,
        "total": len(queue) + (len(unwritten) if rest else 0),
        "done": [],
        "rest": rest,
        "items": queue,
    }
    return service.jobs.start(novel_id, card_id, KIND, _label(queue or [first], positions, rest), work, detail)


def resume_writing(service: "Service", novel_id: str, job_id: str) -> dict:
    """接着一件停了、出错、中断的写章，返回新的那件活。停下的那一章按现状决定做什么：
    正文已经落笔的只补更新，写到一半的接着写，还没落过笔的照原样重来；后面没写的照旧。"""
    job = service.jobs.read(novel_id, job_id)
    if job is None or job["kind"] != KIND or job["state"] not in (store.STOPPED, store.FAILED, store.INTERRUPTED):
        raise InvalidInput("没有可以接着写的，请重新开始")
    detail, card_id = job["detail"], job["owner_id"]
    left = detail["items"][detail["wrote"] :]
    chapter_id = detail.get("chapter_id")
    if chapter_id is not None and chapter_id not in [d["chapter_id"] for d in detail["done"]]:
        chapter = chapterstore.read_card_chapter(service.root, novel_id, card_id, chapter_id)
        if job["step"] == AFTER:
            left = left[1:]
            if chapter["update_error"]:
                left = [{"mode": FINISH, "chapter_id": chapter_id}, *left]
        elif left and chapter["partial"]:
            left[0] = {**left[0], "mode": "continue"}
    return start_writing(service, novel_id, card_id, left, rest=detail["rest"])


def _write_all(
    job: Job,
    service: "Service",
    novel_id: str,
    card_id: str,
    queue: list[dict],
    rest: bool,
    autosave_every: float,
    clock: Callable[[], float],
) -> None:
    done: list[dict] = []
    queue = list(queue)
    while True:
        job.check()
        if queue:
            item = queue.pop(0)
        elif rest:
            chapters = chapterstore.read_card_chapters(
                service.root, novel_id, card_id, statuses=chapterstore.CHAPTER_STATUSES
            )
            if chapterstore.next_to_write(chapters) is None:
                return
            item = {"mode": "new", "chapter_id": None, "idea": ""}
        else:
            return
        run = _prepare(service, novel_id, card_id, **item)
        if done and done[-1]["chapter_id"] == run.chapter_id:  # 刚写完的章还算没写完：再写只会重复
            raise RuntimeError("章表没有更新，先停在这里")
        done.append(_finish_one(job, run) if run.mode == FINISH else _write_one(job, run, autosave_every, clock))
        job.progress(wrote=len(done), done=done)
