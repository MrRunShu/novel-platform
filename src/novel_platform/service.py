"""用户动作的流程编排：补完世界观、章节规划（LangGraph）。不碰 HTTP，也不碰文件路径。

每个方法都是"开断点库 -> 调用 storage / 图 / 模型"。同一条流程（thread_id）的所有图操作（启动、审阅、查询）在同一把锁里串行。
"""

import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Callable, Optional

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import ValidationError

from novel_platform import errors, plan_graph, storage, worldbuild_graph
from novel_platform.parsing import describe_errors
from novel_platform.storage import POSITIONS
from novel_platform.world_replies import PLAN_REPLY, STEP_EDIT_REPLY, WORLD_REPLY

# 世界观补完：每种暂停（kind）允许的回复动作（回复的形状由 world_replies 校验）
_KIND_ACTIONS = {
    "question": {"answer", "skip", "rest_auto", "back", "back_round", "goto", "cancel"},
    "step_review": {"approve", "object", "back_round", "goto", "cancel"},
    "step_edit": {"save", "cancel", "next", "object"},
    "final": {"confirm", "redo", "goto"},
    "error": {"retry"},
}

# 跳回改已定稿的站期间（payload 的 away）不能再跳走、退轮或交给模型包办：出口只有跳回页自己的几个，
# 否则「回到跳走前的页面」的停放状态会被覆盖，或带着半截的站回去
_AWAY_BLOCKED = {"back", "back_round", "goto", "rest_auto"}

# 章节规划：每种暂停（kind）允许的回复动作（回复的形状由 world_replies.PLAN_REPLY 校验）
_PLAN_KIND_ACTIONS = {
    "question": {"answer", "skip", "back_round", "discard"},
    "review": {"approve", "object", "edit", "back_round", "discard"},
    "error": {"retry", "back_round", "discard"},
}


def _check_answers(answers: dict, card: dict) -> None:
    """answers 里的问题 id 要在当前卡片里，选的项要在该问题的选项 label 里，单选题最多一项。"""
    questions = {q["id"]: q for q in card["questions"]}
    for qid, item in answers.items():
        if qid not in questions:
            raise errors.InvalidInput(f"卡片里没有这个问题: {qid!r}")
        labels = {o["label"] for o in questions[qid]["options"]}
        if any(c not in labels for c in item.choices):
            raise errors.InvalidInput(f"问题 {qid} 的选项不在卡片里: {item.choices}")
        if not questions[qid]["multi"] and len(item.choices) > 1:
            raise errors.InvalidInput(f"问题 {qid} 是单选题，只能选一项")


def pending_review(graph, cfg) -> Optional[dict]:
    """是否在等用户审阅的唯一定义：真正停在 interrupt() 上才算，返回审阅界面所需的内容；否则 None。
    模型报错、解析失败、进程被杀留下的失败检查点 next 也非空，但它们的任务里没有 interrupt，不算。"""
    for task in graph.get_state(cfg).tasks:
        for it in task.interrupts:
            return it.value
    return None


