"""Service 的流程部分：start / pending / reply 的校验与全流程，新建、删除小说，删卡。图本身的行为在 test_flow_graph。"""

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat
from test_flow_graph import CAST_GUIDE

from novel_platform.storage import changes, docs, novels, plan, state, undo
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service, parse_scope

DONE = '{"done": true, "card": null, "suggestions": []}'
DOC_S1 = "【总纲】\n总纲全文"
DOC_CAST = "【主角派系】\n主角这一边\n【敌对派系】\n反派那一边"
OUTLINE = "这一卷讲主角入山。"
CARD = "【建议位置】\n卷中部\n【故事卡】\n# 初见\n\n正文一"
ANSWER_GENRE = {"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}
ANSWER_IDEA = {"action": "answer", "answers": {"idea": {"choices": [], "text": "主角入山"}}}
ANSWER_OUTLINE = {"action": "answer", "answers": {"want": {"choices": [], "text": "活下来"}}}
ANSWER_CARD = {"action": "answer", "answers": {"function": {"choices": ["推动主线"], "text": ""}}}
WORLD = "world"
VOL = "volume:01"


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


def make(tmp_path, responses=(), guide=GUIDE, plan_guide=PLAN_GUIDE):
    fake = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: fake, guide, plan_guide=plan_guide)
    return svc, svc.create_novel("书"), fake


# ---- scope ----


def test_parse_scope():
    assert parse_scope("world") == ("world", None)
    assert parse_scope("volume:02") == ("volume", "02")
    for bad in (
        "",
        "volume",
        "volume:",
        "volume:1",
        "volume:001",
        "volume:0a",
        "volume:01:x",
        "World",
        "volume：01",
        None,
    ):
        with pytest.raises(InvalidInput):
            parse_scope(bad)


# ---- 世界观 ----


def test_world_single_step_start_reply_done_with_next(tmp_path):
    svc, nid, fake = make(tmp_path, [DONE, DOC_S1])
    out = svc.start_flow(nid, WORLD, ["s1"])
    assert out["pending"] and out["kind"] == "question" and out["scope"] == "world" and out["task"] == "s1"
    assert fake.calls == []
    assert svc.pending_flow(nid, WORLD) == out
    assert svc.pending_flow(nid, VOL) == {"pending": False}  # 另一条流程不受影响

    done = svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert done["done"] is True and done["discarded"] is False
    assert [r["ref"] for r in done["results"]] == ["doc:总纲"]
    assert done["next"]["text"] == "世界观补完了，进入正文创作吗？"  # GUIDE 只有一站，写完就全覆盖
    assert done["next"]["primary"] == {"label": "进入正文创作", "action": "goto", "target": f"#/n/{nid}/volume/01"}
    assert svc.pending_flow(nid, WORLD) == {"pending": False}  # 断点已清
    assert docs.read_doc(tmp_path, nid, "总纲", svc.categories) == "总纲全文"


def test_world_two_step_queue_and_partial_run_gets_overview_next(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, DOC_S1, DONE, DOC_CAST], guide=CAST_GUIDE)
    out = svc.start_flow(nid, WORLD, ["s1", "cast"], idea="想法")
    assert [t["id"] for t in out["tasks"]] == ["s1", "cast"]
    out = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert out["pending"] and out["task"] == "cast" and out["index"] == 1
    done = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert [r["ref"] for r in done["results"]] == ["doc:总纲", "doc:主角派系", "doc:敌对派系"]
    assert done["next"]["text"] == "世界观补完了，进入正文创作吗？"

    svc2, nid2, _ = make(tmp_path / "b", [DONE, DOC_S1], guide=CAST_GUIDE)
    svc2.start_flow(nid2, WORLD, ["s1"])
    done = svc2.reply_flow(nid2, WORLD, ANSWER_IDEA)  # 只做了第一站：不算世界观补完
    assert done["next"]["text"] == "补完世界观的下一步：角色"
    assert done["next"]["primary"]["target"] == f"#/n/{nid2}/node/world"


