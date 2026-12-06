"""重新规划时模型看到现有章表，自己决定整个重排还是只改一部分：沿用、改写、新增三种写法。模型一律是假的。"""

from typing import Any

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id, plan_reply
from sqlalchemy import select

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm import context
from novel_platform.llm.client import load_prompt
from novel_platform.planning import plan_card
from novel_platform.service import Service
from novel_platform.storage import cardplan, db, plan, resources
from novel_platform.storage.models import Card, Faction, Person, Shift

OLD_TASKS = ["第1章要做的事", "第2章要做的事", "第3章要做的事", "作者手加的老任务"]


def chapter(task, *, unit=1, end_state="停在这里", **extra) -> dict:
    return {
        "标题": "标题",
        "单元": unit,
        "功能": task,
        "章末情形": end_state,
        "需要的设定": [],
        "不发的东西": [],
        "线": [],
        "张力": 3,
        **extra,
    }


def keep(old_no, *, unit=1, **extra) -> dict:
    """沿用：模型只写章号、单元、沿用第几章；给的内容是故意写错的，用来证明不被采用。"""
    return {"单元": unit, "沿用第几章": old_no, "功能": "模型乱写的复述", "章末情形": "模型乱写的章末", **extra}


def reply(*specs, **override) -> str:
    """规划回复：章表按 specs 的顺序编号；最后一章的章末情形固定为终点。"""
    chapters = [{**spec, "章号": n} for n, spec in enumerate(specs, 1)]
    chapters[-1]["章末情形"] = "魔物扑上来的前一刻。"
    return plan_reply(len(specs), 章表=chapters, **override)


class HookChat(FakeChat):
    """每次被调用前先执行 hook（模拟模型调用的几十秒里作者在改库）。"""

    hook: Any = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if self.hook:
            self.hook()
        return super()._call(messages, stop, run_manager, **kwargs)


def seeded(tmp_path, responses):
    """一张已认可的卡：前三章是 AI 规划的，第 4 章是作者手加的（都是待写章）。返回 (svc, nid, vol, card, fake)。"""
    fake = HookChat(responses=[plan_reply(3), *responses])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 入山\n\n主角入山拜师", volume=vol)
    svc.plan_card_chapters(nid, vol, card)
    svc.accept(nid, vol, card)
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task=OLD_TASKS[3])
    fake.calls.clear()
    return svc, nid, vol, card, fake


def rows(tmp_path, nid, vol, card):
    return plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)


def shape(tmp_path, nid, vol, card):
    """章的完整记录（去掉位置以外会变的东西），用来比较"还原成规划前的样子"。"""
    sources = plan.chapter_sources(tmp_path, nid, card, volume=vol)
    return [
        (c["id"], c["position"], c["status"], sources[c["id"]], c["task"], c["end_state"])
        for c in rows(tmp_path, nid, vol, card)
    ]


def test_existing_chapters_and_who_wrote_them_go_into_the_model_input(tmp_path):
    svc, nid, vol, card, fake = seeded(tmp_path, [reply(keep(1), keep(2))])
    svc.plan_card_chapters(nid, vol, card)
    system, user = fake.calls[0]
    assert "【现有章表】" in user
    assert "第 1 章（AI 规划的）：功能：第1章要做的事；章末情形：第1章停在这里" in user
    assert "第 4 章（作者亲手加的）：功能：作者手加的老任务" in user
    assert "【有现有章表时】" in system and "沿用第几章" in system


def test_keep_some_rewrite_one_add_one(tmp_path):
    svc, nid, vol, card, _ = seeded(
        tmp_path,
        [reply(keep(1), chapter("改写后的第二章", 改写第几章=2), keep(3), chapter("全新的一章"))],
    )
    before = {c["position"]: c for c in rows(tmp_path, nid, vol, card)}
    sources_before = plan.chapter_sources(tmp_path, nid, card, volume=vol)
    done = svc.plan_card_chapters(nid, vol, card)
    sources_after = plan.chapter_sources(tmp_path, nid, card, volume=vol)
    assert done["chapters"] == 4
    assert done["summary"].startswith("保留第 1、3 章，改写了第 2 章，新增第 4 章")
    after = rows(tmp_path, nid, vol, card)
    assert [c["position"] for c in after] == [1, 2, 3, 4]
    assert after[0]["id"] == before[1]["id"] and after[2]["id"] == before[3]["id"]  # 沿用的章记录不变
    for no, new in ((1, after[0]), (3, after[2])):  # 内容取库里的，不是模型复述的
        assert (new["task"], new["end_state"], new["status"], sources_after[new["id"]]) == (
            before[no]["task"],
            before[no]["end_state"],
            "planned",
            sources_before[before[no]["id"]],
        )
    assert after[1]["task"] == "改写后的第二章" and after[1]["id"] != before[2]["id"]
    assert after[3]["task"] == "全新的一章" and after[3]["id"] not in {c["id"] for c in before.values()}
    assert before[4]["id"] not in {c["id"] for c in after}  # 没被沿用也没被改写的现有章被删掉
    assert after[3]["end_state"] == "魔物扑上来的前一刻。"
    got = cardplan.read_plan(tmp_path, nid, card, volume=vol)
    assert [c["position"] for c in got["chapters"]] == [1, 2, 3, 4]


