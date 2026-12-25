"""开书流程在 Service 里的部分：start / pending / reply 的校验与全流程。图本身的行为在 test_flow_graph。"""

import json
import threading
from pathlib import Path

import pytest
from conftest import FakeChat
from test_flow_graph import CAST_GUIDE, DRAFT, DRAFT_SKIP_2, ENTRY, FOLLOW, GUIDE, SAVE, answer

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import changes, docs, plan, refs, state, undo

DOC_S1 = "【总纲】\n总纲全文"
DOC_CAST = "【主角派系】\n主角这一边\n【敌对派系】\n反派那一边"
ANSWER_GENRE = answer("genre", "玄幻")
ANSWER_IDEA = answer("idea", "主角入山")
WORLD = "world"


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


def make(tmp_path, responses=(), guide=GUIDE):
    fake = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: fake, guide)
    return svc, svc.create_novel("书"), fake


def ref(svc, nid, name):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def test_world_single_step_start_reply_done_with_next(tmp_path):
    svc, nid, fake = make(tmp_path, [DRAFT, DOC_S1])
    out = svc.start_flow(nid, ["s1"])
    assert out["pending"] and out["kind"] == "question" and out["scope"] == "world" and out["task"] == "s1"
    assert fake.calls == []
    assert svc.pending_flow(nid) == out

    review = svc.reply_flow(nid, ANSWER_GENRE)
    assert review["pending"] and review["kind"] == "review" and review["docs"][0]["name"] == "总纲"
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == ""  # 看稿时还没写进库
    done = svc.reply_flow(nid, SAVE)
    assert done["done"] is True and done["discarded"] is False
    assert [r["ref"] for r in done["results"]] == [ref(svc, nid, "总纲")]
    assert done["next"]["text"] == "该立这一卷的卷纲了"  # GUIDE 只有一站，写完就全覆盖，接着是卷纲
    assert done["next"]["primary"]["target"] == f"#/n/{nid}/volume/{plan.first_volume(tmp_path, nid)}"
    assert svc.pending_flow(nid) == {"pending": False}  # 断点已清
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == "总纲全文"


def test_pending_world_flow_is_void_when_its_step_is_already_done(tmp_path):
    svc, nid, _ = make(tmp_path)
    out = svc.start_flow(nid, ["s1"])
    assert svc.pending_flow(nid) == out  # 对应站没补完：有效
    state.mark_world_done(tmp_path, nid, "s1")  # 比如迁移时按已有内容标成了完成
    assert svc.pending_flow(nid) == {"pending": False}  # 遗留的：当它不存在
    again = svc.start_flow(nid, ["s1"], idea="重来")  # 遗留的断点不拦新的启动
    assert again["pending"] and again["task"] == "s1" and again["asked"] == out["asked"]


def test_world_two_step_queue_and_partial_run_gets_overview_next(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, ENTRY, DRAFT, DOC_CAST], guide=CAST_GUIDE)
    out = svc.start_flow(nid, ["s1", "cast"], idea="想法")
    assert [t["id"] for t in out["tasks"]] == ["s1", "cast"]
    svc.reply_flow(nid, ANSWER_IDEA)
    out = svc.reply_flow(nid, SAVE)
    assert out["pending"] and out["task"] == "cast" and out["index"] == 1
    svc.reply_flow(nid, ANSWER_IDEA)
    done = svc.reply_flow(nid, SAVE)
    assert [r["ref"] for r in done["results"]] == [
        ref(svc, nid, "总纲"),
        ref(svc, nid, "主角派系"),
        ref(svc, nid, "敌对派系"),
    ]
    assert done["next"]["text"] == "该立这一卷的卷纲了"

    svc2, nid2, _ = make(tmp_path / "b", [DRAFT, DOC_S1], guide=CAST_GUIDE)
    svc2.start_flow(nid2, ["s1"])
    svc2.reply_flow(nid2, ANSWER_IDEA)
    done = svc2.reply_flow(nid2, SAVE)  # 只做了第一站：不算世界观补完
    assert done["next"]["text"] == "补完世界观的下一步：角色"
    assert done["next"]["primary"]["target"] == f"#/n/{nid2}/node/world"