def test_discard_returns_overview_next_and_clears_checkpoint(tmp_path):
    svc, nid, _ = make(tmp_path)
    svc.start_flow(nid, WORLD, ["s1"])
    done = svc.reply_flow(nid, WORLD, {"action": "discard"})
    assert done["done"] and done["discarded"] is True and done["results"] == []
    assert done["next"]["primary"]["action"] == "goto" and "补完世界观" in done["next"]["text"]
    assert svc.pending_flow(nid, WORLD) == {"pending": False}
    assert svc.start_flow(nid, WORLD, ["s1"])["pending"]  # 放弃后可以重新开始


def test_rest_auto_in_world_skips_questions(tmp_path):
    svc, nid, fake = make(tmp_path, [DOC_S1])
    svc.start_flow(nid, WORLD, ["s1"])
    done = svc.reply_flow(nid, WORLD, {"action": "rest_auto"})
    assert done["done"] and len(fake.calls) == 1


def test_start_with_skip_questions(tmp_path):
    svc, nid, fake = make(tmp_path, [DOC_S1])
    done = svc.start_flow(nid, WORLD, ["s1"], skip_questions=True)
    assert done["done"] and len(fake.calls) == 1


# ---- 卷纲、故事卡 ----


def test_outline_flow_done_next_points_to_new_card(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, OUTLINE])
    out = svc.start_flow(nid, VOL, ["outline"])
    assert out["scope"] == "volume:01" and out["task"] == "outline"
    done = svc.reply_flow(nid, VOL, ANSWER_OUTLINE)
    assert [r["ref"] for r in done["results"]] == ["outline:01"]
    assert done["next"]["text"] == "卷纲有了，先写一张故事卡试一试？"
    assert done["next"]["primary"]["target"] == f"#/n/{nid}/card/01/new"
    assert done["next"]["secondary"] == {"label": "先看看", "action": "dismiss"}
    assert plan.read_outline(tmp_path, nid) == OUTLINE


def test_card_flow_done_next_writes_first_chapter_of_new_card(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, CARD])
    out = svc.start_flow(nid, VOL, ["card"])
    assert out["must_ask"] is True
    done = svc.reply_flow(nid, VOL, ANSWER_CARD)
    (entry,) = done["results"]
    assert plan.read_card(tmp_path, nid, entry["card_id"])["source"] == "ai"
    assert done["next"]["text"] == "这张故事卡有了，要写第一章吗？"
    assert done["next"]["primary"] == {"label": "写第一章", "action": "write_chapter", "target": entry["ref"]}


def test_other_volume_scope_writes_into_that_volume(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, OUTLINE])
    plan.create_volume(tmp_path, nid)
    svc.start_flow(nid, "volume:02", ["outline"])
    done = svc.reply_flow(nid, "volume:02", ANSWER_OUTLINE)
    assert done["results"][0]["ref"] == "outline:02"
    assert plan.read_outline(tmp_path, nid, volume="02") == OUTLINE
    assert plan.read_outline(tmp_path, nid) == ""


def test_flows_in_different_scopes_do_not_block_each_other(tmp_path):
    svc, nid, _ = make(tmp_path)
    assert svc.start_flow(nid, WORLD, ["s1"])["pending"]
    assert svc.start_flow(nid, VOL, ["outline"])["pending"]
    plan.create_volume(tmp_path, nid)
    assert svc.start_flow(nid, "volume:02", ["card"])["pending"]


def test_other_novel_is_independent(tmp_path):
    svc, nid, _ = make(tmp_path)
    nid2 = svc.create_novel("乙")
    svc.start_flow(nid, WORLD, ["s1"])
    assert svc.pending_flow(nid2, WORLD) == {"pending": False}
    assert svc.start_flow(nid2, WORLD, ["s1"])["pending"]


# ---- start 的校验 ----


@pytest.mark.parametrize("scope", ["bad", "volume:1", "volume:", "", "volume:01:x"])
def test_start_bad_scope_is_400(tmp_path, scope):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput):
        svc.start_flow(nid, scope, ["s1"])


