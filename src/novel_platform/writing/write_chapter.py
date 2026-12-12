"""流式写一章：一边写一边把事件推给调用方，一边自动存盘。

事件是 {'event': 名, 'data': {...}}，顺序：
  prepare → start → title? → token… → (compressing → compressed?) → (summary?) → (proposed?) → done
  done 带 check（字数、不发清单命中、这一章是否写到计划章末）、proposed（写完后更新提了几条 {records, resources, lines}；
  proposed 事件只在这三个数不全是 0 时发，带给聊天的那一句话）、over_limit（压缩之后仍超过硬上限）。
  正文超过硬上限时发 compressing，压缩一次；压缩成功再发 compressed（带压缩前后的汉字数），失败就保留第一版、不发 compressed。
  或在 token 之间被 stopped（作者点了停止）/ error（模型出错）结束。
写的是"下一个要写的章"（卡里先有计划、后有正文）；交给模型的只有 bundle 拼出的写章组件，开写时把它存成快照。
自动存盘只写章文件（章.json 里记成 partial），不记改动、不进撤销仓库；写完时才走一次正式落笔。
"""

import logging
import threading
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, Optional

from langchain_core.messages import HumanMessage, SystemMessage

from novel_platform.writing import bundle as bundle_mod
from novel_platform.writing.chapter_check import HARD_LIMIT, check_chapter, compress_if_over, han_count
from novel_platform.errors import InvalidInput, LLMError, NovelPlatformError
from novel_platform.writing.lines_update import propose_for_chapter
from novel_platform.llm import context, trace
from novel_platform.llm.client import ask, load_prompt, stream_text
from novel_platform.llm.usage import block_tag
from novel_platform.next_step import NO_PLANNED_CHAPTERS
from novel_platform.storage import changes, plan, refs, resources

if TYPE_CHECKING:
    from novel_platform.service import Service

MODES = ("new", "continue", "rewrite")
_BLOCK = "写章"
_JOB_NAMES = {"new": "写章", "continue": "续写", "rewrite": "重写"}  # 排查轨迹的文件名
_PREPARE_STEPS = ["读本章任务", "拼写章组件", "回顾前文摘要"]
_STILL_WRITING = "这一章还在写，请稍后再试"
_WAIT_SECONDS = 15.0
_TITLE_BODY_CHARS = 600  # 补章名时只给模型正文的开头：起个章名不需要整章
_TITLE_MAX = 12  # 回复超过这个字数就当没起成（模型多半是在解释，不是在给章名）
_TITLE_SYSTEM = (
    "你是小说编辑。用户会给你一章小说的“本章任务”和这一章正文的开头，请给这一章起一个章名。"
    "只回答章名本身：4 到 10 个字，不要“#”，不要引号、书名号、句号，不要解释，不要换行。"
)
DELETED, RESTORED, _KEPT = "deleted", "restored", "kept"  # 丢弃的三种结果

_log = logging.getLogger(__name__)

Key = tuple[str, str, str]  # (小说, 卷, 故事卡)


# ---- 登记表：同一张卡同时只有一个写章任务 ----


@dataclass
class Handle:
    key: Key
    stop: threading.Event = field(default_factory=threading.Event)
    exited: threading.Event = field(default_factory=threading.Event)
    chapter_id: Optional[str] = None  # 这次任务写的那一章；任务准备好之后才有
    discard: bool = False  # 作者要丢弃这次写的内容：任务收手时自己按模式善后，不存半成品
    outcome: Optional[str] = None  # 丢弃的结果 deleted / restored，由任务写；没丢弃就是 None


