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
from novel_platform.chat.agent import ChatManager
from novel_platform.chat.scope import VOLUME_PREFIX, parse_scope
from novel_platform.flow.discussion import check_answers
from novel_platform.flow.graph import build_flow_graph, start_input
from novel_platform.flow.next_step import next_step
from novel_platform.flow.tasks import plan_tasks, world_tasks
from novel_platform.flow.world_replies import FLOW_REPLY
from novel_platform.llm import book_names
from novel_platform.llm.parsing import describe_errors
from novel_platform.llm.usage import UsageHandler
from novel_platform.storage import docs, novels, plan, refs, state, undo
from novel_platform.write_chapter import ChapterWriters

# 每种暂停（kind）允许的回复动作（回复的形状由 world_replies.FLOW_REPLY 校验）
_KIND_ACTIONS = {
    "question": {"answer", "skip", "rest_auto", "back_round", "discard"},
    "error": {"retry", "back_round", "discard"},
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
        self.steps = [{"id": s["id"], "title": s["title"], "intro": s["intro"]} for s in guide["steps"]]
        self.world_tasks = world_tasks(guide)
        # 缺省为 None 是为了不改动直接构造 Service 的代码和测试；用到规划任务时才报错
        self.plan_tasks = plan_tasks(plan_guide) if plan_guide is not None else None
        # 写章不走流程图，只要指导文件里 chapter 目标的说明和目标字数
        self.chapter_task = (
            next((t for t in plan_guide["targets"] if t["id"] == "chapter"), None) if plan_guide else None
        )
        self.check_chapter_end = check_chapter_end  # 最后一章写完后是否让模型判断一次有没有到终点
        self.writers = ChapterWriters()
        self.chat = ChatManager(self)
        # 每条流程（thread_id）一把锁：同一条流程的两次操作同时跑会互相覆盖。只在本进程内有效（MVP 单进程部署）。
        # 用 setdefault 取锁：它是原子的，两个线程不会各拿到一把不同的锁。
        self._locks: dict[str, threading.Lock] = {}

    # ---- 流程的共用部分 ----

    def usage_for(self, novel_id: str, model: BaseChatModel) -> UsageHandler:
        """这本书的用量记录回调（型号名取自 model）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        return UsageHandler(self.root, novel_id, str(name))

    def model_for(self, novel_id: str) -> BaseChatModel:
        """当前模型，挂上这本书的用量记录回调。
        只对直接调用有效：create_react_agent 给模型绑工具时会丢掉 with_config 带的回调，agent 要把回调放进运行配置（见 chat.py）。"""
        model = self.get_model()
        return model.with_config(callbacks=[self.usage_for(novel_id, model)])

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
                graph = build_flow_graph(tasks, ctx_base, lambda: self.model_for(novel_id), saver)
                yield graph, saver, {"configurable": {"thread_id": thread_id}}

    def _settle(self, novel_id: str, scope: str, kind: str, out: dict, saver: SqliteSaver, cfg: dict) -> dict:
        """图跑完一段后的返回：停住就带暂停内容，断点留着；走完就删断点（不让断点库越积越大）并给出结果和下一步。"""
        if out.get("__interrupt__"):
            return {"pending": True, **out["__interrupt__"][0].value}
        saver.delete_thread(cfg["configurable"]["thread_id"])
        event, card_ref = self._finished_event(novel_id, kind, out)
        return {
            "done": True,
            "discarded": out["discarded"],
            "results": out["results"],
            "next": next_step(
                self.root, novel_id, self.steps, event=event, card_ref=card_ref, volume=parse_scope(scope)[1]
            ),
        }

    def _finished_event(self, novel_id: str, kind: str, out: dict) -> tuple[Optional[str], Optional[str]]:
        """走完后该给什么"下一步"：(event, card_ref)。放弃了或没有特别的事就是 (None, None)，即总览的规则。"""
        if out["discarded"]:
            return None, None
        if kind == "world":
            covered = {s["id"] for s in self.steps} <= set(state.world_done(self.root, novel_id))
            return ("world_done" if covered else None), None
        last = out["queue"][-1]
        if last == "outline":
            return "outline_done", None
        card = next((r for r in out["results"] if "card_id" in r), None)
        return ("card_done", card["ref"]) if last == "card" and card else (None, None)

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
        with self._flow(novel_id, scope, kind, volume) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 直接重新开始会悄悄丢掉进行中的流程
                raise errors.InvalidInput("有一次流程正在进行，请先处理")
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
        """提交对当前暂停的回复，运行到下一次暂停或走完。"""
        kind, volume = parse_scope(scope)
        with self._flow(novel_id, scope, kind, volume) as (graph, saver, cfg):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput("没有进行中的流程")
            # resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它
            out = graph.invoke(Command(resume=_check_reply(reply, payload)), cfg)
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
        return book_names.suggest(self.model_for(novel_id), entries)

    def delete_novel(self, novel_id: str) -> None:
        """删除整本小说。先按固定顺序拿齐这本书所有流程的锁，免得删除时正好有流程在写文件；
        书目录改名失败（Windows 上文件被占用等）原样抛出，书不动。"""
        volumes = plan.list_volumes(self.root, novel_id)  # id 不合法或不存在先报错，不往锁字典里塞任意字符串
        self.writers.stop_novel_and_wait(novel_id)  # 自动存盘会把刚删掉的目录重建出来
        threads = {f"{novel_id}:world", *(f"{novel_id}:{VOLUME_PREFIX}{v['id']}" for v in volumes)}
        threads |= {t for t in list(self._locks) if t.startswith(f"{novel_id}:")}
        with ExitStack() as stack:
            for t in sorted(threads):
                stack.enter_context(self._locks.setdefault(t, threading.Lock()))
            novels.delete(self.root, novel_id)
        undo.forget(novel_id)  # 作者标记在 book.db 里，随目录一起删了
        self.chat.forget(novel_id)

    def delete_card(self, novel_id: str, card_id: str, *, volume: str) -> None:
        """删故事卡（连它下面的章）。库里的记录、作者标记、已看记录由存储层在一个事务里清；
        这里清撤销仓库和聊天记忆。"""
        self.writers.stop_and_wait((novel_id, volume, card_id))  # 同上：先停写章再删文件
        chapter_ids = plan.delete_card(self.root, novel_id, card_id, volume=volume)
        card_ref = refs.card_ref(card_id)
        for ref in (card_ref, *map(refs.chapter_ref, chapter_ids)):
            undo.forget(novel_id, ref)
        self.chat.forget(novel_id, card_ref)

    def ensure_not_writing(self, novel_id: str, volume: str, card_id: str) -> None:
        """改这张卡的章结构（加章、删章、改章计划、改终点、转折点）之前调：正在写章时拒绝。
        写章的自动存盘会把章再建出来，计划也会在写的途中被覆盖；这条保护只在这里写一处。"""
        if self.writers.is_active((novel_id, volume, card_id)):
            raise errors.InvalidInput("这张卡正在写章，请先停止再改")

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
        undo.forget(novel_id, refs.chapter_ref(chapter_id))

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