def test_keeping_nothing_is_a_full_replan(tmp_path):
    svc, nid, vol, card, _ = seeded(tmp_path, [reply(chapter("甲"), chapter("乙"))])
    before = {c["id"] for c in rows(tmp_path, nid, vol, card)}
    done = svc.plan_card_chapters(nid, vol, card)
    assert done["summary"].startswith("重新排了 2 章")
    after = rows(tmp_path, nid, vol, card)
    assert [c["task"] for c in after] == ["甲", "乙"] and not before & {c["id"] for c in after}


def test_a_kept_chapter_may_move_but_only_with_a_reason(tmp_path):
    moved = reply(keep(3), keep(1))
    explained = reply(keep(3), keep(1, 理由="第 1 章的事要放在第 3 章之后"))
    svc, nid, vol, card, fake = seeded(tmp_path, [moved, explained])
    ids = {c["position"]: c["id"] for c in rows(tmp_path, nid, vol, card)}
    svc.plan_card_chapters(nid, vol, card)  # 第一次缺理由，被当格式错误重问
    assert len(fake.calls) == 2 and "理由" in fake.calls[1][1]
    assert [c["id"] for c in rows(tmp_path, nid, vol, card)] == [ids[3], ids[1]]


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (reply(keep(9), keep(1)), "不存在"),
        (reply(keep(1), keep(1)), "不止一次"),
        (reply(keep(2), chapter("x", 改写第几章=2)), "既被沿用又被改写"),
        (reply(keep(1), chapter("x", 改写第几章=9)), "不存在"),
        (reply(keep(1), chapter("")), "功能不能是空的"),
    ],
    ids=["missing-number", "reused-twice", "reused-and-rewritten", "rewrite-missing-number", "empty-new-chapter"],
)
def test_bad_reuse_is_retried_as_a_format_error_then_gives_up_without_touching_the_card(tmp_path, bad, message):
    svc, nid, vol, card, fake = seeded(tmp_path, [bad, bad, bad])
    before = shape(tmp_path, nid, vol, card)
    card_before = plan.read_card(tmp_path, nid, card, volume=vol)
    with pytest.raises(AgentOutputError, match=message):
        svc.plan_card_chapters(nid, vol, card)
    assert len(fake.calls) == 3  # 第一次加最多再问 2 次
    assert shape(tmp_path, nid, vol, card) == before
    assert plan.read_card(tmp_path, nid, card, volume=vol) == card_before


def test_reuse_is_refused_when_the_card_has_no_chapters(tmp_path):
    fake = FakeChat(responses=[reply(keep(1), chapter("x"))] * 3)
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 入山\n\n主角入山拜师", volume=vol)
    with pytest.raises(AgentOutputError, match="没有章表"):
        svc.plan_card_chapters(nid, vol, card)
    assert rows(tmp_path, nid, vol, card) == []


def test_cells_the_author_touched_stay_and_kept_chapters_keep_the_authors_text(tmp_path):
    svc, nid, vol, card, _ = seeded(tmp_path, [reply(keep(4), chapter("新的"), 终点="模型想改的终点")])
    plan.set_card_endpoint(tmp_path, nid, card, "作者定的终点", volume=vol)  # 作者亲手改：记"作者改过"
    plan.update_chapter(
        tmp_path, nid, card, rows(tmp_path, nid, vol, card)[0]["id"], {"task": "作者改过的任务"}, volume=vol
    )
    svc.plan_card_chapters(nid, vol, card)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["endpoint"] == "作者定的终点"
    assert rows(tmp_path, nid, vol, card)[0]["task"] == OLD_TASKS[3]  # 沿用的第 4 章内容没变