class ChapterWriters:
    """正在写章的任务表。新任务开始前先停掉同一张卡的旧任务，删卡、删书前也先停：
    否则自动存盘会把刚删掉的目录又建出来。"""

    def __init__(self, wait: float = _WAIT_SECONDS) -> None:
        self._wait = wait
        self._lock = threading.Lock()
        self._tasks: dict[Key, Handle] = {}

    def _wait_exit(self, handle: Handle) -> None:
        if not handle.exited.wait(self._wait):
            raise InvalidInput(_STILL_WRITING)

    def start(self, key: Key) -> Handle:
        deadline = time.monotonic() + self._wait
        while True:
            with self._lock:
                old = self._tasks.get(key)
                if old is None:
                    handle = self._tasks[key] = Handle(key)
                    return handle
            old.stop.set()
            if not old.exited.wait(max(0.0, deadline - time.monotonic())):
                raise InvalidInput(_STILL_WRITING)

    def is_active(self, key: Key) -> bool:
        with self._lock:
            return key in self._tasks

    def stop(self, key: Key) -> None:
        with self._lock:
            handle = self._tasks.get(key)
        if handle is not None:
            handle.stop.set()

    def stop_and_wait(self, key: Key) -> None:
        with self._lock:
            handle = self._tasks.get(key)
        if handle is not None:
            handle.stop.set()
            self._wait_exit(handle)

    def discard(self, key: Key, chapter_id: str) -> Optional[str]:
        """停掉这张卡正在写的这一章并丢弃已写的内容，等任务善后完才返回结果（deleted / restored）。
        这张卡没在写这一章返回 None；任务在收到停止前已经写完时没有可丢弃的，返回 kept。"""
        with self._lock:
            handle = self._tasks.get(key)
        if handle is None or handle.chapter_id != chapter_id:
            return None
        handle.discard = True
        handle.stop.set()
        self._wait_exit(handle)
        return handle.outcome or _KEPT

    def stop_novel_and_wait(self, novel_id: str) -> None:
        with self._lock:
            handles = [h for key, h in self._tasks.items() if key[0] == novel_id]
        for handle in handles:
            handle.stop.set()
        for handle in handles:
            self._wait_exit(handle)

    def release(self, handle: Handle) -> None:
        """任务结束（含出错、被放弃）时调用；重复调用无妨。"""
        with self._lock:
            if self._tasks.get(handle.key) is handle:
                del self._tasks[handle.key]
        handle.exited.set()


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
    volume: str
    card_id: str
    mode: str  # 实际的模式：new 碰上写到一半的章时已经按 continue 处理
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

    @property
    def was_partial(self) -> bool:
        """开写前这一章是不是半成品：撤销时要连状态一起回去。"""
        return self.existing["partial"]


