import threading
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from conftest import CHAPTER, OK, FakeChat, make_service
from novel_platform import storage
from novel_platform.chapter_graph import build_chapter_graph, start_input
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.service import Service

APPROVE_ALL = {"action": "approve", "accepted": [0, 1]}
APPROVE_NONE = {"action": "approve"}
DISCARD = {"action": "discard"}
CONFLICT = '{"results":[{"id":1,"verdict":"conflict","quote":"师父李白"}]}'
BOTH_OK = '{"results":[{"id":1,"verdict":"ok"},{"id":2,"verdict":"ok"}]}'  # 第一章两条事实都已确认
CHAPTER_V2 = CHAPTER.replace("初入山门", "再入山门").replace("见到了陈玄", "见到了李白")
CHAPTER_V3 = CHAPTER.replace("初入山门", "三入山门")


def revise(feedback="再短一点"):
    return {"action": "revise", "feedback": feedback}


def new_novel(svc, **sections):
    nid = storage.create(svc.root, "测试")
    with storage.novel(svc.root, nid) as db:
        for k, v in sections.items():
            storage.set_section(db, k, v)
    return nid


def add_confirmed_fact(tmp_path, nid, text="师父是陈玄"):
    with storage.novel(tmp_path, nid) as db:
        storage.add_fact(db, 0, text, confirmed=True)


def stored(tmp_path, nid):
    """(章节列表, 事实列表)"""
    with storage.novel(tmp_path, nid) as db:
        return storage.list_chapters(db), storage.snapshot(db)["facts"]


def checkpoint_rows(tmp_path, nid):
    with storage.checkpoints(tmp_path, nid) as cp:
        return cp.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]


# ---- 每一章都暂停，由用户决定 ----


def test_generate_always_pauses_and_saves_nothing(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc, setting="青云山修仙界", characters="林风：少年")

    r = svc.generate_chapter(nid)

    assert r["pending"] and "saved" not in r and r["revision"] == 0
    assert r["draft"]["title"] == "初入山门" and r["draft"]["new_facts"] == ["林风拜入青云山", "陈玄收林风为徒"]
    assert r["verdicts"] == [] and r["checked_facts"] == []  # 没有已确认事实：不调用检查模型
    assert len(fake.calls) == 1
    assert "青云山修仙界" in fake.calls[0][1] and "林风：少年" in fake.calls[0][1]  # 设定和主要人物进了模型输入
    assert stored(tmp_path, nid) == ([], [])  # interrupt 之前没有任何写库


def test_approve_saves_chapter_and_only_chosen_facts_are_confirmed(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    svc.generate_chapter(nid)

    done = svc.review_chapter(nid, {"action": "approve", "accepted": [1]})

    assert done["saved"] and done["chapter"]["no"] == 1 and done["chapter"]["title"] == "初入山门"
    chapters, facts = stored(tmp_path, nid)
    assert len(chapters) == 1  # 节点重跑没有重复存
    assert [(f["text"], f["confirmed"]) for f in facts] == [("林风拜入青云山", False), ("陈玄收林风为徒", True)]


def test_approve_without_accepted_leaves_all_facts_unconfirmed(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    assert svc.review_chapter(nid, APPROVE_NONE)["saved"]
    assert not any(f["confirmed"] for f in stored(tmp_path, nid)[1])


def test_second_chapter_sees_only_confirmed_facts(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER, CHAPTER, OK % 1])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    svc.review_chapter(nid, {"action": "approve", "accepted": [0]})

    r = svc.generate_chapter(nid)

    write_prompt = fake.calls[1][1]
    assert "林风拜入青云山" in write_prompt and "陈玄收林风为徒" not in write_prompt
    assert [f["text"] for f in r["checked_facts"]] == ["林风拜入青云山"]
    assert svc.review_chapter(nid, APPROVE_NONE)["chapter"]["no"] == 2


def test_conflict_also_pauses_and_user_can_still_approve(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER, CONFLICT])
    nid = new_novel(svc)
    add_confirmed_fact(tmp_path, nid)

    r = svc.generate_chapter(nid)

    assert r["pending"]
    assert r["verdicts"] == [{"fact_id": 1, "verdict": "conflict", "quote": "师父李白"}]
    assert [(f["id"], f["text"]) for f in r["checked_facts"]] == [(1, "师父是陈玄")]  # 并排显示事实原文用
    assert stored(tmp_path, nid)[0] == []

    assert svc.review_chapter(nid, APPROVE_NONE)["saved"]  # 系统只提醒，最终决定权在用户
    assert len(stored(tmp_path, nid)[0]) == 1


