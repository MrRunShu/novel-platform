"""用户动作的编排：建书删书删卡、规划和采纳、提方向、按批注改。不碰 HTTP，也不碰文件路径。
每个方法都是"调用 storage / planning / 模型"。
"""

import threading
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Callable, Optional

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError

from novel_platform import errors
from novel_platform.planning import drafting, plan_beats, plan_outline
from novel_platform.planning.annotate import apply_annotations, undo_annotations
from novel_platform.chat.agent import ChatManager
from novel_platform.chat.scope import parse_chat_scope
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.tasks import volume_tasks, world_tasks
from novel_platform.flow.world_replies import FLOW_REPLY
from novel_platform.next_step import is_opening, next_step, volume_to_enter
from novel_platform.writing.lines_update import propose_for_chapter
from novel_platform.llm import trace
from novel_platform.llm.parsing import describe_errors
from novel_platform.llm.usage import UsageHandler
from novel_platform.planning import new_card
from novel_platform.planning.plan_card import plan_existing_card
from novel_platform.storage import (
    cardplan,
    chat_sessions,
    novels,
    outline_plan,
    plan,
    plan_undo,
    refs,
    resources,
    state,
    turns,
    undo,
)
from novel_platform.writing.write_chapter import ChapterWriters

FLOW_DB = novels.FLOW_DB
WORLD = "world"  # 世界观的流程（开书）；卷页的流程是 volume:<卷id>
_FLOW_JOBS = {"world": "补完世界观", "volume": "卷页固定步骤"}  # 流程轨迹的任务名，按范围的种类
# 每种暂停（kind）允许的回复动作（回复的形状由 world_replies.FLOW_REPLY 校验）
_KIND_ACTIONS = {
    "question": {"answer", "skip", "rest_auto", "back_round", "discard", "skip_step"},
    "review": {"save", "revise", "talk", "skip_step"},
    "error": {"retry", "back_round", "discard", "skip_step"},
}


def _check_reply(reply: object, payload: dict) -> dict:
    """先校验形状（world_replies），再校验依赖当前暂停状态的部分；返回规范化后要送进图的回复。"""
    try:
        parsed = FLOW_REPLY.validate_python(reply)
    except ValidationError as exc:
        raise errors.InvalidInput(f"回复不合格：{describe_errors(exc)}") from exc
    allowed = _KIND_ACTIONS[payload["kind"]]
    if parsed.action not in allowed:
        raise errors.InvalidInput(f"现在只能回复这些动作: {', '.join(sorted(allowed))}；收到 {parsed.action!r}")
    if parsed.action == "answer":
        unknown = set(parsed.answers) - {payload["question_id"]}
        if unknown:
            raise errors.InvalidInput(f"现在要回答的问题是 {payload['question_id']!r}，不认识 {sorted(unknown)}")
    elif parsed.action == "revise" and not payload["can_revise"]:
        raise errors.InvalidInput("这一步改稿的次数已经用完，请存下，或者跳过这一步")
    elif parsed.action == "back_round" and not payload["can_back"]:
        raise errors.InvalidInput("现在没有上一个问题可以退回")
    # exclude_none：图只认出现的键，别把没填的字段当成 None 送进去
    return parsed.model_dump(exclude_none=True)


def pending_review(graph, cfg) -> Optional[dict]:
    """是否在等用户回复的唯一定义：真正停在 interrupt() 上才算，返回暂停的内容；否则 None。
    模型报错、解析失败、进程被杀留下的失败检查点 next 也非空，但它们的任务里没有 interrupt，不算。"""
    for task in graph.get_state(cfg).tasks:
        for it in task.interrupts:
            return it.value
    return None


# 控制台里哪些格子是作者亲手写的内容：改了它们就是认可这张卡。answers、people、attached_lines 不是
ACCEPTING = {"idea", "core"}