REAL_GUIDE = parse_guide(
    (Path(__file__).resolve().parents[1] / "src/novel_platform/prompts/worldbuild_guide.json").read_text(
        encoding="utf-8"
    )
)


UNASSIGNED_DRAFT = "【未分配】\n## 罗兰\n标签：主角\n\n商人\n\n## 魔王\n标签：反派\n\n暗处的人"


def test_real_guide_cast_step_fills_only_the_fixed_unassigned_faction(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT_SKIP_2, UNASSIGNED_DRAFT], guide=REAL_GUIDE)
    svc.start_flow(nid, ["cast"])
    svc.reply_flow(nid, ANSWER_IDEA)
    done = svc.reply_flow(nid, SAVE)
    assert [r["ref"] for r in done["results"]] == [ref(svc, nid, "未分配")]
    factions = [d for d in docs.list_docs(svc.root, nid, svc.categories) if d["kind"] == docs.FACTION]
    assert [f["name"] for f in factions] == ["未分配"]
    assert [p["name"] for p in factions[0]["people"]] == ["罗兰", "魔王"]


def test_real_guide_draft_with_an_intro_for_unassigned_is_asked_again(tmp_path):
    bad = "【未分配】\n这个派系是主角这一边。\n\n## 罗兰\n标签：主角\n\n商人"
    svc, nid, fake = make(tmp_path, [DRAFT_SKIP_2, bad, UNASSIGNED_DRAFT], guide=REAL_GUIDE)
    svc.start_flow(nid, ["cast"])
    svc.reply_flow(nid, ANSWER_IDEA)
    done = svc.reply_flow(nid, SAVE)
    assert done["done"] and len(done["results"]) == 1
    assert len(fake.calls) == 3  # 回应一次，起草两次


def test_discard_returns_overview_next_and_clears_checkpoint(tmp_path):
    svc, nid, _ = make(tmp_path)
    svc.start_flow(nid, ["s1"])
    done = svc.reply_flow(nid, {"action": "discard"})
    assert done["done"] and done["discarded"] is True and done["results"] == []
    assert done["next"]["primary"]["action"] == "goto" and "补完世界观" in done["next"]["text"]
    assert svc.pending_flow(nid) == {"pending": False}
    assert svc.start_flow(nid, ["s1"])["pending"]  # 放弃后可以重新开始


def test_rest_auto_in_world_skips_questions(tmp_path):
    svc, nid, fake = make(tmp_path, [DOC_S1])
    svc.start_flow(nid, ["s1"])
    svc.reply_flow(nid, {"action": "rest_auto"})
    done = svc.reply_flow(nid, SAVE)
    assert done["done"] and len(fake.calls) == 1


def test_start_with_skip_questions(tmp_path):
    svc, nid, fake = make(tmp_path, [DOC_S1])
    assert svc.start_flow(nid, ["s1"], skip_questions=True)["kind"] == "review"
    done = svc.reply_flow(nid, SAVE)
    assert done["done"] and len(fake.calls) == 1


def test_other_novel_is_independent(tmp_path):
    svc, nid, _ = make(tmp_path)
    nid2 = svc.create_novel("乙")
    svc.start_flow(nid, ["s1"])
    assert svc.pending_flow(nid2) == {"pending": False}
    assert svc.start_flow(nid2, ["s1"])["pending"]


@pytest.mark.parametrize(
    "queue",
    [[], ["nope"], ["s1", "nope"]],
)
def test_start_bad_queue_is_400_and_leaves_nothing(tmp_path, queue):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput):
        svc.start_flow(nid, queue)
    assert svc.pending_flow(nid) == {"pending": False}


def test_start_twice_is_400_and_keeps_first_pause(tmp_path):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, ["s1"])
    with pytest.raises(InvalidInput, match="正在进行"):
        svc.start_flow(nid, ["s1"])
    assert svc.pending_flow(nid) == first


def test_missing_and_invalid_novel(tmp_path):
    svc, _, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.start_flow("0" * 32, ["s1"])
    with pytest.raises(NotFound):
        svc.pending_flow("0" * 32)
    with pytest.raises(NotFound):
        svc.reply_flow("0" * 32, {"action": "skip"})
    with pytest.raises(InvalidInput):
        svc.pending_flow("NOT-VALID")
    assert not svc._flow_locks  # 不存在的书不往锁字典里塞东西


