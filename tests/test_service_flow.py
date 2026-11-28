"""Service 的流程部分：start / pending / reply 的校验与全流程，新建、删除小说，删卡。图本身的行为在 test_flow_graph。"""

import json
from pathlib import Path

import pytest
from conftest import FakeChat, GUIDE, PLAN_GUIDE, all_marks, fake_id, plan_reply
from test_flow_graph import CAST_GUIDE

from novel_platform.storage import cardplan, changes, docs, novels, plan, refs, state, undo
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service, parse_scope
from novel_platform.writing.write_chapter import write_chapter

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


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


def make(tmp_path, responses=(), guide=GUIDE, plan_guide=PLAN_GUIDE):
    fake = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: fake, guide, plan_guide=plan_guide)
    return svc, svc.create_novel("书"), fake


def ref(svc, nid, name):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def vol_scope(tmp_path, nid):
    return f"volume:{plan.first_volume(tmp_path, nid)}"


# ---- scope ----


def test_parse_scope():
    assert parse_scope("world") == ("world", None)
    assert parse_scope(f"volume:{fake_id('ab12')}") == ("volume", fake_id("ab12"))
    for bad in (
        "",
        "volume",
        "volume:",
        "volume:01",
        "volume:abc",
        f"volume:{fake_id('abc')}0",
        f"volume:{fake_id('abc')[:-1]}",
        "volume:ABCD",
        "volume:ab12:x",
        "World",
        "volume：ab12",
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
    assert svc.pending_flow(nid, vol_scope(tmp_path, nid)) == {"pending": False}  # 另一条流程不受影响

    done = svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert done["done"] is True and done["discarded"] is False
    assert [r["ref"] for r in done["results"]] == [ref(svc, nid, "总纲")]
    assert done["next"]["text"] == "世界观补完了，进入正文创作吗？"  # GUIDE 只有一站，写完就全覆盖
    assert done["next"]["primary"] == {
        "label": "进入正文创作",
        "action": "goto",
        "target": f"#/n/{nid}/volume/{plan.first_volume(tmp_path, nid)}",
    }
    assert svc.pending_flow(nid, WORLD) == {"pending": False}  # 断点已清
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == "总纲全文"


def test_pending_world_flow_is_void_when_its_step_is_already_done(tmp_path):
    svc, nid, _ = make(tmp_path)
    out = svc.start_flow(nid, WORLD, ["s1"])
    assert svc.pending_flow(nid, WORLD) == out  # 对应站没补完：有效
    state.mark_world_done(tmp_path, nid, "s1")  # 比如迁移时按已有内容标成了完成
    assert svc.pending_flow(nid, WORLD) == {"pending": False}  # 遗留的：当它不存在
    with pytest.raises(InvalidInput):  # 断点还在，再次启动照常被拦；回复也仍可处理，不删用户的断点库
        svc.start_flow(nid, WORLD, ["s1"])


def test_world_two_step_queue_and_partial_run_gets_overview_next(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, DOC_S1, DONE, DOC_CAST], guide=CAST_GUIDE)
    out = svc.start_flow(nid, WORLD, ["s1", "cast"], idea="想法")
    assert [t["id"] for t in out["tasks"]] == ["s1", "cast"]
    out = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert out["pending"] and out["task"] == "cast" and out["index"] == 1
    done = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert [r["ref"] for r in done["results"]] == [
        ref(svc, nid, "总纲"),
        ref(svc, nid, "主角派系"),
        ref(svc, nid, "敌对派系"),
    ]
    assert done["next"]["text"] == "世界观补完了，进入正文创作吗？"

    svc2, nid2, _ = make(tmp_path / "b", [DONE, DOC_S1], guide=CAST_GUIDE)
    svc2.start_flow(nid2, WORLD, ["s1"])
    done = svc2.reply_flow(nid2, WORLD, ANSWER_IDEA)  # 只做了第一站：不算世界观补完
    assert done["next"]["text"] == "补完世界观的下一步：角色"
    assert done["next"]["primary"]["target"] == f"#/n/{nid2}/node/world"


