"""用户动作的编排：删书删卡删卷删章、接着断了的活、撤销。不碰 HTTP，也不碰文件路径。
每个方法都是"调用 storage / planning / 模型"。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform import deduce, errors, next_step, outline
from novel_platform.chat.agent import ChatManager
from novel_platform.jobs import Jobs
from novel_platform.llm import trace
from novel_platform.llm.models import Models, Task
from novel_platform.llm.seen import ReadHandler
from novel_platform.llm.usage import UsageHandler
from novel_platform.outline import newcomers
from novel_platform.planning import chapters, promote, stages, volume_plan
from novel_platform.storage import (
    cardstore,
    changes,
    chapter_notes,
    chapter_plans,
    chapterstore,
    chat_sessions,
    drafts,
    novels,
    page_edits,
    refs,
    route,
    shelf,
    state,
)
from novel_platform.userskills import chosen
from novel_platform.userskills.book import BookSkills
from novel_platform.userskills.sorting import Sorter
from novel_platform.userskills.store import FOLDER, Shelf
from novel_platform.world import blend, opening
from novel_platform.writing import reviewing, rework, write_chapter

_ON_CARD = (write_chapter.KIND, deduce.KIND, chapters.KIND)  # 做完以后，下一步还在那张故事卡上的活


class Service:
    def __init__(self, root: Path, models: Models, skills: Shelf | None = None) -> None:
        """skills 是作者装的 Skill，全软件一份，运行时一定给；测试不给，就放在这批书旁边，碰不到用户的那一份。"""
        self.root = Path(root)
        self.skills = skills or Shelf(self.root / FOLDER)
        self.sorter = Sorter(self.skills, lambda: self.models.get(Task.CHAT))
        # 每本书加载了哪几个；一次模型调用带哪些都从这里取
        self.book_skills = BookSkills(self.root, self.skills, lambda *said: self.chat.tell(*said))
        self.models = models  # 没连服务商时应用也能启动，调用模型时才报错
        self.jobs = Jobs(self.root)  # 写章、分章这些大活的占位和后台线程：同一张卡同一时间只干一件
        self.opening = opening.Opening(
            self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "开书"), self.book_skills
        )
        self.blending = blend.Blending(
            self.root, self.jobs, lambda nid, task: self.model_for(nid, task, "融合"), self.opening
        )
        self.chat = ChatManager(self)
        self.jobs.on_done = self._tell_done

    def _tell_done(self, novel_id: str, job: dict) -> Callable[[], None] | None:
        """一件活做完：在对话里留一份交代，后面写上下一步。这件活还没放掉位子，算下一步时当它已经不占着了。
        审核做完再问一次该不该审：审着的时候又写完了一段的，接上。"""
        following = None
        if job["kind"] in _ON_CARD:
            following = next_step.decide(next_step.card_now(self, novel_id, job["owner_id"], but=job["id"]))
        elif job["kind"] == opening.KIND:  # 开完书接着写第一张故事卡
            following = next_step.look(self, novel_id)
        self.chat.report(novel_id, job, following)
        if job["kind"] == newcomers.KIND:
            return newcomers.after(self, novel_id, job)
        if job["kind"] not in reviewing.KINDS:
            return None
        card_id, auto = job["owner_id"].removeprefix(reviewing.owner("")), job["detail"].get("auto", False)

        def then() -> None:
            reviewing.start_due(self, novel_id, card_id, auto=auto)
            if job["kind"] == reviewing.KIND and not auto:  # 完全不问的，冒出来的都直接入库了
                newcomers.look_at_chapters(
                    self, novel_id, card_id, job["detail"]["chapter_ids"], job["label"].removeprefix("审核")
                )

        return then

    # ---- 模型 ----

    def callbacks_for(
        self, novel_id: str, model: BaseChatModel, job: trace.Job | None = None, task: Task = Task.CHAT
    ) -> list:
        """这本书的模型回调：用量记录（型号名取自 model，算在 task 名下）、排查轨迹、读到了哪些最近的改动。job 不给的只有聊天回复本身（记进对话的轨迹）。"""
        name = getattr(model, "model_name", None) or getattr(model, "model", None) or ""
        found = [UsageHandler(self.root, novel_id, str(name), task.value), trace.TraceHandler(self.root, novel_id, job)]
        if job is not None:  # 聊天回复带去的由 chat/agent.py 自己记
            found.append(ReadHandler(self.root, novel_id, lambda: self.jobs.feed(novel_id).publish("edits", {})))
        return found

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
        owners = [
            *owners,
            *(owner for x in card_ids for owner in (x, stages.names_owner(x), reviewing.owner(x), newcomers.owner(x))),
        ]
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

    def ensure_card_free(self, novel_id: str, card_id: str) -> None:
        """改这张卡的步、章、终点之前调：卡上正有大活（写章、分章）时拒绝，并说清在干什么。
        写章的自动存盘会把章再建出来，章纲也会在写的途中被覆盖；这条保护只在这里写一处。"""
        self.jobs.ensure_free(novel_id, card_id)

    def resume_job(self, novel_id: str, job_id: str) -> dict:
        """从断的地方接着一件停了、出错、中断的活，返回新的那件活。"""
        job = self.jobs.read(novel_id, job_id)
        if job is None:
            raise errors.NotFound("找不到这件活")
        gone = self.book_skills.dropped(novel_id)  # 他后来从这本书去掉的，接着做也不带
        skills = [x for x in job["detail"].pop(chosen.KEY, []) if x["id"] not in gone]
        with chosen.scope(filter(None, [self._still_there(novel_id, job, x) for x in skills])):  # 新起的活自然又记上
            return self._resume(novel_id, job)

    def _still_there(self, novel_id: str, job: dict, skill: dict) -> dict | None:
        """接着做时照样指定着的；用不了了，剩下的又不用它，就当没指定，不挡着。"""
        try:
            return self.skills.pick(**skill)
        except errors.InvalidInput as exc:
            if job["kind"] not in (outline.KIND, rework.KIND, write_chapter.KIND):
                return None
            if job["kind"] == write_chapter.KIND and not write_chapter.needs_chosen(self, novel_id, job):
                return None
            raise errors.InvalidInput(f"{exc}。不想用它了，先点「不用了」，再重新开始") from exc

    def _resume(self, novel_id: str, job: dict) -> dict:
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
        if kind == outline.KIND:
            return outline.resume(self, novel_id, job)
        if kind == newcomers.KIND:
            return newcomers.look_at_card(
                self,
                novel_id,
                job["detail"]["card_id"],
                then=job["detail"].get("then", False),
                wish=job["detail"].get("wish", ""),
            )
        if kind == promote.KIND:
            return promote.resume(self, novel_id, owner_id)
        if kind == volume_plan.KIND:
            return volume_plan.resume(self, novel_id, owner_id)["job"]
        if kind == stages.EXPAND:
            return stages.expand(self, novel_id, owner_id, **job["detail"])
        if kind == stages.DESCRIBE:
            return stages.describe(self, novel_id, owner_id, job["detail"]["change_id"])
        if kind == rework.KIND:
            return rework.start(self, novel_id, owner_id, job["detail"]["notes"], again=job["detail"].get("again", ""))
        if kind in reviewing.KINDS:
            return reviewing.resume(self, novel_id, job)
        return write_chapter.resume_writing(self, novel_id, job["id"])

    def undo_change(self, novel_id: str, change_id: str, *, confirm: bool = False, back: bool = False) -> dict:
        """撤销一次改动，back 为真是把撤销过的恢复回来；返回值见 changes.undo。规矩见 _reverse。"""
        act = changes.redo if back else changes.undo
        return self._reverse(
            novel_id,
            [change_id],
            confirm,
            would_ask=lambda: changes.would_ask(self.root, novel_id, change_id, back=back),
            act=lambda: act(self.root, novel_id, change_id, confirm=confirm),
        )

    def undo_edit(self, novel_id: str, edit_id: str, *, confirm: bool = False) -> dict:
        """撤销「最近的改动」里的一处：合着的几次一起撤，要么都撤、要么一格不动。返回值同 undo_change。"""
        change_ids = page_edits.changes_of(self.root, novel_id, edit_id)
        if not change_ids:
            raise errors.NotFound("这一处已经不在了，可能撤过了，或那样东西已经删了")
        return self._reverse(
            novel_id,
            change_ids,
            confirm,
            would_ask=lambda: changes.undo_together(self.root, novel_id, change_ids, look=True),
            act=lambda: changes.undo_together(self.root, novel_id, change_ids, confirm=confirm),
        )

    def _reverse(
        self,
        novel_id: str,
        change_ids: list[str],
        confirm: bool,
        *,
        would_ask: Callable[[], dict | None],
        act: Callable[[], dict],
    ) -> dict:
        """撤或恢复这几次改动。它们碰过的卡上正有大活时拒绝。
        碰到正在审的那几章，才先停下审核，撤完自己接着审；还要先问他的，等他点了确认才停。"""
        for card_id in {x for i in change_ids for x in changes.touched_cards(self.root, novel_id, i)}:
            self.ensure_card_free(novel_id, card_id)
        chapter_ids = {x for i in change_ids for x in changes.touched_chapters(self.root, novel_id, i)}
        if not confirm and reviewing.under_way(self, novel_id, chapter_ids) and (asked := would_ask()):
            return asked
        with reviewing.paused(self, novel_id, chapter_ids):
            done = act()
        for card_id in done.pop("draft_left", ()):
            body = "这张故事卡上已经摆着一份新的建议，原来那一份没有放回来。"
            told = {"kind": "undo", "title": "撤销了", "body": body, "link": refs.card_ref(card_id)}
            self.chat.tell(novel_id, "report", told)
        return done

    def delete_chapter(self, novel_id: str, card_id: str, chapter_id: str) -> None:
        """删一章：直接删，不留撤销。这张卡正在写章时拒绝。"""
        self.ensure_card_free(novel_id, card_id)
        with novels.session_with_files(self.root, novel_id) as (s, _):
            chapter_notes.drop(s, chapter_id)  # 从它的正文里记下的跟着没，不当成有事没讲到
            chapter_plans.report_untold(s, card_id, chapter_id)
            route.let_go_chapter(s, chapter_id)
            chapterstore.delete_chapter(self.root, novel_id, card_id, chapter_id)
            drafts.drop_outdated(s)

    def retry_chapter_update(self, novel_id: str, card_id: str, chapter_id: str) -> dict:
        """写完的章，落笔之后的事没做完或失败了：在后台补齐，返回这件活。只有作者点才做，见 write_chapter.start_update。"""
        return write_chapter.start_update(self, novel_id, card_id, chapter_id)