class Service:
    def __init__(
        self,
        root: Path,
        get_model: Callable[[], BaseChatModel],
        guide: dict,
        plan_guide: Optional[dict] = None,
        check_chapter_end: bool = True,
    ) -> None:
        self.root = Path(root)
        self.get_model = get_model  # 工厂：没配 key 时应用也能启动，调用模型时才报错
        self.guide = guide  # parse_guide 校验过的指导文件内容
        self.categories = {d["name"]: d["category"] for d in guide["docs"]}  # 指导文件里的顺序
        self.steps = [
            {"id": s["id"], "title": s["title"], "intro": s["intro"], "docs": s["docs"], "questions": s["questions"]}
            for s in guide["steps"]
        ]
        # 规划指导文件按目标取：chapter 是写章的说明和目标字数，outline 是卷纲各节的写法。
        # 缺省为 None 是为了不改动直接构造 Service 的代码和测试；用到时才报错
        targets = {t["id"]: t for t in plan_guide["targets"]} if plan_guide else {}
        self.world_tasks = world_tasks(guide)
        # 卷页的固定流程「主线」「卷纲」（有序）；没有规划指导文件时为空，卷页照旧自由聊天
        self.volume_tasks = volume_tasks(plan_guide) if plan_guide else {}
        self.chapter_task = targets.get("chapter")
        self.outline_task = targets.get("outline")
        self.check_chapter_end = check_chapter_end  # 每章写完后是否让模型判断一次有没有写到计划章末
        self.writers = ChapterWriters()
        self.chat = ChatManager(self)
        # 每条流程（thread_id）一把锁：同一条流程的两次操作同时跑会互相覆盖。只在本进程内有效（单进程部署）。
        # 用 setdefault 取锁：它是原子的，两个线程不会各拿到一把不同的锁。
        self._flow_locks: dict[str, threading.Lock] = {}
        # 正在规划章的卡：同一张卡的规划是几十秒的模型调用，同时两次会各写一份章表
        self._planning: set[tuple[str, str]] = set()
        self._planning_lock = threading.Lock()
        self._enter_volume_lock = threading.Lock()  # 全书共用一把：建第一卷很快，不值得按书分
        # 规划被校验打回、正在重问第几次：只在进程内，给前端轮询显示进度，规划结束就清掉
        self._plan_retries: dict[tuple[str, str], int] = {}

    @contextmanager
    def _planning_slot(self, novel_id: str, owner_id: str, busy_message: str):
        """占住一张卡或一卷的"规划"（都是几十秒的模型调用）：已被占住就拒绝；成功或失败都释放。卡和卷的 id 全书唯一，共用一张表。"""
        key = (novel_id, owner_id)
        with self._planning_lock:
            if key in self._planning:
                raise errors.InvalidInput(busy_message)
            self._planning.add(key)
        try:
            yield
        finally:
            with self._planning_lock:
                self._planning.discard(key)

    def _planning_card(self, novel_id: str, card_id: str):
        return self._planning_slot(novel_id, card_id, "这张卡正在规划，请稍等。")

    @contextmanager
    def _plan_progress(self, novel_id: str, card_id: str):
        """规划期间给 plan_existing_card 的 on_retry 回调；无论成功失败，退出时都清掉这张卡的重问次数。"""
        key = (novel_id, card_id)
        try:
            yield lambda n: self._plan_retries.__setitem__(key, n)
        finally:
            self._plan_retries.pop(key, None)

    def plan_retry(self, novel_id: str, card_id: str) -> int:
        """这张卡的规划正在重问第几次；没有进行中的重问是 0。"""
        return self._plan_retries.get((novel_id, card_id), 0)

    def _updating_chapter(self, novel_id: str, chapter_id: str):
        """占住一章的"写完后更新"（模型调用，几十秒）：连点重试、重试时重写都被挡住。章 id 全书唯一，和卡、卷共用一张表。"""
        return self._planning_slot(novel_id, chapter_id, "这一章正在更新，请稍等。")

    def ensure_chapter_not_updating(self, novel_id: str, chapter_id: str) -> None:
        if (novel_id, chapter_id) in self._planning:
            raise errors.InvalidInput("这一章正在更新，请稍等。")

    def _planning_volume(self, novel_id: str, volume: str):
        return self._planning_slot(novel_id, volume, "这一卷正在规划，请稍等。")

    # ---- 模型 ----

    def callbacks_for(self, novel_id: str, model: BaseChatModel, job: trace.Job | None = None) -> list:
        """这本书的模型回调：用量记录（型号名取自 model）和排查轨迹。job 不给的只有聊天回复本身（记进对话的轨迹）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        return [UsageHandler(self.root, novel_id, str(name)), trace.TraceHandler(self.root, novel_id, job)]

    def model_for(self, novel_id: str, job: str | trace.Job) -> BaseChatModel:
        """当前模型，挂上这本书的用量和轨迹回调。job 说这些调用是在干什么：一个动作取一次模型、全程用它，
        轨迹就在同一个文件里；跨几次请求的活自己留着 Job 传进来。
        只对直接调用有效：给模型绑工具时会丢掉 with_config 带的回调，绑了工具的调用要把回调放进运行配置（见 chat/agent.py）。"""
        model = self.get_model()
        job = trace.Job(job) if isinstance(job, str) else job
        return model.with_config(callbacks=self.callbacks_for(novel_id, model, job))

    def _card_label(self, novel_id: str, volume: str, card_id: str) -> str:
        """轨迹文件名里认卡用。"""
        return plan.read_card(self.root, novel_id, card_id, volume=volume)["title"][:10]

    # ---- 开书流程：启动、查询、回复 ----

    def _scope_tasks(self, scope: str) -> dict:
        """这个范围（已经过 _check_scope）能做的任务表：世界观是各站，卷是「主线」「卷纲」两步。"""
        return self.world_tasks if scope == WORLD else self.volume_tasks

    @contextmanager
    def _flow(
        self,
        novel_id: str,
        scope: str,
        make_saver: Callable[..., SqliteSaver] = SqliteSaver,
        *,
        lock: bool = True,
    ):
        """锁住这条流程（书 + 范围一条），给出 (图, 断点存储, 配置, 轨迹 Job)。scope 要先过 _check_scope。
        拿锁跑流程期间算一件在跑的活（这本书不让退回）。
        make_saver 让聊天换上"停止后不再写入"的存储；lock=False 只给只读的查询用：流程在跑模型时它占着锁，总览不该等它。"""
        kind, volume, _ = parse_chat_scope(scope)
        thread_id = f"{novel_id}:{scope}"
        ctx_base = {"root": self.root, "novel_id": novel_id, "categories": self.categories, "source": "ai"}
        if volume is not None:
            ctx_base["volume"] = volume  # 任务的作用范围由它定（flow.tasks.scope_of）
        job = trace.Job(_FLOW_JOBS[kind])
        # 先开断点库再拿锁：id 不合法或小说不存在在这里就报错，不会往锁字典里塞任意字符串。
        with novels.checkpoints(self.root, novel_id, FLOW_DB) as cp, turns.working(novel_id) if lock else nullcontext():
            with self._flow_locks.setdefault(thread_id, threading.Lock()) if lock else nullcontext():
                saver = make_saver(cp)
                graph = build_flow_graph(
                    self._scope_tasks(scope),
                    ctx_base,
                    lambda task_id: self.model_for(novel_id, job),
                    saver,
                    whole=(scope != WORLD),
                )
                yield graph, saver, {"configurable": {"thread_id": thread_id}}, job

    def _settle(self, novel_id: str, scope: str, out: dict, saver: SqliteSaver, cfg: dict, job: trace.Job) -> dict:
        """图跑完一段后的返回：停住就带暂停内容，断点留着；走完就删断点（不让断点库越积越大）并给出结果和下一步。
        下一步（总览的建议位）只在世界观范围给，卷范围是 None：主线做完回到卷页聊天，不用另指路。"""
        if out.get("__interrupt__"):
            paused = out["__interrupt__"][0].value
            trace.record(
                self.root,
                novel_id,
                "flow_pause",
                job=job,
                scope=scope,
                task=paused["task"],
                asked=paused["asked"],
                followups=paused["followups"],
                pause=paused["kind"],
                question=paused["question"],
                error=paused.get("message"),
            )
            return {"pending": True, **paused}
        saver.delete_thread(cfg["configurable"]["thread_id"])
        return {
            "done": True,
            "discarded": out["discarded"],
            "results": out["results"],
            "next": next_step(self.root, novel_id, self.steps, self.categories) if scope == WORLD else None,
        }

    def _check_scope(self, novel_id: str, scope: str) -> None:
        """流程的范围：world，或 volume:<卷id>（要有规划指导文件、卷要存在）；别的都不认。"""
        if scope == WORLD:
            return
        kind, volume, _ = parse_chat_scope(scope)
        if kind != "volume":
            raise errors.InvalidInput(f"流程的 scope 必须是 {WORLD} 或 volume:<卷id>：{scope!r}")
        if not self.volume_tasks:
            raise errors.InvalidInput("未配置规划指导文件，卷页没有固定步骤")
        plan.read_volume(self.root, novel_id, volume)

    def _step_done(self, novel_id: str, scope: str, task_id: str) -> bool:
        """这个范围里这一步是否已经做完（或跳过）：世界观看站的完成记录，卷看这一卷的步骤记录。"""
        if scope == WORLD:
            return task_id in state.world_done(self.root, novel_id)
        return task_id in plan.volume_steps_done(self.root, novel_id, parse_chat_scope(scope)[1])

    def _flow_started(self, novel_id: str, scope: str) -> bool:
        """这个范围的流程线程有断点、还没走完（停在暂停点上，或停在节点中间等续跑）。走完会删线程，所以不会误判。"""
        if not (novels.novel_dir(self.root, novel_id) / FLOW_DB).exists():  # 不为查询建一个空库
            return False
        with self._flow(novel_id, scope, lock=False) as (graph, _, cfg, _job):
            return bool(graph.get_state(cfg).next)

    def _volume_remaining(self, novel_id: str, volume: str) -> list[str]:
        """整张卷页任务表里这一卷还没做完的步，按表的顺序。"""
        done = plan.volume_steps_done(self.root, novel_id, volume)
        return [task_id for task_id in self.volume_tasks if task_id not in done]

    def volume_flow_state(self, novel_id: str, volume: str) -> str:
        """这一卷进卷页的固定流程（主线、卷纲）走到哪，只在这里判断（聊天路由、卷页数据、聊天驱动都调它）：
        off：没有规划指导文件，卷页照旧自由聊天；done：每一步都做完或跳过了；
        pending：要走流程，聊天交给流程（世界观已开完书，或作者手动开始了）；
        waiting：世界观还没开完书、作者也没手动开始，卷页显示提示和「现在开始」按钮，聊天照常。"""
        if not self.volume_tasks:
            return "off"
        if not self._volume_remaining(novel_id, volume):
            return "done"
        if not is_opening(self.root, novel_id, self.steps) or self._flow_started(novel_id, f"volume:{volume}"):
            return "pending"
        return "waiting"

    def volume_opening(self, novel_id: str, volume: str) -> dict | None:
        """流程还没启动时，给卷页顶替步骤条的第一步：还没做完的第一步的
        {step_id, title, index（在整张表里的位置）, total（整张表的步数）, phase: "question", question}；
        question 是它的第 1 个固定问题原文，先起草的步是 None。都做完返回 None。"""
        remaining = self._volume_remaining(novel_id, volume)
        if not remaining:
            return None
        task = self.volume_tasks[remaining[0]]
        return {
            "step_id": task.id,
            "title": task.title,
            "index": list(self.volume_tasks).index(task.id),
            "total": len(self.volume_tasks),
            "phase": "question",
            "question": task.questions[0]["question"] if task.questions else None,
        }

    @staticmethod
    def _run_config(cfg: dict, callbacks: list | None) -> dict:
        """callbacks 是聊天给的（停止时掐断模型调用）；图里每次调模型都继承它。"""
        return {**cfg, "callbacks": callbacks} if callbacks else cfg

    def start_flow(
        self,
        novel_id: str,
        scope: str,
        queue: list[str] | None = None,
        idea: str = "",
        skip_questions: bool = False,
        *,
        callbacks: list | None = None,
        make_saver: Callable[..., SqliteSaver] = SqliteSaver,
    ) -> dict:
        """启动一次流程，依次做 queue 里这个范围的步骤，运行到第一次暂停（第一个固定问题，或先起草的步的稿）或走完。
        世界观要给 queue；卷范围不看调用方给的 queue，按这一卷还没做完的步排（Service._volume_remaining）。"""
        self._check_scope(novel_id, scope)
        if scope != WORLD:
            queue = self._volume_remaining(novel_id, parse_chat_scope(scope)[1])
            if not queue:  # 在拿锁、开断点库之前就报错
                raise errors.InvalidInput("这一卷的固定步骤都做完了")
        if not queue:
            raise errors.InvalidInput("没有要做的任务")
        tasks = self._scope_tasks(scope)
        for task_id in queue:
            if task_id not in tasks:
                raise errors.InvalidInput(f"{scope} 里没有这个任务：{task_id!r}")
        if len(set(queue)) != len(queue):  # 图的答案、问题卡按任务 id 存，同一个任务做两遍会互相覆盖
            raise errors.InvalidInput(f"队列里有重复的任务：{queue!r}")
        with self._flow(novel_id, scope, make_saver) as (graph, saver, cfg, job):
            if pending_review(graph, cfg) is not None:  # 直接重新开始会悄悄丢掉进行中的流程
                raise errors.InvalidInput("有一次流程正在进行，请先处理")
            trace.record(self.root, novel_id, "flow_start", job=job, scope=scope, queue=queue, idea=idea)
            out = graph.invoke(start_input(novel_id, queue, idea, skip_questions), self._run_config(cfg, callbacks))
            return self._settle(novel_id, scope, out, saver, cfg, job)

    def pending_flow(self, novel_id: str, scope: str, *, lock: bool = True) -> dict:
        """这条流程当前是否停在暂停上；有则返回和暂停时一样的内容，没有返回 {'pending': False}。"""
        self._check_scope(novel_id, scope)
        if not (novels.novel_dir(self.root, novel_id) / FLOW_DB).exists():  # 没开过流程：不为查询建一个空库
            return {"pending": False}
        with self._flow(novel_id, scope, lock=lock) as (graph, _, cfg, _job):
            payload = pending_review(graph, cfg)
        if payload is None:
            return {"pending": False}
        # 对应的步骤已经做完（比如迁移时按已有内容标成了完成）：这条断点是遗留的，当它不存在。
        # 断点不删，下次真正启动会覆盖它
        if self._step_done(novel_id, scope, payload["task"]):
            return {"pending": False}
        return {"pending": True, **payload}

    def reply_flow(
        self,
        novel_id: str,
        scope: str,
        reply: object,
        *,
        callbacks: list | None = None,
        make_saver: Callable[..., SqliteSaver] = SqliteSaver,
    ) -> dict:
        """提交对当前暂停的回复，运行到下一次暂停或走完。
        reply 里可以带 task（第几步）、asked（问到第几个固定问题）、followups（追问了几次）、revisions（改过几次稿），说明回的是哪一次暂停：
        和现在停着的对不上就拒绝。"""
        self._check_scope(novel_id, scope)
        expected = {}
        if isinstance(reply, dict):
            expected = {k: reply[k] for k in ("task", "asked", "followups", "revisions") if k in reply}
            reply = {k: v for k, v in reply.items() if k not in expected}
        with self._flow(novel_id, scope, make_saver) as (graph, saver, cfg, job):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput("没有进行中的流程")
            if any(payload[key] != value for key, value in expected.items()):
                raise errors.InvalidInput("这个问题已经过时了，流程已经往下走了。请看现在的问题再回答。")
            # resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它
            checked = _check_reply(reply, payload)
            trace.record(
                self.root,
                novel_id,
                "flow_reply",
                job=job,
                scope=scope,
                task=payload["task"],
                asked=payload["asked"],
                followups=payload["followups"],
                reply=checked,
            )
            out = graph.invoke(Command(resume=checked), self._run_config(cfg, callbacks))
            return self._settle(novel_id, scope, out, saver, cfg, job)

    def resume_flow(
        self,
        novel_id: str,
        scope: str,
        *,
        callbacks: list | None = None,
        make_saver: Callable[..., SqliteSaver] = SqliteSaver,
    ) -> dict | None:
        """流程停在节点中间（作者点了停止、进程被杀：没有停在暂停点上）时，从断点续跑到下一次暂停或走完，返回同 reply_flow；
        不是这种状态返回 None。"""
        self._check_scope(novel_id, scope)
        with self._flow(novel_id, scope, make_saver) as (graph, saver, cfg, job):
            if not graph.get_state(cfg).next or pending_review(graph, cfg) is not None:
                return None
            out = graph.invoke(None, self._run_config(cfg, callbacks))
            return self._settle(novel_id, scope, out, saver, cfg, job)

    # ---- 小说和故事卡的增删 ----

    def create_novel(self, title: str = "") -> str:
        return novels.create(self.root, title)

    def enter_volume(self, novel_id: str) -> dict:
        """{volume: 该进的卷 id, created: 这次是不是刚建的}。还没有卷就建第一卷；已有卷就不建，选卷见 volume_to_enter。
        连点两次或两个页面同时点，靠锁让后到的看见先到的建好的卷，不会建出两卷。"""
        with self._enter_volume_lock:
            volume = volume_to_enter(self.root, novel_id)
            created = volume is None
            if created:
                volume = plan.create_volume(self.root, novel_id)
        return {"volume": volume, "created": created}

    def delete_novel(self, novel_id: str) -> None:
        """删除整本小说。书目录改名失败（Windows 上文件被占用等）原样抛出，书不动。排查记录搬到归档目录留着。"""
        novels.get_meta(self.root, novel_id)  # id 不合法或不存在先报错，不往锁字典里塞任意字符串
        self.chat.stop_novel_and_wait(novel_id)  # 回复还在往书目录里写；停不下来在这里就报错
        self.writers.stop_novel_and_wait(novel_id)  # 自动存盘会把刚删掉的目录重建出来
        # 流程开着 flow.db，目录改不了名：拿这本书所有流程（世界观和各卷）的锁，等正在跑的那一步结束再删。
        # 先拷一份键：遍历时别的线程可能往字典里加键；按键排序依次拿，两处不会互相等
        prefix = f"{novel_id}:"
        keys = {k for k in list(self._flow_locks) if k.startswith(prefix)} | {f"{novel_id}:{WORLD}"}
        with ExitStack() as held:
            for key in sorted(keys):
                held.enter_context(self._flow_locks.setdefault(key, threading.Lock()))
            title = novels.get_meta(self.root, novel_id)["title"]
            novels.delete(self.root, novel_id, lambda d: state.archive_trace(self.root, d, novel_id, title))
        undo.forget(novel_id)  # 作者标记在 book.db 里，随目录一起删了
        plan_undo.forget(novel_id)

    def delete_card(self, novel_id: str, card_id: str, *, volume: str) -> None:
        """删故事卡（连它下面的章）。库里的记录、作者标记、已看记录由存储层在一个事务里清；
        这里清撤销仓库；聊天不跟卡走（全书一个对话列表），不清。"""
        self.writers.stop_and_wait((novel_id, volume, card_id))  # 同上：先停写章再删文件
        chapter_ids = plan.delete_card(self.root, novel_id, card_id, volume=volume)
        card_ref = refs.card_ref(card_id)
        for ref in (card_ref, *map(refs.chapter_ref, chapter_ids)):
            undo.forget(novel_id, ref)

    def delete_chat_session(self, novel_id: str, session_id: str) -> None:
        """删一个聊天对话：只从列表里拿掉；已经写进库里的东西不受影响。正在回复的对话不能删（流还在写）。
        会话文件、轨迹文件和子文件夹故意不删：记录要留着（整本书删掉时搬到归档目录）。"""
        if self.chat.is_busy(novel_id, session_id):
            raise errors.InvalidInput("这个对话正在回复")
        chat_sessions.delete(self.root, novel_id, session_id)

    def mark_accepted(self, novel_id: str, volume: str, card_id: str) -> dict:
        """只做"认可"这一步（清掉"待采纳"），不规划、不调模型；和 accept 的区别是 accept 对点子卡会先规划再调它。
        认可只由作者自己的动作触发：采纳、开始写、亲手改卡纲或章计划；AI 改的路径（聊天 edit_content、规划）不调它。
        清 pending 的只有 plan.accept_card，经这里调用（cardplan.reject_card 还原 replan 卡时也会清，但那是还原不是认可）。"""
        return plan.accept_card(self.root, novel_id, card_id, volume=volume)

    def accept_if_edited(self, novel_id: str, volume: str, card_id: str, fields: dict) -> None:
        """控制台这次请求改了哪些格子：碰到作者亲手写的内容（ACCEPTING）才认可；只回答 AI 的问题、挂人挂线不算采纳。
        例外：重新规划等着采纳时改想法不认可，认可会清掉快照，作者就没法拒绝还原了；想法是写给下一次规划的。
        改卡纲正文（core）仍认可：那是作者亲手改了这张卡本身。"""
        accepting = ACCEPTING & set(fields)
        if accepting == {"idea"} and plan.read_card(self.root, novel_id, card_id, volume=volume)["pending"] == (
            plan.PENDING_REPLAN
        ):
            return
        if accepting:
            self.mark_accepted(novel_id, volume, card_id)

    def accept(self, novel_id: str, volume: str, card_id: str) -> dict:
        """作者点"采纳"（整卷页行菜单、聊天建议卡、聚焦页脚）：认可这张卡，返回最新的卡。
        卷纲放出的点子卡（待采纳、一个章都没有）此时才规划：调一次模型拆章，规划完它就是已认可的普通卡；
        规划失败（模型错误）原样抛出，卡保持待采纳，可以再点。有章的卡只认可，不规划。可能耗时几十秒。
        规划的几十秒里作者可能拒绝了这张卡：规划结果照样落库（撤销拒绝后还在），但不算采纳成功，抛错。"""
        with self._planning_card(novel_id, card_id):
            card = plan.read_card(self.root, novel_id, card_id, volume=volume)
            if card["pending"] == plan.PENDING_REJECTED:
                raise errors.InvalidInput("这张卡已经被拒绝了，先撤销拒绝。")
            if card["pending"] == plan.PENDING_NEW and not plan.read_card_chapters(
                self.root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume
            ):
                # 待采纳的卡 replace_plan 不会把它改成 replan，所以这里规划完直接认可即可
                with self._plan_progress(novel_id, card_id) as on_retry:
                    plan_existing_card(
                        self.root,
                        novel_id,
                        volume,
                        card_id,
                        self.categories,
                        self.model_for(novel_id, f"规划卡_{card['title'][:10]}"),
                        on_retry=on_retry,
                    )
                if plan.read_card(self.root, novel_id, card_id, volume=volume)["pending"] == plan.PENDING_REJECTED:
                    raise errors.InvalidInput("这张卡在规划期间被拒绝了，先撤销拒绝。")
            return self.mark_accepted(novel_id, volume, card_id)

    def reject(self, novel_id: str, volume: str, card_id: str) -> None:
        """拒绝建议卡：新建的卡藏起来，重新规划的卡还原成规划前的样子。只有待采纳的卡能拒绝（校验在 cardplan）。
        原因不在这里存：前端把它当"补充说明"随下一条聊天消息发给 AI。"""
        cardplan.reject_card(self.root, novel_id, card_id, volume=volume)

    def restore_rejected(self, novel_id: str, volume: str, card_id: str) -> None:
        """撤销拒绝：被藏起来的卡回到待采纳。"""
        cardplan.restore_rejected(self.root, novel_id, card_id, volume=volume)

    def ensure_not_writing(self, novel_id: str, volume: str, card_id: str) -> None:
        """改这张卡的章结构（加章、删章、改章计划、改终点、转折点）之前调：正在写章时拒绝。
        写章的自动存盘会把章再建出来，计划也会在写的途中被覆盖；这条保护只在这里写一处。"""
        if self.writers.is_active((novel_id, volume, card_id)):
            raise errors.InvalidInput("这张卡正在写章，请先停止再改")

    def plan_card_chapters(
        self, novel_id: str, volume: str, card_id: str, direction: str = "", opinion: str = ""
    ) -> dict:
        """让 AI 给这张已有的卡规划章表并落库，返回 {chapters: 章数, summary}。卡上已有任何章、或正在写章时拒绝。
        网页的按钮、聊天的 plan_card_chapters 工具、聊天的"交给 AI"都走这里。
        direction 是作者选定的方向（"标题：说明"），和卡上作者自己的想法分开传；opinion 是作者对这次规划的意见（原话）。"""
        opinion = plan.check_text(opinion, "意见", plan.IDEA_MAX)
        self.ensure_not_writing(novel_id, volume, card_id)
        with self._planning_card(novel_id, card_id), self._plan_progress(novel_id, card_id) as on_retry:
            return plan_existing_card(
                self.root,
                novel_id,
                volume,
                card_id,
                self.categories,
                self.model_for(novel_id, f"规划卡_{self._card_label(novel_id, volume, card_id)}"),
                direction=direction,
                opinion=opinion,
                on_retry=on_retry,
            )

    def create_card(
        self,
        novel_id: str,
        volume: str,
        *,
        outline: str,
        position: str = "",
        idea: str = "",
        before_id: str | None = None,
    ) -> dict:
        """聊天的 create_card 工具走这里：建一张建议卡并拆章（几十秒），占住这一卷的规划位。返回见 new_card.create_card。"""
        with self._planning_volume(novel_id, volume):
            return new_card.create_card(
                self.root,
                novel_id,
                volume,
                self.categories,
                self.model_for(novel_id, f"新建卡_{plan.card_title(outline)[:10]}"),
                outline=outline,
                position=position,
                idea=idea,
                before_id=before_id,
            )

    def insert_card_before(self, novel_id: str, volume: str, card_id: str, *, title: str, story: str) -> dict:
        """审核清单的「补一张故事卡」：按标题和故事建一张建议卡并拆章，插在 card_id 这张卡前面。返回同 create_card。"""
        plan.read_card(self.root, novel_id, card_id, volume=volume)  # 目标卡不在就别白调模型
        outline = f"# {' '.join(title.split())}\n\n## 核心\n\n{story}"
        made = self.create_card(novel_id, volume, outline=outline, before_id=card_id)
        plan.move_card_before(self.root, novel_id, made["card_id"], card_id, volume=volume)
        return made

    def draft_content(
        self, novel_id: str, target: drafting.Target, *, brief: str, said: list[str], previous: str
    ) -> str:
        """聊天的 draft_content 工具走这里：专门起草一份内容，只返回稿子全文。"""
        specs = {d["name"]: d["spec"] for d in self.guide["docs"]}
        if self.outline_task:
            specs["卷纲"] = self.outline_task["spec"]
        elif target.kind == "卷纲":
            raise errors.InvalidInput("未配置规划指导文件")
        model = self.model_for(novel_id, f"起草_{target.title[:10]}")
        return drafting.draft(
            self.root,
            novel_id,
            self.categories,
            specs,
            model,
            target,
            brief=brief,
            said=said,
            previous=previous,
        )

    # ---- 让 AI 提几个方向（卷纲、故事卡共用一套：提方向 -> 选一个 -> 规划 -> 作者采纳）----

    def plan_volume_directions(self, novel_id: str, volume: str) -> dict:
        """让 AI 给这一卷的卷纲提三个方向并存起来（盖掉没选的旧方向），返回 {directions}。可能耗时几十秒。
        网页的按钮和聊天的 propose_directions 工具都走这里。"""
        number = plan.read_volume(self.root, novel_id, volume)["position"]
        with self._planning_volume(novel_id, volume):
            model = self.model_for(novel_id, f"卷纲方向_第{number}卷")
            found, _ = plan_outline.propose_directions(self.root, novel_id, volume, self.categories, model)
        return {"directions": found}

    def propose_beats(self, novel_id: str, volume: str, answers: str = "") -> dict:
        """让 AI 给这一卷提几个节拍，存成待确认的，返回 {beats}。answers 是作者在聊天里回答的话。聊天的 propose_beats 工具走这里。"""
        number = plan.read_volume(self.root, novel_id, volume)["position"]
        with self._planning_volume(novel_id, volume):
            model = self.model_for(novel_id, f"节拍建议_第{number}卷")
            found = plan_beats.propose_beats(self.root, novel_id, volume, model, answers)
        return {"beats": found}

    def check_beats(self, novel_id: str, volume: str) -> dict:
        """让 AI 检验这一卷的节拍表，返回 {links, items}。不存结果。"""
        number = plan.read_volume(self.root, novel_id, volume)["position"]
        model = self.model_for(novel_id, f"节拍检验_第{number}卷")
        return plan_beats.check_beats(self.root, novel_id, volume, model)

    def plan_volume_outline(self, novel_id: str, volume: str, index: int) -> dict:
        """作者选了第 index 个方向：AI 写一份卷纲草稿存起来，等作者采纳（不直接落卷纲）。返回 {proposal}。
        调用失败方向还留着，可以再点。"""
        if self.outline_task is None:
            raise errors.InvalidInput("未配置规划指导文件")
        number = plan.read_volume(self.root, novel_id, volume)["position"]
        with self._planning_volume(novel_id, volume):
            proposal = plan_outline.propose_outline(
                self.root,
                novel_id,
                volume,
                self.categories,
                self.model_for(novel_id, f"卷纲草稿_第{number}卷"),
                task=self.outline_task,
                index=index,
            )
        return {"proposal": proposal}

    def clear_volume_directions(self, novel_id: str, volume: str) -> None:
        """ "都不要，我自己写"。"""
        outline_plan.put(self.root, novel_id, outline_plan.VOLUME, volume, None, volume=volume)

    def accept_outline(self, novel_id: str, volume: str) -> dict:
        """采纳卷纲建议，返回 {change_id, beat_ids}：卷纲落进去（可撤销），再放待确认的建议节拍（这一卷已有节拍就不放）。"""
        return plan_outline.accept_outline(self.root, novel_id, volume, self.categories)

    def reject_outline(self, novel_id: str, volume: str) -> None:
        plan_outline.reject_outline(self.root, novel_id, volume)

    def plan_card_directions(self, novel_id: str, volume: str, card_id: str) -> dict:
        """让 AI 给这张还没有章的卡提三个方向并存起来，返回 {directions, beats}：beats 是节拍表为空时 AI 顺带建议的节拍，
        只在这次响应里给作者看，不落库。卡上已有章、或正在写章时拒绝。"""
        self.ensure_not_writing(novel_id, volume, card_id)
        with self._planning_card(novel_id, card_id):
            if plan.read_card_chapters(self.root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume):
                raise errors.InvalidInput("这张卡已经有章了，不用再提方向")
            model = self.model_for(novel_id, f"卡方向_{self._card_label(novel_id, volume, card_id)}")
            found, suggested = plan_outline.propose_directions(
                self.root, novel_id, volume, self.categories, model, card_id=card_id
            )
        return {"directions": found, "beats": suggested}

    def plan_card_with_direction(self, novel_id: str, volume: str, card_id: str, index: int) -> dict:
        """作者选了第 index 个方向：按它规划这张卡的章表（结果是待采纳的建议卡），返回 {chapters, summary}。
        先原子认领方向再规划，失败了方向还回去。"""
        chosen, kept = outline_plan.claim(self.root, novel_id, outline_plan.CARD, card_id, index, volume=volume)
        try:
            return self.plan_card_chapters(novel_id, volume, card_id, direction=plan_outline.direction_text(chosen))
        except BaseException:
            outline_plan.restore(self.root, novel_id, outline_plan.CARD, card_id, kept, volume=volume)
            raise

    def clear_card_directions(self, novel_id: str, volume: str, card_id: str) -> None:
        outline_plan.put(self.root, novel_id, outline_plan.CARD, card_id, None, volume=volume)

    def apply_annotations(self, novel_id: str, volume: str, card_id: str, notes: list[dict]) -> dict:
        """让 AI 按作者的批注改这张卡的章计划，返回 {change_id, summary, touched}。这张卡正在写章时拒绝。
        AI 的路径，不认可这张卡。"""
        self.ensure_not_writing(novel_id, volume, card_id)
        model = self.model_for(novel_id, f"按批注改_{self._card_label(novel_id, volume, card_id)}")
        return apply_annotations(self.root, novel_id, volume, card_id, notes, model)

    def undo_plan_change(self, novel_id: str, volume: str, card_id: str, change_id: str) -> None:
        """撤销一次按批注改；这几处之后被作者手改过就拒绝。"""
        self.ensure_not_writing(novel_id, volume, card_id)
        undo_annotations(self.root, novel_id, volume, card_id, change_id)

    def delete_chapter(self, novel_id: str, volume: str, card_id: str, chapter_id: str) -> None:
        """删一章：直接删，不留撤销。这张卡正在写章时拒绝。"""
        self.ensure_not_writing(novel_id, volume, card_id)
        self.drop_chapter(novel_id, volume, card_id, chapter_id)

    def drop_chapter(self, novel_id: str, volume: str, card_id: str, chapter_id: str) -> None:
        """删章并清掉它的撤销条目。不查是否正在写：写章任务自己丢弃半成品时也走这里。"""
        plan.delete_chapter(self.root, novel_id, volume, card_id, chapter_id)
        undo.forget(novel_id, refs.chapter_ref(chapter_id))

    def reset_chapter(self, novel_id: str, volume: str, card_id: str, chapter_id: str) -> None:
        """让一章回到待写（计划留着）并清掉它的撤销条目。和 drop_chapter 一样不查是否正在写。"""
        plan.reset_to_planned(self.root, novel_id, card_id, chapter_id, volume=volume)
        resources.clear_chapter_proposals(self.root, novel_id, chapter_id)
        undo.forget(novel_id, refs.chapter_ref(chapter_id))

    def retry_chapter_update(self, novel_id: str, volume: str, card_id: str, chapter_id: str) -> dict:
        """章页上"更新失败"的重试：对写完的、记着失败的章再做一次写完后更新（和写完时同一个函数），返回 {proposed, error}。
        这张卡正在写章、这一章正在更新时拒绝；这次又失败了也不是 HTTP 错误（失败原因照样存在章上，error 非空）。不自动重试，只有作者点才做。"""
        chapter = plan.read_card_chapter(self.root, novel_id, card_id, chapter_id, volume=volume)
        if chapter["status"] != plan.DONE or not chapter["update_error"]:
            raise errors.InvalidInput("这一章没有失败的更新可以重试")
        if self.writers.is_active((novel_id, volume, card_id)):
            raise errors.InvalidInput("这张卡正在写章，请等写完再重试")
        with self._updating_chapter(novel_id, chapter_id):
            job = trace.Job(f"重试写后更新_第{chapter['position']}章", chapter=chapter_id)
            model = self.model_for(novel_id, job)
            proposed, error = propose_for_chapter(self, novel_id, volume, card_id, chapter_id, chapter["body"], model)
        return {"proposed": proposed, "error": error}

    def discard_chapter(self, novel_id: str, volume: str, card_id: str, chapter_id: str) -> str:
        """停掉正在写的这一章并丢弃已写的内容：新章回到待写（计划留着），重写、续写恢复成原来的样子。
        返回 deleted / restored / kept。这一章现在没在写：写到一半的保留着（kept），其它的不能丢弃。"""
        plan.check_chapter_id(chapter_id)
        outcome = self.writers.discard((novel_id, volume, card_id), chapter_id)
        if outcome is not None:
            return outcome
        chapter = next(
            (c for c in plan.read_card_chapters(self.root, novel_id, card_id, volume=volume) if c["id"] == chapter_id),
            None,
        )
        if chapter is None or not chapter["partial"]:
            raise errors.InvalidInput("这一章现在没有在写，也不是写到一半的，没有可以丢弃的内容")
        return "kept"