REAL_GUIDE = parse_guide(
    (Path(__file__).resolve().parents[1] / "src/novel_platform/prompts/worldbuild_guide.json").read_text(
        encoding="utf-8"
    )
)
UNASSIGNED_DRAFT = "【未分配】\n## 罗兰\n标签：主角\n\n商人\n\n## 魔王\n标签：反派\n\n暗处的人"


def test_real_guide_cast_step_fills_only_the_fixed_unassigned_faction(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, UNASSIGNED_DRAFT], guide=REAL_GUIDE)
    svc.start_flow(nid, WORLD, ["cast"])
    done = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert [r["ref"] for r in done["results"]] == [ref(svc, nid, "未分配")]
    factions = [d for d in docs.list_docs(svc.root, nid, svc.categories) if d["kind"] == docs.FACTION]
    assert [f["name"] for f in factions] == ["未分配"]
    assert [p["name"] for p in factions[0]["people"]] == ["罗兰", "魔王"]


def test_real_guide_draft_with_an_intro_for_unassigned_is_asked_again(tmp_path):
    bad = "【未分配】\n这个派系是主角这一边。\n\n## 罗兰\n标签：主角\n\n商人"
    svc, nid, fake = make(tmp_path, [DONE, bad, UNASSIGNED_DRAFT], guide=REAL_GUIDE)
    svc.start_flow(nid, WORLD, ["cast"])
    done = svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    assert done["done"] and len(done["results"]) == 1
    assert len(fake.calls) == 3  # 追问一次，起草两次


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


def test_outline_flow_done_without_key_cards_offers_a_new_card_and_places_none(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, OUTLINE])
    vol = plan.first_volume(tmp_path, nid)
    out = svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])
    assert out["scope"] == vol_scope(tmp_path, nid) and out["task"] == "outline"
    done = svc.reply_flow(nid, vol_scope(tmp_path, nid), ANSWER_OUTLINE)
    assert [r["ref"] for r in done["results"]] == [f"outline:{vol}"]
    assert done["next"]["text"] == "卷纲有了，新增一张故事卡？"
    assert done["next"]["primary"]["target"] == f"#/n/{nid}/card/{plan.first_volume(tmp_path, nid)}/new"
    assert done["next"]["secondary"] == {"label": "先看看", "action": "dismiss"}
    assert plan.read_outline(tmp_path, nid, volume=vol) == OUTLINE
    assert plan.read_cards(tmp_path, nid, volume=vol) == []  # 没有"关键故事卡"一节：不放卡，也不报错


OUTLINE_WITH_CARDS = """## 这一卷讲什么

主角入山拜师，一路闯到卷末。

## 想要、阻碍、卷末状态

- **他想要的**：活下来。

## 所用框架：起承转合（✦ AI 建议）

选它是因为这一卷是单线推进。

1. **起**：入山。

## 关键故事卡（✦ AI 建议）

AI 为这一卷放了 3 张点子，其余的卡由你随时加。

- **初到山门**（开头）：引入主角和山门，不推进主线。
- 《反杀掌门》（卷末尾）：收束，两条线交汇。
- 山中试炼：卷中部的小高潮，主角第一次站出来。
- 没有冒号的一行
"""


def run_outline(tmp_path, text):
    svc, nid, fake = make(tmp_path, [DONE, text])
    scope = vol_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["outline"])
    return svc, nid, scope, fake, svc.reply_flow(nid, scope, ANSWER_OUTLINE)


