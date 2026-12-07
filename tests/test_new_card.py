"""新建一张建议卡（聊天 create_card 走的 Service.create_card）：拆章落库、重问、失败不留半张卡。模型是假的。"""

import json

import pytest
from conftest import CAST_GUIDE, PLAN_GUIDE, FakeChat, plan_reply

from novel_platform import overview
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.service import Service
from novel_platform.storage import cardplan, changes, docs, plan, undo
from novel_platform.writing.write_chapter import write_chapter

CARD = "# 初见\n\n## 核心\n正文一"


@pytest.fixture(autouse=True)
def _clean_undo_store():
    undo._store.clear()
    yield
    undo._store.clear()


def plan_book(tmp_path, responses):
    """有两个派系（主角派系、敌对派系）的书；主角派系里有罗兰，总纲有内容。返回 (svc, nid, fake, 罗兰的 id)。"""
    fake = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: fake, CAST_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    docs.write_doc(tmp_path, nid, docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["id"], "全书的方向。")
    hero = docs.find_by_name(tmp_path, nid, "主角派系", svc.categories)
    roland = docs.add_person(tmp_path, nid, hero["id"], {"name": "罗兰", "tags": [], "body": "被赶出城的少年。"})
    return svc, nid, fake, roland["id"]


def make_card(svc, nid, **kwargs):
    """在第一卷建卡，返回 (卷, 卡 id, 章计划, create_card 的结果)。"""
    vol = plan.first_volume(svc.root, nid)
    made = svc.create_card(nid, vol, outline=CARD, **kwargs)
    return vol, made["card_id"], cardplan.read_plan(svc.root, nid, made["card_id"], volume=vol), made


