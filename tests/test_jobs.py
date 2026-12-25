"""后台活：占位、停止（掐断正在等的模型调用）、进度落库、出错、软件重启后认出没干完的，和一本书一条带序号的事件流。"""

import asyncio
import json
import signal
import threading
import time
from contextlib import ExitStack

import builders
import httpx
import pytest
import uvicorn
from conftest import PLAN_GUIDE, STREAM_CHUNK, FakeChat, GateChat, fake_id
from fake_models import FakeModels
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage

from novel_platform import stopping
from novel_platform.app import close_streams_on_exit, create_app
from novel_platform.errors import InvalidInput, LLMError
from novel_platform.feed import Feed
from novel_platform.jobs import Ask, Jobs
from novel_platform.llm import client as llm
from novel_platform.service import Service
from novel_platform.stopping import Stopped
from novel_platform.storage import activity, changes, chapterstore, lines, mdsections, turns
from novel_platform.storage import jobs as store
from novel_platform.writing import write_chapter
from novel_platform.writing.write_chapter import UPDATE_PENDING

CARD = fake_id("abc")
CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"
LONG = "# 一个很长的章节标题\n\n" + "".join(f"这是第{i}句话。" for i in range(60))
UPDATE = '{"线记录": [], "资源变化": [], "新线候选": []}'
MSG = [HumanMessage("写")]


def _book(tmp_path, model=None, planned=2):
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE, check_chapter_end=False)
    nid = builders.book(tmp_path)
    builders.shelf.add_card(tmp_path, nid, CARD, "# 初见\n\n## 核心\n两人相遇")
    for n in range(planned):
        builders.planned_chapter(tmp_path, nid, CARD, task=f"任务{n + 1}")
    return svc, nid


def _jobs(svc, nid):
    return svc.jobs.snapshot(nid)["jobs"]