def test_outline_flow_places_the_key_cards_as_ideas_without_planning(tmp_path):
    _, nid, _, fake, done = run_outline(tmp_path, OUTLINE_WITH_CARDS)
    vol = plan.first_volume(tmp_path, nid)
    assert len(fake.calls) == 2  # 追问判断 + 卷纲：没有为点子卡调规划
    cards = plan.read_cards(tmp_path, nid, volume=vol)
    assert [(c["title"], c["position"], c["pending"], c["source"]) for c in cards] == [
        ("初到山门", "开头", "new", "ai"),
        ("山中试炼", "卷中部", "new", "ai"),
        ("反杀掌门", "卷末尾", "new", "ai"),
    ]
    assert cards[0]["body"] == "# 初到山门\n\n## 核心\n\n引入主角和山门，不推进主线。"
    assert all(
        plan.read_card_chapters(tmp_path, nid, c["id"], statuses=plan.CHAPTER_STATUSES, volume=vol) == [] for c in cards
    )
    assert done["results"][0].get("card_ids") is None
    assert sorted(done["results"][1]["card_ids"]) == sorted(c["id"] for c in cards)  # 按卷纲里的顺序建，列表按位置排
    assert done["next"]["text"] == "先写哪一张？从「初到山门」开始？"
    assert done["next"]["primary"] == {
        "label": "写「初到山门」",
        "action": "adopt_card",
        "target": f"#/n/{nid}/card/{vol}/{cards[0]['id']}",
    }


def test_outline_with_ai_suggested_headings_keeps_its_preview(tmp_path):
    _, nid, _, _, _ = run_outline(tmp_path, OUTLINE_WITH_CARDS)
    vol = plan.first_volume(tmp_path, nid)
    assert plan.core_preview(plan.read_outline(tmp_path, nid, volume=vol)) == "主角入山拜师，一路闯到卷末。"


def test_outline_flow_does_not_place_cards_again_when_the_volume_has_cards(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, OUTLINE_WITH_CARDS])
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, plan.new_card_id(tmp_path, nid), "", "# 我自己的卡", volume=vol)
    scope = vol_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["outline"])
    done = svc.reply_flow(nid, scope, ANSWER_OUTLINE)
    assert [c["title"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == ["我自己的卡"]
    assert all("card_ids" not in r for r in done["results"])


def test_rejecting_the_placed_cards_one_by_one_hides_them_all(tmp_path):
    svc, nid, _, _, done = run_outline(tmp_path, OUTLINE_WITH_CARDS)
    vol = plan.first_volume(tmp_path, nid)
    for card_id in done["results"][1]["card_ids"]:
        svc.reject(nid, vol, card_id)  # 聊天里"新增 N 张卡"的撤销：逐张走同一个拒绝
    assert plan.read_cards(tmp_path, nid, volume=vol) == []


def test_card_flow_done_has_no_next_card(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, CARD, plan_reply()])
    vol = plan.first_volume(tmp_path, nid)
    out = svc.start_flow(nid, vol_scope(tmp_path, nid), ["card"])
    assert out["must_ask"] is True
    done = svc.reply_flow(nid, vol_scope(tmp_path, nid), ANSWER_CARD)
    (entry,) = done["results"]
    assert plan.read_card(tmp_path, nid, entry["card_id"], volume=vol)["source"] == "ai"
    assert done["next"] is None  # 新建卡走完不再问"要写第一章吗"：聊天里有建议卡和"交给 AI"


def test_other_volume_scope_writes_into_that_volume(tmp_path):
    svc, nid, _ = make(tmp_path, [DONE, OUTLINE])
    vol = plan.first_volume(tmp_path, nid)
    second = plan.create_volume(tmp_path, nid)
    svc.start_flow(nid, f"volume:{second}", ["outline"])
    done = svc.reply_flow(nid, f"volume:{second}", ANSWER_OUTLINE)
    assert done["results"][0]["ref"] == f"outline:{second}"
    assert plan.read_outline(tmp_path, nid, volume=second) == OUTLINE
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""


def test_flows_in_different_scopes_do_not_block_each_other(tmp_path):
    svc, nid, _ = make(tmp_path)
    assert svc.start_flow(nid, WORLD, ["s1"])["pending"]
    assert svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])["pending"]
    second = plan.create_volume(tmp_path, nid)
    assert svc.start_flow(nid, f"volume:{second}", ["card"])["pending"]


def test_other_novel_is_independent(tmp_path):
    svc, nid, _ = make(tmp_path)
    nid2 = svc.create_novel("乙")
    svc.start_flow(nid, WORLD, ["s1"])
    assert svc.pending_flow(nid2, WORLD) == {"pending": False}
    assert svc.start_flow(nid2, WORLD, ["s1"])["pending"]


# ---- start 的校验 ----