def test_rejecting_restores_the_whole_plan_including_kept_chapters(tmp_path):
    svc, nid, vol, card, _ = seeded(
        tmp_path, [reply(keep(1), chapter("改写后的第二章", 改写第几章=2), keep(3), chapter("全新的一章"))]
    )
    before = shape(tmp_path, nid, vol, card)
    plan_before = cardplan.read_plan(tmp_path, nid, card, volume=vol)
    svc.plan_card_chapters(nid, vol, card)
    assert shape(tmp_path, nid, vol, card) != before
    svc.reject(nid, vol, card)
    assert shape(tmp_path, nid, vol, card) == before
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol) == plan_before
    assert plan.read_card(tmp_path, nid, card, volume=vol)["pending"] == ""


def test_input_without_existing_chapters_is_exactly_the_old_input(tmp_path):
    fake = FakeChat(responses=[plan_reply(3)])
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 入山\n\n主角入山拜师", volume=vol)
    svc.plan_card_chapters(nid, vol, card)
    system, user = fake.calls[0]
    assert "现有章表" not in user and not user.endswith("\n")
    kwargs = {"card_body": "x", "idea": "", "answers": [], "outline": "", "settings": [], "people": []}
    assert context.plan_chapters_input(**kwargs, existing_chapters=[]) == context.plan_chapters_input(**kwargs)
    # 系统提示词：没有"有现有章表时"那一段，其余和 plan_chapters.md 原文只差占位符
    assert "有现有章表" not in system and "沿用第几章" not in system
    original = load_prompt("plan_chapters").partition("\n【有现有章表时】")[0].rstrip("\n") + "\n"
    assert (
        system
        == plan_card._system_prompt(None)
        == original.replace("{{min_chapters}}", "2")
        .replace("{{max_chapters}}", "20")
        .replace("{{chapter_count}}", "（本次没有指定）")
    )


def test_summary_wording():
    chapters = [{"reuse": 1}, {"replaces": 2}, {"reuse": 3}, {}]
    assert plan_card._plan_summary(chapters, had_existing=True) == "保留第 1、3 章，改写了第 2 章，新增第 4 章"
    assert plan_card._plan_summary([{"reuse": 1}, {"reuse": 2}], had_existing=True) == "保留第 1、2 章"
    assert plan_card._plan_summary([{}, {}, {}], had_existing=True) == "重新排了 3 章"
    assert plan_card._plan_summary([{}, {}, {}], had_existing=False) == "AI 规划了 3 章"


def test_summary_goes_to_the_change_log(tmp_path):
    from novel_platform.storage import changes

    svc, nid, vol, card, _ = seeded(tmp_path, [reply(keep(1), keep(2), chapter("新"), 缺信息的问题=["谁？"])])
    done = svc.plan_card_chapters(nid, vol, card)
    assert done["summary"].startswith("保留第 1、2 章，新增第 3 章。AI 规划时有 1 个问题没法定")
    assert done["summary"] in [r["summary"] for r in changes.read_changes(tmp_path, nid)]


# ---- 规划期间章表被改：沿用按位置号取，落库时核对章 id ----


def _snapshot_of_card(tmp_path, nid, vol, card):
    return (
        shape(tmp_path, nid, vol, card),
        plan.read_card(tmp_path, nid, card, volume=vol),
        cardplan.read_plan(tmp_path, nid, card, volume=vol),
    )


def _author_acts_during_planning(fake, tmp_path, nid, vol, card, act) -> dict:
    """模型被调用时作者先动手（act），并记下动完之后的样子；落库被拒时库里应该还是这个样子。"""
    seen: dict = {}

    def hook():
        act()
        seen["state"] = _snapshot_of_card(tmp_path, nid, vol, card)

    fake.hook = hook
    return seen


def test_a_chapter_deleted_while_the_model_was_working_refuses_the_whole_plan(tmp_path):
    svc, nid, vol, card, fake = seeded(tmp_path, [reply(keep(1), keep(2))])
    first = rows(tmp_path, nid, vol, card)[0]["id"]
    seen = _author_acts_during_planning(
        fake, tmp_path, nid, vol, card, lambda: plan.delete_chapter(tmp_path, nid, vol, card, first)
    )
    with pytest.raises(InvalidInput, match="规划期间章表变了，请重新规划"):
        svc.plan_card_chapters(nid, vol, card)
    assert len(rows(tmp_path, nid, vol, card)) == 3  # 删章生效了
    assert _snapshot_of_card(tmp_path, nid, vol, card) == seen["state"]  # 规划一点没改
    assert plan.read_card(tmp_path, nid, card, volume=vol)["pending"] == ""


