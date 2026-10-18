"""用户动作的流程编排：生成一章（LangGraph）。不碰 HTTP，也不写 SQL。

每个方法都是"开库 -> 调用 storage / 图 / 模型"。同一本小说的所有图操作（启动、审阅、查询）在同一把锁里串行。
"""

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from novel_platform import errors, storage
from novel_platform.chapter_graph import build_chapter_graph, pending_review, start_input

_EXTRA_FIELD = {"approve": "accepted", "revise": "feedback", "discard": None}  # 每种决定允许的唯一附加字段


def _check_decision(decision: object, n_new_facts: int) -> None:
    """必须在 resume 之前校验：坏值一旦送进去，会连同失败的节点一起留在断点里，之后再 resume 还会读到它。"""
    if not isinstance(decision, dict):
        raise errors.InvalidInput(f"决定必须是对象: {decision!r}")
    action = decision.get("action")
    if not isinstance(action, str) or action not in _EXTRA_FIELD:
        raise errors.InvalidInput(f"action 必须是 approve / revise / discard 之一: {action!r}")
    extra = set(decision) - {"action", _EXTRA_FIELD[action]}
    if extra:
        raise errors.InvalidInput(f"{action} 不接受这些字段: {sorted(extra)}")
    if action == "approve":
        accepted = decision.get("accepted", [])
        if not isinstance(accepted, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) and 0 <= i < n_new_facts for i in accepted
        ):
            raise errors.InvalidInput(f"确认的事实下标不合法: {accepted!r}（共 {n_new_facts} 条）")
    elif action == "revise":
        feedback = decision.get("feedback")
        if not isinstance(feedback, str) or not feedback.strip():
            raise errors.InvalidInput("重新写需要非空的修改意见")


class Service:
    def __init__(self, root: Path, get_model: Callable[[], BaseChatModel]) -> None:
        self.root = Path(root)
        self.get_model = get_model  # 工厂：没配 key 时应用也能启动，调用模型时才报错
        # 每本小说一把锁：同时生成两章会读到同一个章号和上一章结尾。只在本进程内有效（MVP 单进程部署）。
        # 用 setdefault 取锁：它是原子的，两个线程不会各拿到一把不同的锁。
        self._locks: dict[str, threading.Lock] = {}

    # ---- 生成一章：LangGraph ----

    @contextmanager
    def _chapter_flow(self, novel_id: str):
        """锁住这本小说，给出 (图, 断点存储, 配置)。"""
        # 先开库再拿锁：id 不合法或小说不存在在这里就报错，不会往锁字典里塞任意字符串。
        with storage.novel(self.root, novel_id) as db, storage.checkpoints(self.root, novel_id) as cp:
            with self._locks.setdefault(novel_id, threading.Lock()):
                saver = SqliteSaver(cp)
                graph = build_chapter_graph(db, self.get_model, saver)
                cfg = {"configurable": {"thread_id": novel_id}}  # 一本小说同时只有一个生成流程
                yield graph, saver, cfg

    @staticmethod
    def _outcome(out: dict, saver: SqliteSaver, novel_id: str) -> dict:
        if out.get("__interrupt__"):  # 停在审阅上：断点要留着
            return {"pending": True, **out["__interrupt__"][0].value}
        saver.delete_thread(novel_id)  # 流程走完（存了或放弃）：断点没用了，不让断点库越积越大
        return {"saved": True, "chapter": out["chapter"]} if out.get("chapter") else {"discarded": True}

    def generate_chapter(self, novel_id: str, instruction: str = "") -> dict:
        """启动一次生成，运行到第一次暂停（等用户审阅）。"""
        with self._chapter_flow(novel_id) as (graph, saver, cfg):
            if pending_review(graph, cfg) is not None:  # 断点在库里：进程重启后也能发现
                # 直接重新开始会悄悄丢掉待审阅的那一章（还白花一次模型调用）
                raise errors.InvalidInput("有一章正在等待审阅，请先处理（同意、重新写或放弃）")
            return self._outcome(graph.invoke(start_input(novel_id, instruction), cfg), saver, novel_id)

    def pending_chapter(self, novel_id: str) -> dict:
        """当前是否有待审阅的章；有则返回和暂停时一样的内容。"""
        with self._chapter_flow(novel_id) as (graph, _, cfg):
            payload = pending_review(graph, cfg)
        return {"pending": False} if payload is None else {"pending": True, **payload}

    def review_chapter(self, novel_id: str, decision: dict) -> dict:
        """提交审阅决定：approve 存章，revise 重新写并再次暂停，discard 放弃。"""
        with self._chapter_flow(novel_id) as (graph, saver, cfg):
            payload = pending_review(graph, cfg)
            if payload is None:
                raise errors.InvalidInput("没有等待审阅的章节")
            _check_decision(decision, len(payload["draft"]["new_facts"]))
            return self._outcome(graph.invoke(Command(resume=decision), cfg), saver, novel_id)