@pytest.mark.parametrize("scope", ["bad", "volume:1", "volume:", "", "volume:ab12:x"])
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
        ("volume", ["s1"]),  # 世界观站不是卷任务
        ("volume", ["outline", "chapter"]),  # 章不走这张图
    ],
)
def test_start_bad_queue_is_400_and_leaves_nothing(tmp_path, scope, queue):
    svc, nid, _ = make(tmp_path)
    scope = vol_scope(tmp_path, nid) if scope == "volume" else scope
    with pytest.raises(InvalidInput):
        svc.start_flow(nid, scope, queue)
    assert svc.pending_flow(nid, scope) == {"pending": False}


def test_start_twice_is_400_and_keeps_first_pause(tmp_path):
    svc, nid, _ = make(tmp_path)
    first = svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])
    with pytest.raises(InvalidInput, match="正在进行"):
        svc.start_flow(nid, vol_scope(tmp_path, nid), ["card"])
    assert svc.pending_flow(nid, vol_scope(tmp_path, nid)) == first


def test_start_without_plan_guide_only_fails_for_volume_scope(tmp_path):
    svc, nid, _ = make(tmp_path, plan_guide=None)
    assert svc.start_flow(nid, WORLD, ["s1"])["pending"]
    with pytest.raises(InvalidInput, match="未配置规划指导文件"):
        svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])
    with pytest.raises(InvalidInput, match="未配置规划指导文件"):
        svc.pending_flow(nid, vol_scope(tmp_path, nid))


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
    first = svc.start_flow(nid, vol_scope(tmp_path, nid), ["card"])
    with pytest.raises(InvalidInput, match="需要你来定"):
        svc.reply_flow(nid, vol_scope(tmp_path, nid), {"action": "rest_auto"})
    assert svc.pending_flow(nid, vol_scope(tmp_path, nid)) == first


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
    assert done["done"] and [r["ref"] for r in done["results"]] == [ref(svc, nid, "总纲")]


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
    assert done["done"] and docs.find_by_name(tmp_path, nid, "总纲", svc2.categories)["text"] == "总纲全文"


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
    docs.write_doc(
        tmp_path, nid, docs.find_by_name(tmp_path, nid, "主角卡", svc.categories)["id"], "作者暂停时亲手写的主角：林风"
    )
    svc.reply_flow(nid, WORLD, ANSWER_GENRE)
    assert "作者暂停时亲手写的主角：林风" in fake.calls[-1][1]  # 起草读的是磁盘上的最新内容


# ---- 新建、删除小说，删卡 ----


def test_new_novel_lists_every_registered_doc_and_faction_as_an_empty_object_with_an_id(tmp_path):
    svc, nid, _ = make(tmp_path, guide=CAST_GUIDE)
    assert novels.get_meta(tmp_path, nid)["title"] == "书"
    listed = docs.list_docs(tmp_path, nid, svc.categories)
    assert [(d["name"], d["kind"], d["text"]) for d in listed] == [
        ("总纲", "doc", ""),
        ("主角派系", "faction", ""),
        ("敌对派系", "faction", ""),
    ]
    assert len({d["id"] for d in listed}) == 3


def test_categories_follow_guide_order(tmp_path):
    svc, _, _ = make(tmp_path, guide=CAST_GUIDE)
    assert list(svc.categories.items()) == [("总纲", "故事基础"), ("主角派系", "角色设计"), ("敌对派系", "角色设计")]


def test_delete_novel_with_pending_flows_and_undo_entries(tmp_path):
    svc, nid, _ = make(tmp_path)
    other = svc.create_novel("乙")
    svc.start_flow(nid, WORLD, ["s1"])
    svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])
    second = plan.create_volume(tmp_path, nid)
    svc.start_flow(nid, f"volume:{second}", ["card"])
    changes.apply_write(tmp_path, nid, ref(svc, nid, "总纲"), "内容", "user", svc.categories)
    changes.apply_write(tmp_path, other, ref(svc, other, "总纲"), "内容", "user", svc.categories)

    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()
    assert nid not in undo._store and other in undo._store
    with pytest.raises(NotFound):
        svc.pending_flow(nid, WORLD)
    assert (tmp_path / other / "book.db").is_file()