def test_reply_without_pending_is_400(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput, match="没有进行中的流程"):
        svc.reply_flow(nid, {"action": "skip"})


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "approve"},  # 审阅类动作已删
        {"action": "goto", "step": "s1"},
        {"action": "answer"},
        {"action": "skip", "x": 1},
        {"action": "retry"},  # 形状对，但问题卡暂停不允许
        {"action": "back_round"},  # 第一轮没有上一轮
        {"action": "answer", "answers": {"nope": {"text": "x"}}},  # 不是现在这个问题
        {"action": "answer", "answers": {"genre": {"choices": ["科幻"], "text": ""}}},  # 没有选项了
        {"action": "save"},  # 形状对，但还没起草
        {"action": "revise", "text": "改"},
        "skip",
        None,
    ],
)
def test_bad_reply_is_400_and_keeps_pause(tmp_path, reply):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, ["s1"])
    with pytest.raises(InvalidInput):
        svc.reply_flow(nid, reply)
    assert svc.pending_flow(nid) == first


def test_back_round_needs_can_back(tmp_path):
    svc, nid, _ = make(tmp_path, [FOLLOW])
    first = svc.start_flow(nid, ["s1"])
    with pytest.raises(InvalidInput, match="没有上一个问题"):
        svc.reply_flow(nid, {"action": "back_round"})
    second = svc.reply_flow(nid, ANSWER_GENRE)
    assert (second["asked"], second["followups"], second["can_back"]) == (1, 1, True)
    back = svc.reply_flow(nid, {"action": "back_round"})
    assert back == first  # 退回到一模一样的第 1 题


def test_error_pause_allows_retry_back_discard_skip_step_only(tmp_path):
    svc, nid, fake = make(tmp_path, [])  # 没有预设回复：回应调模型就出错
    svc.start_flow(nid, ["s1"])
    err = svc.reply_flow(nid, ANSWER_GENRE)
    assert err["kind"] == "error" and err["can_back"] is True
    for bad in (ANSWER_GENRE, {"action": "skip"}, {"action": "rest_auto"}, SAVE):
        with pytest.raises(InvalidInput, match="现在只能回复"):
            svc.reply_flow(nid, bad)
    assert svc.pending_flow(nid) == err

    fake.refill(DRAFT, DOC_S1)
    assert svc.reply_flow(nid, {"action": "retry"})["kind"] == "review"
    done = svc.reply_flow(nid, SAVE)
    assert done["done"] and [r["ref"] for r in done["results"]] == [ref(svc, nid, "总纲")]


def test_review_pause_allows_save_revise_skip_step_only_and_limits_revisions(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, DOC_S1, DOC_S1])
    svc.start_flow(nid, ["s1"])
    review = svc.reply_flow(nid, ANSWER_GENRE)
    assert review["kind"] == "review" and review["can_revise"] is True
    for bad in (ANSWER_GENRE, {"action": "skip"}, {"action": "retry"}, {"action": "back_round"}, {"action": "discard"}):
        with pytest.raises(InvalidInput, match="现在只能回复"):
            svc.reply_flow(nid, bad)
    with pytest.raises(InvalidInput):
        svc.reply_flow(nid, {"action": "revise", "text": "  "})
    svc.reply_flow(nid, {"action": "revise", "text": "再强一点"})
    last = svc.reply_flow(nid, {"action": "revise", "text": "再强一点"})
    assert last["can_revise"] is False  # max_rounds 默认 2
    with pytest.raises(InvalidInput, match="次数已经用完"):
        svc.reply_flow(nid, {"action": "revise", "text": "还要改"})
    assert svc.pending_flow(nid) == last


def test_skip_step_marks_it_done_without_calling_the_model(tmp_path):
    svc, nid, fake = make(tmp_path)
    svc.start_flow(nid, ["s1"])
    done = svc.reply_flow(nid, {"action": "skip_step"})
    assert done["done"] and fake.calls == [] and state.world_done(tmp_path, nid) == ["s1"]