def _until(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "等了太久"
        time.sleep(0.005)


async def _hear(feed, after):
    """从 after 听到流关掉（或接不上）为止。"""
    return [event async for event in feed.listen(after)]


# ---- 停止信号：掐断正在等的调用 ----


class SlowChat(FakeChat):
    """非流式调用卡住，直到 release；entered 置位表示调用已经发出去了。"""

    entered: threading.Event = None
    release: threading.Event = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        self.entered.set()
        self.release.wait(20)
        return super()._call(messages, stop, run_manager, **kwargs)


def test_ask_is_cut_off_at_once_when_stopped_and_stopped_is_not_wrapped_as_a_failed_call():
    model = SlowChat(responses=["回复"], entered=threading.Event(), release=threading.Event())
    signal_, outcome = threading.Event(), []

    def work():
        with stopping.stop_on(signal_):
            try:
                outcome.append(llm.ask(model, "chapter_summary", "正文", str))
            except BaseException as exc:
                outcome.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    assert model.entered.wait(5)
    began = time.monotonic()
    signal_.set()
    thread.join(5)
    assert time.monotonic() - began < 2 and not thread.is_alive()  # 模型还没回，等的人已经醒了
    assert type(outcome[0]) is Stopped and not isinstance(outcome[0], LLMError)
    model.release.set()


def test_a_reply_that_arrives_after_the_stop_is_never_handed_over():
    class StopThenReply(FakeChat):
        stop: object = None

        def _call(self, messages, stop=None, run_manager=None, **kwargs):
            self.stop.set()  # 调用进行到一半被叫停，随后模型照常回了
            return super()._call(messages, stop, run_manager, **kwargs)

    signal_ = threading.Event()
    with stopping.stop_on(signal_), pytest.raises(Stopped):
        llm.ask(StopThenReply(responses=["晚到的回复"], stop=signal_), "chapter_summary", "正文", str)


def test_stream_gives_nothing_more_after_the_stop():
    signal_, got = threading.Event(), []
    with stopping.stop_on(signal_), pytest.raises(Stopped):
        for text in llm.stream_text(FakeChat(responses=["一二三四五六七八九十" * 3]), MSG, tags=[]):
            got.append(text)
            if len(got) == 2:
                signal_.set()
    assert len(got) == 2


def test_without_a_stop_signal_calls_run_in_the_callers_own_thread():
    threads = []

    class Where(FakeChat):
        def _call(self, messages, stop=None, run_manager=None, **kwargs):
            threads.append(threading.current_thread())
            return super()._call(messages, stop, run_manager, **kwargs)

    assert llm.ask(Where(responses=["回复"]), "chapter_summary", "正文", str) == "回复"
    assert threads == [threading.current_thread()]


def test_errors_inside_a_stoppable_call_are_still_reported_as_failed_calls():
    with stopping.stop_on(threading.Event()):
        with pytest.raises(LLMError, match="调用模型失败"):
            llm.ask(FakeChat(responses=[]), "chapter_summary", "正文", str)
        with pytest.raises(LLMError, match="调用模型失败"):
            list(llm.stream_text(FakeChat(responses=[]), MSG, tags=[]))


# ---- 一件活：占位、进度、结束 ----


def _start(svc, nid, work, owner=CARD, label="试一件活"):
    return svc.jobs.start(nid, owner, "probe", label, work)


def test_a_job_runs_in_the_background_and_its_progress_is_in_the_database(tmp_path):
    svc, nid = _book(tmp_path)
    go = threading.Event()

    def work(job):
        job.progress("第一步", count=1)
        go.wait(10)
        job.progress("第二步", extra="有")

    job = _start(svc, nid, work)
    assert job["state"] == "running" and job["owner_id"] == CARD
    _until(lambda: store.read(tmp_path, nid, job["id"])["step"] == "第一步")
    assert activity.busy(nid)  # 有活在跑：这本书不让退回
    go.set()
    assert svc.jobs.wait(job["id"], 10)
    final = store.read(tmp_path, nid, job["id"])
    assert (final["state"], final["step"], final["detail"]) == ("done", "第二步", {"count": 1, "extra": "有"})
    assert not activity.busy(nid) and svc.jobs.holder(nid, CARD) is None


def test_an_error_is_stored_with_its_reason_and_frees_the_slot(tmp_path):
    svc, nid = _book(tmp_path)

    def known(job):
        raise InvalidInput("这一章还没有本章任务，请先填写")

    def unknown(job):
        raise KeyError("内部字段")

    job = _start(svc, nid, known)
    assert svc.jobs.wait(job["id"], 10)
    assert [(j["state"], j["error"]) for j in _jobs(svc, nid)] == [("failed", "这一章还没有本章任务，请先填写")]
    job = _start(svc, nid, unknown)  # 上一件的结果到这里才换掉
    assert svc.jobs.wait(job["id"], 10)
    [final] = _jobs(svc, nid)
    assert final["state"] == "failed" and final["error"].startswith("试一件活出错：")


def test_only_one_job_per_owner_and_the_refusal_says_what_is_running(tmp_path):
    svc, nid = _book(tmp_path)
    go = threading.Event()
    job = _start(svc, nid, lambda job: go.wait(10), label="推演")
    with pytest.raises(InvalidInput, match="正在推演，请等它完成，或先停止。"):
        _start(svc, nid, lambda job: None)
    with pytest.raises(InvalidInput, match="正在推演"):
        svc.jobs.ensure_free(nid, CARD)
    with pytest.raises(InvalidInput, match="正在推演"), svc.jobs.hold(nid, CARD, "plan", "规划章"):
        pass
    other = _start(svc, nid, lambda job: None, owner=fake_id("def"))  # 别的对象不受影响
    assert svc.jobs.wait(other["id"], 10)
    go.set()
    assert svc.jobs.wait(job["id"], 10)
    svc.jobs.ensure_free(nid, CARD)


def test_a_hold_occupies_while_the_request_runs_and_leaves_nothing_behind(tmp_path):
    svc, nid = _book(tmp_path)
    cursor = svc.jobs.snapshot(nid)["cursor"]
    with svc.jobs.hold(nid, CARD, "plan", "规划章"):
        assert [(j["kind"], j["state"]) for j in _jobs(svc, nid)] == [("plan", "running")]
        with pytest.raises(InvalidInput, match="正在规划章"):
            builders.start_write(svc, nid, CARD)
    assert _jobs(svc, nid) == []
    events = [(name, data.get("gone", False)) for _, name, data in svc.jobs.feed(nid).since(cursor)]
    assert events == [("job", False), ("job", True)]
    with pytest.raises(RuntimeError), svc.jobs.hold(nid, CARD, "plan", "规划章"):
        raise RuntimeError("规划出错")
    assert _jobs(svc, nid) == []  # 出错也放掉


def test_writes_of_the_jobs_table_are_never_logged_under_a_chat_turn(tmp_path):
    svc, nid = _book(tmp_path)
    with turns.during("s" * 12, "t1"):
        job = _start(svc, nid, lambda job: job.progress("一步"))
        assert svc.jobs.wait(job["id"], 10)
        with svc.jobs.hold(nid, fake_id("def"), "plan", "规划章"):
            pass
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert [j["state"] for j in _jobs(svc, nid)] == ["done"]  # 退回那句话，活的记录原样还在


def test_a_chapter_mentioned_in_a_job_can_still_be_rewound(tmp_path):
    svc, nid = _book(tmp_path)
    with turns.during("s" * 12, "t1"):
        chapter = builders.planned_chapter(tmp_path, nid, CARD, task="聊天里加的")
    job = _start(svc, nid, lambda job: job.progress(chapter_id=chapter))
    assert svc.jobs.wait(job["id"], 10)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []  # 活的记录里提到它，不算下面挂着东西


# ---- 停止 ----


def test_stop_ends_a_job_that_is_waiting_for_the_model_and_its_late_reply_writes_nothing(tmp_path):
    svc, nid = _book(tmp_path)
    model = SlowChat(responses=["晚到的回复"], entered=threading.Event(), release=threading.Event())
    wrote = []

    def work(job):
        wrote.append(llm.ask(model, "chapter_summary", "正文", str))
        job.progress("拿到回复了")

    job = _start(svc, nid, work)
    assert model.entered.wait(5)
    svc.jobs.stop(nid, job["id"])
    assert svc.jobs.wait(job["id"], 5)  # 模型还卡着，活已经停了
    model.release.set()
    time.sleep(0.1)  # 模型这时才回：没有人收
    final = store.read(tmp_path, nid, job["id"])
    assert (final["state"], final["step"], wrote) == ("stopped", "", [])
    svc.jobs.stop(nid, job["id"])  # 已经结束的再停一次无妨


def test_a_job_taken_away_by_force_cannot_record_progress_any_more(tmp_path):
    svc, nid = _book(tmp_path)
    svc.jobs = Jobs(tmp_path, wait=0.05)
    go, outcome = threading.Event(), []

    def stubborn(job):  # 不看停止信号、也不调模型
        go.wait(10)
        try:
            job.progress("醒来想接着写")
        except Stopped as exc:
            outcome.append(exc)
            raise

    job = _start(svc, nid, stubborn)
    with pytest.raises(InvalidInput, match="它还没停下来"):
        svc.jobs.stop_and_wait(nid, CARD)  # 等不到：报错，调用方什么都别删
    svc.jobs.shutdown()  # 退出时也等不到：库里直接记成中断
    assert store.read(tmp_path, nid, job["id"])["state"] == "interrupted"
    go.set()
    _until(lambda: outcome)
    assert store.read(tmp_path, nid, job["id"])["step"] == ""  # 旧线程醒来写不进去


def test_saving_writes_the_book_and_the_progress_together_or_not_at_all(tmp_path):
    svc, nid = _book(tmp_path, planned=1)
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD, statuses=["planned"])

    def write(text):
        chapterstore.update_chapter(tmp_path, nid, CARD, chapter["id"], {"summary": text})

    def work(job):
        with job.saving("第一步", a=1) as note:
            write("写进去了")
            note["b"] = 2
        with job.saving("第二步", a=9):
            write("这次不算")
            raise RuntimeError("写到一半出错")

    job = _start(svc, nid, work)
    assert svc.jobs.wait(job["id"], 10)
    final = store.read(tmp_path, nid, job["id"])
    assert (final["state"], final["step"], final["detail"]) == ("failed", "第一步", {"a": 1, "b": 2})
    assert chapterstore.read_card_chapter(tmp_path, nid, CARD, chapter["id"])["summary"] == "写进去了"