@pytest.mark.parametrize(
    "scope, queue",
    [
        (WORLD, []),
        (WORLD, ["nope"]),
        (WORLD, ["s1", "nope"]),
        (WORLD, ["outline"]),  # 卷纲不是世界观任务
        (VOL, ["s1"]),  # 世界观站不是卷任务
        (VOL, ["outline", "chapter"]),  # 章不走这张图
    ],
)
def test_start_bad_queue_is_400_and_leaves_nothing(tmp_path, scope, queue):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput):
        svc.start_flow(nid, scope, queue)
    assert svc.pending_flow(nid, scope) == {"pending": False}


def test_start_twice_is_400_and_keeps_first_pause(tmp_path):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, VOL, ["outline"])
    with pytest.raises(InvalidInput, match="正在进行"):
        svc.start_flow(nid, VOL, ["card"])
    assert svc.pending_flow(nid, VOL) == first


def test_start_without_plan_guide_only_fails_for_volume_scope(tmp_path):
    svc, nid, _ = make(tmp_path, plan_guide=None)
    assert svc.start_flow(nid, WORLD, ["s1"])["pending"]
    with pytest.raises(InvalidInput, match="未配置规划指导文件"):
        svc.start_flow(nid, VOL, ["outline"])
    with pytest.raises(InvalidInput, match="未配置规划指导文件"):
        svc.pending_flow(nid, VOL)


def test_missing_and_invalid_novel(tmp_path):
    svc, _, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.start_flow("0" * 32, WORLD, ["s1"])
    with pytest.raises(NotFound):
        svc.pending_flow("0" * 32, WORLD)
    with pytest.raises(NotFound):
        svc.reply_flow("0" * 32, WORLD, {"action": "skip"})
    with pytest.raises(InvalidInput):
        svc.pending_flow("NOT-VALID", WORLD)


# ---- reply 的校验：被拒的回复不能弄坏暂停 ----


def test_reply_without_pending_is_400(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput, match="没有进行中的流程"):
        svc.reply_flow(nid, WORLD, {"action": "skip"})


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "approve"},  # 审阅类动作已删
        {"action": "goto", "step": "s1"},
        {"action": "answer"},
        {"action": "skip", "x": 1},
        {"action": "retry"},  # 形状对，但问题卡暂停不允许
        {"action": "back_round"},  # 第一轮没有上一轮
        {"action": "answer", "answers": {"nope": {"choices": [], "text": "x"}}},
        {"action": "answer", "answers": {"genre": {"choices": ["科幻"], "text": ""}}},
        {"action": "answer", "answers": {"genre": {"choices": ["玄幻", "玄幻"], "text": ""}}},  # 单选题
        "skip",
        None,
    ],
)
def test_bad_reply_is_400_and_keeps_pause(tmp_path, reply):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, WORLD, ["s1"])
    with pytest.raises(InvalidInput):
        svc.reply_flow(nid, WORLD, reply)
    assert svc.pending_flow(nid, WORLD) == first


def test_rest_auto_rejected_when_task_must_ask(tmp_path):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, VOL, ["card"])
    with pytest.raises(InvalidInput, match="需要你来定"):
        svc.reply_flow(nid, VOL, {"action": "rest_auto"})
    assert svc.pending_flow(nid, VOL) == first


def test_back_round_needs_can_back(tmp_path):
    followup = (
        '{"done": false, "suggestions": [], "card": {"questions": [{"id": "q1", "header": "h", "question": "q?",'
        ' "options": [{"label": "甲", "description": "d"}], "multi": false}]}}'
    )
    svc, nid, _ = make(tmp_path, [followup])
    svc.start_flow(nid, WORLD, ["s1"])
    second = svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert second["round"] == 1 and second["can_back"] is True
    back = svc.reply_flow(nid, WORLD, {"action": "back_round"})
    assert back["round"] == 0 and back["can_back"] is False
    assert back["answers"] == {"genre": {"choices": ["玄幻"], "text": ""}}  # 上一轮的答案预填


