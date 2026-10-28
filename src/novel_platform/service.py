"""用户动作的流程编排：生成一章（LangGraph）。不碰 HTTP，也不碰文件路径。

每个方法都是"开断点库 -> 调用 storage / 图 / 模型"。同一条流程（thread_id）的所有图操作（启动、审阅、查询）在同一把锁里串行。
"""

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from novel_platform import errors, storage
from novel_platform.chapter_graph import build_chapter_graph, start_input

_EXTRA_FIELD = {"approve": None, "revise": "feedback", "discard": None}  # 每种决定允许的唯一附加字段


def _check_decision(decision: object) -> None:
    """必须在 resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它。"""
    if not isinstance(decision, dict):
        raise errors.InvalidInput(f"决定必须是对象: {decision!r}")
    action = decision.get("action")
    if not isinstance(action, str) or action not in _EXTRA_FIELD:
        raise errors.InvalidInput(f"action 必须是 approve / revise / discard 之一: {action!r}")
    extra = set(decision) - {"action", _EXTRA_FIELD[action]}
    if extra:
        raise errors.InvalidInput(f"{action} 不接受这些字段: {sorted(extra)}")
    if action == "revise":
        feedback = decision.get("feedback")
        if not isinstance(feedback, str) or not feedback.strip():
            raise errors.InvalidInput("重新写需要非空的修改意见")


def pending_review(graph, cfg) -> Optional[dict]:
    """是否在等用户审阅的唯一定义：真正停在 interrupt() 上才算，返回审阅界面所需的内容；否则 None。
    模型报错、解析失败、进程被杀留下的失败检查点 next 也非空，但它们的任务里没有 interrupt，不算。"""
    for task in graph.get_state(cfg).tasks:
        for it in task.interrupts:
            return it.value
    return None


class Service:
    def __init__(self, root: Path, get_model: Callable[[], BaseChatModel], guide: dict) -> None:
        self.root = Path(root)
        self.get_model = get_model  # 工厂：没配 key 时应用也能启动，调用模型时才报错
        self.guide = guide  # parse_guide 校验过的指导文件内容
        # 每条流程（thread_id）一把锁：同时生成两章会读到同一个章号和上一章结尾。只在本进程内有效（MVP 单进程部署）。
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

    # ---- 生成一章：LangGraph ----

    def _chapter_build(self, novel_id: str) -> Callable[[SqliteSaver], object]:
        return lambda saver: build_chapter_graph(self.root, novel_id, self.doc_names, self.get_model, saver)

    @staticmethod
    def _chapter_result(out: dict) -> dict:
        return {"saved": True, "chapter": out["chapter"]} if out.get("chapter") else {"discarded": True}

    def generate_chapter(self, novel_id: str, instruction: str = "") -> dict:
        """启动一次生成，运行到第一次暂停（等用户审阅）。"""
        # 写章的 thread_id 就是 novel_id：不改，已有断点才不会失效
        with self._flow(novel_id, novel_id, self._chapter_build(novel_id)) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 断点在库里：进程重启后也能发现
                # 直接重新开始会悄悄丢掉待审阅的那一章（还白花一次模型调用）
                raise errors.InvalidInput("有一章正在等待审阅，请先处理（同意、重新写或放弃）")
            out = graph.invoke(start_input(novel_id, instruction), cfg)
            return self._pending_or_clear(out, saver, novel_id) or self._chapter_result(out)

    def pending_chapter(self, novel_id: str) -> dict:
        """当前是否有待审阅的章；有则返回和暂停时一样的内容。"""
        with self._flow(novel_id, novel_id, self._chapter_build(novel_id)) as (graph, _, cfg):
            payload = pending_review(graph, cfg)
        return {"pending": False} if payload is None else {"pending": True, **payload}

    def review_chapter(self, novel_id: str, decision: dict) -> dict:
        """提交审阅决定：approve 存章，revise 重新写并再次暂停，discard 放弃。"""
        with self._flow(novel_id, novel_id, self._chapter_build(novel_id)) as (graph, saver, cfg):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput("没有等待审阅的章节")
            _check_decision(decision)
            out = graph.invoke(Command(resume=decision), cfg)
            return self._pending_or_clear(out, saver, novel_id) or self._chapter_result(out)