def test_a_job_taken_away_by_force_cannot_write_the_book_any_more(tmp_path):
    svc, nid = _book(tmp_path, planned=1)
    svc.jobs = Jobs(tmp_path, wait=0.05)
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD, statuses=["planned"])
    go, outcome = threading.Event(), []

    def stubborn(job):
        go.wait(10)
        try:
            with job.saving("醒来想接着写"):
                chapterstore.update_chapter(tmp_path, nid, CARD, chapter["id"], {"summary": "旧线程写的"})
        except Stopped as exc:
            outcome.append(exc)
            raise

    _start(svc, nid, stubborn)
    svc.jobs.shutdown()
    go.set()
    _until(lambda: outcome)
    assert chapterstore.read_card_chapter(tmp_path, nid, CARD, chapter["id"])["summary"] == ""


# ---- 停下来等作者 ----


def _ask_then_go_on(svc, nid):
    """一件推到第 3 步要问作者的活，已经停下来在等。返回 (活的整行, 接着跑时用的 work, 跑过几次)。"""
    ran = []

    def work(job):
        ran.append(job.id)
        return Ask("第 3 步", {"text": "选哪条"}) if len(ran) == 1 else None

    job = svc.jobs.start(nid, CARD, "deduce", "推演", work)
    assert svc.jobs.wait(job["id"], 10)
    return store.read(svc.root, nid, job["id"]), work, ran


def test_waiting_for_the_author_keeps_the_card_without_a_thread_and_survives_a_restart(tmp_path):
    svc, nid = _book(tmp_path, FakeChat(responses=[CHAPTER, "概述", UPDATE]))
    row, _, _ = _ask_then_go_on(svc, nid)
    assert row["state"] == "waiting" and row["detail"]["question"]["text"] == "选哪条"
    assert not activity.busy(nid)  # 等几天也不挡着聊天退回
    again = Service(tmp_path, svc.models, plan_guide=PLAN_GUIDE, check_chapter_end=False)
    assert _jobs(again, nid) == [row]  # 重启不变
    with pytest.raises(InvalidInput, match="推演停在第 3 步，等你选。请先回答，或先停止推演。"):
        builders.start_write(again, nid, CARD)
    again.jobs.dismiss(nid, row["id"])  # 清理旧结果碰不到它
    assert _jobs(again, nid) == [row]
    again.jobs.stop(nid, row["id"])
    assert store.read(tmp_path, nid, row["id"])["state"] == "stopped"
    assert builders.write(again, nid, CARD).state == "done"  # 先停推演，再写章
    assert again.jobs.start(nid, CARD, "deduce", "推演", lambda job: None)["state"] == "running"  # 之后还能接着推


def test_an_answer_is_taken_once_and_only_for_the_question_it_was_given_to(tmp_path):
    svc, nid = _book(tmp_path)
    row, work, ran = _ask_then_go_on(svc, nid)
    question, taken = row["detail"]["question"]["id"], []

    def answer(question_id):
        return svc.jobs.answer(nid, row["id"], question_id, work, lambda: taken.append(question_id))

    with pytest.raises(InvalidInput, match="已经答过了"):
        answer("过期的编号")
    results = []

    def click():
        try:
            results.append(answer(question)["state"])
        except InvalidInput:
            results.append("拒绝")

    clicks = [threading.Thread(target=click) for _ in range(4)]
    for thread in clicks:
        thread.start()
    for thread in clicks:
        thread.join(10)
    assert svc.jobs.wait(row["id"], 10)
    assert sorted(results) == ["running", "拒绝", "拒绝", "拒绝"]
    assert taken == [question] and len(ran) == 2  # 只收下一次，只多跑一次
    assert [(j["id"], j["state"]) for j in _jobs(svc, nid)] == [(row["id"], "done")]
    with pytest.raises(InvalidInput, match="已经答过了"):  # 推完以后再点一次，不会当成新开一次
        answer(question)