def test_delete_novel_missing_or_invalid_id(tmp_path):
    svc, _, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.delete_novel("0" * 32)
    with pytest.raises(InvalidInput):
        svc.delete_novel("ABC")
    assert not svc._locks  # 不存在的书不往锁字典里塞东西


def test_delete_card_removes_chapters_undo_entries_and_marks(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 乙\n正文", volume=vol)
    first = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第一章", "章正文", volume=vol)["id"]
    second = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "第二章", "章正文", volume=vol)["id"]
    other = plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "乙的章", "章正文", volume=vol)["id"]
    ref_a, ref_b, ref_other = (refs.chapter_ref(i) for i in (first, second, other))
    changes.apply_write(tmp_path, nid, f"card:{fake_id('aaa')}", "# 甲\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, ref_a, "# 第一章\n\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, ref_b, "# 第二章\n\n改过", "ai", svc.categories)
    changes.apply_write(tmp_path, nid, ref_other, "# 乙的章\n\n改过", "user", svc.categories)
    changes.apply_write(tmp_path, nid, f"card:{fake_id('bbb')}", "# 乙\n改过", "user", svc.categories)
    state.set_seen(tmp_path, nid, fake_id("aaa"), [first, second])
    state.set_seen(tmp_path, nid, fake_id("bbb"), [other])
    files = [tmp_path / nid / "chapters" / f"{i}.md" for i in (first, second)]
    assert all(f.is_file() for f in files)

    svc.delete_card(nid, fake_id("aaa"), volume=vol)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)
    assert not any(f.exists() for f in files)  # 章文件都没了
    for chapter_id in (first, second):
        with pytest.raises(NotFound):
            plan.find_chapter(tmp_path, nid, chapter_id)
    assert {e.ref for e in undo._store[nid].values()} == {f"card:{fake_id('bbb')}", ref_other}
    assert set(all_marks(tmp_path, nid)) == {f"card:{fake_id('bbb')}", ref_other}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {other}  # 别的卡不受影响
    assert plan.find_chapter(tmp_path, nid, other) == (vol, fake_id("bbb"), 1)


def test_delete_chapter_removes_it_and_its_traces_only(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    ids = [
        plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "章正文", volume=vol)["id"] for t in ("一", "二", "三")
    ]
    refs_ = [refs.chapter_ref(i) for i in ids]
    for ref in refs_:
        changes.apply_write(tmp_path, nid, ref, "# 改\n\n过", "ai", svc.categories)
    state.set_seen(tmp_path, nid, fake_id("aaa"), ids)

    svc.delete_chapter(nid, vol, fake_id("aaa"), ids[1])
    assert [(c["id"], c["position"]) for c in plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)] == [
        (ids[0], 1),
        (ids[2], 2),
    ]
    assert {e.ref for e in undo._store[nid].values()} == {refs_[0], refs_[2]}  # 不做撤销
    assert set(all_marks(tmp_path, nid)) == {refs_[0], refs_[2]}
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == {ids[0], ids[2]}
    for call in (
        lambda: svc.delete_chapter(nid, vol, fake_id("aaa"), ids[1]),  # 已经删了
        lambda: svc.delete_chapter(nid, vol, fake_id("zzz"), ids[0]),  # 没有这张卡
    ):
        with pytest.raises(NotFound):
            call()
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, vol, fake_id("aaa"), "不是id")


def test_delete_chapter_is_refused_while_the_card_is_being_written(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), "一", "正文", volume=vol)["id"]
    handle = svc.writers.start((nid, vol, fake_id("aaa")))
    with pytest.raises(InvalidInput):
        svc.delete_chapter(nid, vol, fake_id("aaa"), chapter_id)
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol)] == [chapter_id]
    svc.writers.release(handle)
    svc.delete_chapter(nid, vol, fake_id("aaa"), chapter_id)
    assert plan.read_card_chapters(tmp_path, nid, fake_id("aaa"), volume=vol) == []


