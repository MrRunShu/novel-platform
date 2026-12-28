"""后台活：占位、开始、停止、等作者回答、进度、出错、软件重启后认出没干完的。写章、分章用它，以后的推演、检查也用它。

一件活 = jobs 表里的一行（真相）+ 在跑时这里的一个线程。同一个对象（现在是故事卡）同一时间只有一件活占着。
干活的函数拿到一个 Job：用 saving 写业务表并记下「干到哪一步」（同一个事务，活已经被收走就写不进），只记进度用 progress，
用 live / token 发逐字输出（只在内存和事件流里），用 check 在两步之间看有没有被叫停；
它线程里的模型调用会在叫停时当场断开（见 stopping.py）。
函数返回 None 是做完；返回 Ask 是要等作者回答：线程就此结束、位还占着，重启也不变，答了用 answer 接着跑；
抛 Stopped 是停了，抛别的是出错，原因落库。

页面怎么知道：每本书一条事件流（feed.py）。snapshot 给现状和位置，listen 从那个位置往后给事件：
  job    一件活的整行（开始、换步、进度、结束都发）；带 gone 的是这一行没了
  live   {job_id, ...}：这件活正在输出的东西里，这几样换成新的（比如章名、已有的正文）
  token  {job_id, text}：接在正在输出的正文后面
  chat   {session_id}：这个对话里多了东西
  edits  AI 读到了作者最近的改动，重新读清单（storage/page_edits.py）
  moved  放书的文件夹换了，这本书不一定还在
  reset  位置接不上了，重新读现状
事件流断了不影响活；软件关掉时还在跑的活，下次打开是「中断了」（interrupted），不自动接着跑，免得悄悄花钱。
"""

import contextvars
import functools
import logging
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from novel_platform import stopping
from novel_platform.errors import Conflict, InvalidInput, NovelPlatformError
from novel_platform.feed import Feed
from novel_platform.stopping import Stopped
from novel_platform.storage import activity, changelog, novels
from novel_platform.storage import jobs as store
from novel_platform.userskills import chosen

_WAIT_SECONDS = 15.0
_STILL_RUNNING = "它还没停下来，请稍后再试"
_CLOSING = "软件正在退出，现在不能开始"
_ANSWERED = "这个问题已经答过了，或已经不用答了。"

_log = logging.getLogger(__name__)


def busy_message(row: dict) -> str:
    """row 这件活占着位，别的活来占、作者来改时怎么说。"""
    label = row["label"]
    if row["state"] == store.WAITING:
        return f"{label}停在{row['detail']['question']['place']}，等你选。请先回答，或先停止{label}。"
    return f"正在{label}，请等它完成" + ("，或先停止。" if row["can_stop"] else "。")


@dataclass
class Ask:
    """干活的函数返回它：停下来等作者。place 是停在哪（「第 3 步」），question 是给页面的问题，形状由各种活自己定。"""

    place: str
    question: dict


@dataclass
class _Book:
    """一本书在这个进程里的东西。lock 让「占位、结束」和「登记谁在跑」是一件事；拿着它可以读写这本书的库。"""

    lock: threading.Lock = field(default_factory=threading.Lock)
    feed: Feed = field(default_factory=Feed)
    checked: bool = False  # 已经找过「上次没干完的活」


class Job:
    """交给干活函数的把手。"""

    def __init__(self, root: Path, novel_id: str, book: _Book, row: dict) -> None:
        self._root = root
        self.book = book
        self.id: str = row["id"]
        self.novel_id = novel_id
        self.owner_id: str = row["owner_id"]
        self.label: str = row["label"]
        self.stopping = threading.Event()
        self.exited = threading.Event()
        self.live_state: dict = {}  # 正在输出的东西；只在事件流的锁里改

    def check(self) -> None:
        """两步之间调：被叫停了就抛 Stopped。"""
        if self.stopping.is_set():
            raise Stopped

    def detail(self) -> dict:
        """现在的进度。"""
        row = store.read(self._root, self.novel_id, self.id)
        return row["detail"] if row else {}

    def progress(self, step: str | None = None, **detail) -> None:
        """记下干到哪一步（不给就不换步），把 detail 并进已有的进度，并通知页面。
        这件活已经被收走（强行停掉、判成中断）时抛 Stopped。"""
        self._announce(self._note(step, detail))

    @contextmanager
    def saving(self, step: str | None = None, **detail) -> Iterator[dict]:
        """里面写业务表和章正文，和进度落在同一个事务里：一起成，或一起不成。先确认这件活还在跑，已经被收走就抛 Stopped、
        一个字也不写，所以旧线程醒来写不进业务表。给出的字典是要记的进度，写的时候才知道的往里加。里面不要调模型。"""
        with novels.session_with_files(self._root, self.novel_id):
            self._note(step, {})
            yield detail
            row = self._note(None, detail)
        self._announce(row)

    def _note(self, step: str | None, detail: dict) -> dict:
        fields = {} if step is None else {"step": step}
        row = store.change(self._root, self.novel_id, self.id, store.RUNNING, detail=detail, **fields)
        if row is None:
            raise Stopped
        return row

    def _announce(self, row: dict) -> None:
        self.book.feed.publish("job", row)

    def live(self, **fields) -> None:
        """正在输出的东西里，fields 这几样换成新的。"""
        self.book.feed.publish("live", {"job_id": self.id, **fields}, lambda: self.live_state.update(fields))

    def token(self, text: str) -> None:
        """正文多出一段。"""

        def append() -> None:
            self.live_state["text"] = self.live_state.get("text", "") + text

        self.book.feed.publish("token", {"job_id": self.id, "text": text}, append)


