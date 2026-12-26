"""用户动作的编排：建书删书删卡、采纳。不碰 HTTP，也不碰文件路径。
每个方法都是"调用 storage / planning / 模型"。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform import deduce, errors, relay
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
    def __init__(self, root: Path, models: Models) -> None:
        self.root = Path(root)
        self.models = models  # 没连服务商时应用也能启动，调用模型时才报错
        self.jobs = Jobs(self.root)  # 写章、分章这些大活的占位和后台线程：同一张卡同一时间只干一件
        self.opening = opening.Opening(self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "开书"))
        self.blending = blend.Blending(
            self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "融合"), self.opening
        )
        self.chat = ChatManager(self)
        self.jobs.on_done = lambda novel_id, job: relay.after(self, novel_id, job)

    # ---- 模型 ----

    def callbacks_for(
        self, novel_id: str, model: BaseChatModel, job: trace.Job | None = None, task: Task = Task.CHAT
    ) -> list:
        """这本书的模型回调：用量记录（型号名取自 model，算在 task 名下）和排查轨迹。job 不给的只有聊天回复本身（记进对话的轨迹）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        return [UsageHandler(self.root, novel_id, str(name), task.value), trace.TraceHandler(self.root, novel_id, job)]

    def model_for(self, novel_id: str, task: Task, job: str | trace.Job) -> BaseChatModel:
        """这项任务用的模型，挂上这本书的用量和轨迹回调。job 说这些调用是在干什么：一个动作取一次模型、全程用它，
        轨迹就在同一个文件里；跨几次请求的活自己留着 Job 传进来。
        只对直接调用有效：给模型绑工具时会丢掉 with_config 带的回调，绑了工具的调用要把回调放进运行配置（见 chat/agent.py）。"""
        model = self.models.get(task)
        job = trace.Job(job) if isinstance(job, str) else job
        return model.with_config(callbacks=self.callbacks_for(novel_id, model, job, task))

    # ---- 小说和故事卡的增删 ----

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
        with self._stopped(novel_id, [], [card_id]):
            shelf.delete_card(self.root, novel_id, card_id)

    def delete_volume(self, novel_id: str, volume_id: str) -> None:
        """删一卷，连它的卷纲、故事卡、章和正文；人物、线、设定留着。"""
        cards = [x["id"] for x in cardstore.read_cards(self.root, novel_id, volume_id)]
        with self._stopped(novel_id, [volume_id], cards):
            shelf.delete_volume(self.root, novel_id, volume_id)

    @contextmanager
    def _stopped(self, novel_id: str, owners: list[str], card_ids: list[str]) -> Iterator[None]:
        """在里面删这几张卡（和 owners 说的别的东西）：先停掉它们的活再删，不然活的存盘会把刚删掉的又建出来；删完清掉活的记录。"""
        owners = [*owners, *(owner for x in card_ids for owner in (x, stages.names_owner(x)))]
        for owner_id in owners:
            self.jobs.stop_and_wait(novel_id, owner_id)
        yield
        for owner_id in owners:
            self.jobs.forget(novel_id, owner_id)

    def delete_chat_session(self, novel_id: str, session_id: str) -> None:
        """删一个聊天对话：只从列表里拿掉；已经写进库里的东西不受影响。正在回复的对话不能删（流还在写）。
        会话文件、轨迹文件和子文件夹故意不删：记录要留着（整本书删掉时搬到归档目录）。"""
        if self.chat.is_busy(novel_id, session_id):
            raise errors.InvalidInput("这个对话正在回复")
        chat_sessions.delete(self.root, novel_id, session_id)

    def accept_if_edited(self, novel_id: str, card_id: str, fields: dict) -> None:
        """控制台这次请求改了哪些格子：碰到作者亲手写的内容（ACCEPTING）才认可；挂人不算采纳。"""
        if ACCEPTING & set(fields):
            cardstore.accept_card(self.root, novel_id, card_id)

    def accept(self, novel_id: str, card_id: str) -> dict:
        """作者点"采纳"：认可这张卡，返回最新的卡。"""
        card = cardstore.read_card(self.root, novel_id, card_id)
        if card["pending"] == cardstore.PENDING_REJECTED:
            raise errors.InvalidInput("这张卡已经被拒绝了，先撤销拒绝。")
        return cardstore.accept_card(self.root, novel_id, card_id)

    def ensure_card_free(self, novel_id: str, card_id: str) -> None:
        """改这张卡的步、章、终点之前调：卡上正有大活（写章、分章）时拒绝，并说清在干什么。
        写章的自动存盘会把章再建出来，章纲也会在写的途中被覆盖；这条保护只在这里写一处。"""
        self.jobs.ensure_free(novel_id, card_id)

    def resume_job(self, novel_id: str, job_id: str) -> dict:
        """从断的地方接着一件停了、出错、中断的活，返回新的那件活。"""
        job = self.jobs.read(novel_id, job_id)
        if job is None:
            raise errors.NotFound("找不到这件活")
        owner_id, kind, onward = job["owner_id"], job["kind"], job["detail"].get("relay", "")
        if kind == deduce.KIND:
            return deduce.resume(self, novel_id, owner_id, relay=onward)
        if kind == chapters.KIND:
            return chapters.start(self, novel_id, owner_id, auto=job["detail"]["auto"], relay=onward)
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