def test_ensure_not_writing_guards_one_card_only(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    svc.ensure_not_writing(nid, vol, fake_id("aaa"))  # 没在写：放行
    handle = svc.writers.start((nid, vol, fake_id("aaa")))
    with pytest.raises(InvalidInput, match="正在写章"):
        svc.ensure_not_writing(nid, vol, fake_id("aaa"))
    svc.ensure_not_writing(nid, vol, fake_id("bbb"))  # 另一张卡不受影响
    svc.writers.release(handle)
    svc.ensure_not_writing(nid, vol, fake_id("aaa"))


def test_delete_card_in_other_volume_and_errors(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    second = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=second)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 另一张\n正文", volume=vol)
    svc.delete_card(nid, fake_id("aaa"), volume=second)
    assert plan.read_cards(tmp_path, nid, volume=second) == []
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("bbb")]
    with pytest.raises(NotFound):
        svc.delete_card(nid, fake_id("zzz"), volume=vol)
    with pytest.raises(NotFound):
        svc.delete_card(nid, fake_id("bbb"), volume=second)  # 卡不在这一卷
    with pytest.raises(InvalidInput):
        svc.delete_card(nid, "AB", volume=vol)


def test_start_flow_rejects_duplicate_queue_ids(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(InvalidInput, match="重复"):
        svc.start_flow(nid, WORLD, ["s1", "s1"])
    assert svc.pending_flow(nid, WORLD) == {"pending": False}


def test_start_flow_on_a_volume_that_does_not_exist_is_not_found(tmp_path):
    svc, nid, _ = make(tmp_path)
    with pytest.raises(NotFound):
        svc.start_flow(nid, f"volume:{fake_id('zzzz')}", ["outline"])


def test_delete_card_forgets_its_seen_chapters(tmp_path):
    svc, nid, _ = make(tmp_path)
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("bbb"), "", "# 乙\n正文", volume=vol)
    mine = [plan.add_card_chapter(tmp_path, nid, fake_id("aaa"), t, "正文", volume=vol)["id"] for t in "一二"]
    theirs = plan.add_card_chapter(tmp_path, nid, fake_id("bbb"), "三", "正文", volume=vol)["id"]
    state.set_seen(tmp_path, nid, fake_id("aaa"), mine)
    state.set_seen(tmp_path, nid, fake_id("bbb"), [theirs])
    svc.delete_card(nid, fake_id("aaa"), volume=vol)
    assert state.get_seen(tmp_path, nid, fake_id("aaa")) == set()
    assert state.get_seen(tmp_path, nid, fake_id("bbb")) == {theirs}


def test_create_novel_leaves_no_half_book_when_the_first_volume_fails(tmp_path, monkeypatch):
    svc = Service(tmp_path, lambda: FakeChat(responses=[]), GUIDE, plan_guide=PLAN_GUIDE)

    def boom(root, novel_id):
        raise OSError("磁盘满了")

    monkeypatch.setattr(plan, "create_volume", boom)
    with pytest.raises(OSError):
        svc.create_novel("书")
    assert novels.list_all(tmp_path) == []
    assert [d for d in tmp_path.iterdir() if not d.name.startswith(".deleting-")] == []


# ---- 故事卡规划：起草之后再拆成章表、转折点、人物状态变化 ----


def plan_book(tmp_path, responses):
    """有两个派系（主角派系、敌对派系）的书；主角派系里有罗兰，总纲有内容。返回 (svc, nid, fake, 罗兰的 id)。"""
    svc, nid, fake = make(tmp_path, responses, guide=CAST_GUIDE)
    docs.write_doc(tmp_path, nid, docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["id"], "全书的方向。")
    hero = docs.find_by_name(tmp_path, nid, "主角派系", svc.categories)
    roland = docs.add_person(tmp_path, nid, hero["id"], {"name": "罗兰", "tags": [], "body": "被赶出城的少年。"})
    return svc, nid, fake, roland["id"]


def run_card_flow(svc, nid, tmp_path):
    scope = vol_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["card"])
    return svc.reply_flow(nid, scope, ANSWER_CARD)


def planned_card(nid, tmp_path, done):
    vol = plan.first_volume(tmp_path, nid)
    (entry,) = done["results"]
    return vol, entry["card_id"], cardplan.read_plan(tmp_path, nid, entry["card_id"], volume=vol)