def test_error_pause_without_history_cannot_back_round(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    err = svc.start_flow(nid, ["s1"], skip_questions=True)  # 不问直接起草，起草失败
    assert err["kind"] == "error" and err["can_back"] is False
    with pytest.raises(InvalidInput, match="没有上一个问题"):
        svc.reply_flow(nid, {"action": "back_round"})
    assert svc.reply_flow(nid, {"action": "discard"})["discarded"] is True


def test_question_pause_with_followup_survives_restart(tmp_path):
    svc1, nid, _ = make(tmp_path, [FOLLOW])
    svc1.start_flow(nid, ["s1"])
    first = svc1.reply_flow(nid, ANSWER_GENRE)
    assert first["kind"] == "question" and first["question_id"] == "followup" and first["followups"] == 1

    fake2 = FakeChat(responses=[DRAFT, DOC_S1])
    svc2 = Service(tmp_path, lambda: fake2, GUIDE)  # 新进程：只共享磁盘
    assert svc2.pending_flow(nid) == first
    assert fake2.calls == []  # 查询不调用模型
    assert svc2.reply_flow(nid, answer("followup", "再补一点"))["kind"] == "review"
    done = svc2.reply_flow(nid, SAVE)
    assert done["done"] and docs.find_by_name(tmp_path, nid, "总纲", svc2.categories)["text"] == "总纲全文"


def test_reply_for_an_outdated_pause_is_rejected(tmp_path):
    svc, nid, _ = make(tmp_path, [FOLLOW])
    svc.start_flow(nid, ["s1"])
    svc.reply_flow(nid, ANSWER_GENRE)  # 现在停在 asked=1、followups=1
    with pytest.raises(InvalidInput, match="已经过时"):
        svc.reply_flow(nid, {**answer("followup", "x"), "task": "s1", "asked": 1, "followups": 0})
    ok = svc.reply_flow(nid, {**answer("followup", "x"), "task": "s1", "asked": 1, "followups": 1})
    assert ok["pending"]  # 对得上的回复照常处理（这里没有预设回复，所以停在出错暂停）


def test_error_pause_survives_restart_and_retry_continues(tmp_path):
    svc1, nid, _ = make(tmp_path, [])
    svc1.start_flow(nid, ["s1"])
    err = svc1.reply_flow(nid, ANSWER_GENRE)
    assert err["kind"] == "error"

    fake2 = FakeChat(responses=[DRAFT, DOC_S1])
    svc2 = Service(tmp_path, lambda: fake2, GUIDE)
    assert svc2.pending_flow(nid) == err
    assert svc2.reply_flow(nid, {"action": "retry"})["kind"] == "review"
    assert svc2.reply_flow(nid, SAVE)["done"] is True


def test_author_edit_during_pause_shows_up_in_the_draft_input(tmp_path):
    svc, nid, fake = make(tmp_path, [DRAFT, DOC_S1])
    svc.start_flow(nid, ["s1"])
    docs.write_doc(
        tmp_path, nid, docs.find_by_name(tmp_path, nid, "主角卡", svc.categories)["id"], "作者暂停时亲手写的主角：林风"
    )
    svc.reply_flow(nid, ANSWER_GENRE)
    assert "作者暂停时亲手写的主角：林风" in fake.calls[-1][1]  # 起草读的是磁盘上的最新内容


def test_delete_novel_with_a_pending_flow_and_undo_entries(tmp_path):
    svc, nid, _ = make(tmp_path)
    other = svc.create_novel("乙")
    svc.start_flow(nid, ["s1"])
    changes.apply_write(tmp_path, nid, ref(svc, nid, "总纲"), "内容", "user", svc.categories)
    changes.apply_write(tmp_path, other, ref(svc, other, "总纲"), "内容", "user", svc.categories)

    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()
    assert nid not in undo._store and other in undo._store
    with pytest.raises(NotFound):
        svc.pending_flow(nid)
    assert (tmp_path / other / "book.db").is_file()


def test_start_flow_rejects_duplicate_queue_ids(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput, match="重复"):
        svc.start_flow(nid, ["s1", "s1"])
    assert svc.pending_flow(nid) == {"pending": False}


def test_delete_novel_waits_for_the_flow_lock(tmp_path):
    svc, nid, _ = make(tmp_path)
    svc.start_flow(nid, ["s1"])
    deleted = threading.Event()
    lock = svc._flow_locks[f"{nid}:{WORLD}"]
    lock.acquire()  # 假装流程正在跑一步
    worker = threading.Thread(target=lambda: (svc.delete_novel(nid), deleted.set()))
    worker.start()
    try:
        assert not deleted.wait(0.5)  # 流程没放锁，书删不掉
        assert (tmp_path / nid).exists()
    finally:
        lock.release()
    worker.join(10)
    assert deleted.is_set() and not (tmp_path / nid).exists()


def test_flow_start_pause_and_reply_are_traced(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1])
    svc.start_flow(nid, ["s1"], idea="想法")
    svc.reply_flow(nid, ANSWER_GENRE)
    svc.reply_flow(nid, SAVE)
    rows = [
        json.loads(line)
        for f in (tmp_path / nid).rglob("*.jsonl")
        for line in f.read_text(encoding="utf-8").splitlines()
    ]
    kinds = [r["kind"] for r in rows if r.get("kind", "").startswith("flow_")]
    assert sorted(kinds) == ["flow_pause", "flow_pause", "flow_reply", "flow_reply", "flow_start"]
    assert next(r for r in rows if r.get("kind") == "flow_start")["queue"] == ["s1"]