def test_checker_format_error_is_retried_once(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER, "不是json", OK % 1])
    nid = new_novel(svc)
    add_confirmed_fact(tmp_path, nid)
    assert svc.generate_chapter(nid)["pending"]
    assert len(fake.calls) == 3


def test_writer_format_error_is_retried_once(tmp_path):
    # 真 DeepSeek 曾漏写【正文】标签：写章和检查一样，格式不对重试一次
    svc, fake = make_service(tmp_path, ["【标题】T\n直接写了正文，没有正文标签", CHAPTER])
    assert svc.generate_chapter(new_novel(svc))["pending"]
    assert len(fake.calls) == 2


def test_malformed_chapter_raises_and_saves_nothing(tmp_path):
    svc, _ = make_service(tmp_path, ["我不按格式输出", "我不按格式输出"])
    nid = new_novel(svc)
    with pytest.raises(AgentOutputError):
        svc.generate_chapter(nid)
    assert stored(tmp_path, nid)[0] == []


def test_model_failure_is_llm_error(tmp_path):
    svc, _ = make_service(tmp_path, [])
    with pytest.raises(LLMError):
        svc.generate_chapter(new_novel(svc))


# ---- 不同意：带意见重新写 ----


def test_revise_rewrites_with_previous_draft_and_feedback_and_can_repeat(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER, CHAPTER_V2, CHAPTER_V3])
    nid = new_novel(svc)
    svc.generate_chapter(nid)

    r2 = svc.review_chapter(nid, revise("不要出现李白"))
    assert r2["pending"] and r2["revision"] == 1 and r2["draft"]["title"] == "再入山门"
    rewrite_input = fake.calls[1][1]
    assert "## 上一版草稿" in rewrite_input and "初入山门" in rewrite_input and "林风走进青云山" in rewrite_input
    assert "## 作者的修改意见\n不要出现李白" in rewrite_input
    assert "上一版草稿" not in fake.calls[0][1]

    r3 = svc.review_chapter(nid, revise("  更紧凑  "))
    assert r3["pending"] and r3["revision"] == 2 and r3["draft"]["title"] == "三入山门"
    third_input = fake.calls[2][1]
    assert "再入山门" in third_input and "初入山门" not in third_input  # 给模型看的是最近一版
    assert "## 作者的修改意见\n更紧凑" in third_input and "不要出现李白" not in third_input
    assert stored(tmp_path, nid) == ([], [])  # 重写不存任何东西

    done = svc.review_chapter(nid, APPROVE_ALL)
    chapters, facts = stored(tmp_path, nid)
    assert done["chapter"]["title"] == "三入山门" and [c["no"] for c in chapters] == [1]  # 最终只存一章
    assert len(facts) == 2


def test_revise_runs_the_check_again(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER, CONFLICT, CHAPTER_V2, OK % 1])
    nid = new_novel(svc)
    add_confirmed_fact(tmp_path, nid)
    first = svc.generate_chapter(nid)
    second = svc.review_chapter(nid, revise("改掉冲突"))
    assert first["verdicts"][0]["verdict"] == "conflict" and second["verdicts"][0]["verdict"] == "ok"
    assert len(fake.calls) == 4


def test_failed_rewrite_loses_the_pending_draft_but_not_the_ability_to_retry(tmp_path):
    # 已知取舍：重写时模型报错，流程停在失败节点，待审阅的章不再存在（修改意见由前端留在输入框里）。
    svc, _ = make_service(tmp_path, [CHAPTER, "坏", "坏", CHAPTER_V2])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    with pytest.raises(AgentOutputError):
        svc.review_chapter(nid, revise())
    assert svc.pending_chapter(nid) == {"pending": False}
    assert stored(tmp_path, nid) == ([], [])
    assert svc.generate_chapter(nid)["pending"]