class Service:
    def __init__(
        self, root: Path, get_model: Callable[[], BaseChatModel], guide: dict, plan_guide: Optional[dict] = None
    ) -> None:
        self.root = Path(root)
        self.get_model = get_model  # 工厂：没配 key 时应用也能启动，调用模型时才报错
        self.guide = guide  # parse_guide 校验过的指导文件内容
        # 规划指导文件（parse_plan_guide 校验过）。缺省为 None 是为了不改动已有直接构造 Service 的代码和测试；
        # start_plan 遇到 None 会报错。
        self.plan_guide = plan_guide
        # 每条流程（thread_id）一把锁：同一条流程的两次操作同时跑会互相覆盖。只在本进程内有效（MVP 单进程部署）。
        # 用 setdefault 取锁：它是原子的，两个线程不会各拿到一把不同的锁。
        self._locks: dict[str, threading.Lock] = {}

    @property
    def doc_names(self) -> list[str]:
        """设定文件名清单，顺序就是指导文件里 docs 的顺序。"""
        return [d["name"] for d in self.guide["docs"]]

    # ---- 流程的共用部分 ----

    @contextmanager
    def _flow(self, novel_id: str, thread_id: str, build: Callable[[SqliteSaver], object]):
        """锁住这条流程，给出 (图, 断点存储, 配置)。build(saver) 由调用方给出要用的图，这里不判断是哪种流程。"""
        # 先开断点库再拿锁：id 不合法或小说不存在在这里就报错，不会往锁字典里塞任意字符串。
        with storage.checkpoints(self.root, novel_id) as cp:
            with self._locks.setdefault(thread_id, threading.Lock()):
                saver = SqliteSaver(cp)
                graph = build(saver)
                cfg = {"configurable": {"thread_id": thread_id}}
                yield graph, saver, cfg

    @staticmethod
    def _pending_or_clear(out: dict, saver: SqliteSaver, thread_id: str) -> Optional[dict]:
        """停住就返回 pending；走完就删断点并返回 None，走完后返回什么由调用方决定。"""
        if out.get("__interrupt__"):  # 停在审阅上：断点要留着
            return {"pending": True, **out["__interrupt__"][0].value}
        saver.delete_thread(thread_id)  # 流程走完：断点没用了，不让断点库越积越大
        return None

    def _pending(self, novel_id: str, thread_id: str, build: Callable[[SqliteSaver], object]) -> dict:
        """这条流程当前是否停在暂停上；有则返回和暂停时一样的内容。"""
        with self._flow(novel_id, thread_id, build) as (graph, _, cfg):
            payload = pending_review(graph, cfg)
        return {"pending": False} if payload is None else {"pending": True, **payload}

    def _resume(
        self,
        novel_id: str,
        thread_id: str,
        build: Callable[[SqliteSaver], object],
        reply: object,
        check: Callable[[object, dict], dict],
        nothing_pending: str,
        finish: Callable[[dict], dict],
    ) -> dict:
        """提交对当前暂停的回复：没有待处理的就报错；check(回复, 暂停内容) 在 resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它；
        并返回要送进图的回复；走完后返回什么由 finish(图的输出) 决定。"""
        with self._flow(novel_id, thread_id, build) as (graph, saver, cfg):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput(nothing_pending)
            reply = check(reply, payload)
            out = graph.invoke(Command(resume=reply), cfg)
            return self._pending_or_clear(out, saver, thread_id) or finish(out)

    def delete_novel(self, novel_id: str) -> None:
        """删除整本小说。先按固定顺序拿齐两条流程的锁，免得删除时正好有流程在写文件；
        Windows 上文件被占用等失败原样抛出。"""
        storage.get_meta(self.root, novel_id)  # id 不合法或不存在先报错，不往锁字典里塞任意字符串
        threads = (self._world_thread(novel_id), self._plan_thread(novel_id))
        with ExitStack() as stack:
            for t in threads:
                stack.enter_context(self._locks.setdefault(t, threading.Lock()))
            storage.delete(self.root, novel_id)

    # ---- 世界观补完：LangGraph ----

    @staticmethod
    def _world_thread(novel_id: str) -> str:
        return f"{novel_id}:worldbuild"  # 和规划的 thread_id 不同，两条流程互不排队

    def _world_build(self, novel_id: str) -> Callable[[SqliteSaver], object]:
        return lambda saver: worldbuild_graph.build_worldbuild_graph(
            self.guide,
            self.root,
            novel_id,
            self.get_model,
            saver,
        )

    def start_worldbuild(self, novel_id: str, mode: str, idea: str = "", step_id: Optional[str] = None) -> dict:
        """启动世界观补完，运行到第一次暂停（详细：第一张问题卡；快速：通读后的确认，或出错暂停）。"""
        if mode not in ("detailed", "quick"):
            raise errors.InvalidInput(f"mode 必须是 detailed / quick: {mode!r}")
        index = 0 if step_id is None else worldbuild_graph.step_index(self.guide, step_id)
        thread_id = self._world_thread(novel_id)
        with self._flow(novel_id, thread_id, self._world_build(novel_id)) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 直接重新开始会悄悄丢掉进行中的补完
                raise errors.InvalidInput("有一次补完正在进行，请先处理")
            out = graph.invoke(worldbuild_graph.start_input(novel_id, mode, idea, index), cfg)
            # 走完返回 done：设定在补完过程中已逐步写进文件
            return self._pending_or_clear(out, saver, thread_id) or {"done": True}

    def pending_worldbuild(self, novel_id: str) -> dict:
        """当前是否有进行中的补完；有则返回和暂停时一样的内容。"""
        return self._pending(novel_id, self._world_thread(novel_id), self._world_build(novel_id))

    def reply_worldbuild(self, novel_id: str, reply: dict) -> dict:
        """提交作者对当前暂停的回复，运行到下一次暂停或走完（走完返回 done）。"""
        return self._resume(
            novel_id,
            self._world_thread(novel_id),
            self._world_build(novel_id),
            reply,
            self._check_world_reply,
            "没有进行中的补完",
            lambda out: {"done": True},
        )

    def _check_world_reply(self, reply: object, payload: dict) -> dict:
        """先校验形状（world_replies），再校验依赖当前暂停状态的部分；返回规范化后要送进图的回复。"""
        try:
            parsed = (STEP_EDIT_REPLY if payload["kind"] == "step_edit" else WORLD_REPLY).validate_python(reply)
        except ValidationError as exc:
            raise errors.InvalidInput(f"回复不合格：{describe_errors(exc)}") from exc
        allowed = _KIND_ACTIONS[payload["kind"]]
        if parsed.action not in allowed:
            raise errors.InvalidInput(f"现在只能回复这些动作: {', '.join(sorted(allowed))}；收到 {parsed.action!r}")
        if payload.get("away") and parsed.action in _AWAY_BLOCKED:
            raise errors.InvalidInput(f"跳回修改期间不能回复 {parsed.action!r}")
        if parsed.action == "cancel" and not payload.get("away"):
            raise errors.InvalidInput("只有跳回修改期间才能放弃修改")
        if parsed.action == "rest_auto" and payload.get("opinion"):
            raise errors.InvalidInput("正在按你的意见修改，不能让 AI 包办；先答完这张意见卡")
        if parsed.action == "answer":
            _check_answers(parsed.answers, payload["card"])
        elif parsed.action == "back" and payload["index"] == 0:
            raise errors.InvalidInput("第一步没有上一步可以返回")
        elif parsed.action == "redo":
            worldbuild_graph.step_index(self.guide, parsed.step)  # 步骤 id 不在指导文件里会抛 InvalidInput
        elif parsed.action == "goto":
            if "current" not in payload:
                raise errors.InvalidInput("这次补完是旧版本创建的，请先走完或重开")
            target = worldbuild_graph.step_index(self.guide, parsed.step)
            if target >= payload["current"]:
                raise errors.InvalidInput("只能回到已经定稿的步骤")
            if parsed.issue is not None:
                if not (payload["kind"] == "final" and parsed.issue < len(payload["issues"])):
                    raise errors.InvalidInput("issue 只能是通读页上存在的问题序号")
                if payload["issues"][parsed.issue]["step"] != parsed.step:
                    raise errors.InvalidInput("issue 所属的步骤和要回到的步骤不一致")
        elif parsed.action == "back_round":
            if "round" not in payload:
                raise errors.InvalidInput("这次补完是旧版本创建的，请先走完或重开")
            if payload["round"] == 0 and payload["kind"] == "question":
                raise errors.InvalidInput("已经是这一站最早的一轮，没法再往回")
        elif (
            parsed.action in ("save", "object")
            and payload["kind"] == "step_edit"
            and set(parsed.docs) != set(payload["docs"])
        ):
            raise errors.InvalidInput(f"提交的设定文件必须正好是本步这几份：{sorted(payload['docs'])}")
        return (
            parsed.model_dump(exclude_none=True) if parsed.action == "goto" else parsed.model_dump()
        )  # 老的 goto 回复不带 issue 键

    # ---- 章节规划（卷纲 / 故事卡 / 章）：LangGraph ----

    @staticmethod
    def _plan_thread(novel_id: str) -> str:
        return f"{novel_id}:plan"  # 与世界观的 thread_id 不同，两条流程互不排队

    def _plan_build(self, novel_id: str) -> Callable[[SqliteSaver], object]:
        return lambda saver: plan_graph.build_plan_graph(
            self.plan_guide,
            self.root,
            novel_id,
            self.doc_names,
            self.get_model,
            saver,
        )

    @staticmethod
    def _plan_result(out: dict) -> dict:
        """图走完后的返回值，给 _resume 的 finish 参数用。commit 后 result 是 {'target', 'id'?}，
        放弃是 {'discarded': True}；done 总是 True，其余字段照搬。"""
        return {"done": True, **out["result"]}

    def start_plan(self, novel_id: str, target: str, idea: str = "", card_id: str = "") -> dict:
        """启动一次规划（target: outline / card / chapter / card_edit），运行到第一次暂停（第一张问题卡）。
        写章（chapter）要给 card_id：这张卡必须存在，且不能是已完成（要先重新打开）。
        改卡（card_edit）也要给 card_id，卡必须存在（已完成的也行），idea 写改法、不能为空。"""
        if self.plan_guide is None:
            raise errors.InvalidInput("未配置规划指导文件")
        if target not in plan_graph.TARGETS:
            raise errors.InvalidInput(f"target 必须是 {' / '.join(plan_graph.TARGETS)}：{target!r}")
        if target == "chapter":
            if storage.read_card(self.root, novel_id, card_id)["status"] != storage.STATUSES[0]:
                raise errors.InvalidInput("这张卡已完成，请先重新打开再写章")
        if target == "card_edit":
            storage.read_card(self.root, novel_id, card_id)  # 空 id 报 400、不存在报 404；已完成的卡也能改
            if not idea.strip():
                raise errors.InvalidInput("请写下你想怎么改这张卡")
        thread_id = self._plan_thread(novel_id)
        with self._flow(novel_id, thread_id, self._plan_build(novel_id)) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 直接重新开始会悄悄丢掉进行中的规划
                raise errors.InvalidInput("有一次规划正在进行，请先处理")
            out = graph.invoke(plan_graph.start_input(novel_id, target, idea, card_id, self.plan_guide), cfg)
            return self._pending_or_clear(out, saver, thread_id) or self._plan_result(out)

    def delete_card(self, novel_id: str, card_id: str) -> None:
        """删故事卡（连它下面的章）。这张卡正被一次进行中的规划占着（写章、改卡）时，先放弃它再删：
        否则作者点“同意”时卡已经没了，草稿丢掉，断点还留着。要不要删由前端的确认框问作者。
        查询、放弃、删除三步之间没有加锁，不是原子的。"""
        pending = self.pending_plan(novel_id)
        if (
            pending.get("pending")
            and plan_graph.TARGETS[pending["target"]]["locks_card"]
            and pending.get("card_id") == card_id
        ):
            self.reply_plan(novel_id, {"action": "discard"})
        storage.delete_card(self.root, novel_id, card_id)

    def pending_plan(self, novel_id: str) -> dict:
        """当前是否有进行中的规划（卷纲、故事卡、章或改卡）；有则返回和暂停时一样的内容，没有返回 {'pending': False}。"""
        return self._pending(novel_id, self._plan_thread(novel_id), self._plan_build(novel_id))

    def reply_plan(self, novel_id: str, reply: dict) -> dict:
        """提交作者对当前暂停的回复，运行到下一次暂停或走完（走完返回 done，存盘的带 target 和 id，放弃的带 discarded）。"""
        return self._resume(
            novel_id,
            self._plan_thread(novel_id),
            self._plan_build(novel_id),
            reply,
            self._check_plan_reply,
            "没有进行中的规划",
            self._plan_result,
        )

    @staticmethod
    def _check_plan_reply(reply: object, payload: dict) -> dict:
        """先校验形状（PLAN_REPLY），再校验依赖当前暂停状态的部分；返回规范化后要送进图的回复。"""
        try:
            parsed = PLAN_REPLY.validate_python(reply)
        except ValidationError as exc:
            raise errors.InvalidInput(f"回复不合格：{describe_errors(exc)}") from exc
        allowed = _PLAN_KIND_ACTIONS[payload["kind"]]
        if parsed.action not in allowed:
            raise errors.InvalidInput(f"现在只能回复这些动作: {', '.join(sorted(allowed))}；收到 {parsed.action!r}")
        if parsed.action == "answer":
            _check_answers(parsed.answers, payload["card"])
        elif parsed.action == "back_round":
            if not payload.get("can_back"):
                raise errors.InvalidInput("现在没有上一轮可以退回")
        elif parsed.action == "edit":
            if not plan_graph.TARGETS[payload["target"]]["editable"]:
                raise errors.InvalidInput("章不能直接修改，请写意见让模型重写")
            if parsed.position is not None:
                if "position" not in payload["draft"]:
                    raise errors.InvalidInput("卷纲没有位置可以改")
                if parsed.position != "" and parsed.position not in POSITIONS:
                    raise errors.InvalidInput(f"位置必须是空或这几个之一 {list(POSITIONS)}：{parsed.position!r}")
        # exclude_none：PlanEdit 的 position 缺省是 None，默认 model_dump 会带上 'position': None；
        # 图的 review 节点用 'position' in reply 判断是否更新，None 会把故事卡原有位置覆盖成 None 并让写盘失败。
        return parsed.model_dump(exclude_none=True)