def test_a_chapter_added_while_the_model_was_working_refuses_the_plan_too(tmp_path):
    # 不拒绝的话，作者刚加的章不在沿用也不在改写里，会被当成"被删掉"悄悄丢掉
    svc, nid, vol, card, fake = seeded(tmp_path, [reply(keep(1), keep(2))])
    seen = _author_acts_during_planning(
        fake,
        tmp_path,
        nid,
        vol,
        card,
        lambda: plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="期间加的"),
    )
    with pytest.raises(InvalidInput, match="规划期间章表变了"):
        svc.plan_card_chapters(nid, vol, card)
    assert [c["task"] for c in rows(tmp_path, nid, vol, card)][-1] == "期间加的"
    assert _snapshot_of_card(tmp_path, nid, vol, card) == seen["state"]


def test_a_full_replan_does_not_depend_on_the_old_chapters(tmp_path):
    svc, nid, vol, card, fake = seeded(tmp_path, [reply(chapter("甲"), chapter("乙"))])
    first = rows(tmp_path, nid, vol, card)[0]["id"]
    fake.hook = lambda: plan.delete_chapter(tmp_path, nid, vol, card, first)
    assert svc.plan_card_chapters(nid, vol, card)["chapters"] == 2
    assert [c["task"] for c in rows(tmp_path, nid, vol, card)] == ["甲", "乙"]


# ---- 沿用章的人物状态变化和资源变化 ----


def seeded_with_changes(tmp_path, responses):
    """seeded 再加一个人物罗兰：第 1 章有一条人物状态变化和一条资源变化，第 2 章有一条资源变化。"""
    svc, nid, vol, card, fake = seeded(tmp_path, responses)
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(Person(id=fake_id("per"), faction_id=fake_id("fac"), position=1, name="罗兰", body="少年"))
    resources.add_resource(tmp_path, nid, fake_id("per"), "银币")
    first, second = (c["id"] for c in rows(tmp_path, nid, vol, card)[:2])
    cardplan.add_shift(
        tmp_path,
        nid,
        card,
        {"kind": "person", "person_id": fake_id("per"), "chapter_id": first, "before": "怕", "after": "不怕"},
        volume=vol,
    )
    with db.session(tmp_path, nid) as s:
        s.get(Card, card).planned_resources = [
            {"person_id": fake_id("per"), "resource": "银币", "kind": "使用", "chapter_id": first, "note": "买路"},
            {"person_id": fake_id("per"), "resource": "银币", "kind": "使用", "chapter_id": second, "note": "第二章"},
        ]
    return svc, nid, vol, card, fake, first, second


def person_shifts(tmp_path, nid, vol, card):
    return [s for s in cardplan.read_plan(tmp_path, nid, card, volume=vol)["shifts"] if s["kind"] == "person"]


def position_of(tmp_path, nid, vol, card, chapter_id):
    return next(c["position"] for c in rows(tmp_path, nid, vol, card) if c["id"] == chapter_id)


def test_kept_chapters_keep_their_shifts_and_resource_changes_under_the_new_number(tmp_path):
    svc, nid, vol, card, _fake, first, second = seeded_with_changes(
        tmp_path, [reply(chapter("新开头"), keep(1), keep(2))]
    )
    svc.plan_card_chapters(nid, vol, card)
    shifts = person_shifts(tmp_path, nid, vol, card)
    assert [(s["chapter_id"], s["before"], s["after"]) for s in shifts] == [(first, "怕", "不怕")]
    assert position_of(tmp_path, nid, vol, card, first) == 2  # 第 1 章挪到了第 2 位，变化跟着走
    planned = cardplan.read_plan(tmp_path, nid, card, volume=vol)["planned_resources"]
    assert sorted((r["chapter_id"], r["position"], r["note"]) for r in planned) == sorted(
        [(first, 2, "买路"), (second, 3, "第二章")]
    )