def test_an_answer_that_cannot_be_stored_leaves_the_question_open(tmp_path):
    svc, nid = _book(tmp_path)
    row, work, ran = _ask_then_go_on(svc, nid)

    def broken():
        raise InvalidInput("没有这个选项")

    with pytest.raises(InvalidInput, match="没有这个选项"):
        svc.jobs.answer(nid, row["id"], row["detail"]["question"]["id"], work, broken)
    assert _jobs(svc, nid) == [row] and len(ran) == 1


# ---- 软件退出、重启 ----


def _write_until_held(tmp_path, *responses, hold_at=6):
    model = GateChat(responses=list(responses), hold_at=hold_at)
    svc, nid = _book(tmp_path, model)
    job = builders.start_write(svc, nid, CARD, autosave_every=0)
    assert model.reached.wait(10)
    held = mdsections.parse_chapter_text(responses[0][: hold_at * STREAM_CHUNK])[1]  # 停住之前模型给出的正文
    # 等写章的线程把这几块都处理完、存过盘：之后它只是等着，不再动任何东西
    _until(lambda: [c["body"] for c in chapterstore.read_card_chapters(tmp_path, nid, CARD)] == [held])
    return svc, nid, model, job


def test_shutdown_stops_running_jobs_saves_what_was_written_and_marks_them_interrupted(tmp_path):
    svc, nid, _, job = _write_until_held(tmp_path, LONG)
    svc.jobs.shutdown()
    [final] = [j for j in store.list_jobs(tmp_path, nid) if j["id"] == job["id"]]
    assert final["state"] == "interrupted" and final["detail"]["chars"] > 0
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert chapter["partial"] and len(chapter["body"]) == final["detail"]["chars"]
    with pytest.raises(InvalidInput, match="软件正在退出"):
        builders.start_write(svc, nid, CARD)


def test_a_new_service_sees_the_unfinished_job_as_interrupted_and_writing_can_go_on(tmp_path):
    svc, nid, model, job = _write_until_held(tmp_path, LONG)
    # 软件被直接关掉：没有收场，库里这件活还写着 running，章是自动存盘存下的半成品
    assert store.read(tmp_path, nid, job["id"])["state"] == "running"
    saved = chapterstore.read_card_chapters(tmp_path, nid, CARD)[0]

    again = Service(
        tmp_path, FakeModels(lambda: FakeChat(responses=["接着写完。", "概述", UPDATE])), plan_guide=PLAN_GUIDE
    )
    [seen] = _jobs(again, nid)
    assert (seen["id"], seen["state"], seen["label"]) == (job["id"], "interrupted", "写第 1 章")
    assert "live" not in seen  # 逐字输出只在内存里，重启就没了；已写的在章里
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid)] == ["AI 写了第 1 章"]  # 没写完也有记录，能撤
    done = builders.write(again, nid, CARD, mode="continue", chapter_id=saved["id"])  # 从中断处继续
    assert done.state == "done"
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert not chapter["partial"] and chapter["body"] == saved["body"] + "接着写完。"
    assert [j["id"] for j in _jobs(again, nid)] == [done.job["id"]]  # 中断的那件换掉了
    model.release.set()
    svc.jobs.shutdown()


class HoldCall(FakeChat):
    """第 at 次调用（从 0 数，流式和非流式一起数）卡住。"""

    at: int = 1
    entered: threading.Event = None
    release: threading.Event = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if len(self.calls) == self.at:
            self.entered.set()
            self.release.wait(20)
        return super()._call(messages, stop, run_manager, **kwargs)


@pytest.mark.parametrize("at, step", [(1, "概述"), (2, "写完后更新")])
def test_killed_after_the_text_landed_the_chapter_is_done_undoable_and_the_rest_can_be_finished(tmp_path, at, step):
    model = HoldCall(responses=[CHAPTER, "概述", UPDATE], at=at, entered=threading.Event(), release=threading.Event())
    svc, nid = _book(tmp_path, model, planned=1)
    job = builders.start_write(svc, nid, CARD)
    assert model.entered.wait(10)  # 正文已经落笔，正在做落笔之后的事
    # 这一刻软件被关掉：只看库和文件
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert chapter["status"] == "done" and chapter["body"] == "第一段正文。\n\n第二段正文。"
    assert chapter["update_error"] == UPDATE_PENDING, step  # 没做完的事标在章上
    [record] = changes.read_changes(tmp_path, nid)
    assert store.read(tmp_path, nid, job["id"])["detail"]["change_id"] == record["change_id"]

    again = Service(tmp_path, FakeModels(lambda: FakeChat(responses=["概述", UPDATE][at - 1 :])), plan_guide=PLAN_GUIDE)
    assert [j["state"] for j in _jobs(again, nid)] == ["interrupted"]
    assert again.retry_chapter_update(nid, CARD, chapter["id"])["error"] == ""  # 章页的"重试"把剩下的补齐
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert (chapter["summary"], chapter["update_error"]) == ("概述", "")
    model.release.set()
    svc.jobs.shutdown()
    assert [c["change_id"] for c in changes.read_changes(tmp_path, nid)] == [record["change_id"]]  # 补的也算在那一次里
    assert again.undo_change(nid, record["change_id"])["done"]
    assert chapterstore.read_card_chapters(tmp_path, nid, CARD) == []