def test_card_flow_plans_chapters_shifts_and_endpoint_and_lists_the_open_questions(tmp_path):
    reply = json.loads(plan_reply(4))
    reply["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "罗兰"}, {"类型": "设定", "名称": "总纲"}]
    reply["章表"][0]["不发的东西"] = [
        {"名称": "蕾亚", "类型": "人物", "关键词": []},
        {"名称": "魔物的真相", "类型": "情节", "关键词": ["魔物", "魔物"]},
    ]
    reply["人物状态变化"] = [{"人物": "罗兰", "从": "怕", "到": "不怕", "发生在章": 4}]
    reply["缺信息的问题"] = ["小队有几个人？", "各自什么性格？"]
    svc, nid, fake, roland = plan_book(tmp_path, [DONE, CARD, json.dumps(reply, ensure_ascii=False)])
    done = run_card_flow(svc, nid, tmp_path)
    vol, card_id, got = planned_card(nid, tmp_path, done)

    assert got["endpoint"] == "魔物扑上来的前一刻。" and got["warnings"] == []
    assert [(c["position"], c["status"]) for c in got["chapters"]] == [(n, "planned") for n in (1, 2, 3, 4)]
    first = got["chapters"][0]
    assert first["task"] == "第1章要做的事" and first["end_state"] == "第1章停在这里"
    overview_id = docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["id"]
    assert first["needs"] == [f"person:{roland}", f"doc:{overview_id}"]
    assert first["withheld"] == [  # 规范化：人物类没给关键词就用名字，重复的关键词去掉
        {"name": "蕾亚", "type": "人物", "keywords": ["蕾亚"]},
        {"name": "魔物的真相", "type": "情节", "keywords": ["魔物"]},
    ]
    chapter_ids = [c["id"] for c in got["chapters"]]
    shifts = [(s["kind"], s["chapter_id"], s["content"], s["tag"], s["person_id"], s["after"]) for s in got["shifts"]]
    assert shifts == [("person", chapter_ids[3], "", "", roland, "不怕")]  # 规划不再产生情节转折点
    assert all(
        c["unit_id"]
        for c in plan.read_card_chapters(tmp_path, nid, card_id, statuses=plan.CHAPTER_STATUSES, volume=vol)
    )
    # 规划时没法定的问题完整写进这次改动的说明，聊天的"已改"行里作者看得到
    summary = next(c["summary"] for c in changes.read_changes(tmp_path, nid) if c["ref"] == f"card:{card_id}")
    assert "AI 规划时有 2 个问题没法定：1. 小队有几个人？；2. 各自什么性格？" in summary
    # 规划那一次调用拿到的是卡纲、名单和章数范围
    assert "正文一" in fake.calls[2][1] and "罗兰：被赶出城的少年。" in fake.calls[2][1]
    assert "章数在 2 到 20 之间" in fake.calls[2][0]  # 章数范围在系统提示词里
    # 撤销这张新卡，连章和变化一起没
    changes.undo_change(tmp_path, nid, done["results"][0]["change_id"], svc.categories)
    assert plan.read_cards(tmp_path, nid, volume=vol) == []


def test_card_done_next_step_leads_to_a_card_that_can_really_write_its_first_chapter(tmp_path):
    chapter = "# 入席\n\n罗兰走进林子。"
    svc, nid, _, _ = plan_book(tmp_path, [DONE, CARD, plan_reply(3), chapter, "概述。"])
    done = run_card_flow(svc, nid, tmp_path)
    vol, card_id, got = planned_card(nid, tmp_path, done)
    assert done["next"] is None
    assert plan.next_to_write(got["chapters"])["id"] == got["chapters"][0]["id"]  # 有待写章可写，且带着本章任务
    events = list(write_chapter(svc, nid, vol, card_id, mode="new"))
    assert events[-1]["event"] == "done" and "next" not in events[-1]["data"]
    after = cardplan.read_plan(tmp_path, nid, card_id, volume=vol)["chapters"]
    assert [c["status"] for c in after] == ["done", "planned", "planned"]
    assert after[0]["task"] == "第1章要做的事"  # 计划没丢


def test_card_flow_pauses_with_the_concrete_reason_after_three_bad_plans_and_retry_recovers(tmp_path):
    unknown = json.loads(plan_reply(3))
    unknown["章表"][1]["需要的设定"] = [{"类型": "设定", "名称": "不存在的城"}]
    bad = json.dumps(unknown, ensure_ascii=False)
    svc, nid, fake, _ = plan_book(tmp_path, [DONE, CARD, bad, bad, bad])
    out = run_card_flow(svc, nid, tmp_path)
    assert out["pending"] and out["kind"] == "error"
    assert "「不存在的城」不在名单里" in out["message"] and "调用模型失败" not in out["message"]
    assert len(fake.calls) == 5  # 追问、起草、规划三次
    assert plan.read_cards(tmp_path, nid, volume=plan.first_volume(tmp_path, nid)) == []  # 没落笔
    fake.refill(CARD, plan_reply(3))
    done = svc.reply_flow(nid, vol_scope(tmp_path, nid), {"action": "retry"})
    assert done["done"] and len(planned_card(nid, tmp_path, done)[2]["chapters"]) == 3


def test_a_name_not_on_the_roster_is_asked_again_and_the_second_answer_is_used(tmp_path):
    unknown = json.loads(plan_reply(2))
    unknown["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "路人甲"}]
    good = json.loads(plan_reply(2))
    good["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "罗兰"}]
    replies = [json.dumps(r, ensure_ascii=False) for r in (unknown, good)]
    svc, nid, fake, roland = plan_book(tmp_path, [DONE, CARD, *replies])
    done = run_card_flow(svc, nid, tmp_path)
    assert planned_card(nid, tmp_path, done)[2]["chapters"][0]["needs"] == [f"person:{roland}"]
    assert len(fake.calls) == 4 and fake.calls[2][0] == fake.calls[3][0]  # 系统提示词不变
    assert fake.calls[3][1].startswith(fake.calls[2][1]) and "路人甲" in fake.calls[3][1].split("上次输出不合格：")[1]


def test_people_with_the_same_name_in_two_factions_are_told_apart_by_faction(tmp_path):
    svc, nid, fake, roland = plan_book(tmp_path, [])
    enemy = docs.find_by_name(tmp_path, nid, "敌对派系", svc.categories)
    other = docs.add_person(tmp_path, nid, enemy["id"], {"name": "罗兰", "tags": [], "body": "同名的敌人。"})
    shift = {"人物": "罗兰（敌对派系）", "从": "", "到": "投降", "发生在章": 2}
    fake.refill(DONE, CARD, plan_reply(2, 人物状态变化=[shift]))
    done = run_card_flow(svc, nid, tmp_path)
    plan_input = fake.calls[2][1]
    assert "罗兰（主角派系）：被赶出城的少年。" in plan_input and "罗兰（敌对派系）：同名的敌人。" in plan_input
    (got,) = planned_card(nid, tmp_path, done)[2]["shifts"]
    assert got["person_id"] == other["id"] != roland


def test_a_plan_that_cannot_be_saved_leaves_no_half_card(tmp_path, monkeypatch):
    svc, nid, _, _ = plan_book(tmp_path, [DONE, CARD, plan_reply(3)])

    def broken(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(cardplan, "replace_plan", broken)
    with pytest.raises(InvalidInput, match="写不进去"):
        run_card_flow(svc, nid, tmp_path)
    assert plan.read_cards(tmp_path, nid, volume=plan.first_volume(tmp_path, nid)) == []  # 新建的卡被收回
    assert [c for c in changes.read_changes(tmp_path, nid) if c["ref"].startswith("card:")] == []


def test_the_outline_task_does_not_plan_chapters(tmp_path):
    svc, nid, fake = make(tmp_path, [DONE, OUTLINE])
    svc.start_flow(nid, vol_scope(tmp_path, nid), ["outline"])
    svc.reply_flow(nid, vol_scope(tmp_path, nid), ANSWER_OUTLINE)
    assert len(fake.calls) == 2  # 追问和起草，没有第三次调用