def _prepare(
    service: "Service", novel_id: str, volume: str, card_id: str, mode: str, chapter_id: Optional[str], idea: str
) -> _Run:
    """入口校验：全部在这里做，开始写之前就报错。"""
    if mode not in MODES:
        raise InvalidInput(f"mode 必须是 {' / '.join(MODES)}：{mode!r}")
    if service.chapter_task is None:
        raise InvalidInput("未配置规划指导文件")
    root = service.root
    chapters = plan.read_card_chapters(root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    if chapter_id is not None:
        plan.check_chapter_id(chapter_id)
    if mode == "new":
        # 目标是"下一个要写的章"：待写的就写它；写到一半的接着写（比如双击"写这一章"，旧任务刚把它存成半成品）
        existing = plan.next_to_write(chapters)
        if existing is None:
            raise InvalidInput(NO_PLANNED_CHAPTERS)
        if chapter_id not in (None, existing["id"]):
            raise InvalidInput("这一章不是下一个要写的章，请先写前面的章")
        if existing["status"] == plan.PARTIAL:
            mode = "continue"
        elif not existing["task"]:  # 旧章继续、重写没有计划也能写（组件里退回卡纲），新写的章必须先有计划
            raise InvalidInput("这一章还没有本章任务，请先填写")
    else:
        if chapter_id is None:
            raise InvalidInput(f"{mode} 要给 chapter_id")
        existing = plan.read_card_chapter(root, novel_id, card_id, chapter_id, volume=volume)
        if existing["status"] == plan.PLANNED:
            raise InvalidInput("这一章还没写，请用写这一章，不是续写或重写")
        if mode == "continue" and not existing["partial"]:
            raise InvalidInput("这一章已经写完，不能接着写")
    service.ensure_chapter_not_updating(novel_id, existing["id"])  # 这一章的更新还在跑，别在它底下重写正文
    return _Run(service, novel_id, volume, card_id, mode, existing, existing["id"], existing["position"], idea.strip())


class _Draft:
    """正在写的这一章：模型到目前为止输出的原文，和由它拼出的标题、正文。"""

    def __init__(self, run: _Run, handle: Handle) -> None:
        self._run = run
        self._handle = handle
        self.raw = ""
        self.recorded = False
        self.change_id: Optional[str] = None
        # 自动存盘会改作者标记；撤销要回到写之前的标记，所以先留一份
        self._start_marks = changes.marks_snapshot(run.service.root, run.novel_id, run.ref)
        self._backup: Optional[Path] = None
        self._backed_up = False
        self._snapshot: dict | None = None
        self._snapshot_pending = False
        self._old_bundle: dict | None = None

    def arm(self, snapshot: dict, old_bundle: dict | None) -> None:
        """开写前交给草稿：这次要存的写章组件快照，和这一章原来的快照（丢弃时要还回去）。
        快照和原来的是同一个对象（续写沿用）时不用再存。"""
        self._snapshot, self._old_bundle = snapshot, old_bundle
        self._snapshot_pending = snapshot is not old_bundle

    def parts(self) -> tuple[str, str]:
        if self._run.mode == "continue":  # 输出没有标题，直接接在已写的正文后面
            return self._run.existing["title"], self._run.existing["body"] + self.raw
        title, body = plan.parse_chapter_text(self.raw)
        return title.strip(), body

    def save(self) -> None:
        run = self._run
        if run.mode == "rewrite" and not self._backed_up:  # 第一次覆盖原章之前
            self._backed_up = True
            self._backup = plan.backup_chapter(
                run.service.root, run.novel_id, run.card_id, run.chapter_id, volume=run.volume
            )
        if self._snapshot_pending:  # 第一次存盘之前：快照记的是开写那一刻发出去的内容
            plan.update_chapter(
                run.service.root,
                run.novel_id,
                run.card_id,
                run.chapter_id,
                {"bundle": self._snapshot},
                volume=run.volume,
            )
            self._snapshot_pending = False
        title, body = self.parts()
        plan.write_chapter_partial(
            run.service.root, run.novel_id, run.card_id, title, body, chapter_id=run.chapter_id, volume=run.volume
        )
        # 停止后再接着写：这些段落得已经是 ai，否则写完时会被当成"没标记的旧内容"算作者的
        text = refs.read_ref(run.service.root, run.novel_id, run.ref, run.service.categories)
        changes.mark_authors(run.service.root, run.novel_id, run.ref, text, "ai")

    def interrupted(self, old_text: Optional[str]) -> None:
        """写不下去了（停止、出错、被丢弃）：作者要求丢弃就丢弃，否则把已写的存成半成品。"""
        if self._handle.discard:
            self.discard(old_text)
        elif self.raw:
            self.save_interrupted(old_text)

    def discard(self, old_text: Optional[str]) -> None:
        """丢弃这次写的内容，让这一章回到开写之前：新章回到待写（计划留着），重写、续写恢复成原来的样子
        （内容、半成品状态、作者标记、写章组件快照）。这次写章没记过改动、没进撤销仓库，所以只有新章要清撤销仓库。"""
        run = self._run
        root = run.service.root
        if run.mode == "new":
            run.service.reset_chapter(run.novel_id, run.volume, run.card_id, run.chapter_id)
            self._handle.outcome = DELETED
            return
        if old_text is None:  # 还没读到原文就出错了：什么都没动过
            self._handle.outcome = RESTORED
            return
        plan.restore_chapter(
            root,
            run.novel_id,
            run.card_id,
            run.chapter_id,
            old_text,
            partial=run.was_partial,
            bundle=self._old_bundle,
            update_error=run.existing["update_error"],
            volume=run.volume,
        )
        changes.restore_marks(root, run.novel_id, run.ref, self._start_marks)
        self.drop_backup()
        self._handle.outcome = RESTORED

    def drop_backup(self) -> None:
        """原章已经记在撤销里（或写成了新章），备份没用了。"""
        if self._backup is not None:
            self._backup.unlink(missing_ok=True)
            self._backup = None

    def change_data(self) -> dict:
        """结束事件里带的改动编号：这次生成已经记过改动才有。"""
        return {"change_id": self.change_id} if self.change_id else {}

    def save_interrupted(self, old_text: Optional[str]) -> None:
        """中断时存盘。重写会把原章覆盖成半成品，原文只在内存里：这时记一次改动，作者撤销才回得到原章。
        整次生成只记一次，自动存盘不记。"""
        self.save()
        run = self._run
        if run.mode != "rewrite" or self.recorded or old_text is None:
            return
        self.recorded = True
        root = run.service.root
        new_text = refs.read_ref(root, run.novel_id, run.ref, run.service.categories)
        self.change_id = self.record(f"AI 重写第 {run.target_no} 章（中途停止）", old_text, new_text)
        self.drop_backup()

    def record(self, summary: str, old_text: Optional[str], new_text: str) -> str:
        run = self._run
        return changes.record_change(
            run.service.root,
            run.novel_id,
            run.ref,
            "ai",
            summary,
            old_text,
            new_text,
            self._start_marks,
            old_partial=run.was_partial,
        )


def _with_idea(snapshot: dict, fresh_sections: list[dict]) -> dict:
    idea = [s for s in fresh_sections if s["key"] == "idea"]
    return {**snapshot, "sections": [s for s in snapshot["sections"] if s["key"] != "idea"] + idea}


def _clean_summary(reply: str) -> str:
    """模型常守不住字数：超过上限就截到最近的句号，没有句号就硬截。"""
    text = reply.strip()
    if len(text) <= plan.CHAPTER_SUMMARY_MAX:
        return text
    cut = text[: plan.CHAPTER_SUMMARY_MAX]
    end = cut.rfind("。")
    return cut[: end + 1] if end >= 0 else cut


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _tokens(splitter: Optional[_TitleSplitter], text: str, *, final: bool = False) -> Iterator[dict]:
    pieces = [("token", text)] if splitter is None else (splitter.flush() if final else splitter.feed(text))
    for name, piece in pieces:
        yield _event(name, text=piece)


def _events(run: _Run, handle: Handle, autosave_every: float, clock: Callable[[], float]) -> Iterator[dict]:
    service = run.service
    root = service.root
    settled = False  # 已经发出了结束事件（或已落笔）：之后不能再把半成品存回去
    draft = _Draft(run, handle)
    chunks = None
    old_text = None
    try:
        yield _event("prepare", steps=_PREPARE_STEPS)
        guide = service.chapter_task
        if run.mode != "new":  # 撤销要回到写之前的样子：重写回原章，续写回半成品
            old_text = refs.read_ref(root, run.novel_id, run.ref, service.categories)
        try:
            job = trace.Job(f"{_JOB_NAMES[run.mode]}_第{run.target_no}章", chapter=run.chapter_id)
            model = service.model_for(run.novel_id, job)
        except LLMError as exc:
            settled = True
            where = {"chapter_id": None, "position": None} if run.mode == "new" else run.where
            yield _event("error", message=str(exc), **where, chars=0)
            return
        old_bundle = plan.read_bundle(root, run.novel_id, run.card_id, run.chapter_id, volume=run.volume)
        bundle = bundle_mod.assemble_bundle(
            root,
            run.novel_id,
            run.volume,
            run.card_id,
            run.chapter_id,
            guide=guide,
            categories=service.categories,
            idea=run.idea,
        )
        # 续写沿用开写时的快照（检查对照它）；模型这次收到的是现拼的组件加上已写出的部分。
        # 作者这次续写时新给了要求的话，快照里的"作者的要求"换成新的，章页看到的才是模型实际收到的
        snapshot = old_bundle if run.mode == "continue" and old_bundle else bundle
        if snapshot is old_bundle and run.idea:
            snapshot = _with_idea(old_bundle, bundle["sections"])
        draft.arm(snapshot, old_bundle)
        sections = bundle["sections"]
        if run.mode == "continue":
            sections = [*sections, context.partial_section(run.existing["body"])]
        user = context.chapter_bundle(sections)
        yield _event("start", **run.where, mode=run.mode, target_words=guide.get("target_words"))
        if run.mode != "new":  # 旧正文的待确认提议作废，已确认记录的位置也对不上新正文了
            resources.clear_chapter_proposals(root, run.novel_id, run.chapter_id)
            plan.update_chapter(
                root, run.novel_id, run.card_id, run.chapter_id, {"update_error": ""}, volume=run.volume
            )

        messages = [SystemMessage(load_prompt("plan_chapter_draft")), HumanMessage(user)]
        chunks = stream_text(model, messages, tags=[block_tag(_BLOCK)], role="plan_chapter_draft")
        splitter = None if run.mode == "continue" else _TitleSplitter()
        last_save = clock()
        try:
            for text in chunks:
                if handle.stop.is_set():
                    draft.interrupted(old_text)
                    settled = True
                    chars = 0 if handle.discard else len(draft.parts()[1])
                    yield _event("stopped", **run.where, chars=chars, **draft.change_data())
                    return
                draft.raw += text
                yield from _tokens(splitter, text)
                now = clock()
                if now - last_save >= autosave_every:
                    draft.save()
                    last_save = now
        except LLMError as exc:
            draft.interrupted(old_text)
            settled = True
            yield _event("error", message=str(exc), **run.where, chars=len(draft.parts()[1]), **draft.change_data())
            return
        yield from _tokens(splitter, "", final=True)

        title, body = draft.parts()
        body = body.strip()
        if run.mode != "continue" and not title:  # 续写的输出没有标题行，不处理
            title = _fill_title(run, model, body)
        draft.save()  # finish_chapter 只覆盖已有的章；写得太快还没自动存过盘时，先让这一章存在
        plan.finish_chapter(root, run.novel_id, run.card_id, run.chapter_id, title, body, volume=run.volume)
        settled = True
        over_limit = han_count(body) > HARD_LIMIT
        if over_limit and not handle.stop.is_set():
            before = han_count(body)
            yield _event("compressing", **run.where, han_chars=before, limit=HARD_LIMIT)
            new_title, new_body, over_limit = compress_if_over(model, title, body, block=_BLOCK)
            if new_body != body:
                title, body = new_title, new_body
                plan.finish_chapter(root, run.novel_id, run.card_id, run.chapter_id, title, body, volume=run.volume)
                changes.mark_authors(
                    root, run.novel_id, run.ref, refs.read_ref(root, run.novel_id, run.ref, service.categories), "ai"
                )
                yield _event("compressed", **run.where, before=before, after=han_count(body))
        # 放在记"写了第 N 章"之前：改动列表新到旧，最新一条要仍是能撤销的写章记录
        _add_people(run, body)
        final_text = refs.read_ref(root, run.novel_id, run.ref, service.categories)
        verb = {"new": "写了", "continue": "续写了", "rewrite": "重写了"}[run.mode]
        change_id = draft.change_id = draft.record(f"AI {verb}第 {run.target_no} 章", old_text, final_text)
        draft.drop_backup()

        summary = _summarize(model, final_text)
        check = check_chapter(
            model if service.check_chapter_end else None,
            text=body,
            bundle=snapshot,
            plan_end=bundle_mod.plan_end(snapshot),
            block=_BLOCK,
        )
        plan.update_chapter(
            root, run.novel_id, run.card_id, run.chapter_id, {"summary": summary, "check": check}, volume=run.volume
        )
        if summary:
            yield _event("summary", text=summary)
        proposed = _propose(run, handle, model, body)
        if any(proposed.values()):
            yield _event("proposed", **proposed)
        yield _event(
            "done",
            **run.where,
            title=title,
            chars=len(body),
            change_id=change_id,
            check=check,
            proposed=proposed,
            over_limit=over_limit,
        )
    except Exception as exc:  # 自动存盘的 OSError、卡被删的 NotFound 等：客户端要收到 error，不是一条断掉的流
        _log.warning("写章出错", exc_info=True)
        if not settled:
            settled = True
            _save_quietly(draft, old_text)
        message = str(exc) if isinstance(exc, NovelPlatformError) else f"写章出错: {exc}"
        yield _event("error", message=message, **run.where, chars=len(draft.parts()[1]), **draft.change_data())
    finally:
        if chunks is not None:
            chunks.close()
        if not settled:  # 消费方中途丢弃：自动存盘只保证最多丢最后几秒，这里尽量补上
            _save_quietly(draft, old_text)
        service.writers.release(handle)


def _save_quietly(draft: _Draft, old_text: Optional[str]) -> None:
    """善后的补存（或按作者要求丢弃）：失败只记日志，不能盖过正在传的那个错误，也不能让登记释放不了。"""
    try:
        draft.interrupted(old_text)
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
    """模型把章名写成空的时补一个：再问一次模型，起不成就用“第 N 章”。失败只记日志，不能让写好的章变成“写章出错”。"""
    user = f"本章任务：{run.existing['task']}\n\n正文开头：\n{body[:_TITLE_BODY_CHARS]}"
    try:
        title = ask(model, "chapter_title", user, _clean_title, block=_BLOCK, system=_TITLE_SYSTEM)
    except Exception:
        _log.warning("补章名失败，改用“第 %d 章”", run.target_no, exc_info=True)
        title = ""
    if not title:
        _log.warning("补章名没有得到可用的章名，改用“第 %d 章”", run.target_no)
        title = f"第 {run.target_no} 章"
    return title


def _add_people(run: _Run, body: str) -> None:
    """写完后把正文里出现的人物并进这张卡的"对应的人物"。失败只记日志：不能让写好的章变成"写章出错"。"""
    try:
        added = plan.add_people_named_in(run.service.root, run.novel_id, run.card_id, body, volume=run.volume)
        if added:
            changes.append_log(
                run.service.root,
                run.novel_id,
                refs.card_ref(run.card_id),
                "ai",
                f"出场人物更新：加了{'、'.join(added)}",
            )
    except Exception:
        _log.warning("写章后更新出场人物失败", exc_info=True)


def _propose(run: _Run, handle: Handle, model, body: str) -> dict:
    """写完后更新：提出线记录、资源变化、新线候选（待确认）。失败不挡写章，原因记在章上（见 propose_for_chapter）。
    作者已点停止就不做：返回空计数，既不报错也不留失败记录——停止是作者自己的意思，章页不该显示"更新失败"
    （想要更新可以重写这一章）。"""
    if handle.stop.is_set():
        return {"records": 0, "resources": 0, "lines": 0}
    counts, _error = propose_for_chapter(
        run.service, run.novel_id, run.volume, run.card_id, run.chapter_id, body, model
    )
    return counts


def write_chapter(
    service: "Service",
    novel_id: str,
    volume: str,
    card_id: str,
    *,
    mode: str,
    chapter_id: Optional[str] = None,
    idea: str = "",
    autosave_every: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[dict]:
    """写一章，返回事件迭代器。入口校验和登记在调用这个函数时就做完，不等开始迭代：
    路由因此能在开始流之前把错误作为普通的 JSON 错误返回。
    mode：new 写新的一章（不给 chapter_id）；continue 接着写未写完的 chapter_id 那一章；rewrite 重写它。"""
    _prepare(service, novel_id, volume, card_id, mode, chapter_id, idea)
    handle = service.writers.start((novel_id, volume, card_id))
    try:
        # 先校验再停旧任务：无效请求不该打断正在写的章；停完再算一遍：旧任务收手时存下的半成品会改变章号和前文
        run = _prepare(service, novel_id, volume, card_id, mode, chapter_id, idea)
        service.mark_accepted(novel_id, volume, card_id)  # 开始写就是认可；放在第二次校验之后，被拒绝的请求不算
    except BaseException:
        service.writers.release(handle)
        raise
    handle.chapter_id = run.chapter_id
    events = _events(run, handle, autosave_every, clock)
    # 生成器一次都没被迭代就被丢掉时，它的 finally 不会跑；登记不能因此留着
    weakref.finalize(events, service.writers.release, handle).atexit = False
    return events