# ---- 放弃 ----


def test_discard_stores_nothing_and_generation_can_restart(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER, CHAPTER_V2])
    nid = new_novel(svc)
    svc.generate_chapter(nid)

    assert svc.review_chapter(nid, DISCARD) == {"discarded": True}

    assert stored(tmp_path, nid) == ([], [])
    assert svc.pending_chapter(nid) == {"pending": False}
    r = svc.generate_chapter(nid)
    assert r["pending"] and r["draft"]["title"] == "再入山门" and r["revision"] == 0


# ---- 待审阅的唯一性与 400 ----


def test_cannot_start_over_while_pending_nor_review_without_pending(tmp_path):
    svc, fake = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    for d in (APPROVE_NONE, revise(), DISCARD):
        with pytest.raises(InvalidInput):
            svc.review_chapter(nid, d)
    svc.generate_chapter(nid)
    with pytest.raises(InvalidInput):
        svc.generate_chapter(nid)  # 不能悄悄丢掉待审阅的那一章
    assert len(fake.calls) == 1
    svc.review_chapter(nid, DISCARD)
    with pytest.raises(InvalidInput):
        svc.review_chapter(nid, DISCARD)  # 已经处理完了


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "yes"}, {"action": None}, {"action": ["approve"]}, {},
        {"action": "revise"}, {"action": "revise", "feedback": ""}, {"action": "revise", "feedback": " \n\t"},
        {"action": "revise", "feedback": 5},
        {"action": "approve", "accepted": [5]}, {"action": "approve", "accepted": [-1]},
        {"action": "approve", "accepted": [True]}, {"action": "approve", "accepted": "0"},
        {"action": "discard", "feedback": "x"}, {"action": "approve", "feedback": "x"},
        {"action": "revise", "feedback": "x", "accepted": []},
    ],
)
def test_invalid_decision_is_rejected_before_resume_and_valid_one_still_works(tmp_path, bad):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    with pytest.raises(InvalidInput):
        svc.review_chapter(nid, bad)
    assert svc.pending_chapter(nid)["pending"]  # 坏值没有污染断点
    assert svc.review_chapter(nid, APPROVE_ALL)["saved"]


def test_non_dict_decision_is_rejected(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    for bad in ("approve", ["approve"], None):
        with pytest.raises(InvalidInput):
            svc.review_chapter(nid, bad)
    assert svc.review_chapter(nid, DISCARD) == {"discarded": True}


# ---- 断点：重启后恢复 / 暂停时保留 / 结束后清理 ----


def test_pending_survives_process_restart(tmp_path):
    svc1, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc1)
    first = svc1.generate_chapter(nid)

    # "重启"：全新的 Service 和模型，什么都不共享，只有磁盘上的 checkpoints.db
    svc2, fake2 = make_service(tmp_path, [])
    assert svc2.pending_chapter(nid) == first
    assert fake2.calls == []  # 查询不调用模型
    done = svc2.review_chapter(nid, {"action": "approve", "accepted": [0]})
    assert done["saved"] and fake2.calls == []  # 恢复不重新调用模型


def test_revise_after_process_restart(tmp_path):
    svc1, _ = make_service(tmp_path, [CHAPTER])
    nid = new_novel(svc1)
    svc1.generate_chapter(nid)
    svc2, fake2 = make_service(tmp_path, [CHAPTER_V2])
    assert svc2.review_chapter(nid, revise())["draft"]["title"] == "再入山门"
    assert "初入山门" in fake2.calls[0][1]  # 上一版草稿也在断点里


def test_pending_chapter_is_false_for_fresh_novel_and_failed_run(tmp_path):
    svc, _ = make_service(tmp_path, ["坏", "坏"])
    nid = new_novel(svc)
    assert svc.pending_chapter(nid) == {"pending": False}
    with pytest.raises(AgentOutputError):
        svc.generate_chapter(nid)
    assert svc.pending_chapter(nid) == {"pending": False}  # 失败残留不算待审阅