def test_error_pause_allows_retry_back_discard_only(tmp_path):
    svc, nid, fake = make(tmp_path, [])  # 没有预设回复：追问调模型就出错
    svc.start_flow(nid, WORLD, ["s1"])
    err = svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert err["kind"] == "error" and err["can_back"] is True
    for bad in (ANSWER_GENRE, {"action": "skip"}, {"action": "rest_auto"}):
        with pytest.raises(InvalidInput, match="现在只能回复"):
            svc.reply_flow(nid, WORLD, bad)
    assert svc.pending_flow(nid, WORLD) == err

    fake.refill(DONE, DOC_S1)
    done = svc.reply_flow(nid, WORLD, {"action": "retry"})
    assert done["done"] and [r["ref"] for r in done["results"]] == ["doc:总纲"]


def test_error_pause_without_history_cannot_back_round(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    err = svc.start_flow(nid, WORLD, ["s1"], skip_questions=True)  # 不问直接起草，起草失败
    assert err["kind"] == "error" and err["can_back"] is False
    with pytest.raises(InvalidInput, match="没有上一轮"):
        svc.reply_flow(nid, WORLD, {"action": "back_round"})
    assert svc.reply_flow(nid, WORLD, {"action": "discard"})["discarded"] is True


# ---- 重启恢复、设定是活文档 ----

FOLLOWUP_CARD = (
    '{"done": false, "suggestions": [], "card": {"questions": [{"id": "more", "header": "h", "question": "q?",'
    ' "options": [], "multi": false}]}}'
)
ANSWER_MORE = {"action": "answer", "answers": {"more": {"choices": [], "text": "再补一点"}}}


def test_question_pause_with_followup_card_survives_restart(tmp_path):
    svc1, nid, _ = make(tmp_path, [FOLLOWUP_CARD])
    svc1.start_flow(nid, WORLD, ["s1"])
    first = svc1.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert first["kind"] == "question" and first["card"]["questions"][0]["id"] == "more"

    fake2 = FakeChat(responses=[DONE, DOC_S1])
    svc2 = Service(tmp_path, lambda: fake2, GUIDE, plan_guide=PLAN_GUIDE)  # 新进程：只共享磁盘
    assert svc2.pending_flow(nid, WORLD) == first
    assert fake2.calls == []  # 查询不调用模型
    done = svc2.reply_flow(nid, WORLD, ANSWER_MORE)
    assert done["done"] and docs.read_doc(tmp_path, nid, "总纲", svc2.categories) == "总纲全文"


def test_error_pause_survives_restart_and_retry_continues(tmp_path):
    svc1, nid, _ = make(tmp_path, [])
    svc1.start_flow(nid, WORLD, ["s1"])
    err = svc1.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert err["kind"] == "error"

    fake2 = FakeChat(responses=[DONE, DOC_S1])
    svc2 = Service(tmp_path, lambda: fake2, GUIDE, plan_guide=PLAN_GUIDE)
    assert svc2.pending_flow(nid, WORLD) == err
    assert svc2.reply_flow(nid, WORLD, {"action": "retry"})["done"] is True


def test_author_edit_during_pause_shows_up_in_the_draft_input(tmp_path):
    svc, nid, fake = make(tmp_path, [DONE, DOC_S1])
    svc.start_flow(nid, WORLD, ["s1"])
    docs.write_doc(tmp_path, nid, "主角卡", "作者暂停时亲手写的主角：林风", svc.categories)
    svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert "作者暂停时亲手写的主角：林风" in fake.calls[-1][1]  # 起草读的是磁盘上的最新内容


# ---- 新建、删除小说，删卡 ----


def test_create_novel_makes_default_faction_files_with_zero_bytes(tmp_path):
    svc, nid, _ = make(tmp_path, guide=CAST_GUIDE)
    assert novels.get_meta(tmp_path, nid)["title"] == "书"
    for name in ("主角派系", "敌对派系"):
        path = tmp_path / nid / "设定" / "角色设计" / f"{name}.md"
        assert path.is_file() and path.stat().st_size == 0
    assert not (tmp_path / nid / "设定" / "故事基础").exists()  # 只建派系，不建别的设定


def test_categories_follow_guide_order(tmp_path):
    svc, _, _ = make(tmp_path, guide=CAST_GUIDE)
    assert list(svc.categories.items()) == [("总纲", "故事基础"), ("主角派系", "角色设计"), ("敌对派系", "角色设计")]


def test_delete_novel_with_pending_flows_and_undo_entries(tmp_path):
    svc, nid, _ = make(tmp_path)
    other = svc.create_novel("乙")
    svc.start_flow(nid, WORLD, ["s1"])
    svc.start_flow(nid, VOL, ["outline"])
    plan.create_volume(tmp_path, nid)
    svc.start_flow(nid, "volume:02", ["card"])
    changes.apply_write(tmp_path, nid, "doc:总纲", "内容", "user", svc.categories)
    changes.apply_write(tmp_path, other, "doc:总纲", "内容", "user", svc.categories)

    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()
    assert nid not in undo._store and other in undo._store
    with pytest.raises(NotFound):
        svc.pending_flow(nid, WORLD)
    assert (tmp_path / other / "novel.json").is_file()


def test_delete_novel_missing_or_invalid_id(tmp_path):
    svc, _, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.delete_novel("0" * 32)
    with pytest.raises(InvalidInput):
        svc.delete_novel("ABC")
    assert not svc._locks  # 不存在的书不往锁字典里塞东西


def test_delete_card_removes_chapters_undo_entries_and_marks(tmp_path):
    svc, nid, _ = make(tmp_path)
    plan.add_card(tmp_path, nid, "aaa", "", "# 甲\n正文")
    plan.add_card(tmp_path, nid, "bbb", "", "# 乙\n正文")
    plan.add_card_chapter(tmp_path, nid, "aaa", "第一章", "章正文")
    changes.apply_write(tmp_path, nid, "card:01:aaa", "# 甲\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, "chapter:01:aaa:1", "# 第一章\n\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, "card:01:bbb", "# 乙\n改过", "user", svc.categories)

    svc.delete_card(nid, "aaa")
    assert [c["id"] for c in plan.read_cards(tmp_path, nid)] == ["bbb"]
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, "aaa")
    assert {e.ref for e in undo._store[nid].values()} == {"card:01:bbb"}
    assert set(changes._read_marks(tmp_path, nid)) == {"card:01:bbb"}


def test_delete_card_in_other_volume_and_errors(tmp_path):
    svc, nid, _ = make(tmp_path)
    plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, "aaa", "", "# 甲\n正文", volume="02")
    plan.add_card(tmp_path, nid, "aaa", "", "# 同名\n正文")
    svc.delete_card(nid, "aaa", volume="02")
    assert plan.read_cards(tmp_path, nid, volume="02") == []
    assert [c["id"] for c in plan.read_cards(tmp_path, nid)] == ["aaa"]
    with pytest.raises(NotFound):
        svc.delete_card(nid, "zzz")
    with pytest.raises(InvalidInput):
        svc.delete_card(nid, "AB")


def test_start_flow_rejects_duplicate_queue_ids(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput, match="重复"):
        svc.start_flow(nid, WORLD, ["s1", "s1"])
    assert svc.pending_flow(nid, WORLD) == {"pending": False}


def test_start_flow_on_a_volume_that_does_not_exist_is_not_found(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.start_flow(nid, "volume:02", ["outline"])
    assert not (tmp_path / nid / "规划").exists()


def test_delete_card_forgets_its_seen_chapter_count(tmp_path):
    svc, nid, _ = make(tmp_path)
    plan.add_card(tmp_path, nid, "aaa", "", "# 甲\n正文")
    plan.add_card(tmp_path, nid, "bbb", "", "# 乙\n正文")
    state.set_seen(tmp_path, nid, "01", "aaa", 2)
    state.set_seen(tmp_path, nid, "01", "bbb", 1)
    svc.delete_card(nid, "aaa")
    assert state.get_seen(tmp_path, nid, "01", "aaa") == 0
    assert state.get_seen(tmp_path, nid, "01", "bbb") == 1
