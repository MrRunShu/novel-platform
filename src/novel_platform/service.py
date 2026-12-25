"""用户动作的编排：建书删书删卡、规划和采纳、按批注改。不碰 HTTP，也不碰文件路径。
每个方法都是"调用 storage / planning / 模型"。
"""

from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Optional

from langchain_core.language_models import BaseChatModel

from novel_platform import errors
from novel_platform.chat.agent import ChatManager
from novel_platform.jobs import Jobs, busy_message
from novel_platform.llm import trace
from novel_platform.llm.models import Models, Task
from novel_platform.llm.usage import UsageHandler
from novel_platform.planning import drafting
from novel_platform.planning.annotate import apply_annotations
from novel_platform.planning.plan_card import plan_existing_card
from novel_platform.storage import (
    cardplan,
    cardstore,
    changes,
    chapterstore,
    chat_sessions,
    checks,
    novels,
    shelf,
    state,
)
from novel_platform.writing import write_chapter

_PLAN_KIND = "plan"  # 规划章这种活在 jobs 表里的名字

# 控制台里哪些格子是作者亲手写的内容：改了它们就是认可这张卡。answers、people、attached_lines 不是
ACCEPTING = {"idea", "core"}


class Service:
    def __init__(
        self,
        root: Path,
        models: Models,
        plan_guide: Optional[dict] = None,
        check_chapter_end: bool = True,
    ) -> None:
        self.root = Path(root)
        self.models = models  # 没连服务商时应用也能启动，调用模型时才报错
        # 规划指导文件按目标取：chapter 是写章的说明和目标字数，outline 是卷纲各节的写法。
        # 缺省为 None 是为了不改动直接构造 Service 的代码和测试；用到时才报错
        targets = {t["id"]: t for t in plan_guide["targets"]} if plan_guide else {}
        self.chapter_task = targets.get("chapter")
        self.outline_task = targets.get("outline")
        self.check_chapter_end = check_chapter_end  # 每章写完后是否让模型判断一次有没有写到计划章末
        self.jobs = Jobs(self.root)  # 写章、规划这些大活的占位和后台线程：同一张卡同一时间只干一件
        # 新开书、融合接在这里：Opening(self.root, self.jobs, self.models.get)、Blending(同样三个, 上一个)；
        # 聊天的口子是 ChatManager.send：opening.look 里有 question 时，作者的话先交给 opening.said
        self.chat = ChatManager(self)
        # 规划被校验打回、正在重问第几次：只在进程内，给前端轮询显示进度，规划结束就清掉
        self._plan_retries: dict[tuple[str, str], int] = {}

    def _planning_card(self, novel_id: str, card_id: str) -> AbstractContextManager:
        """占住这张卡做规划（几十秒的模型调用）：卡上正有别的活就拒绝；成功或失败都放掉。"""
        return self.jobs.hold(novel_id, card_id, _PLAN_KIND, "规划章")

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

    # ---- 模型 ----

    def callbacks_for(self, novel_id: str, model: BaseChatModel, job: trace.Job | None = None) -> list:
        """这本书的模型回调：用量记录（型号名取自 model）和排查轨迹。job 不给的只有聊天回复本身（记进对话的轨迹）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        return [UsageHandler(self.root, novel_id, str(name)), trace.TraceHandler(self.root, novel_id, job)]

    def model_for(self, novel_id: str, task: Task, job: str | trace.Job) -> BaseChatModel:
        """这项任务用的模型，挂上这本书的用量和轨迹回调。job 说这些调用是在干什么：一个动作取一次模型、全程用它，
        轨迹就在同一个文件里；跨几次请求的活自己留着 Job 传进来。
        只对直接调用有效：给模型绑工具时会丢掉 with_config 带的回调，绑了工具的调用要把回调放进运行配置（见 chat/agent.py）。"""
        model = self.models.get(task)
        job = trace.Job(job) if isinstance(job, str) else job
        return model.with_config(callbacks=self.callbacks_for(novel_id, model, job))

    def _card_label(self, novel_id: str, card_id: str) -> str:
        """轨迹文件名里认卡用。"""
        return cardstore.read_card(self.root, novel_id, card_id)["title"][:10]

    # ---- 小说和故事卡的增删 ----

    def create_novel(self, title: str = "") -> str:
        return novels.create(self.root, title)

    def delete_novel(self, novel_id: str) -> None:
        """删除整本小说。书目录改名失败（Windows 上文件被占用等）原样抛出，书不动。排查记录搬到归档目录留着。"""
        novels.get_meta(self.root, novel_id)  # id 不合法或不存在先报错
        self.chat.stop_novel_and_wait(novel_id)  # 回复还在往书目录里写；停不下来在这里就报错
        self.jobs.stop_and_wait(novel_id)  # 写章的自动存盘会把刚删掉的目录重建出来
        title = novels.get_meta(self.root, novel_id)["title"]
        novels.delete(self.root, novel_id, lambda d: state.archive_trace(self.root, d, novel_id, title))
        self.jobs.forget(novel_id)

    def delete_card(self, novel_id: str, card_id: str) -> None:
        """删故事卡（连它下面的章）。聊天不跟卡走（全书一个对话列表），不清。"""
        self.jobs.stop_and_wait(novel_id, card_id)  # 同上：先停写章再删文件
        shelf.delete_card(self.root, novel_id, card_id)
        self.jobs.forget(novel_id, card_id)

    def demote_volume(self, novel_id: str, volume_id: str, *, confirm: bool = False) -> str:
        """撤销升格：卷里恰好一张看得见的卡时，卡回到书下，卷删掉，返回那张卡的 id。
        卷纲、基调、想法、涉及的线有一格不空就拒绝并说明会丢什么，confirm 为真才照做（见 shelf.demote）。"""
        return shelf.demote(self.root, novel_id, volume_id, confirm=confirm)

    def delete_volume(self, novel_id: str, volume_id: str) -> None:
        """删一卷，连它的卷纲、故事卡、章和正文；人物、线、设定留着。先停掉这一卷里正在写的章，再删文件。"""
        cards = cardstore.read_cards(self.root, novel_id, volume_id)
        for card in cards:
            self.jobs.stop_and_wait(novel_id, card["id"])
        shelf.delete_volume(self.root, novel_id, volume_id)
        for card in cards:
            self.jobs.forget(novel_id, card["id"])

    def delete_chat_session(self, novel_id: str, session_id: str) -> None:
        """删一个聊天对话：只从列表里拿掉；已经写进库里的东西不受影响。正在回复的对话不能删（流还在写）。
        会话文件、轨迹文件和子文件夹故意不删：记录要留着（整本书删掉时搬到归档目录）。"""
        if self.chat.is_busy(novel_id, session_id):
            raise errors.InvalidInput("这个对话正在回复")
        chat_sessions.delete(self.root, novel_id, session_id)

    def mark_accepted(self, novel_id: str, card_id: str) -> dict:
        """只做"认可"这一步（清掉"待采纳"），不查卡有没有被拒绝；作者点"采纳"走 accept。
        认可只由作者自己的动作触发：采纳、开始写、亲手改卡纲或章计划；AI 改的路径（聊天 edit_content、规划）不调它。
        清 pending 的只有 cardstore.accept_card，经这里调用（cardplan.reject_card 还原 replan 卡时也会清，但那是还原不是认可）。"""
        return cardstore.accept_card(self.root, novel_id, card_id)

    def accept_if_edited(self, novel_id: str, card_id: str, fields: dict) -> None:
        """控制台这次请求改了哪些格子：碰到作者亲手写的内容（ACCEPTING）才认可；只回答 AI 的问题、挂人挂线不算采纳。
        例外：重新规划等着采纳时改想法不认可，认可会清掉快照，作者就没法拒绝还原了；想法是写给下一次规划的。
        改卡纲正文（core）仍认可：那是作者亲手改了这张卡本身。"""
        accepting = ACCEPTING & set(fields)
        if accepting == {"idea"} and cardstore.read_card(self.root, novel_id, card_id)["pending"] == (
            cardstore.PENDING_REPLAN
        ):
            return
        if accepting:
            self.mark_accepted(novel_id, card_id)

    def accept(self, novel_id: str, card_id: str) -> dict:
        """作者点"采纳"（整卷页行菜单、聊天建议卡、聚焦页脚）：认可这张卡，返回最新的卡。
        正在规划时拒绝：规划落库会按这张卡当时的状态决定要不要再等采纳。"""
        holder = self.jobs.holder(novel_id, card_id)
        if holder is not None and holder["kind"] == _PLAN_KIND:
            raise errors.InvalidInput(busy_message(holder))
        card = cardstore.read_card(self.root, novel_id, card_id)
        if card["pending"] == cardstore.PENDING_REJECTED:
            raise errors.InvalidInput("这张卡已经被拒绝了，先撤销拒绝。")
        return self.mark_accepted(novel_id, card_id)

    def reject(self, novel_id: str, card_id: str) -> None:
        """拒绝建议卡：新建的卡藏起来，重新规划的卡还原成规划前的样子。只有待采纳的卡能拒绝（校验在 cardplan）。
        原因不在这里存：前端把它当"补充说明"随下一条聊天消息发给 AI。"""
        cardplan.reject_card(self.root, novel_id, card_id)

    def restore_rejected(self, novel_id: str, card_id: str) -> None:
        """撤销拒绝：被藏起来的卡回到待采纳。"""
        cardplan.restore_rejected(self.root, novel_id, card_id)

    def ensure_card_free(self, novel_id: str, card_id: str) -> None:
        """改这张卡的章结构（加章、删章、改章计划、改终点、转折点）之前调：卡上正有大活（写章、规划）时拒绝，并说清在干什么。
        写章的自动存盘会把章再建出来，计划也会在写的途中被覆盖；这条保护只在这里写一处。"""
        self.jobs.ensure_free(novel_id, card_id)

    def plan_card_chapters(self, novel_id: str, card_id: str, opinion: str = "") -> dict:
        """让 AI 给这张已有的卡规划章表并落库，返回 {chapters: 章数, summary}。卡上已有任何章、或正在写章时拒绝。
        网页的按钮、聊天的 plan_card_chapters 工具、聊天的"交给 AI"都走这里。
        opinion 是作者对这次规划的意见（原话）。"""
        opinion = checks.check_text(opinion, "意见", checks.IDEA_MAX)
        with self._planning_card(novel_id, card_id), self._plan_progress(novel_id, card_id) as on_retry:
            return plan_existing_card(
                self.root,
                novel_id,
                card_id,
                self.model_for(novel_id, Task.PLOT, f"规划卡_{self._card_label(novel_id, card_id)}"),
                opinion=opinion,
                on_retry=on_retry,
            )

    def draft_outline(self, novel_id: str, volume_id: str, *, brief: str, said: list[str], previous: str) -> str:
        """聊天的 draft_outline 工具走这里：专门起草这一卷的卷纲，只返回稿子全文。"""
        if self.outline_task is None:
            raise errors.InvalidInput("未配置规划指导文件")
        model = self.model_for(novel_id, Task.PLOT, "起草卷纲")
        spec = self.outline_task["spec"]
        return drafting.draft(self.root, novel_id, volume_id, model, spec, brief=brief, said=said, previous=previous)

    def apply_annotations(self, novel_id: str, card_id: str, notes: list[dict]) -> dict:
        """让 AI 按作者的批注改这张卡的章计划，返回 {change_id, summary, touched}。这张卡正在写章时拒绝。
        AI 的路径，不认可这张卡。"""
        self.ensure_card_free(novel_id, card_id)
        model = self.model_for(novel_id, Task.PLOT, f"按批注改_{self._card_label(novel_id, card_id)}")
        return apply_annotations(self.root, novel_id, card_id, notes, model)

    def undo_change(self, novel_id: str, change_id: str, *, confirm: bool = False, back: bool = False) -> dict:
        """撤销一次改动，back 为真是把撤销过的恢复回来；返回值见 changes.undo。它碰过的卡上正有大活时拒绝。"""
        for card_id in changes.touched_cards(self.root, novel_id, change_id):
            self.ensure_card_free(novel_id, card_id)
        act = changes.redo if back else changes.undo
        return act(self.root, novel_id, change_id, confirm=confirm)

    def delete_chapter(self, novel_id: str, card_id: str, chapter_id: str) -> None:
        """删一章：直接删，不留撤销。这张卡正在写章时拒绝。"""
        self.ensure_card_free(novel_id, card_id)
        chapterstore.delete_chapter(self.root, novel_id, card_id, chapter_id)

    def retry_chapter_update(self, novel_id: str, card_id: str, chapter_id: str) -> dict:
        """章页上"更新失败"的重试：对写完的、记着没做完或失败的章，把落笔之后的事补齐（概述、章末检查、写完后更新，
        和写完时同一个函数），返回 {proposed, error}。这张卡正有别的活时拒绝；这次又失败了也不是 HTTP 错误
        （失败原因照样存在章上，error 非空）。不自动重试，只有作者点才做。"""
        chapter = chapterstore.read_card_chapter(self.root, novel_id, card_id, chapter_id)
        if chapter["status"] != chapterstore.DONE or not chapter["update_error"]:
            raise errors.InvalidInput("这一章没有失败的更新可以重试")
        with self.jobs.hold(novel_id, card_id, "update", f"更新第 {chapter['position']} 章的记录") as held:
            job = trace.Job(f"重试写后更新_第{chapter['position']}章", chapter=chapter_id)
            models = write_chapter.after_models(self, novel_id, job, checked=chapter["check"] is not None)
            with write_chapter.same_change(self.root, novel_id, chapter_id):
                after = write_chapter.finish_after(held, self, novel_id, card_id, chapter_id, models)
        return {"proposed": after["proposed"], "error": after["error"]}
