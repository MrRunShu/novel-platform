"""第三次模拟测出的缺口：写章前文跨卡、前面各卡概要、章表每章的线、被拒绝的新线、规划输入改过、
章页待确认条里资源说明可改。模型一律是假的。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id, plan_reply
from fastapi.testclient import TestClient
from sqlalchemy import select

from novel_platform.writing import bundle
from novel_platform.app import create_app
from novel_platform.llm import context
from novel_platform.planning import plan_card
from novel_platform.service import Service
from novel_platform.storage import cardplan, db, lines, pending, plan, proposals, resources
from novel_platform.storage.models import Card, Chapter, Faction, Person


@pytest.fixture
def env(tmp_path):
    model = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE, check_chapter_end=False)
    nid = svc.create_novel("书")
    return svc, nid, plan.first_volume(tmp_path, nid), model


def add_card(svc, nid, vol, body, slot="", pending_state=""):
    card = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card, slot, body, pending=pending_state, volume=vol)
    return card


def write_done(svc, nid, vol, card, title, body, summary):
    chapter = plan.add_card_chapter(svc.root, nid, card, title, body, volume=vol)
    plan.update_chapter(svc.root, nid, card, chapter["id"], {"summary": summary}, volume=vol)
    return chapter["id"]


def person(root, nid, name="罗兰"):
    with db.session(root, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=fake_id("per"), faction_id=fake_id("fac"), position=1, name=name, body="一个少年。"))
    return fake_id("per")


# ---- 1. 写章前文跨卡 ----


def prior_text(svc, nid, vol, card, chapter):
    sections = bundle.assemble_bundle(
        svc.root, nid, vol, card, chapter, guide=svc.chapter_task, categories=svc.categories
    )["sections"]
    return next((s["text"] for s in sections if s["key"] == "prior"), "")


def planned(svc, nid, vol, card, count=2):
    ids = [plan.add_planned_chapter(svc.root, nid, card, volume=vol, task=f"任务{n}")["id"] for n in range(count)]
    return ids


def test_first_chapter_of_a_card_gets_only_the_last_chapter_of_the_previous_written_card(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲第一章正文。", "甲第一章摘要")
    write_done(svc, nid, vol, a, "二", "甲第二章正文，结尾在这里。", "甲第二章摘要")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    first = planned(svc, nid, vol, b)[0]
    text = prior_text(svc, nid, vol, b, first)
    assert "上一张卡《甲》第 2 章 二：甲第二章摘要" in text
    assert "上一张卡《甲》最后一章的末尾原文：\n甲第二章正文，结尾在这里。" in text
    assert "甲第一章摘要" not in text  # 只带上一章，不带更多历史


def test_cross_card_tail_names_the_chapter_when_it_is_not_the_last_of_its_card(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲第一章正文。", "甲第一章摘要")
    planned(svc, nid, vol, a, 1)  # 甲还有一章没写，写完的最后一章不是甲的最后一章
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    first = planned(svc, nid, vol, b)[0]
    text = prior_text(svc, nid, vol, b, first)
    assert "上一张卡《甲》第 1 章 一：甲第一章摘要" in text
    assert "上一张卡《甲》第 1 章的末尾原文：\n甲第一章正文。" in text


def test_a_chapter_with_written_chapters_before_it_in_its_own_card_does_not_cross_cards(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲正文", "甲摘要")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    own = write_done(svc, nid, vol, b, "乙一", "乙正文", "乙摘要")
    (nxt,) = planned(svc, nid, vol, b, 1)
    text = prior_text(svc, nid, vol, b, nxt)
    assert "第 1 章 乙一：乙摘要" in text and "上一章（第 1 章）的末尾原文：\n乙正文" in text
    assert "上一张卡" not in text and "甲摘要" not in text
    assert own


def test_the_first_card_of_a_volume_has_no_prior_even_when_an_earlier_volume_is_written(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲正文", "甲摘要")
    vol2 = plan.create_volume(svc.root, nid)
    b = add_card(svc, nid, vol2, "# 乙\n\n正文")
    (first,) = planned(svc, nid, vol2, b, 1)
    assert prior_text(svc, nid, vol2, b, first) == ""


def test_an_unwritten_previous_card_is_skipped_for_the_nearest_card_that_has_written_chapters(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲正文", "甲摘要")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    planned(svc, nid, vol, b)  # 排在 c 前面，但一章都还没写
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    (first,) = planned(svc, nid, vol, c, 1)
    assert "甲摘要" in prior_text(svc, nid, vol, c, first)


def test_a_half_written_previous_card_gives_its_last_done_chapter_and_a_pending_card_is_not_a_source(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    write_done(svc, nid, vol, a, "一", "甲一正文", "甲一摘要")
    plan.write_chapter_partial(svc.root, nid, a, "二", "写到一半", volume=vol)
    suggested = add_card(svc, nid, vol, "# 建议\n\n正文", pending_state=plan.PENDING_NEW)
    write_done(svc, nid, vol, suggested, "建一", "建议卡的正文", "建议卡摘要")
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    (first,) = planned(svc, nid, vol, c, 1)
    text = prior_text(svc, nid, vol, c, first)
    assert "甲一摘要" in text and "写到一半" not in text and "建议卡摘要" not in text


# ---- 2. 前面各卡概要 ----


def test_clip_sentences_cuts_at_sentence_boundaries_never_mid_sentence():
    text = "第一句话在这里。第二句话也在这里！第三句话很长很长很长很长很长很长。"
    assert context.clip_sentences(text, 100) == text
    assert context.clip_sentences(text, 20) == "第一句话在这里。第二句话也在这里！"
    assert context.clip_sentences(text, 8) == "第一句话在这里。"


def test_clip_sentences_falls_back_to_a_clause_then_a_hard_cut_when_the_first_sentence_is_too_long():
    assert context.clip_sentences("先说这个，再说那个，然后还有很多很多后话没有句号", 12) == "先说这个，再说那个…"
    hard = context.clip_sentences("没有任何标点的一整段话" * 5, 10)
    assert len(hard) == 10 and hard.endswith("…")


def test_earlier_cards_use_the_actual_chapter_summaries_and_the_plan_sentence_when_nothing_is_written(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n## 故事介绍\n\n计划里说甲会去山里。")
    write_done(svc, nid, vol, a, "一", "正文一", "实际上甲进了城。")
    write_done(svc, nid, vol, a, "二", "正文二", "然后他遇见了师父")  # 没有句号：拼接时补上
    plan.set_card_endpoint(svc.root, nid, a, "甲的终点", volume=vol)
    b = add_card(svc, nid, vol, "# 乙\n\n## 故事介绍\n\n计划里乙去海边。后面还有一句。")
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    got = plan_card.earlier_context(svc.root, nid, vol, card_id=c)
    assert [(x["title"], x["story"], x["endpoint"]) for x in got["earlier_cards"]] == [
        ("甲", "实际上甲进了城。然后他遇见了师父。", "甲的终点"),
        ("乙", "计划里乙去海边。后面还有一句。", ""),
    ]
    assert got["prev_end"] == ""
    assert b


def test_an_unwritten_cards_long_plan_story_is_clipped_at_a_sentence_boundary_within_the_limit(env):
    svc, nid, vol, _ = env
    sentence = "这是一句有十个字的话呢。"  # 12 字
    add_card(svc, nid, vol, "# 甲\n\n## 故事介绍\n\n" + sentence * 20)
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    (story,) = [x["story"] for x in plan_card.earlier_context(svc.root, nid, vol, card_id=c)["earlier_cards"]]
    assert story == sentence * 10 and len(story) <= plan_card.STORY_MAX


def test_every_written_chapter_gets_a_share_of_the_story_so_late_chapters_are_not_dropped(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    for n in range(6):  # 300 // 6 = 50 字的份额：每章留下放得进去的前几句，后面的句子丢掉
        write_done(svc, nid, vol, a, f"章{n}", "正文", f"第{n}章的第一句话在这。" + "后面还有别的话在这里。" * 6)
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    (story,) = [x["story"] for x in plan_card.earlier_context(svc.root, nid, vol, card_id=c)["earlier_cards"]]
    assert all(f"第{n}章的第一句话在这。" in story for n in range(6))
    assert story.index("第0章") < story.index("第5章") and story.endswith("。")
    assert len(story) <= plan_card.STORY_ACTUAL_MAX + 6  # 每章补句号最多多 1 字
    assert story.count("后面还有别的话在这里。") == 6 * 3  # 每章份额 50 字：首句 + 3 句，整句整句地留


def test_a_chapter_whose_first_sentence_overflows_its_share_is_cut_at_a_clause(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    for n in range(6):
        write_done(svc, nid, vol, a, f"章{n}", "正文", f"第{n}章先发生了这件事，" + "又发生了那件很长很长的事" * 8)
    c = add_card(svc, nid, vol, "# 丙\n\n正文")
    (story,) = [x["story"] for x in plan_card.earlier_context(svc.root, nid, vol, card_id=c)["earlier_cards"]]
    assert all(f"第{n}章先发生了这件事" in story for n in range(6))


# ---- 3. 章表每章涉及的线 ----


def test_chapter_list_resolves_the_lines_and_leaves_out_deleted_ones(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    (chapter,) = planned(svc, nid, vol, a, 1)
    kept = lines.create_line(svc.root, nid, "红祭司", "查清仪式")
    gone = lines.create_line(svc.root, nid, "旧案", "了结")
    candidate = lines.create_line(svc.root, nid, "新线", "候选", state="pending")
    uses = [
        {"line_id": line["id"], "kind": kind, "note": note}
        for line, kind, note in ((kept, "进展", "推一把"), (gone, "伏笔", ""), (candidate, "伏笔", "先埋"))
    ]
    plan.update_chapter(svc.root, nid, a, chapter, {"lines": uses}, volume=vol)
    lines.delete_line(svc.root, nid, gone["id"])
    client = TestClient(create_app(svc))
    [row] = client.get(f"/api/novels/{nid}/volumes/{vol}/cards/{a}/chapters").json()
    assert row["lines"] == [
        {
            "line_id": kept["id"],
            "name": "红祭司",
            "serial": kept["serial"],
            "is_main": False,
            "is_long": False,
            "is_reference": False,
            "kind": "进展",
            "note": "推一把",
            "state": "",
        },
        {
            "line_id": candidate["id"],
            "name": "新线",
            "serial": candidate["serial"],
            "is_main": False,
            "is_long": False,
            "is_reference": False,
            "kind": "伏笔",
            "note": "先埋",
            "state": "pending",
        },
    ]


# ---- 4. 被拒绝的新线不再被重新提出 ----


def propose(svc, nid, vol, card, *names):
    cardplan.propose_lines(svc.root, nid, card, [{"name": n, "role": f"{n}的作用"} for n in names], [], volume=vol)


def line_id(svc, nid, name):
    return next(x["id"] for x in lines.list_lines(svc.root, nid) if x["name"] == name)


def rejected_of(svc, nid, vol, card):
    return plan.read_planning_inputs(svc.root, nid, vol, card)["rejected_lines"]


def test_rejecting_a_candidate_line_is_stored_on_the_card_that_used_it_and_read_by_the_whole_volume(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    propose(svc, nid, vol, a, "黑塔")
    pending.reject(svc.root, nid, line_id(svc, nid, "黑塔"))
    assert rejected_of(svc, nid, vol, a) == [{"name": "黑塔", "role": "黑塔的作用"}]
    assert rejected_of(svc, nid, vol, b) == rejected_of(svc, nid, vol, a)  # 同卷别的卡也看得到
    assert rejected_of(svc, nid, vol, None) == rejected_of(svc, nid, vol, a)  # 新建卡（还没落库）也看得到
    with db.session(svc.root, nid) as s:
        assert s.get(Card, b).rejected_lines == []  # 存储仍是卡级，读时才合并
    assert lines.list_lines(svc.root, nid) == []


def test_rejections_in_another_volume_do_not_leak_into_this_one(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    vol2 = plan.create_volume(svc.root, nid)
    b = add_card(svc, nid, vol2, "# 乙\n\n正文")
    propose(svc, nid, vol, a, "黑塔")
    pending.reject(svc.root, nid, line_id(svc, nid, "黑塔"))
    assert rejected_of(svc, nid, vol2, b) == [] and rejected_of(svc, nid, vol2, None) == []


def test_the_volume_union_dedupes_by_name_keeps_the_latest_twenty_in_card_order(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    with db.session(svc.root, nid) as s:
        s.get(Card, a).rejected_lines = [{"name": f"甲线{n}", "role": ""} for n in range(15)] + [
            {"name": "同名", "role": "旧"}
        ]
        s.get(Card, b).rejected_lines = [{"name": f"乙线{n}", "role": ""} for n in range(8)] + [
            {"name": "同名", "role": "新"}
        ]
    got = rejected_of(svc, nid, vol, a)
    names = [x["name"] for x in got]
    assert len(names) == 20 and names.count("同名") == 1 and names[-1] == "同名" and "甲线0" not in names
    assert got[-1]["role"] == "新"


def test_rejecting_the_record_first_remembers_the_line_on_the_records_card(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    chapter = plan.add_card_chapter(svc.root, nid, a, "一", "正文", volume=vol)["id"]
    line = lines.create_line(svc.root, nid, "黑塔", "塔的作用", state="pending")
    record = lines.add_record(svc.root, nid, line["id"], "伏笔", "塔影", card_id=a, chapter_id=chapter, state="pending")
    pending.reject(svc.root, nid, record["id"])  # 先拒记录：线此后不再有记录指回卡
    assert rejected_of(svc, nid, vol, b) == [{"name": "黑塔", "role": "塔的作用"}]
    pending.reject(svc.root, nid, line["id"])
    assert rejected_of(svc, nid, vol, b) == [{"name": "黑塔", "role": "塔的作用"}]  # 再拒线，不重复


def test_rejecting_a_record_of_a_confirmed_line_remembers_nothing(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    line = lines.create_line(svc.root, nid, "老线", "已确认")
    record = lines.add_record(svc.root, nid, line["id"], "进展", "原文", card_id=a, state="pending")
    pending.reject(svc.root, nid, record["id"])
    assert rejected_of(svc, nid, vol, a) == []


def test_a_line_shared_by_two_cards_through_a_candidate_and_a_record_is_recorded_on_both(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    propose(svc, nid, vol, a, "黑塔")
    lines.add_record(svc.root, nid, line_id(svc, nid, "黑塔"), "伏笔", "塔影", card_id=b, state="pending")
    pending.reject(svc.root, nid, line_id(svc, nid, "黑塔"))
    assert rejected_of(svc, nid, vol, a) == rejected_of(svc, nid, vol, b) == [{"name": "黑塔", "role": "黑塔的作用"}]


def test_rejected_lines_dedupe_by_name_cap_at_twenty_and_survive_replanning(env):
    svc, nid, vol, model = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    for n in range(22):
        propose(svc, nid, vol, a, f"线{n}")
        pending.reject(svc.root, nid, line_id(svc, nid, f"线{n}"))
    propose(svc, nid, vol, a, "线21")
    pending.reject(svc.root, nid, line_id(svc, nid, "线21"))
    names = [x["name"] for x in rejected_of(svc, nid, vol, a)]
    assert len(names) == 20 and names[-1] == "线21" and names.count("线21") == 1 and "线0" not in names
    model.refill(plan_reply(3))
    svc.plan_card_chapters(nid, vol, a)
    assert len(rejected_of(svc, nid, vol, a)) == 20  # 重新规划不清它


def test_a_rollback_rejection_from_the_after_write_update_is_not_recorded(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    propose(svc, nid, vol, a, "黑塔")
    lines.reject(svc.root, nid, line_id(svc, nid, "黑塔"))
    assert rejected_of(svc, nid, vol, a) == []


def test_the_planning_input_names_the_rejected_lines_only_when_there_are_some(env):
    svc, nid, vol, model = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    model.refill(plan_reply(3), plan_reply(3), plan_reply(3))
    svc.plan_card_chapters(nid, vol, a)
    assert "作者已拒绝的新线" not in model.calls[-1][1]
    propose(svc, nid, vol, a, "黑塔", "白河")
    for name in ("黑塔", "白河"):
        pending.reject(svc.root, nid, line_id(svc, nid, name))
    plan.set_card_status(svc.root, nid, a, "施工中", volume=vol)
    svc.plan_card_chapters(nid, vol, a)
    assert "作者已拒绝的新线（不要再提）：黑塔：黑塔的作用；白河：白河的作用" in model.calls[-1][1]
    svc.plan_card_chapters(nid, vol, b)
    assert "作者已拒绝的新线（不要再提）：黑塔：黑塔的作用；白河：白河的作用" in model.calls[-1][1]  # 同卷别的卡也告诉


def test_remember_rejected_line_leaves_the_card_alone_when_nothing_references_the_line(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    lonely = lines.create_line(svc.root, nid, "孤线", "没人用", state="pending")
    pending.reject(svc.root, nid, lonely["id"])
    assert rejected_of(svc, nid, vol, a) == []
    with db.session(svc.root, nid) as s:
        assert proposals.cards_using_line(s, lonely["id"]) == []


# ---- 5. 输入改过 -> 规划还没更新 ----


def changed(svc, nid, vol, card):
    return cardplan.read_plan(svc.root, nid, card, volume=vol)["inputs_changed"]


def planned_card(env, reply=None):
    svc, nid, vol, model = env
    a = add_card(svc, nid, vol, "# 甲\n\n## 核心\n\n主角上山。")
    model.refill(reply or plan_reply(3))
    svc.plan_card_chapters(nid, vol, a)
    return a


def test_planning_stores_a_fingerprint_and_a_fresh_plan_is_not_flagged_even_though_the_story_was_rewritten(env):
    svc, nid, vol, _ = env
    a = planned_card(env)
    assert plan.read_card(svc.root, nid, a, volume=vol)["planned_inputs"] != ""
    assert "一个小故事" in plan.read_card(svc.root, nid, a, volume=vol)["body"]
    assert changed(svc, nid, vol, a) is False


@pytest.mark.parametrize("what", ["idea", "answer", "line", "people", "body"])
def test_changing_any_planning_input_flags_it_and_replanning_clears_it(env, what):
    svc, nid, vol, model = env
    a = planned_card(env, plan_reply(3, 缺信息的问题=["师父是谁？"]))
    open_line = lines.create_line(svc.root, nid, "红祭司", "查清仪式")
    who = person(svc.root, nid)
    assert changed(svc, nid, vol, a) is False
    fields = {
        "idea": {"idea": "想写下山"},
        "answer": {"answers": [{"index": 0, "answer": "老陈"}]},
        "line": {"attached_lines": [{"line_id": open_line["id"], "kind": "进展"}]},
        "people": {"people": [who]},
    }
    if what == "body":
        plan.write_card(svc.root, nid, a, "", "# 甲\n\n## 核心\n\n主角下山。", volume=vol, by_author=True)
    else:
        plan.set_card_console(svc.root, nid, a, fields[what], volume=vol)
    assert changed(svc, nid, vol, a) is True
    model.refill(plan_reply(3))
    svc.plan_card_chapters(nid, vol, a)
    assert changed(svc, nid, vol, a) is False


def test_an_old_card_without_a_fingerprint_is_never_flagged(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    plan.set_card_idea(svc.root, nid, a, "想法", volume=vol)
    assert plan.read_card(svc.root, nid, a, volume=vol)["planned_inputs"] == ""
    assert changed(svc, nid, vol, a) is False


def test_rejecting_a_replan_restores_the_previous_fingerprint(env):
    svc, nid, vol, model = env
    a = planned_card(env)
    first = plan.read_card(svc.root, nid, a, volume=vol)["planned_inputs"]
    plan.accept_card(svc.root, nid, a, volume=vol)
    plan.set_card_idea(svc.root, nid, a, "换个想法", volume=vol)
    model.refill(plan_reply(3))
    svc.plan_card_chapters(nid, vol, a)
    second = plan.read_card(svc.root, nid, a, volume=vol)["planned_inputs"]
    assert second not in ("", first)
    svc.reject(nid, vol, a)
    assert plan.read_card(svc.root, nid, a, volume=vol)["planned_inputs"] == first
    assert changed(svc, nid, vol, a) is True  # 想法在还原之后仍是新的，对不上旧规划


def test_a_card_created_by_the_new_card_flow_with_the_same_inputs_is_not_flagged(env):
    """新建卡流程里规划先于落库：指纹用的是同样的输入，落库后不能一上来就"对不上"。"""
    svc, nid, vol, model = env
    model.refill(plan_reply(3))
    body = "# 甲\n\n## 核心\n\n主角上山。"
    result = plan_card.request_plan(svc.root, nid, vol, svc.categories, model, card_body=body, idea="作者的想法")
    card = add_card(svc, nid, vol, body, pending_state=plan.PENDING_NEW)
    plan.set_card_idea(svc.root, nid, card, "作者的想法", volume=vol)
    cardplan.replace_plan(svc.root, nid, card, result, volume=vol)
    assert changed(svc, nid, vol, card) is False


# ---- 6. 待确认条里资源变化的说明能改 ----


def test_pending_resource_items_carry_each_changes_own_id_so_two_changes_of_one_new_resource_stay_apart(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    (chapter,) = planned(svc, nid, vol, a, 1)
    owner = person(svc.root, nid)
    res = resources.add_resource(svc.root, nid, owner, "宝剑", state="pending")
    first = resources.add_change(
        svc.root, nid, res["id"], "获得", chapter_id=chapter, card_id=a, note="捡到", state="pending"
    )
    second = resources.add_change(
        svc.root, nid, res["id"], "使用", chapter_id=chapter, card_id=a, note="用掉", state="pending"
    )
    items = cardplan.chapter_pending_items(svc.root, nid, a, chapter, volume=vol)
    rows = [i for i in items if i["kind"] == "resource"]
    assert {i["change_id"] for i in rows} == {first["id"], second["id"]}
    assert {i["id"] for i in rows} == {res["id"]}  # 新资源待确认时，采纳拒绝认资源 id
    assert {i["change_id"]: i["note"] for i in rows} == {first["id"]: "捡到", second["id"]: "用掉"}

    client = TestClient(create_app(svc))
    put = client.put(f"/api/novels/{nid}/resource-changes/{second['id']}", json={"note": "改成：交给了师兄"})
    assert put.status_code == 200
    again = cardplan.chapter_pending_items(svc.root, nid, a, chapter, volume=vol)
    assert {i["change_id"]: i["note"] for i in again if i["kind"] == "resource"}[second["id"]] == "改成：交给了师兄"


def test_a_pending_change_on_a_confirmed_resource_has_its_own_id_as_item_id(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    (chapter,) = planned(svc, nid, vol, a, 1)
    owner = person(svc.root, nid)
    res = resources.add_resource(svc.root, nid, owner, "银币")
    change = resources.add_change(svc.root, nid, res["id"], "获得", chapter_id=chapter, card_id=a, state="pending")
    [item] = [
        i for i in cardplan.chapter_pending_items(svc.root, nid, a, chapter, volume=vol) if i["kind"] == "resource"
    ]
    assert item["id"] == item["change_id"] == change["id"]


# ---- 7. 章末检测：前端用 check.reached，后端只是照存 ----


def test_card_dict_exposes_the_fingerprint_column_and_card_row_defaults_are_empty(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    with db.session(svc.root, nid) as s:
        row = s.get(Card, a)
        assert row.rejected_lines == [] and row.planned_inputs == ""


# ---- 采纳规划建的新线候选：挂到用到它的卡 ----


def plan_with_candidate(env, card, kinds=("进展", "伏笔")):
    """规划一张卡：第 1 章引用候选线「红祭司」（kinds[0]）、第 2 章也引用（kinds[1]）；单元也引用它。"""
    svc, nid, vol, model = env
    reply = json.loads(plan_reply(2))
    reply["新线候选"] = [{"名称": "红祭司", "作用": "查清仪式"}]
    reply["单元表"][0]["线"] = [{"线": "红祭司", "种类": "收束", "说明": ""}]
    reply["章表"][0]["线"] = [{"线": "红祭司", "种类": kinds[0], "说明": ""}]
    reply["章表"][1]["线"] = [{"线": "红祭司", "种类": kinds[1], "说明": ""}]
    model.refill(json.dumps(reply, ensure_ascii=False))
    svc.plan_card_chapters(nid, vol, card)
    return line_id(svc, nid, "红祭司")


def attached_of(svc, nid, vol, card):
    return plan.read_card(svc.root, nid, card, volume=vol)["attached_lines"]


def changed_flag(svc, nid, vol, card):
    return cardplan.read_plan(svc.root, nid, card, volume=vol)["inputs_changed"]


def test_accepting_a_planned_candidate_line_attaches_it_with_the_kind_the_plan_used(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    red = plan_with_candidate(env, a, kinds=("进展", "伏笔"))
    assert attached_of(svc, nid, vol, a) == []
    pending.accept(svc.root, nid, red)
    assert attached_of(svc, nid, vol, a) == [{"line_id": red, "kind": "进展"}]  # 取章表里第一处，不取单元的"收束"


def test_accepting_does_not_make_the_page_say_the_plan_is_out_of_date(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    red = plan_with_candidate(env, a)
    assert changed_flag(svc, nid, vol, a) is False
    pending.accept(svc.root, nid, red)
    assert changed_flag(svc, nid, vol, a) is False  # 指纹含挂的线：采纳时一并重算
    plan.set_card_console(svc.root, nid, a, {"idea": "作者后来改了想法"}, volume=vol)
    assert changed_flag(svc, nid, vol, a) is True  # 本来对得上才重算；之后作者改的照常报


def test_a_card_whose_inputs_were_already_stale_stays_stale_after_the_accept(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    red = plan_with_candidate(env, a)
    plan.set_card_console(svc.root, nid, a, {"idea": "改过了"}, volume=vol)
    assert changed_flag(svc, nid, vol, a) is True
    pending.accept(svc.root, nid, red)
    assert changed_flag(svc, nid, vol, a) is True


def test_an_already_attached_candidate_is_left_alone(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    red = plan_with_candidate(env, a)
    plan.set_card_console(svc.root, nid, a, {"attached_lines": [{"line_id": red, "kind": "收束"}]}, volume=vol)
    pending.accept(svc.root, nid, red)
    assert attached_of(svc, nid, vol, a) == [{"line_id": red, "kind": "收束"}]


def test_a_candidate_shared_by_two_cards_is_attached_to_each_with_its_own_kind(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    red = plan_with_candidate(env, a, kinds=("进展", "进展"))
    assert plan_with_candidate(env, b, kinds=("收束", "进展")) == red  # 同名候选线复用
    pending.accept(svc.root, nid, red)
    assert attached_of(svc, nid, vol, a) == [{"line_id": red, "kind": "进展"}]
    assert attached_of(svc, nid, vol, b) == [{"line_id": red, "kind": "收束"}]


def test_a_candidate_only_a_unit_uses_takes_the_units_kind_and_with_no_use_the_default_is_a_foreshadow(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    red = plan_with_candidate(env, a)
    with db.session(svc.root, nid) as s:
        for chapter in s.scalars(select(Chapter).where(Chapter.card_id == a)):
            chapter.lines = []
    pending.accept(svc.root, nid, red)
    assert attached_of(svc, nid, vol, a) == [{"line_id": red, "kind": "收束"}]
    b = add_card(svc, nid, vol, "# 乙\n\n正文")
    other = lines.create_line(svc.root, nid, "孤候选", "x", state="pending")
    with db.session(svc.root, nid) as s:
        s.get(Card, b).candidate_lines = [other["id"]]
    pending.accept(svc.root, nid, other["id"])
    assert attached_of(svc, nid, vol, b) == [{"line_id": other["id"], "kind": "伏笔"}]


def test_a_line_proposed_by_the_after_write_update_or_chat_is_not_attached_when_accepted(env):
    svc, nid, vol, _ = env
    a = add_card(svc, nid, vol, "# 甲\n\n正文")
    made = lines.create_line(svc.root, nid, "写后提的线", "x", state="pending")  # 不在任何卡的 candidate_lines 里
    pending.accept(svc.root, nid, made["id"])
    assert attached_of(svc, nid, vol, a) == []
    propose(svc, nid, vol, a, "聊天提的线")  # 聊天提的线挂了卡，但不进 candidate_lines；采纳也不会重复挂
    pending.accept(svc.root, nid, line_id(svc, nid, "聊天提的线"))
    assert len(attached_of(svc, nid, vol, a)) == 1
