"""用户动作的编排：建书删书删卡、采纳。不碰 HTTP，也不碰文件路径。
每个方法都是"调用 storage / planning / 模型"。
"""

from pathlib import Path
from typing import Callable, Optional

from langchain_core.language_models import BaseChatModel

from novel_platform import deduce, errors, next_step
from novel_platform.chat.agent import ChatManager
from novel_platform.jobs import Jobs
from novel_platform.llm import trace
from novel_platform.llm.models import Models, Task
from novel_platform.llm.usage import UsageHandler
from novel_platform.planning import chapters, promote, stages, volume_plan
from novel_platform.storage import (
    cardstore,
    changes,
    chapter_plans,
    chapterstore,
    chat_sessions,
    deduction,
    novels,
    shelf,
    state,
)
from novel_platform.world import blend, opening
from novel_platform.writing import rework, write_chapter
from novel_platform.writing.desk import Desk

# 控制台里哪些格子是作者亲手写的内容：改了它们就是认可这张卡。people 不是
ACCEPTING = {"idea", "core"}


class Service:
    def __init__(
        self,
        root: Path,
        models: Models,
        plan_guide: Optional[dict] = None,
    ) -> None:
        self.root = Path(root)
        self.models = models  # 没连服务商时应用也能启动，调用模型时才报错
        # 规划指导文件按目标取：chapter 是写章的说明和目标字数。
        # 缺省为 None 是为了不改动直接构造 Service 的代码和测试；用到时才报错
        targets = {t["id"]: t for t in plan_guide["targets"]} if plan_guide else {}
        self.chapter_task = targets.get("chapter")
        self.jobs = Jobs(self.root)  # 写章、分章这些大活的占位和后台线程：同一张卡同一时间只干一件
        self.opening = opening.Opening(self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "开书"))
        self.blending = blend.Blending(
            self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "融合"), self.opening
        )
        self.chat = ChatManager(self)
        self.jobs.on_done = self._after_job

    def _after_job(self, novel_id: str, job: dict) -> Callable[[], None] | None:
        """一件大活做完：在对话里留一份交代。作者说了完全不问的，接着往下做：推到终点就分章，分好就把章都写完。"""
        self.chat.report(novel_id, job)
        card_id, kind, detail = job["owner_id"], job["kind"], job["detail"]
        if kind == deduce.KIND:
            with novels.session(self.root, novel_id) as s:
                run = deduction.row(s, detail["run_id"])
                go_on = run.mode == deduction.AUTO and run.progress["ended"]
        else:
            go_on = kind == chapters.KIND and detail["auto"] and "change_id" in detail
        if not go_on:
            return None

        def then() -> None:
            following = next_step.look(self, novel_id, card_id)["kind"]
            if following == "plan" and kind == deduce.KIND:
                chapters.start(self, novel_id, card_id, auto=True)
            elif following == "write":
                write_chapter.start_writing(self, novel_id, card_id, [], rest=True, auto=True)

        return then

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
        owners = (card_id, stages.names_owner(card_id))
        for owner_id in owners:
            self.jobs.stop_and_wait(novel_id, owner_id)  # 同上：先停写章再删文件
        shelf.delete_card(self.root, novel_id, card_id)
        for owner_id in owners:
            self.jobs.forget(novel_id, owner_id)

    def demote_volume(self, novel_id: str, volume_id: str, *, confirm: bool = False) -> str:
        """撤销升格：卷里恰好一张看得见的卡时，卡回到书下，卷删掉，返回那张卡的 id。
        有作者写的卷纲就拒绝并说明会丢什么，confirm 为真才照做（见 shelf.demote）。"""
        return shelf.demote(self.root, novel_id, volume_id, confirm=confirm)

    def delete_volume(self, novel_id: str, volume_id: str) -> None:
        """删一卷，连它的卷纲、故事卡、章和正文；人物、线、设定留着。先停掉这一卷里正在写的章，再删文件。"""
        cards = cardstore.read_cards(self.root, novel_id, volume_id)
        owners = [volume_id, *(x["id"] for x in cards)]
        for owner_id in owners:
            self.jobs.stop_and_wait(novel_id, owner_id)
        shelf.delete_volume(self.root, novel_id, volume_id)
        for owner_id in owners:
            self.jobs.forget(novel_id, owner_id)

    def delete_chat_session(self, novel_id: str, session_id: str) -> None:
        """删一个聊天对话：只从列表里拿掉；已经写进库里的东西不受影响。正在回复的对话不能删（流还在写）。
        会话文件、轨迹文件和子文件夹故意不删：记录要留着（整本书删掉时搬到归档目录）。"""
        if self.chat.is_busy(novel_id, session_id):
            raise errors.InvalidInput("这个对话正在回复")
        chat_sessions.delete(self.root, novel_id, session_id)

    def mark_accepted(self, novel_id: str, card_id: str) -> dict:
        """只做"认可"这一步（清掉"待采纳"），不查卡有没有被拒绝；作者点"采纳"走 accept。
        认可只由作者自己的动作触发：采纳、开始写、亲手改卡纲或章；AI 改的路径（聊天 edit_content、分章）不调它。"""
        return cardstore.accept_card(self.root, novel_id, card_id)

    def accept_if_edited(self, novel_id: str, card_id: str, fields: dict) -> None:
        """控制台这次请求改了哪些格子：碰到作者亲手写的内容（ACCEPTING）才认可；挂人不算采纳。"""
        if ACCEPTING & set(fields):
            self.mark_accepted(novel_id, card_id)

    def accept(self, novel_id: str, card_id: str) -> dict:
        """作者点"采纳"：认可这张卡，返回最新的卡。"""
        card = cardstore.read_card(self.root, novel_id, card_id)
        if card["pending"] == cardstore.PENDING_REJECTED:
            raise errors.InvalidInput("这张卡已经被拒绝了，先撤销拒绝。")
        return self.mark_accepted(novel_id, card_id)

    def ensure_card_free(self, novel_id: str, card_id: str) -> None:
        """改这张卡的步、章、终点之前调：卡上正有大活（写章、分章）时拒绝，并说清在干什么。
        写章的自动存盘会把章再建出来，章纲也会在写的途中被覆盖；这条保护只在这里写一处。"""
        self.jobs.ensure_free(novel_id, card_id)

    def resume_job(self, novel_id: str, job_id: str) -> dict:
        """从断的地方接着一件停了、出错、中断的活，返回新的那件活。"""
        job = self.jobs.read(novel_id, job_id)
        if job is None:
            raise errors.NotFound("找不到这件活")
        owner_id, kind = job["owner_id"], job["kind"]
        if kind == deduce.KIND:
            return deduce.resume(self, novel_id, owner_id)
        if kind == chapters.KIND:
            return chapters.start(self, novel_id, owner_id, auto=job["detail"]["auto"])
        if kind == opening.KIND:
            return self.opening.resume(novel_id)["job"]
        if kind == blend.KIND:
            again = {blend.RUNNING: self.blending.redo, blend.ADOPTING: self.blending.adopt}
            return again.get(job["detail"]["doing"], self.blending.look_again)(novel_id)["job"]
        if kind == promote.KIND:
            return promote.resume(self, novel_id, owner_id)
        if kind == volume_plan.KIND:
            return volume_plan.resume(self, novel_id, owner_id)["job"]
        if kind == stages.EXPAND:
            return stages.expand(self, novel_id, owner_id, **job["detail"])
        if kind == stages.DESCRIBE:
            return stages.describe(self, novel_id, owner_id, job["detail"]["change_id"])
        if kind == rework.KIND:
            return rework.start(self, novel_id, owner_id, job["detail"]["notes"])
        return write_chapter.resume_writing(self, novel_id, job_id)

    def undo_change(self, novel_id: str, change_id: str, *, confirm: bool = False, back: bool = False) -> dict:
        """撤销一次改动，back 为真是把撤销过的恢复回来；返回值见 changes.undo。它碰过的卡上正有大活时拒绝。"""
        for card_id in changes.touched_cards(self.root, novel_id, change_id):
            self.ensure_card_free(novel_id, card_id)
        act = changes.redo if back else changes.undo
        return act(self.root, novel_id, change_id, confirm=confirm)

    def delete_chapter(self, novel_id: str, card_id: str, chapter_id: str) -> None:
        """删一章：直接删，不留撤销。这张卡正在写章时拒绝。"""
        self.ensure_card_free(novel_id, card_id)
        with novels.session_with_files(self.root, novel_id) as (s, _):
            chapter_plans.report_untold(s, card_id, chapter_id)
            chapterstore.delete_chapter(self.root, novel_id, card_id, chapter_id)

    def retry_chapter_update(self, novel_id: str, card_id: str, chapter_id: str) -> dict:
        """章页上"更新失败"的重试：对写完的、记着没做完或失败的章，把落笔之后的事补齐（查和改、写后更新，
        和写完时同一个函数），返回 {proposed, error}。这张卡正有别的活时拒绝；这次又失败了也不是 HTTP 错误
        （失败原因照样存在章上，error 非空）。不自动重试，只有作者点才做。"""
        chapter = chapterstore.read_card_chapter(self.root, novel_id, card_id, chapter_id)
        if chapter["status"] != chapterstore.DONE or not chapter["update_error"]:
            raise errors.InvalidInput("这一章没有失败的更新可以重试")
        with self.jobs.hold(novel_id, card_id, "update", f"更新第 {chapter['position']} 章的记录") as held:
            call = trace.Job(f"重试写后更新_第{chapter['position']}章", chapter=chapter_id)
            with write_chapter.same_change(self.root, novel_id, chapter_id):
                after = write_chapter.after_landing(Desk(held, self, card_id, call), chapter_id)
        return {"proposed": after["proposed"], "error": after["error"]}