def test_rewritten_and_new_chapters_take_the_models_changes_and_kept_ones_ignore_the_models(tmp_path):
    shift = {"人物": "罗兰", "从": "冷", "到": "暖", "发生在章": 1}
    gain = {"人物": "罗兰", "资源": "钥匙", "变化": "获得", "发生在章": 3, "说明": "新增章里得到"}
    stray = {"人物": "罗兰", "从": "多余", "到": "多余", "发生在章": 2}  # 指向沿用章：不采用
    svc, nid, vol, card, _fake, _first, _second = seeded_with_changes(
        tmp_path,
        [
            reply(
                chapter("改写后的第一章", 改写第几章=1),
                keep(2),
                chapter("新增章"),
                人物状态变化=[shift, stray],
                资源变化=[gain],
            )
        ],
    )
    svc.plan_card_chapters(nid, vol, card)
    shifts = person_shifts(tmp_path, nid, vol, card)
    assert [(s["before"], s["after"]) for s in shifts] == [("冷", "暖")]  # 被改写的第 1 章原来的变化没了
    assert position_of(tmp_path, nid, vol, card, shifts[0]["chapter_id"]) == 1
    planned = cardplan.read_plan(tmp_path, nid, card, volume=vol)["planned_resources"]
    assert sorted((r["resource"], r["position"], r["note"]) for r in planned) == [
        ("钥匙", 3, "新增章里得到"),
        ("银币", 2, "第二章"),  # 沿用的第 2 章（现在第 2 位）的资源变化留着
    ]


def test_rejecting_restores_the_changes_of_kept_chapters_too(tmp_path):
    svc, nid, vol, card, _fake, first, _second = seeded_with_changes(
        tmp_path, [reply(chapter("新开头"), keep(1), keep(2))]
    )
    before = _snapshot_of_card(tmp_path, nid, vol, card)
    svc.plan_card_chapters(nid, vol, card)
    assert _snapshot_of_card(tmp_path, nid, vol, card) != before
    svc.reject(nid, vol, card)
    assert _snapshot_of_card(tmp_path, nid, vol, card) == before
    assert [s["chapter_id"] for s in person_shifts(tmp_path, nid, vol, card)] == [first]


def test_the_model_sees_the_existing_changes_and_is_told_the_program_keeps_them(tmp_path):
    svc, nid, vol, card, fake, _first, _second = seeded_with_changes(tmp_path, [reply(keep(1), keep(2))])
    svc.plan_card_chapters(nid, vol, card)
    system, user = fake.calls[0]
    assert "人物状态变化：罗兰：怕→不怕；资源变化：罗兰使用银币" in user
    assert "沿用的章已有的人物状态变化和资源变化（【现有章表】里列着）由程序保留" in system


def all_person_shifts(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return [
            (x.id, x.chapter_id, x.person_id, x.before, x.after) for x in s.scalars(select(Shift).order_by(Shift.id))
        ]


def delete_roland(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Person, fake_id("per")))


def test_a_kept_chapter_whose_person_was_deleted_is_still_kept(tmp_path):
    svc, nid, vol, card, _fake, first, _second = seeded_with_changes(
        tmp_path, [reply(chapter("新开头"), keep(1), keep(2))]
    )
    delete_roland(tmp_path, nid)
    before = all_person_shifts(tmp_path, nid)
    assert [(b[1], b[2]) for b in before] == [(first, None)]  # 人物删了，变化行还在，person_id 空了
    svc.plan_card_chapters(nid, vol, card)
    after = all_person_shifts(tmp_path, nid)
    assert after == before  # 同一行（id 不变），没有重复
    assert position_of(tmp_path, nid, vol, card, first) == 2  # 章号跟着新位置


def test_the_person_deleted_while_the_model_was_working_does_not_fail_the_plan(tmp_path):
    svc, nid, vol, card, fake, first, _second = seeded_with_changes(tmp_path, [reply(keep(1), keep(2))])
    fake.hook = lambda: delete_roland(tmp_path, nid)
    svc.plan_card_chapters(nid, vol, card)
    assert [(b[1], b[2]) for b in all_person_shifts(tmp_path, nid)] == [(first, None)]


def test_kept_shifts_are_not_duplicated_by_a_replan(tmp_path):
    svc, nid, vol, card, _fake, _first, _second = seeded_with_changes(tmp_path, [reply(keep(1), keep(2))])
    before = all_person_shifts(tmp_path, nid)
    svc.plan_card_chapters(nid, vol, card)
    assert all_person_shifts(tmp_path, nid) == before


def test_rejecting_after_the_person_was_deleted_restores_the_same_shift_rows(tmp_path):
    svc, nid, vol, card, _fake, _first, _second = seeded_with_changes(
        tmp_path, [reply(chapter("新开头"), keep(1), keep(2))]
    )
    delete_roland(tmp_path, nid)
    before = all_person_shifts(tmp_path, nid)
    svc.plan_card_chapters(nid, vol, card)
    svc.reject(nid, vol, card)
    assert all_person_shifts(tmp_path, nid) == before
