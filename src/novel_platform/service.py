"""用户动作的流程编排：世界观补完、卷纲、故事卡共用的一张流程图（flow_graph）。不碰 HTTP，也不碰文件路径。

每个方法都是"开断点库 -> 调用 storage / 图 / 模型"。同一条流程（thread_id = <小说>:<scope>）的所有图操作
（启动、回复、查询）在同一把锁里串行。scope 是 'world'（整本书的世界观）或 'volume:<卷id>'（某一卷的卷纲和故事卡）。
"""

import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Callable, Optional

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError

from novel_platform import errors
from novel_platform.planning import plan_beats, plan_outline
from novel_platform.planning.annotate import apply_annotations, undo_annotations
from novel_platform.chat.agent import ChatManager
from novel_platform.chat.scope import VOLUME_PREFIX, parse_scope
from novel_platform.flow.discussion import check_answers
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.next_step import next_step
from novel_platform.flow.tasks import plan_tasks, world_tasks
from novel_platform.flow.world_replies import FLOW_REPLY
from novel_platform.writing.lines_update import propose_for_chapter
from novel_platform.llm import book_names, pitch, trace
from novel_platform.llm.parsing import describe_errors
from novel_platform.llm.usage import UsageHandler
from novel_platform.planning import new_card
from novel_platform.planning.plan_card import plan_existing_card
from novel_platform.storage import (
    cardplan,
    changes,
    chat_sessions,
    docs,
    novels,
    outline_plan,
    plan,
    plan_undo,
    refs,
    resources,
    state,
    undo,
)
from novel_platform.writing.write_chapter import ChapterWriters

# 每种暂停（kind）允许的回复动作（回复的形状由 world_replies.FLOW_REPLY 校验）
_KIND_ACTIONS = {
    "question": {"answer", "skip", "rest_auto", "back_round", "discard"},
    "error": {"retry", "back_round", "discard"},
}


# 控制台里哪些格子是作者亲手写的内容：改了它们就是认可这张卡。answers、people、attached_lines 不是
ACCEPTING = {"idea", "core"}


def _check_reply(reply: object, payload: dict) -> dict:
    """先校验形状（world_replies），再校验依赖当前暂停状态的部分；返回规范化后要送进图的回复。"""
    try:
        parsed = FLOW_REPLY.validate_python(reply)
    except ValidationError as exc:
        raise errors.InvalidInput(f"回复不合格：{describe_errors(exc)}") from exc
    allowed = _KIND_ACTIONS[payload["kind"]]
    if parsed.action not in allowed:
        raise errors.InvalidInput(f"现在只能回复这些动作: {', '.join(sorted(allowed))}；收到 {parsed.action!r}")
    if parsed.action == "rest_auto" and payload["must_ask"]:
        raise errors.InvalidInput("这一步需要你来定")
    if parsed.action == "answer":
        check_answers(parsed.answers, payload["card"])
    elif parsed.action == "back_round" and not payload["can_back"]:
        raise errors.InvalidInput("现在没有上一轮可以退回")
    # exclude_none：图只认出现的键，别把没填的字段当成 None 送进去
    return parsed.model_dump(exclude_none=True)