def test_checkpoints_kept_while_paused_and_cleaned_when_finished(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER, CHAPTER_V2, CHAPTER])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    assert checkpoint_rows(tmp_path, nid) > 0  # 暂停中：断点必须在
    svc.review_chapter(nid, revise())
    assert checkpoint_rows(tmp_path, nid) > 0  # 重写后再次暂停：仍在
    svc.review_chapter(nid, APPROVE_NONE)
    assert checkpoint_rows(tmp_path, nid) == 0  # 存完：不再堆积

    svc.generate_chapter(nid)
    assert checkpoint_rows(tmp_path, nid) > 0
    svc.review_chapter(nid, DISCARD)
    assert checkpoint_rows(tmp_path, nid) == 0  # 放弃也清


def test_failed_run_does_not_block_next_generate(tmp_path):
    svc, _ = make_service(tmp_path, ["坏", "坏", CHAPTER])
    nid = new_novel(svc)
    with pytest.raises(AgentOutputError):
        svc.generate_chapter(nid)
    with pytest.raises(InvalidInput):  # 失败残留不是"待审阅"：review 是 400 而不是 500
        svc.review_chapter(nid, APPROVE_NONE)
    assert svc.generate_chapter(nid)["pending"]


def test_failed_run_after_finished_chapter_does_not_block_either(tmp_path):
    svc, _ = make_service(tmp_path, [CHAPTER, "坏", "坏", CHAPTER, BOTH_OK])
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    svc.review_chapter(nid, APPROVE_ALL)
    with pytest.raises(AgentOutputError):
        svc.generate_chapter(nid)
    svc.generate_chapter(nid)
    assert svc.review_chapter(nid, APPROVE_NONE)["chapter"]["no"] == 2


def test_run_state_is_reset_even_if_thread_state_survives(tmp_path):
    # 断点不被清理（失败残留、中途放弃的流程）时，同一 thread 的通道会带着上一次的值：直接复现这种情况。
    fake = FakeChat(responses=[CHAPTER, CHAPTER_V2, CHAPTER_V3])
    nid = storage.create(tmp_path, "测试")
    cfg = {"configurable": {"thread_id": nid}}
    with storage.novel(tmp_path, nid) as db:
        graph = build_chapter_graph(db, lambda: fake, InMemorySaver())
        graph.invoke(start_input(nid, "旧要求"), cfg)
        graph.invoke(Command(resume=revise("旧意见")), cfg)  # 第二版待审阅，带着上一版草稿和旧意见
        out = graph.invoke(start_input(nid, ""), cfg)  # 全新运行
        payload = out["__interrupt__"][0].value
    new_input = fake.calls[2][1]
    assert "上一版草稿" not in new_input and "旧意见" not in new_input and "旧要求" not in new_input
    assert payload["revision"] == 0 and payload["draft"]["title"] == "三入山门"


# ---- 并发：同一本小说串行 ----


class Slow(FakeChat):
    def _call(self, *a, **kw):
        time.sleep(0.05)
        return super()._call(*a, **kw)


def run_in_threads(*fns):
    results = [None] * len(fns)

    def runner(i, fn):
        try:
            results[i] = fn()
        except InvalidInput as exc:
            results[i] = exc

    threads = [threading.Thread(target=runner, args=(i, fn)) for i, fn in enumerate(fns)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return results


def test_concurrent_generate_on_same_novel_is_serialized(tmp_path):
    fake = Slow(responses=[CHAPTER, CHAPTER])
    svc = Service(tmp_path, lambda: fake)
    nid = new_novel(svc)
    results = run_in_threads(lambda: svc.generate_chapter(nid), lambda: svc.generate_chapter(nid))
    # 没有锁的话两个线程都会看到"没有待审阅"，各调一次模型
    assert sum(isinstance(r, InvalidInput) for r in results) == 1 and len(fake.calls) == 1


def test_concurrent_review_on_same_novel_saves_once(tmp_path):
    fake = Slow(responses=[CHAPTER])
    svc = Service(tmp_path, lambda: fake)
    nid = new_novel(svc)
    svc.generate_chapter(nid)
    results = run_in_threads(lambda: svc.review_chapter(nid, APPROVE_ALL), lambda: svc.review_chapter(nid, APPROVE_ALL))
    assert sum(isinstance(r, InvalidInput) for r in results) == 1
    assert [c["no"] for c in stored(tmp_path, nid)[0]] == [1]