def _kill_when(tmp_path, monkeypatch, name, *responses, **start):
    """写章时走到 write_chapter.<name> 就当软件被关掉。返回重启后的 (Service, 书, 那件活)。
    新的 Service 用 responses 里剩下没用过的回复。"""
    stuck, go = threading.Event(), threading.Event()

    def killed(*args, **kwargs):
        stuck.set()
        go.wait(20)
        raise Stopped

    model = FakeChat(responses=list(responses))
    svc, nid = _book(tmp_path, model, planned=start.pop("planned", 1))
    if start.get("mode") == "rewrite":
        start["chapter_id"] = builders.chapter(tmp_path, nid, CARD, "原来的正文。", "原")
        update = {"update_error": "模型没有回应", "summary": "旧概述"}
        chapterstore.update_chapter(tmp_path, nid, CARD, start["chapter_id"], update)
    with monkeypatch.context() as patch:
        patch.setattr(write_chapter, name, killed)
        job = builders.start_write(svc, nid, CARD, **start)
        assert stuck.wait(10)
    left = FakeChat(responses=list(responses)[len(model.calls) :])
    again = Service(tmp_path, FakeModels(lambda: left), plan_guide=PLAN_GUIDE, check_chapter_end=False)
    [seen] = _jobs(again, nid)
    assert (seen["id"], seen["state"]) == (job["id"], "interrupted")
    go.set()
    assert svc.jobs.wait(job["id"], 10)
    return again, nid, seen


def _resume(svc, nid, job):
    row = write_chapter.resume_writing(svc, nid, job["id"])
    assert svc.jobs.wait(row["id"], 20)
    return store.read(svc.root, nid, row["id"])


def test_resuming_after_the_text_landed_only_finishes_the_update(tmp_path, monkeypatch):
    svc, nid, job = _kill_when(tmp_path, monkeypatch, "propose_for_chapter", CHAPTER, "概述", UPDATE)
    assert job["step"] == "after"
    done = _resume(svc, nid, job)
    assert (done["state"], done["label"], done["detail"]["wrote"]) == ("done", "补更新第 1 章", 1)
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert (chapter["body"], chapter["update_error"]) == ("第一段正文。\n\n第二段正文。", "")
    assert len(changes.read_changes(tmp_path, nid)) == 1  # 没有重写
    with pytest.raises(InvalidInput, match="没有可以接着写的"):
        _resume(svc, nid, done)


def test_resuming_a_run_finishes_the_landed_chapter_and_then_writes_the_rest(tmp_path, monkeypatch):
    replies = [CHAPTER, "概述", UPDATE, "# 二\n\n第二章。", "概述", UPDATE]
    svc, nid, job = _kill_when(tmp_path, monkeypatch, "_summarize", *replies, rest=True, planned=2)
    done = _resume(svc, nid, job)
    assert (done["state"], done["detail"]["wrote"], done["detail"]["total"]) == ("done", 2, 2)
    chapters = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert [(c["body"], c["update_error"]) for c in chapters] == [
        ("第一段正文。\n\n第二段正文。", ""),
        ("第二章。", ""),
    ]


def test_a_rewrite_that_never_got_a_word_leaves_the_old_chapter_alone_and_resumes_as_a_rewrite(tmp_path, monkeypatch):
    replies = ["# 新\n\n新的正文。", "新概述", UPDATE]
    svc, nid, job = _kill_when(tmp_path, monkeypatch, "stream_text", *replies, mode="rewrite", planned=0, idea="更紧")
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert (chapter["body"], chapter["status"], chapter["summary"]) == ("原来的正文。", "done", "旧概述")
    assert chapter["update_error"] == "模型没有回应"  # 原章没做完的更新照样能重试
    done = _resume(svc, nid, job)
    assert (done["state"], done["label"], done["detail"]["items"][0]["idea"]) == ("done", "重写第 1 章", "更紧")
    assert chapterstore.read_card_chapters(tmp_path, nid, CARD)[0]["body"] == "新的正文。"


def test_stopping_a_rewrite_before_the_first_word_keeps_its_pending_proposals(tmp_path, monkeypatch):
    svc, nid = _book(tmp_path, FakeChat(responses=[]), planned=0)
    chapter = builders.chapter(tmp_path, nid, CARD, "原来的正文。", "原")
    line = lines.create_line(tmp_path, nid, "旧案", "作用")["id"]
    lines.add_record(tmp_path, nid, line, "原来", chapter_id=chapter, state=lines.PENDING)
    monkeypatch.setattr(write_chapter, "stream_text", lambda *a, **k: (_ for _ in ()).throw(Stopped))
    assert builders.write(svc, nid, CARD, mode="rewrite", chapter_id=chapter).state == "stopped"
    assert len(lines.read_line(tmp_path, nid, line)["records"]) == 1