def pending_review(graph, cfg) -> Optional[dict]:
    """是否在等用户回复的唯一定义：真正停在 interrupt() 上才算，返回暂停的内容；否则 None。
    模型报错、解析失败、进程被杀留下的失败检查点 next 也非空，但它们的任务里没有 interrupt，不算。"""
    for task in graph.get_state(cfg).tasks:
        for it in task.interrupts:
            return it.value
    return None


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
            {"id": s["id"], "title": s["title"], "intro": s["intro"], "docs": s["docs"]} for s in guide["steps"]
        ]
        self.world_tasks = world_tasks(guide)
        # 缺省为 None 是为了不改动直接构造 Service 的代码和测试；用到规划任务时才报错
        self.plan_tasks = plan_tasks(plan_guide) if plan_guide is not None else None
        # 写章不走流程图，只要指导文件里 chapter 目标的说明和目标字数
        self.chapter_task = (
            next((t for t in plan_guide["targets"] if t["id"] == "chapter"), None) if plan_guide else None
        )
        # 独立写卷纲（选定方向后）也不走流程图，要指导文件里 outline 目标的说明
        self.outline_task = (
            next((t for t in plan_guide["targets"] if t["id"] == "outline"), None) if plan_guide else None
        )
        self.check_chapter_end = check_chapter_end  # 每章写完后是否让模型判断一次有没有写到计划章末
        self.writers = ChapterWriters()
        self.chat = ChatManager(self)
        # 每条流程（thread_id）一把锁：同一条流程的两次操作同时跑会互相覆盖。只在本进程内有效（MVP 单进程部署）。
        # 用 setdefault 取锁：它是原子的，两个线程不会各拿到一把不同的锁。
        self._locks: dict[str, threading.Lock] = {}
        # 正在规划章的卡：同一张卡的规划是几十秒的模型调用，同时两次会各写一份章表
        self._planning: set[tuple[str, str]] = set()
        self._planning_lock = threading.Lock()
        # 规划被校验打回、正在重问第几次：只在进程内，给前端轮询显示进度，规划结束就清掉
        self._plan_retries: dict[tuple[str, str], int] = {}
        # 进行中的流程各站的轨迹文件：(小说, scope, 任务 id, 对话 id)
        self._stations: dict[tuple[str, str, str, str], trace.Job] = {}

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

    # ---- 流程的共用部分 ----

    def callbacks_for(self, novel_id: str, model: BaseChatModel, job: trace.Job | None = None) -> list:
        """这本书的模型回调：用量记录（型号名取自 model）和排查轨迹。job 不给的只有聊天回复本身（记进对话的轨迹）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        return [UsageHandler(self.root, novel_id, str(name)), trace.TraceHandler(self.root, novel_id, job)]

    def model_for(self, novel_id: str, job: str | trace.Job) -> BaseChatModel:
        """当前模型，挂上这本书的用量和轨迹回调。job 说这些调用是在干什么：一个动作取一次模型、全程用它，
        轨迹就在同一个文件里；跨几次请求的活自己留着 Job 传进来。
        只对直接调用有效：create_react_agent 给模型绑工具时会丢掉 with_config 带的回调，agent 要把回调放进运行配置（见 chat.py）。"""
        model = self.get_model()
        job = trace.Job(job) if isinstance(job, str) else job
        return model.with_config(callbacks=self.callbacks_for(novel_id, model, job))

    def _station_job(self, novel_id: str, scope: str, task_id: str) -> trace.Job:
        """流程（补完、卷纲和故事卡问答）里的一站是一次活，跨好几次请求：追问、起草、问题和回答记进同一个文件。
        聊天代答的部分另算一份，放在那个对话名下。只记在内存里：重启后接着做同一站会另起一个文件。"""
        key = (novel_id, scope, task_id, trace.current_session())
        kind = parse_scope(scope)[0]
        what = f"{'补完' if kind == 'world' else '规划'}_{self._tasks(kind)[task_id].title}"
        return self._stations.setdefault(key, trace.Job(what))

    def _forget_stations(self, novel_id: str, scope: str, keep: str = "") -> None:
        """这条流程里除 keep 以外的站做完了（或作废了）：下次再做另起文件。"""
        for key in [k for k in list(self._stations) if k[:2] == (novel_id, scope) and k[2] != keep]:
            self._stations.pop(key, None)

    def _card_label(self, novel_id: str, volume: str, card_id: str) -> str:
        """轨迹文件名里认卡用。"""
        return plan.read_card(self.root, novel_id, card_id, volume=volume)["title"][:10]

    def _tasks(self, kind: str) -> dict:
        if kind == "world":
            return self.world_tasks
        if self.plan_tasks is None:
            raise errors.InvalidInput("未配置规划指导文件")
        return self.plan_tasks

    @contextmanager
    def _flow(self, novel_id: str, scope: str, kind: str, volume: Optional[str]):
        """锁住这条流程，给出 (图, 断点存储, 配置)。"""
        tasks = self._tasks(kind)
        thread_id = f"{novel_id}:{scope}"
        ctx_base = {
            "root": self.root,
            "novel_id": novel_id,
            "volume": volume,
            "categories": self.categories,
            "source": "ai",
        }
        # 先开断点库再拿锁：id 不合法或小说不存在在这里就报错，不会往锁字典里塞任意字符串。
        with novels.checkpoints(self.root, novel_id) as cp:
            with self._locks.setdefault(thread_id, threading.Lock()):
                saver = SqliteSaver(cp)
                get_model = lambda task_id: self.model_for(novel_id, self._station_job(novel_id, scope, task_id))
                graph = build_flow_graph(tasks, ctx_base, get_model, saver)
                yield graph, saver, {"configurable": {"thread_id": thread_id}}

    def _settle(self, novel_id: str, scope: str, kind: str, out: dict, saver: SqliteSaver, cfg: dict) -> dict:
        """图跑完一段后的返回：停住就带暂停内容，断点留着；走完就删断点（不让断点库越积越大）并给出结果和下一步。"""
        if out.get("__interrupt__"):
            paused = out["__interrupt__"][0].value
            # 断点走完就删：问过什么要留在轨迹里
            self._forget_stations(novel_id, scope, keep=paused["task"])
            trace.record(
                self.root,
                novel_id,
                "flow_pause",
                job=self._station_job(novel_id, scope, paused["task"]),
                scope=scope,
                task=paused["task"],
                round=paused["round"],
                pause=paused["kind"],
                card=paused["card"],
                error=paused.get("message"),
            )
            return {"pending": True, **paused}
        saver.delete_thread(cfg["configurable"]["thread_id"])
        self._forget_stations(novel_id, scope)
        return {
            "done": True,
            "discarded": out["discarded"],
            "results": out["results"],
            "next": self._finished_next(novel_id, scope, kind, out),
        }

    def _finished_next(self, novel_id: str, scope: str, kind: str, out: dict) -> Optional[dict]:
        """走完后的"下一步"确认卡。放弃了是总览的规则；新建卡走完没有下一步卡（聊天里已有建议卡和"交给 AI"），给 None。"""
        if out["discarded"]:
            return next_step(self.root, novel_id, self.steps, self.categories)
        volume = parse_scope(scope)[1]
        if kind == "world":
            covered = {s["id"] for s in self.steps} <= set(state.world_done(self.root, novel_id))
            event = "world_done" if covered else None
            return next_step(self.root, novel_id, self.steps, self.categories, event=event, volume=volume)
        last = out["queue"][-1]
        if last == "outline":
            return next_step(self.root, novel_id, self.steps, self.categories, event="outline_done", volume=volume)
        if last == "card" and any("card_id" in r for r in out["results"]):
            return None
        return next_step(self.root, novel_id, self.steps, self.categories, volume=volume)

    # ---- 流程：启动、查询、回复 ----

    def start_flow(
        self, novel_id: str, scope: str, queue: list[str], idea: str = "", skip_questions: bool = False
    ) -> dict:
        """启动一次流程，依次做 queue 里的任务，运行到第一次暂停（第一张问题卡）或走完。"""
        kind, volume = parse_scope(scope)
        tasks = self._tasks(kind)
        if not queue:
            raise errors.InvalidInput("没有要做的任务")
        for task_id in queue:
            if task_id not in tasks:
                raise errors.InvalidInput(f"{scope} 里没有这个任务：{task_id!r}")
        if len(set(queue)) != len(queue):  # 图的答案、问题卡按任务 id 存，同一个任务做两遍会互相覆盖
            raise errors.InvalidInput(f"队列里有重复的任务：{queue!r}")
        if volume is not None:
            plan.read_volume(self.root, novel_id, volume)  # 卷不存在尽早报 NotFound，别等流程跑到读卷纲才出错
            if "outline" in queue:  # 问答和"让 AI 提方向"是写卷纲的两条路，同时走会各写一份
                waiting = outline_plan.volume_state(self.root, novel_id, volume)
                if waiting["directions"] or waiting["proposal"]:
                    raise errors.InvalidInput("请先处理上面的卷纲建议")
        with self._flow(novel_id, scope, kind, volume) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 直接重新开始会悄悄丢掉进行中的流程
                raise errors.InvalidInput("有一次流程正在进行，请先处理")
            self._forget_stations(novel_id, scope)
            job = self._station_job(novel_id, scope, queue[0])
            trace.record(self.root, novel_id, "flow_start", job=job, scope=scope, queue=queue, idea=idea)
            out = graph.invoke(start_input(novel_id, queue, idea, skip_questions), cfg)
            return self._settle(novel_id, scope, kind, out, saver, cfg)

    def pending_flow(self, novel_id: str, scope: str) -> dict:
        """这条流程当前是否停在暂停上；有则返回和暂停时一样的内容，没有返回 {'pending': False}。"""
        kind, volume = parse_scope(scope)
        with self._flow(novel_id, scope, kind, volume) as (graph, _, cfg):
            payload = pending_review(graph, cfg)
        if payload is None:
            return {"pending": False}
        # 世界观里对应的站已经补完（比如迁移时按已有内容标成了完成）：这条断点是遗留的，当它不存在。
        # 断点不删，下次真正启动补完会覆盖它
        if kind == "world" and payload["task"] in state.world_done(self.root, novel_id):
            return {"pending": False}
        return {"pending": True, **payload}

    def reply_flow(self, novel_id: str, scope: str, reply: object) -> dict:
        """提交对当前暂停的回复，运行到下一次暂停或走完。
        reply 里可以带 task（第几站）和 round（第几轮），说明回的是哪张卡：和现在停着的对不上就拒绝。"""
        expected = {}
        if isinstance(reply, dict):
            expected = {k: reply[k] for k in ("task", "round") if k in reply}
            reply = {k: v for k, v in reply.items() if k not in expected}
        kind, volume = parse_scope(scope)
        with self._flow(novel_id, scope, kind, volume) as (graph, saver, cfg):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput("没有进行中的流程")
            if any(payload[key] != value for key, value in expected.items()):
                raise errors.InvalidInput("这张问题卡已经过时了，流程已经往下走了。请看现在这张卡再回答。")
            # resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它
            checked = _check_reply(reply, payload)
            trace.record(
                self.root,
                novel_id,
                "flow_reply",
                job=self._station_job(novel_id, scope, payload["task"]),
                scope=scope,
                task=payload["task"],
                round=payload["round"],
                reply=checked,
            )
            out = graph.invoke(Command(resume=checked), cfg)
            return self._settle(novel_id, scope, kind, out, saver, cfg)

    # ---- 小说和故事卡的增删 ----

    def create_novel(self, title: str = "") -> str:
        novel_id = novels.create(self.root, title)
        try:
            plan.create_volume(self.root, novel_id)  # 新书自带第一卷
        except BaseException:  # 没有第一卷的书页面打不开，也删不掉：失败就连书一起收回，不留半个书
            novels.delete(self.root, novel_id)
            raise
        return novel_id

    def suggest_book_names(self, novel_id: str) -> list[str]:
        """这本书的书名候选（用量计入这本书）；没有设定内容或模型答不好时是空列表。"""
        novels.get_meta(self.root, novel_id)  # id 不合法或不存在先报错
        entries = docs.list_docs(self.root, novel_id, self.categories)
        if not book_names.pick_docs(entries):  # 没内容就别去拿模型（没配 key 时也不该报错）
            return []
        return book_names.suggest(self.model_for(novel_id, "书名候选"), entries)

    def suggest_pitches(self, novel_id: str) -> list[dict]:
        """这本书的卖点候选 [{point, positioning, ask}]（用量计入这本书）；大纲还没有内容或模型答不好时是空列表。"""
        novels.get_meta(self.root, novel_id)
        entries = docs.list_docs(self.root, novel_id, self.categories)
        if not any(e["name"] == book_names.MAIN_DOC and docs.has_content(e["text"]) for e in entries):
            return []  # 没有大纲就别去拿模型（没配 key 时也不该报错）
        return pitch.suggest_pitches(self.model_for(novel_id, "卖点候选"), book_names.pick_docs(entries))

    def apply_pitch(self, novel_id: str, point: str, positioning: str, title: str) -> dict:
        """把选定的卖点和核心定位写进大纲（作者的改动，可撤销），title 非空就同时改书名。返回 {change_id, title}。"""
        outline = docs.find_by_name(self.root, novel_id, book_names.MAIN_DOC, self.categories)
        if outline is None:
            raise errors.NotFound("这本书没有大纲")
        change_id = changes.apply_write(
            self.root,
            novel_id,
            refs.make_ref(outline["kind"], outline["id"]),
            pitch.replace_lines(outline["text"], point, positioning),
            "user",
            self.categories,
            summary="选定卖点",
        )
        state.finish_pitch_point(self.root, novel_id)
        if title.strip():
            novels.rename(self.root, novel_id, title)
        return {"change_id": change_id, "title": novels.get_meta(self.root, novel_id)["title"]}

    def delete_novel(self, novel_id: str) -> None:
        """删除整本小说。先按固定顺序拿齐这本书所有流程的锁，免得删除时正好有流程在写文件；
        书目录改名失败（Windows 上文件被占用等）原样抛出，书不动。排查记录搬到归档目录留着。"""
        volumes = plan.list_volumes(self.root, novel_id)  # id 不合法或不存在先报错，不往锁字典里塞任意字符串
        self.chat.stop_novel_and_wait(novel_id)  # 回复开着聊天库，目录改不了名；停不下来在这里就报错
        self.writers.stop_novel_and_wait(novel_id)  # 自动存盘会把刚删掉的目录重建出来
        threads = {f"{novel_id}:world", *(f"{novel_id}:{VOLUME_PREFIX}{v['id']}" for v in volumes)}
        threads |= {t for t in list(self._locks) if t.startswith(f"{novel_id}:")}
        with ExitStack() as stack:
            for t in sorted(threads):
                stack.enter_context(self._locks.setdefault(t, threading.Lock()))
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
        """删一个聊天对话：它的消息一并清掉；已经写进库里的东西不受影响。正在回复的对话不能删（删了检查点，流还在写）。
        这个对话的轨迹文件和子文件夹故意不删：排查记录要留着（整本书删掉时搬到归档目录）。"""
        if self.chat.is_busy(novel_id, session_id):
            raise errors.InvalidInput("这个对话正在回复")
        chat_sessions.delete(self.root, novel_id, session_id)
        self.chat.forget(novel_id, session_id)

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

    def create_card(self, novel_id: str, volume: str, *, outline: str, position: str = "", idea: str = "") -> dict:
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
            )

    # ---- 让 AI 提几个方向（卷纲、故事卡共用一套：提方向 -> 选一个 -> 规划 -> 作者采纳）----

    def _outline_flow_pending(self, novel_id: str, volume: str) -> bool:
        """这一卷的卷纲正在问答中（流程停在卷纲的问题卡或出错暂停上）。"""
        try:
            found = self.pending_flow(novel_id, f"{VOLUME_PREFIX}{volume}")
        except errors.InvalidInput:  # 没配规划指导文件：没有流程
            return False
        return found["pending"] and found.get("task") == "outline"

    def plan_volume_directions(self, novel_id: str, volume: str) -> dict:
        """让 AI 给这一卷的卷纲提三个方向并存起来（盖掉没选的旧方向），返回 {directions}。可能耗时几十秒。
        网页的按钮和聊天的 propose_directions 工具都走这里。卷纲正在问答中就拒绝。"""
        number = plan.read_volume(self.root, novel_id, volume)["position"]
        with self._planning_volume(novel_id, volume):
            if self._outline_flow_pending(novel_id, volume):
                raise errors.InvalidInput("卷纲正在问答中，请先答完或放弃")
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
            model = self.model_for(novel_id, f"重试写后更新_第{chapter['position']}章")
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