def test_stale_review_a_reply_for_the_review_before_the_last_revise_is_rejected(tmp_path):
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, DOC_S1])
    svc.start_flow(nid, ["s1"])
    first = svc.reply_flow(nid, ANSWER_GENRE)
    assert first["kind"] == "review" and first["revisions"] == 0
    second = svc.reply_flow(nid, {"action": "revise", "text": "再强一点"})
    assert second["kind"] == "review" and second["revisions"] == 1
    assert (second["task"], second["asked"], second["followups"]) == (first["task"], first["asked"], first["followups"])
    with pytest.raises(InvalidInput, match="已经过时"):
        svc.reply_flow(nid, {**SAVE, "task": "s1", "asked": 1, "followups": 0, "revisions": 0})
    assert svc.pending_flow(nid) == second
    done = svc.reply_flow(nid, {**SAVE, "task": "s1", "asked": 1, "followups": 0, "revisions": 1})
    assert done["done"]


def test_a_flow_rolled_back_to_a_saved_step_does_not_block_the_next_step(tmp_path):
    """旧断点停在 s1 看稿，书里 s1 已经记完成（退回只退了流程）：能照常启动 cast，走完也不受旧断点影响。"""
    svc, nid, _ = make(tmp_path, [DRAFT, DOC_S1, ENTRY, DRAFT, DOC_CAST], guide=CAST_GUIDE)
    svc.start_flow(nid, ["s1", "cast"])
    assert svc.reply_flow(nid, ANSWER_IDEA)["kind"] == "review"
    state.mark_world_done(tmp_path, nid, "s1")
    out = svc.start_flow(nid, ["cast"])
    assert out["pending"] and out["task"] == "cast" and [t["id"] for t in out["tasks"]] == ["cast"]
    assert svc.pending_flow(nid) == out
    with pytest.raises(InvalidInput, match="正在进行"):  # 真在进行的照样拦
        svc.start_flow(nid, ["cast"])


def test_a_refused_save_pauses_and_the_retry_writes_once(tmp_path, monkeypatch):
    svc, nid, fake = make(tmp_path, [DRAFT, DOC_S1])
    real, tries = changes.apply_write, []

    def refuse_first(*args, **kwargs):
        tries.append(args[2])
        if len(tries) == 1:
            raise InvalidInput("这份设定现在写不了")
        return real(*args, **kwargs)

    monkeypatch.setattr(changes, "apply_write", refuse_first)
    svc.start_flow(nid, ["s1"])
    svc.reply_flow(nid, ANSWER_GENRE)
    paused = svc.reply_flow(nid, SAVE)
    assert paused["kind"] == "error" and "写不了" in paused["message"]
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == ""
    assert state.world_done(tmp_path, nid) == [] and svc.pending_flow(nid) == paused
    asked = len(fake.calls)
    done = svc.reply_flow(nid, {"action": "retry"})
    assert done["done"] and [r["ref"] for r in done["results"]] == [ref(svc, nid, "总纲")]
    assert len(tries) == 2 and len(fake.calls) == asked  # 拒一次、写成一次，不再调模型
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == "总纲全文"
    assert [c["ref"] for c in changes.read_changes(tmp_path, nid)] == [ref(svc, nid, "总纲")]