def test_resume_route_continues_a_half_written_chapter(tmp_path):
    svc, nid, model, job = _write_until_held(tmp_path, LONG, "接着写完。", "概述", UPDATE)
    builders.stop_card(svc, nid, CARD)
    assert svc.jobs.wait(job["id"], 10)
    half = chapterstore.read_card_chapters(tmp_path, nid, CARD)[0]["body"]
    client = TestClient(create_app(svc))
    started = client.post(f"/api/novels/{nid}/jobs/{job['id']}/resume").json()["job"]
    assert started["label"] == "续写第 1 章" and svc.jobs.wait(started["id"], 10)
    assert chapterstore.read_card_chapters(tmp_path, nid, CARD)[0]["body"] == half + "接着写完。"
    assert client.post(f"/api/novels/{nid}/jobs/{job['id']}/resume").status_code == 400  # 已经接过了
    model.release.set()


def test_a_chapter_that_failed_midway_leaves_a_partial_and_the_next_start_continues_it(tmp_path):
    class Flaky(FakeChat):
        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            for n, chunk in enumerate(super()._stream(messages, stop, run_manager, **kwargs)):
                if n == 6:
                    raise RuntimeError("网断了")
                yield chunk

    model = Flaky(responses=[LONG, "接着写完。", "概述", UPDATE, "# 二\n\n第二章。", "概述", UPDATE])
    svc, nid = _book(tmp_path, model)
    failed = builders.write(svc, nid, CARD, rest=True)
    assert failed.state == "failed" and "网断了" in failed.error and failed.detail["wrote"] == 0
    assert [c["partial"] for c in chapterstore.read_card_chapters(tmp_path, nid, CARD)] == [True]
    model.__class__ = FakeChat  # 网好了
    done = builders.write(svc, nid, CARD, rest=True)  # 接着来：和开始是同一个动作
    assert done.state == "done" and done.detail["wrote"] == 2
    assert [c["status"] for c in chapterstore.read_card_chapters(tmp_path, nid, CARD)] == ["done", "done"]
    assert len(changes.read_changes(tmp_path, nid)) == 3  # 写了一半、接着写完、第二章


# ---- 连续写几章 ----


def test_rest_writes_every_unwritten_chapter_and_stopping_keeps_the_finished_ones(tmp_path):
    model = FakeChat(responses=[CHAPTER, "概述一", UPDATE, "# 二\n\n第二章。", "概述二", UPDATE])
    svc, nid = _book(tmp_path, model)
    done = builders.write(svc, nid, CARD, rest=True)
    assert (done.state, done.job["label"], done.detail["wrote"], done.detail["total"]) == ("done", "连续写章", 2, 2)
    assert [d["position"] for d in done.detail["done"]] == [1, 2]
    assert done.steps == ["prepare", "writing", "after"] * 2

    gate = GateChat(responses=[CHAPTER, "概述", UPDATE, LONG], hold_at=6, from_call=3)  # 第二章写到一半时停住
    svc2, nid2 = _book(tmp_path / "二", gate)
    job = builders.start_write(svc2, nid2, CARD, rest=True)
    assert gate.reached.wait(10)
    builders.stop_card(svc2, nid2, CARD)
    assert svc2.jobs.wait(job["id"], 10)
    final = store.read(svc2.root, nid2, job["id"])
    assert (final["state"], final["detail"]["wrote"]) == ("stopped", 1)
    assert [c["status"] for c in chapterstore.read_card_chapters(svc2.root, nid2, CARD)][0] == "done"


def test_several_chapters_are_rewritten_in_the_given_order(tmp_path):
    model = FakeChat(responses=["# 新二\n\n新二。", "概述", UPDATE, "# 新一\n\n新一。", "概述", UPDATE])
    svc, nid = _book(tmp_path, model, planned=0)
    first = builders.chapter(tmp_path, nid, CARD, "旧一。", "一")
    second = builders.chapter(tmp_path, nid, CARD, "旧二。", "二")
    items = [{"mode": "rewrite", "chapter_id": second, "idea": "更紧"}, {"mode": "rewrite", "chapter_id": first}]
    done = builders.write(svc, nid, CARD, items=items)
    assert (done.state, done.job["label"], [i["chapter_id"] for i in done.detail["items"]]) == (
        "done",
        "重写第 2、1 章",
        [second, first],
    )
    assert [c["body"] for c in chapterstore.read_card_chapters(tmp_path, nid, CARD)] == ["新一。", "新二。"]
    with pytest.raises(InvalidInput, match="每一章都要给 chapter_id"):
        builders.start_write(svc, nid, CARD, items=[{"mode": "rewrite", "chapter_id": first}, {"mode": "new"}])


# ---- 事件流 ----


def test_feed_resumes_from_a_position_without_losing_or_repeating_events():
    feed = Feed()
    start, _ = feed.snapshot(lambda: None)
    for n in range(5):
        feed.publish("token", {"n": n})
    feed.close()
    everything = asyncio.run(_hear(feed, start))
    assert everything == feed.since(start)
    assert [data["n"] for _, _, data in everything] == [0, 1, 2, 3, 4]
    middle = everything[1][0]  # 收到第 2 个之后断线，带着它的位置重连
    assert [data["n"] for _, _, data in feed.since(middle)] == [2, 3, 4]
    assert feed.since(everything[-1][0]) == []


