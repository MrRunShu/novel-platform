"""一步步走完新开书：该问作者的开表单，该交给模型的在后台跑，走到要等作者的地方停下。

每一步做完就落库（opening_steps），下一步由 steps.next_step 从落库的结果算出来，所以停止、出错、软件重启以后，
resume 都从没做完的那一步接着走；一步做到一半的什么都不留。
每件活写进书里的算一次单独的改动，能逐件撤；走到哪一步的记录不在里面，撤了不会倒回去重做。退回作者的那句话则一起退。
"""

from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.jobs import Job, Jobs
from novel_platform.llm.models import Task
from novel_platform.storage import author_notes, changes, novels, opening_steps, turns
from novel_platform.world import library, sheet, steps
from novel_platform.world.steps import QUESTIONS, STEPS, WORKS, Book

KIND = "opening"
_LABEL = "开书"
Turn = tuple[str, str]  # 作者哪个对话的哪句话引出来的 (session_id, turn_id)，退回它就一起退


class Opening:
    """model_for 按任务取模型：读作者的话用 CHAT，想和写用 WORLD，筛点子用 REVIEW。

    每个函数都返回 look 的结果。写了东西的函数收 turn；在页面上点的没有哪句话，就不给。
    """

    def __init__(self, root: Path, jobs: Jobs, model_for: Callable[[Task], BaseChatModel]) -> None:
        self.root, self.jobs, self.model_for = root, jobs, model_for

    def look(self, novel_id: str) -> dict:
        """现在到哪了 {step, question, job, report}。
        step：没开始是 None；全走完是空串，这时出「写第一张故事卡？」和 report 里的交代。
        question：正等着作者的表单，形状同 asking.look（刚说完话、刚答完时带着 heard）；没有是 None。
        job：最近一次后台的活（jobs 的一行）；没在问、它又不在跑，就是停了或出错了，用 resume 接着。"""
        done, waiting = self._read(novel_id)
        rows = [row for row in self.jobs.snapshot(novel_id)["jobs"] if row["kind"] == KIND]
        return {
            "step": steps.next_step(done) if done or waiting else None,
            "question": waiting and waiting["form"],
            "job": rows[-1] if rows else None,
            "report": steps.report(done),
        }

    # ---- 作者做的 ----

    def start(self, novel_id: str, words: str = "", *, mode: str = "ask", turn: Turn | None = None) -> dict:
        """开始。words 是作者的第一句话，说了流派就不再问；mode 同 asking：ask 照常问、key 只问关键处、auto 完全不问。"""
        with during(turn), novels.session(self.root, novel_id) as s:
            if opening_steps.read(s):
                raise InvalidInput("这本书已经开始了")
            # 完全不问也先把他这句话读完再切，不然流派还没听到就被定了
            self._ask(s, self._book(novel_id, {}), STEPS[0], "ask" if mode == "auto" else mode)
            if words.strip():
                author_notes.add(s, author_notes.FIRST, words.strip())
        heard = self._hear(novel_id, words, "", turn) if words.strip() else None
        now = self.set_mode(novel_id, mode, turn=turn)
        return {**now, "question": heard} if heard else now

    def said(self, novel_id: str, text: str, *, last_reply: str = "", turn: Turn | None = None) -> dict:
        """作者打了一句话。只在 look 里有 question 时用；没有的时候是普通聊天。"""
        heard = self._hear(novel_id, text, last_reply, turn)
        self._go(novel_id, turn)
        return {**self.look(novel_id), "question": heard}

    def answer(self, novel_id: str, ask_id: str, *, turn: Turn | None = None, **reply) -> dict:
        """作者在问题卡上答。reply 是 option、text、leave 里的一样，见 asking.answer。"""
        form_id = self._waiting(novel_id)["form_id"]
        with during(turn), novels.session(self.root, novel_id) as s:
            asking.answer(s, form_id, ask_id, **reply)
        return self.resume(novel_id, turn=turn)

    def use(self, novel_id: str, template_id: str, *, turn: Turn | None = None) -> dict:
        """作者在蓝本里直接点了「使用」：替他答掉「想写什么样的世界」，接着走。"""
        template = library.get(self.root, template_id)
        self.jobs.ensure_free(novel_id, novel_id)
        with during(turn), novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            if not sheet.refs_by_name(s) and steps.next_step(self._progress(s)[0]) not in ("genre", "base"):
                opening_steps.clear(s)  # 铺好的底子被他整个撤了，重新选
            step = self._answer_world(s, novel_id, template.name)
            if not step:
                raise InvalidInput("这本书的世界已经定了，换几类请用融合")
            opening_steps.put(s, f"{step}_match", {"choice": f"t:{template.id}"})
        return self.resume(novel_id, turn=turn)

    def world_made(self, s: Session, novel_id: str, name: str) -> None:
        """世界已经由别处（融合）写好了：替他答掉「想写什么样的世界」，铺底子那几步都算走过。早就走过了的什么都不做。"""
        if self._answer_world(s, novel_id, name):
            done = opening_steps.read(s)
            for key in STEPS[: STEPS.index("build")]:
                opening_steps.put(s, key, done.get(key, {}))
            opening_steps.put(s, "build", {"template": name})

    def _answer_world(self, s: Session, novel_id: str, text: str) -> str:
        """拿 text 答掉正问着的「想写什么样的世界」，返回答的是哪一步；没在问这个是空。还没开始的先开始。"""
        if not opening_steps.read(s):
            self._ask(s, self._book(novel_id, {}), STEPS[0], "ask")
        done, waiting = self._progress(s)
        step = steps.next_step(done)
        if step not in ("genre", "base") or not waiting or not waiting["form"]["question"]:
            return ""
        form_id = waiting["form_id"]
        asking.adjust(s, form_id, paused=False)
        asking.answer(s, form_id, waiting["form"]["question"]["ask_id"], text=text)
        return step

    def set_mode(self, novel_id: str, mode: str, *, turn: Turn | None = None) -> dict:
        """中途换问法。作者已经答过的不动。"""
        with during(turn), novels.session(self.root, novel_id) as s:
            asking.adjust(s, self._last_form(novel_id), mode=mode)
        return self.resume(novel_id, turn=turn)

    def stop(self, novel_id: str) -> dict:
        """停下：在跑的活叫停，正问着的问题先收起来。"""
        holder = self.jobs.holder(novel_id, novel_id)
        if holder:
            self.jobs.stop(novel_id, holder["id"])
        else:
            self._pause(novel_id, True)
        return self.look(novel_id)

    def resume(self, novel_id: str, *, turn: Turn | None = None) -> dict:
        """从停下、出错、中断的地方接着走。"""
        self._pause(novel_id, False)
        self._go(novel_id, turn)
        return self.look(novel_id)

    # ---- 往下走 ----

    def _go(self, novel_id: str, turn: Turn | None) -> None:
        done, waiting = self._read(novel_id)
        if not steps.next_step(done) or _needs_author(waiting) or self.jobs.holder(novel_id, novel_id):
            return
        self.jobs.start(novel_id, novel_id, KIND, _LABEL, lambda job: self._run(job, turn))

    def _run(self, job: Job, turn: Turn | None) -> None:
        with during(turn):
            while True:
                job.check()
                done, waiting = self._read(job.novel_id)
                key = steps.next_step(done)
                if not key or _needs_author(waiting):
                    return
                book = self._book(job.novel_id, done)
                if waiting:
                    self._suggest(job, book, key, waiting["form"])
                elif key in QUESTIONS:
                    mode = self._mode(job.novel_id)
                    with job.saving(), book.session() as s:
                        self._ask(s, book, key, mode)
                else:
                    self._work(job, book, key)

    def _ask(self, s: Session, book: Book, key: str, mode: str) -> None:
        question = QUESTIONS[key]
        slots = question.slots(book)
        form = asking.open_form(s, f"{_LABEL}·{key}", question.about, slots, mode=mode) if slots else {}
        opening_steps.put(s, key, {"form_id": form["form_id"]} if form else {})

    def _suggest(self, job: Job, book: Book, key: str, form: dict) -> None:
        job.progress("想几个选项")
        options = readable("想几个选项", lambda: steps.suggest(book, key, form["need"]))
        with job.saving(), book.session() as s:
            asking.offer(s, form["form_id"], options)

    def _work(self, job: Job, book: Book, key: str) -> None:
        work = WORKS[key]
        job.progress(work.label)
        save = readable(work.label, lambda: work.run(book))
        with job.saving():
            with changes.recording(self.root, job.novel_id, who="ai", summary=work.summary), book.session() as s:
                result = save(s)
            with book.session() as s:
                opening_steps.put(s, key, result)

    # ---- 小件 ----

    def _book(self, novel_id: str, done: dict) -> Book:
        return Book(self.root, novel_id, self.model_for, done)

    def _read(self, novel_id: str) -> tuple[dict[str, dict], dict | None]:
        """(走过的每一步的结果, 还没问完的那一步 {form_id, form})。"""
        with novels.session(self.root, novel_id) as s:
            return self._progress(s)

    def _progress(self, s: Session) -> tuple[dict[str, dict], dict | None]:
        done, waiting = {}, None
        for key, result in opening_steps.read(s).items():
            if "form_id" in result:
                form = asking.look(s, result["form_id"])
                if form["move"] != "done":
                    waiting = {**result, "form": form}
                    continue
                result = {x["key"]: x for x in form["slots"]}
            done[key] = result
        return done, waiting

    def _waiting(self, novel_id: str) -> dict:
        _, waiting = self._read(novel_id)
        if waiting is None:
            raise InvalidInput("现在没有要回答的问题")
        return waiting

    def _last_form(self, novel_id: str) -> str:
        """最近开的那张表单；问法记在它身上，下一张照着来。"""
        with novels.session(self.root, novel_id) as s:
            rows = opening_steps.read(s)
        return next(rows[key]["form_id"] for key in reversed(STEPS) if rows.get(key, {}).get("form_id"))

    def _mode(self, novel_id: str) -> str:
        with novels.session(self.root, novel_id) as s:
            return asking.look(s, self._last_form(novel_id))["mode"]

    def _hear(self, novel_id: str, text: str, last_reply: str, turn: Turn | None) -> dict:
        form_id = self._waiting(novel_id)["form_id"]
        with during(turn):
            model = self.model_for(Task.CHAT)
            return asking.said(self.root, novel_id, form_id, text, model, last_reply=last_reply)

    def _pause(self, novel_id: str, paused: bool) -> None:
        _, waiting = self._read(novel_id)
        if waiting and waiting["form"]["paused"] != paused:
            with novels.session(self.root, novel_id) as s:
                asking.adjust(s, waiting["form_id"], paused=paused)


def during(turn: Turn | None):
    """里面的写入算在作者那句话头上。"""
    return turns.during(*turn) if turn else nullcontext()


def _needs_author(waiting: dict | None) -> bool:
    return bool(waiting) and (waiting["form"]["paused"] or waiting["form"]["move"] != "suggest")


def readable(label: str, call: Callable):
    """回复两次都不合格时，换成作者看得懂的话：原来的原因是写给模型看的，已经记在日志里。"""
    try:
        return call()
    except AgentOutputError as exc:
        raise AgentOutputError(f"{label}没有成功：AI 两次给出的内容都不完整，可以重试。") from exc