def test_create_card_plans_chapters_shifts_and_endpoint_and_lists_the_open_questions(tmp_path):
    reply = json.loads(plan_reply(4))
    reply["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "罗兰"}, {"类型": "设定", "名称": "总纲"}]
    reply["章表"][0]["不发的东西"] = [
        {"名称": "蕾亚", "类型": "人物", "关键词": []},
        {"名称": "魔物的真相", "类型": "情节", "关键词": ["魔物", "魔物"]},
    ]
    reply["人物状态变化"] = [{"人物": "罗兰", "从": "怕", "到": "不怕", "发生在章": 4}]
    reply["缺信息的问题"] = ["小队有几个人？", "各自什么性格？"]
    svc, nid, fake, roland = plan_book(tmp_path, [json.dumps(reply, ensure_ascii=False)])
    vol, card_id, got, made = make_card(svc, nid)

    card = plan.read_card(tmp_path, nid, card_id, volume=vol)
    assert (card["source"], card["pending"], card["idea"]) == ("ai", "new", "")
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
    # 规划时没法定的问题完整写进这次改动的说明，聊天的"已新建"行里作者看得到
    summary = next(c["summary"] for c in changes.read_changes(tmp_path, nid) if c["ref"] == f"card:{card_id}")
    assert "AI 规划时有 2 个问题没法定：1. 小队有几个人？；2. 各自什么性格？" in summary
    # 规划那一次调用拿到的是卡纲、名单和章数范围
    assert "正文一" in fake.calls[0][1] and "罗兰：被赶出城的少年。" in fake.calls[0][1]
    assert "章数在 2 到 20 之间" in fake.calls[0][0]  # 章数范围在系统提示词里
    (suggestion,) = overview.suggestions(tmp_path, nid, vol)
    assert suggestion["card_id"] == card_id and suggestion["state"] == "new" and suggestion["chapters"]
    # 撤销这张新卡，连章和变化一起没
    changes.undo_change(tmp_path, nid, made["change_id"], svc.categories)
    assert plan.read_cards(tmp_path, nid, volume=vol) == []


def test_a_new_card_can_really_write_its_first_chapter(tmp_path):
    chapter = "# 入席\n\n罗兰走进林子。"
    svc, nid, _, _ = plan_book(tmp_path, [plan_reply(3), chapter, "概述。"])
    vol, card_id, got, _ = make_card(svc, nid)
    assert plan.next_to_write(got["chapters"])["id"] == got["chapters"][0]["id"]  # 有待写章可写，且带着本章任务
    events = list(write_chapter(svc, nid, vol, card_id, mode="new"))
    assert events[-1]["event"] == "done" and "next" not in events[-1]["data"]
    after = cardplan.read_plan(tmp_path, nid, card_id, volume=vol)["chapters"]
    assert [c["status"] for c in after] == ["done", "planned", "planned"]
    assert after[0]["task"] == "第1章要做的事"  # 计划没丢


def test_three_bad_plans_give_up_with_the_concrete_reason_and_leave_no_card(tmp_path):
    unknown = json.loads(plan_reply(3))
    unknown["章表"][1]["需要的设定"] = [{"类型": "设定", "名称": "不存在的城"}]
    bad = json.dumps(unknown, ensure_ascii=False)
    svc, nid, fake, _ = plan_book(tmp_path, [bad, bad, bad])
    with pytest.raises(AgentOutputError, match="「不存在的城」不在名单里"):
        make_card(svc, nid)
    assert len(fake.calls) == 3
    assert plan.read_cards(tmp_path, nid, volume=plan.first_volume(tmp_path, nid)) == []


def test_a_name_not_on_the_roster_is_asked_again_and_the_second_answer_is_used(tmp_path):
    unknown = json.loads(plan_reply(2))
    unknown["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "路人甲"}]
    good = json.loads(plan_reply(2))
    good["章表"][0]["需要的设定"] = [{"类型": "人物", "名称": "罗兰"}]
    replies = [json.dumps(r, ensure_ascii=False) for r in (unknown, good)]
    svc, nid, fake, roland = plan_book(tmp_path, replies)
    assert make_card(svc, nid)[2]["chapters"][0]["needs"] == [f"person:{roland}"]
    assert len(fake.calls) == 2 and fake.calls[0][0] == fake.calls[1][0]  # 系统提示词不变
    assert fake.calls[1][1].startswith(fake.calls[0][1]) and "路人甲" in fake.calls[1][1].split("上次输出不合格：")[1]


def test_people_with_the_same_name_in_two_factions_are_told_apart_by_faction(tmp_path):
    svc, nid, fake, roland = plan_book(tmp_path, [])
    enemy = docs.find_by_name(tmp_path, nid, "敌对派系", svc.categories)
    other = docs.add_person(tmp_path, nid, enemy["id"], {"name": "罗兰", "tags": [], "body": "同名的敌人。"})
    shift = {"人物": "罗兰（敌对派系）", "从": "", "到": "投降", "发生在章": 2}
    fake.refill(plan_reply(2, 人物状态变化=[shift]))
    got = make_card(svc, nid)[2]
    plan_input = fake.calls[0][1]
    assert "罗兰（主角派系）：被赶出城的少年。" in plan_input and "罗兰（敌对派系）：同名的敌人。" in plan_input
    (change,) = got["shifts"]
    assert change["person_id"] == other["id"] != roland


def test_a_plan_that_cannot_be_saved_leaves_no_half_card(tmp_path, monkeypatch):
    svc, nid, _, _ = plan_book(tmp_path, [plan_reply(3)])

    def broken(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(cardplan, "replace_plan", broken)
    with pytest.raises(InvalidInput, match="写不进去"):
        make_card(svc, nid)
    assert plan.read_cards(tmp_path, nid, volume=plan.first_volume(tmp_path, nid)) == []  # 新建的卡被收回
    assert [c for c in changes.read_changes(tmp_path, nid) if c["ref"].startswith("card:")] == []


def test_the_authors_words_are_kept_on_the_new_card_and_used_when_replanning(tmp_path):
    svc, nid, fake, _ = plan_book(tmp_path, [plan_reply(3)])
    vol, card_id, _, _ = make_card(svc, nid, idea="想要一个出人意料的开头")
    assert plan.read_card(tmp_path, nid, card_id, volume=vol)["idea"] == "想要一个出人意料的开头"
    fake.refill(plan_reply(3))
    svc.plan_card_chapters(nid, vol, card_id)
    assert "作者的一句话想法：想要一个出人意料的开头" in fake.calls[-1][1]


@pytest.mark.parametrize("used", ["accepted", "written", "partial"])
def test_undo_refuses_to_delete_a_new_card_the_author_has_started_using(tmp_path, used):
    chapter = "# 入席\n\n罗兰走进林子。"
    svc, nid, _, _ = plan_book(tmp_path, [plan_reply(2), chapter, "概述。"])
    vol, card_id, got, made = make_card(svc, nid)
    first = got["chapters"][0]["id"]
    if used == "accepted":
        svc.mark_accepted(nid, vol, card_id)
        reason = "已经采纳了"
    elif used == "written":
        list(write_chapter(svc, nid, vol, card_id, mode="new"))  # 开始写就是认可
        reason = "已经采纳了"
    else:  # 卡还是建议状态，只有一章写到一半
        plan.write_chapter_partial(tmp_path, nid, card_id, "入席", "罗兰走进", chapter_id=first, volume=vol)
        reason = "写好或写到一半的章"

    assert not changes.can_undo(tmp_path, nid, made["change_id"], svc.categories)
    with pytest.raises(InvalidInput, match=reason):
        changes.undo_change(tmp_path, nid, made["change_id"], svc.categories)

    after = cardplan.read_plan(tmp_path, nid, card_id, volume=vol)["chapters"]
    assert [c["id"] for c in after] == [c["id"] for c in got["chapters"]]
    if used != "accepted":
        assert plan.read_chapter(tmp_path, nid, first)["body"].startswith("罗兰走进")