def test_feed_asks_for_a_fresh_read_when_the_position_cannot_be_continued():
    feed = Feed(keep=3)
    start, _ = feed.snapshot(lambda: None)
    for n in range(10):
        feed.publish("token", {"n": n})
    for stale in (
        start,
        "别的流-3",
        "乱写的",
        Feed().snapshot(lambda: None)[0],
    ):  # 落后太多、别的流的位置（软件重启过）
        [(position, name, data)] = asyncio.run(_hear(feed, stale))
        assert (name, data) == ("reset", {}) and position == feed.snapshot(lambda: None)[0]


def test_a_slow_listener_that_falls_behind_is_told_to_read_afresh():
    feed = Feed(keep=3)

    async def slow():
        feed.publish("token", {"n": 0})
        listener = feed.listen(f"{feed.snapshot(lambda: None)[0].split('-')[0]}-0")
        got = [await anext(listener)]
        for n in range(1, 10):
            feed.publish("token", {"n": n})
        return got + [event async for event in listener]

    assert [name for _, name, _ in asyncio.run(slow())] == ["token", "reset"]


def test_threads_taking_turns_to_read_never_leave_the_feed_locked():
    """服务器会换着线程取同一条流。谁取完都不能还拿着锁，否则这本书再也发不出事件。"""
    feed = Feed()
    start, _ = feed.snapshot(lambda: None)
    got = []
    for n in range(6):
        reader = threading.Thread(target=lambda: got.append(feed.since("旧的流-1" if len(got) % 2 else start)))
        reader.start()
        reader.join(5)
        writer = threading.Thread(target=feed.publish, args=("token", {"n": n}), daemon=True)
        writer.start()
        writer.join(5)
        assert not writer.is_alive()
    assert [[name for _, name, _ in events] for events in got[:4]] == [[], ["reset"], ["token"] * 2, ["reset"]]


def test_the_snapshot_and_the_events_after_its_cursor_add_up_to_the_whole_text(tmp_path):
    svc, nid, model, job = _write_until_held(tmp_path, LONG, "概述", UPDATE)
    _until(lambda: _jobs(svc, nid)[0].get("live", {}).get("text"))
    snapshot = svc.jobs.snapshot(nid)  # 一个页面这时才打开
    [seen] = snapshot["jobs"]
    assert seen["state"] == "running" and seen["live"]["title"] == "一个很长的章节标题"
    model.release.set()
    assert svc.jobs.wait(job["id"], 10)
    later = svc.jobs.feed(nid).since(snapshot["cursor"])
    text = seen["live"]["text"] + "".join(data["text"] for _, name, data in later if name == "token")
    [chapter] = chapterstore.read_card_chapters(tmp_path, nid, CARD)
    assert text == chapter["body"]  # 现状加上之后的逐字输出，正好是整章：不丢不重
    assert [data["state"] for _, name, data in later if name == "job"][-1] == "done"
    revs = [data["rev"] for _, name, data in later if name == "job"]
    assert revs == sorted(revs) and revs[0] > seen["rev"] - 1


def test_a_job_that_starts_while_the_page_reads_loses_no_text(tmp_path, monkeypatch):
    """读现状和取位置之间插进来一件刚开始的活：它输出的字要么在现状里，要么在位置之后的事件里。"""
    svc, nid = _book(tmp_path)
    feed, starting, spoke = svc.jobs.feed(nid), [], threading.Event()
    real = Feed.snapshot

    def work(job):
        job.live(text="")
        job.token("第一句。")
        spoke.set()

    def slow_snapshot(self, read):
        starting.append(threading.Thread(target=_start, args=(svc, nid, work)))
        starting[0].start()
        spoke.wait(0.3)  # 活要是能在这时开始，就让它先把字发出来
        return real(self, read)

    with monkeypatch.context() as patch:
        patch.setattr(Feed, "snapshot", slow_snapshot)
        snapshot = svc.jobs.snapshot(nid)
    starting[0].join(10)
    assert spoke.wait(10)
    seen = "".join(j.get("live", {}).get("text", "") for j in snapshot["jobs"])
    later = "".join(data["text"] for _, name, data in feed.since(snapshot["cursor"]) if name == "token")
    assert seen + later == "第一句。"


def test_two_pages_watching_the_same_book_get_the_same_events(tmp_path):
    svc, nid = _book(tmp_path, FakeChat(responses=[CHAPTER, "概述", UPDATE]))
    cursor = svc.jobs.snapshot(nid)["cursor"]

    async def watch():
        got = []
        async for event in svc.jobs.listen(nid, cursor):
            got.append(event)
            if event[1] == "job" and event[2]["state"] == "done":
                return got

    async def two_pages():
        writing = asyncio.to_thread(builders.write, svc, nid, CARD)
        *pages, done = await asyncio.wait_for(asyncio.gather(watch(), watch(), writing), 20)
        assert done.state == "done"
        return pages

    pages = asyncio.run(two_pages())
    assert pages[0] == pages[1] and [name for _, name, _ in pages[0]].count("token") == 3