Work = Callable[[Job], Ask | None]


class Jobs:
    def __init__(self, root: Path, wait: float = _WAIT_SECONDS) -> None:
        self.root = Path(root)
        self._wait = wait
        self._lock = threading.Lock()  # 只护着下面几样内存里的东西，拿着它不读写库
        self._books: dict[str, _Book] = {}
        self._alive: dict[str, Job] = {}  # 这个进程里有线程在跑的活
        self._closing = False
        # 一件活做完时告诉谁 (书, 这件活)；返回的事等位放掉以后再做，没有是 None
        self.on_done: Callable[[str, dict], Callable[[], None] | None] = lambda novel_id, row: None

    def _book(self, novel_id: str) -> _Book:
        novels.novel_dir(self.root, novel_id)  # 不存在的书在这里就报错，不留下东西
        with self._lock:
            book = self._books.setdefault(novel_id, _Book())
        with book.lock:
            if not book.checked:
                store.interrupt_orphans(self.root, novel_id)
                book.checked = True
        return book

    def running(self, novel_id: str | None = None) -> list[Job]:
        with self._lock:
            return [job for job in self._alive.values() if novel_id in (None, job.novel_id)]

    def _all_books(self) -> list[_Book]:
        with self._lock:
            return list(self._books.values())

    # ---- 给页面看 ----

    def snapshot(self, novel_id: str) -> dict:
        """现状：{cursor, jobs}。cursor 交给 listen；正在输出的活带 live。"""
        book = self._book(novel_id)
        with book.lock:  # 这时没有活在开始：「谁在跑」和位置才对得上，不会漏掉一件刚开始的活已经输出的字
            running = self.running(novel_id)
            cursor, live = book.feed.snapshot(lambda: {job.id: dict(job.live_state) for job in running})
        rows = store.list_jobs(self.root, novel_id)  # 比位置晚一点没关系：多出来的变化还会以事件再来一次
        return {
            "cursor": cursor,
            "jobs": [{**row, "live": live[row["id"]]} if live.get(row["id"]) else row for row in rows],
        }

    def latest(self, novel_id: str, owner_id: str) -> dict | None:
        """owner_id 上现在的、没有就是上一次的活，和 snapshot 里的一样；没有是 None。"""
        return next((x for x in reversed(self.snapshot(novel_id)["jobs"]) if x["owner_id"] == owner_id), None)

    def feed(self, novel_id: str) -> Feed:
        return self._book(novel_id).feed

    def listen(self, novel_id: str, after: str | None) -> AsyncIterator[tuple[str, str, dict]]:
        return self.feed(novel_id).listen(after)

    # ---- 占位、开始 ----

    def _occupy(self, novel_id: str, take: Callable[[], dict]) -> tuple[Job, dict]:
        """take 在库里占住位、返回那一行；登记成在跑并通知页面。"""
        book = self._book(novel_id)
        with book.lock:
            if self._closing:
                raise InvalidInput(_CLOSING)
            row = take()
            job = Job(self.root, novel_id, book, row)
            with self._lock:
                self._alive[job.id] = job
            book.feed.publish("job", row)
        return job, row

    def _claim(
        self, novel_id: str, owner_id: str, kind: str, label: str, can_stop: bool, detail: dict, accept=None, keep=""
    ):
        def take() -> dict:
            with novels.session_with_files(self.root, novel_id):
                self._refuse_if_busy(novel_id, owner_id)
                if accept:
                    accept()
                return store.claim(self.root, novel_id, owner_id, kind, label, can_stop, detail, keep)

        return self._occupy(novel_id, take)

    def start(
        self,
        novel_id: str,
        owner_id: str,
        kind: str,
        label: str,
        work: Work,
        detail: dict | None = None,
        *,
        accept: Callable[[], None] | None = None,
        keep: str = "",
    ) -> dict:
        """占住 owner_id，在后台线程里跑 work(job)，马上返回这件活。已经有活占着就拒绝（Conflict，说清它在干什么）。
        accept 是开始前要写进业务表的，和占位同一个事务：没占到就不写，它抛异常就不开始。
        这个对象上以前的活到这时清掉，只有 keep 这一种没做完的留着。
        作者这一回指定了 Skill 的，记进 detail：干活的线程里照样指定着，断了接着来还找得到。"""
        detail = dict(detail or {})
        if skills := chosen.current():
            detail[chosen.KEY] = skills
        job, row = self._claim(novel_id, owner_id, kind, label, True, detail, accept, keep)
        chosen.started(kind, label)
        self._launch(job, work, row)
        return row

    def answer(self, novel_id: str, job_id: str, question_id: str, work: Work, accept: Callable[[], None]) -> dict:
        """作者答了 question_id 这个问题：同一个事务里比编号、accept()（把回答存进业务表）、改回在跑，然后在后台接着跑 work。
        编号对不上（重复点、过期、已经停了）就拒绝，什么都不变。返回这件活。"""

        def take() -> dict:
            with novels.session_with_files(self.root, novel_id):
                row = store.read(self.root, novel_id, job_id)
                question = row and row["detail"].get("question")
                if not question or question["id"] != question_id:
                    raise Conflict(_ANSWERED)
                accept()
                return self._leave_waiting(novel_id, job_id, store.RUNNING)

        job, row = self._occupy(novel_id, take)
        self._launch(job, work, row)
        return row

    def _leave_waiting(self, novel_id: str, job_id: str, state: str) -> dict | None:
        return store.change(self.root, novel_id, job_id, store.WAITING, state=state, detail={"question": None})

    def _launch(self, job: Job, work: Work, row: dict) -> None:
        entered = threading.Event()
        # 空的上下文，只带上作者那句话：聊天里开始的活跟着那句话退回；自己开了改动的（推演）不算在内
        now = changelog.current()
        turn = now if now and now.kind == changelog.TURN else None
        run = functools.partial(
            contextvars.Context().run, self._run, job, work, entered, turn, row["detail"].get(chosen.KEY, [])
        )
        activity.start(job.novel_id, run, f"job-{job.id}")
        entered.wait()  # 返回时这件活已经算「在跑」：这本书从此刻起不让退回

    def _run(
        self, job: Job, work: Work, entered: threading.Event, turn: changelog.Change | None, skills: list[dict]
    ) -> None:
        end, then = {"state": store.DONE}, None
        with activity.working(job.novel_id), changelog.scope(turn), chosen.scope(skills):
            entered.set()
            try:
                with stopping.stop_on(job.stopping):
                    ask = work(job)
                if ask is not None:
                    question = {**ask.question, "id": uuid.uuid4().hex, "place": ask.place}
                    end = {"state": store.WAITING, "detail": {"question": question}}
                else:
                    then = self._tell(job)
            except Stopped:
                end = {"state": store.INTERRUPTED if self._closing else store.STOPPED}
            except Exception as exc:
                _log.warning("%s出错", job.label, exc_info=True)
                error = str(exc) if isinstance(exc, NovelPlatformError) and str(exc) else f"{job.label}出错：{exc}"
                end = {"state": store.FAILED, "error": error}
            finally:
                self._end(job, **end)
        if then and not self._closing:
            try:
                then()
            except Exception:
                _log.warning("%s做完了，没接着往下做", job.label, exc_info=True)

    def _tell(self, job: Job) -> Callable[[], None] | None:
        """在报「做完了」之前告诉 on_done：页面收到事件时，它写下的交代已经在了。它出错不算这件活没做成。"""
        try:
            return self.on_done(job.novel_id, store.read(self.root, job.novel_id, job.id))
        except Exception:
            _log.warning("%s做完了，交代没写成", job.label, exc_info=True)
            return None

    def _end(self, job: Job, state: str, **fields) -> None:
        with job.book.lock:
            if state == store.WAITING and job.stopping.is_set() and not self._closing:
                state, fields = store.STOPPED, {}  # 刚要停下来问，作者就点了停止
            try:
                row = store.change(self.root, job.novel_id, job.id, store.RUNNING, state=state, **fields)
                if row is not None:
                    job.book.feed.publish("job", row)
            except Exception:  # 书被删了之类：没有地方可记
                _log.warning("记录%s的结果失败", job.label, exc_info=True)
            finally:
                self._release(job)

    def _release(self, job: Job) -> None:
        with self._lock:
            self._alive.pop(job.id, None)
        job.exited.set()

    @contextmanager
    def hold(self, novel_id: str, owner_id: str, kind: str, label: str) -> Iterator[Job]:
        """请求里当场做完、停不了的活：做的时候占着 owner_id，做完（或出错）就放掉，不留结果。"""
        job, _ = self._claim(novel_id, owner_id, kind, label, False, {})
        try:
            yield job
        finally:
            try:
                self._gone(job.book, store.remove(self.root, novel_id, job.id))
            finally:
                self._release(job)

    def read(self, novel_id: str, job_id: str) -> dict | None:
        self._book(novel_id)
        return store.read(self.root, novel_id, job_id)

    def holder(self, novel_id: str, owner_id: str) -> dict | None:
        """现在占着 owner_id 的活；没有是 None。"""
        self._book(novel_id)
        return store.holder(self.root, novel_id, owner_id)

    def ensure_free(self, novel_id: str, owner_id: str) -> None:
        """owner_id 上有活占着就拒绝，并说清在干什么。"""
        self._book(novel_id)
        self._refuse_if_busy(novel_id, owner_id)

    def _refuse_if_busy(self, novel_id: str, owner_id: str) -> None:
        row = store.holder(self.root, novel_id, owner_id)
        if row is not None:
            raise Conflict(busy_message(row))

    # ---- 停止 ----

    def stop(self, novel_id: str, job_id: str) -> None:
        """叫停一件活，不等它。它正在等的模型调用当场断开，收尾（比如把写到一半的存下）由它自己做；
        在等作者的没有线程，直接改成停了。已经结束的、别的书的、不认识的什么都不做。"""
        book = self._book(novel_id)
        with book.lock:
            for job in self.running(novel_id):
                if job.id == job_id:
                    return job.stopping.set()
            row = self._leave_waiting(novel_id, job_id, store.STOPPED)
            if row is not None:
                book.feed.publish("job", row)

    def stop_and_wait(self, novel_id: str, owner_id: str | None = None) -> None:
        """叫停 owner_id 上在跑的活（不给就是这本书所有的）并等它们收尾完。
        删卡、删书前先调：否则活的存盘会把刚删掉的东西又建出来。等不到就报错，什么都别删。"""
        jobs = [job for job in self.running(novel_id) if owner_id in (None, job.owner_id)]
        stuck = self._stop_all(jobs)
        if stuck:
            raise Conflict(f"正在{stuck[0].label}，{_STILL_RUNNING}")

    def _stop_all(self, jobs: list[Job]) -> list[Job]:
        """叫停这几件并等它们收尾，返回到时间还没停下的。"""
        for job in jobs:
            job.stopping.set()
        deadline = time.monotonic() + self._wait
        return [job for job in jobs if not job.exited.wait(max(0.0, deadline - time.monotonic()))]

    def wait(self, job_id: str, timeout: float | None = None) -> bool:
        """等一件活的线程结束；timeout 秒内没结束返回 False。不在跑的立刻返回 True。"""
        with self._lock:
            job = self._alive.get(job_id)
        return job is None or job.exited.wait(timeout)

    def dismiss(self, novel_id: str, job_id: str) -> None:
        """作者看过这件活的结果、不要它了：把记录拿掉。还占着位的不动（要先停）；不认识的什么都不做。"""
        self._gone(self._book(novel_id), store.remove(self.root, novel_id, job_id, finished_only=True))

    def _gone(self, book: _Book, row: dict | None) -> None:
        if row is not None:
            book.feed.publish("job", {**row, "gone": True})

    # ---- 对象没了、软件要退出 ----

    def forget(self, novel_id: str, owner_id: str | None = None) -> None:
        """owner_id 删掉了：清掉它的活的记录。不给 owner_id 是整本书删掉了：库已经没了，只放掉内存里这本书的东西。"""
        if owner_id is not None:
            store.forget(self.root, novel_id, owner_id)
            return
        with self._lock:
            book = self._books.pop(novel_id, None)
        if book is not None:
            book.feed.close()

    def shutdown(self) -> None:
        """软件要退出：不再接新活，叫停所有在跑的，等它们收尾（写到一半的章存下来）；它们在库里记成「中断了」。
        等不到的也在库里改成中断：那个线程之后再写会被拒绝。最后关掉所有事件流，听的人随之结束。"""
        self._closing = True
        for book in self._all_books():
            with book.lock:  # 正在占位的先占完：不然它刚好漏在外面
                pass
        for job in self._stop_all(self.running()):
            _log.warning("%s没能在退出前停下，记成中断", job.label)
            self._end(job, store.INTERRUPTED)
        self.close_streams()

    def retire(self) -> None:
        """放书的文件夹换了，这一份不再用：不接新活，告诉每个开着的页面书搬走了（moved），再关掉事件流。调之前没有活在跑。"""
        self._closing = True
        for book in self._all_books():
            book.feed.publish("moved", {})
        self.close_streams()

    def close_streams(self) -> None:
        """关掉所有事件流：正在听的读完剩下的就结束。活不受影响。"""
        for book in self._all_books():
            book.feed.close()