def test_a_listener_that_goes_away_does_not_disturb_the_job(tmp_path):
    svc, nid, model, job = _write_until_held(tmp_path, LONG, "概述", UPDATE)

    async def leave():
        listening = asyncio.create_task(_hear(svc.jobs.feed(nid), None))
        await asyncio.sleep(0.01)
        listening.cancel()  # 页面关了

    asyncio.run(leave())
    model.release.set()
    assert svc.jobs.wait(job["id"], 10)
    assert store.read(tmp_path, nid, job["id"])["state"] == "done"


# ---- 路由 ----


def _sse(text):
    """SSE 响应读成 [(id, 事件名, 数据)]。"""
    events, event = [], {}
    for line in text.splitlines():
        if line.startswith(("id: ", "event: ", "data: ")):
            key, value = line.split(": ", 1)
            event[key] = value
        elif not line and "data" in event:
            events.append((event.get("id"), event.get("event"), json.loads(event["data"])))
            event = {}
    return events


def test_events_route_replays_from_the_cursor_and_from_last_event_id(tmp_path):
    svc, nid = _book(tmp_path, FakeChat(responses=[CHAPTER, "概述", UPDATE]))
    client = TestClient(create_app(svc))
    cursor = client.get(f"/api/novels/{nid}/jobs").json()["cursor"]
    started = client.post(f"/api/novels/{nid}/cards/{CARD}/chapters/write", json={"items": [{"mode": "new"}]})
    assert svc.jobs.wait(started.json()["job"]["id"], 10)
    svc.jobs.close_streams()  # 让流读完攒着的就结束，测试才收得了尾
    response = client.get(f"/api/novels/{nid}/events", params={"after": cursor})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    events = _sse(response.text)
    assert [name for _, name, _ in events].count("token") == 3 and events[-1][2]["state"] == "done"
    assert "".join(d["text"] for _, name, d in events if name == "token") == "第一段正文。\n\n第二段正文。"
    resumed = client.get(f"/api/novels/{nid}/events", headers={"Last-Event-ID": events[2][0]})
    assert _sse(resumed.text) == events[3:]  # 断线重连：从最后收到的那个之后接着给
    stale = _sse(client.get(f"/api/novels/{nid}/events", params={"after": "别的流-1"}).text)
    assert [name for _, name, _ in stale] == ["reset"]
    assert client.get(f"/api/novels/{'0' * 32}/events").status_code == 404
    assert client.get(f"/api/novels/{'0' * 32}/jobs").status_code == 404


def test_many_open_event_streams_do_not_hold_up_other_requests(tmp_path):
    svc, nid = _book(tmp_path)
    server = uvicorn.Server(uvicorn.Config(create_app(svc), host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _until(lambda: server.started)
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/api/novels/{nid}"
    limits = httpx.Limits(max_connections=100)
    with httpx.Client(limits=limits, timeout=10, trust_env=False) as client, ExitStack() as pages:
        for _ in range(45):  # 服务器一共 40 个线程
            pages.enter_context(client.stream("GET", url + "/events"))
        assert client.get(url + "/jobs").status_code == 200
        svc.jobs.close_streams()
    server.should_exit = True
    thread.join(10)
    assert not thread.is_alive()


def test_dismiss_route_drops_a_finished_job_but_not_a_running_one(tmp_path):
    svc, nid, model, job = _write_until_held(tmp_path, LONG)
    client = TestClient(create_app(svc))
    assert client.delete(f"/api/novels/{nid}/jobs/{job['id']}").json() == {"ok": True}
    assert [j["state"] for j in _jobs(svc, nid)] == ["running"]
    builders.stop_card(svc, nid, CARD)
    assert svc.jobs.wait(job["id"], 10)
    assert client.delete(f"/api/novels/{nid}/jobs/{job['id']}").json() == {"ok": True}
    assert _jobs(svc, nid) == []
    assert client.delete(f"/api/novels/{nid}/jobs/{job['id']}").json() == {"ok": True}  # 已经没了也不报错
    model.release.set()


def test_closing_the_app_marks_running_jobs_interrupted(tmp_path):
    svc, nid, _, job = _write_until_held(tmp_path, LONG)
    with TestClient(create_app(svc)):
        pass  # 应用退出
    assert store.read(tmp_path, nid, job["id"])["state"] == "interrupted"


def test_the_exit_signal_closes_the_event_streams_first_and_then_goes_to_the_old_handler(tmp_path):
    svc, nid = _book(tmp_path)
    seen = []
    before = signal.signal(signal.SIGINT, lambda number, frame: seen.append(number))
    try:

        async def server():
            restore = close_streams_on_exit(svc.jobs, asyncio.get_running_loop())
            listening = asyncio.create_task(_hear(svc.jobs.feed(nid), None))
            await asyncio.sleep(0.01)
            signal.raise_signal(signal.SIGINT)
            assert seen == [signal.SIGINT]
            assert await asyncio.wait_for(listening, 5) == []  # 流关了，听的人马上结束，服务器退得出去
            restore()

        asyncio.run(server())
        signal.raise_signal(signal.SIGINT)
        assert seen == [signal.SIGINT] * 2  # 恢复之后还是原来的处理
    finally:
        signal.signal(signal.SIGINT, before)
