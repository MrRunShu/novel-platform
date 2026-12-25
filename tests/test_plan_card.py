"""对一张已有的故事卡让 AI 规划章表：函数、Service、HTTP 接口、聊天工具。模型一律是假的。"""

import json

import builders
import pytest
from conftest import (
    CAST_GUIDE,
    GUIDE,
    PLAN_GUIDE,
    FakeChat,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    fake_id,
    plan_reply,
    usable_tools,
    write_skill,
)
from fastapi.testclient import TestClient
from sqlalchemy import select

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm import context
from novel_platform.planning import plan_card
from novel_platform.service import Service
from novel_platform.skills import retrieve
from novel_platform.storage import (
    cardplan,
    cardstore,
    changes,
    chapterstore,
    checks,
    db,
    docs,
    ledger,
    lines,
    novels,
    resources,
    seeds,
    shelf,
    undo,
    units,
)
from novel_platform.storage.models import Card, Chapter, Doc, Fact, Faction, Line, Person, Resource, Seed, Volume

TOOL = ("plan_card_chapters", {})


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def book(tmp_path, responses=(), model=None):
    model = model or FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = builders.volume(tmp_path, nid)
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 入山\n\n主角入山拜师", volume_id=vol)
    return svc, nid, vol, card, model


def chapters(tmp_path, nid, card):
    return chapterstore.read_card_chapters(tmp_path, nid, card, statuses=chapterstore.CHAPTER_STATUSES)


def test_plans_an_existing_card_and_logs_the_open_questions(tmp_path):
    reply = plan_reply(4, 缺信息的问题=["师父是谁？", "入山为什么？"])
    svc, nid, _, card, fake = book(tmp_path, [reply])
    done = svc.plan_card_chapters(nid, card)
    assert done["chapters"] == 4 and "AI 规划了 4 章" in done["summary"]
    got = cardplan.read_plan(tmp_path, nid, card)
    assert [(c["position"], c["status"]) for c in got["chapters"]] == [(n, "planned") for n in (1, 2, 3, 4)]
    assert got["endpoint"] == "魔物扑上来的前一刻。"
    assert "主角入山拜师" in fake.calls[0][1]  # 用卡纲当故事想法
    [record] = changes.read_changes(tmp_path, nid)
    assert record["who"] == "ai" and record["ref"] == f"card:{card}"
    assert "AI 规划了 4 章" in record["summary"]
    assert "AI 规划时有 2 个问题没法定：1. 师父是谁？；2. 入山为什么？" in record["summary"]
    assert "没法定" in done["summary"]


def test_no_questions_means_no_question_note(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [plan_reply(3)])
    assert "没法定" not in svc.plan_card_chapters(nid, card)["summary"]


@pytest.mark.parametrize("kind", ["partial", "done"])
def test_refuses_when_the_card_has_a_written_chapter_and_never_calls_the_model(tmp_path, kind):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    if kind == "partial":
        chapterstore.write_chapter_partial(tmp_path, nid, card, "半", "半截")
    else:
        chapterstore.add_card_chapter(tmp_path, nid, card, "一", "正文")
    before = chapters(tmp_path, nid, card)
    with pytest.raises(InvalidInput) as caught:
        svc.plan_card_chapters(nid, card)
    assert str(caught.value) == cardplan.HAS_WRITTEN and "先把这些章删掉" in cardplan.HAS_WRITTEN
    assert fake.calls == [] and chapters(tmp_path, nid, card) == before
    assert changes.read_changes(tmp_path, nid) == []


def test_replans_a_card_with_only_planned_chapters_and_rejecting_restores_it(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [plan_reply(4)])
    cardstore.set_card_endpoint(tmp_path, nid, card, "老终点")
    chapterstore.add_planned_chapter(tmp_path, nid, card, task="老任务")
    old = cardplan.read_plan(tmp_path, nid, card)
    assert svc.plan_card_chapters(nid, card)["chapters"] == 4
    assert cardstore.read_card(tmp_path, nid, card)["pending"] == "replan"
    assert len(chapters(tmp_path, nid, card)) == 4
    svc.reject(nid, card)
    assert cardplan.read_plan(tmp_path, nid, card) == old


def test_refuses_while_the_card_is_being_written(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    handle = svc.writers.start((nid, card))
    with pytest.raises(InvalidInput, match="正在写章"):
        svc.plan_card_chapters(nid, card)
    assert fake.calls == []
    svc.writers.release(handle)
    assert svc.plan_card_chapters(nid, card)["chapters"] == 3


def test_api_generates_and_refuses(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [plan_reply(3)])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/cards/{card}/plan/generate"
    ok = client.post(url)
    assert ok.status_code == 200 and ok.json()["chapters"] == 3
    chapterstore.add_card_chapter(tmp_path, nid, card, "一", "正文")
    again = client.post(url)
    assert again.status_code == 400 and "先把这些章删掉" in json.dumps(again.json(), ensure_ascii=False)
    assert client.post(f"/api/novels/{nid}/cards/{'0' * 12}/plan/generate").status_code == 404


def test_api_refuses_while_writing(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [plan_reply(3)])
    client = TestClient(create_app(svc))
    handle = svc.writers.start((nid, card))
    assert client.post(f"/api/novels/{nid}/cards/{card}/plan/generate").status_code == 400
    svc.writers.release(handle)


def chat_book(tmp_path, script, planner):
    """聊天用的假模型和规划用的假模型是两个：规划那次调用走 get_model，这里让它返回聊天模型，所以把规划回复接在脚本后面不行；
    改为替换 Service.plan_card_chapters 的模型来源——直接给 model_for 换成规划假模型。"""
    chat_model = FakeToolChat(script=list(script))
    svc, nid, _, card, _ = book(tmp_path, model=chat_model)
    svc.model_for = lambda novel_id, job: planner  # 规划调用用它
    return svc, nid, card, chat_model


def test_chat_tool_plans_the_card_and_tells_the_model(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    svc, nid, card, chat_model = chat_book(
        tmp_path, [ai_message("我来规划。", TOOL), ai_message("规划了 3 章。")], planner
    )
    events = list(chat_send(svc, nid, f"card:{card}", "重新帮我规划一下这个故事卡"))
    assert [e["event"] for e in events if e["event"] != "token"][-1] == "done"
    assert len(chapters(tmp_path, nid, card)) == 3
    texts = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert len(texts) == 1 and "AI 规划了 3 章" in texts[0] and "聚焦模式" in texts[0] and "采纳" in texts[0]
    [planned] = [e for e in events if e["event"] == "planned"]
    assert planned["data"] == {"chapters": 3} and not [e for e in events if e["event"] == "changed"]
    # 刷新页面后不重放
    assert all(m.get("event") != "planned" for m in chat_history(svc, nid, f"card:{card}")["messages"])


def test_chat_tool_reports_existing_chapters_to_the_model(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    svc, nid, card, chat_model = chat_book(tmp_path, [ai_message("", TOOL), ai_message("已经有章了。")], planner)
    chapterstore.add_card_chapter(tmp_path, nid, card, "一", "正文")
    events = list(chat_send(svc, nid, f"card:{card}", "重新规划"))
    assert not [e for e in events if e["event"] == "planned"]
    texts = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert len(texts) == 1 and "先把这些章删掉" in texts[0]
    assert planner.calls == [] and len(chapters(tmp_path, nid, card)) == 1


def test_the_tool_exists_only_on_card_pages(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)

    def names(scope):
        return {t.name for t in usable_tools(svc.chat._tool_context(nid, scope))}

    assert "plan_card_chapters" in names(f"card:{card}")
    assert "plan_card_chapters" not in names("world") and "plan_card_chapters" not in names(f"volume:{vol}")


# ---- 规划的输入：线库、人物状态与资源、上一张卡的终点、前面各卡概要、卡纲上的想法 ----


def _person(svc, tmp_path, nid, name="罗兰"):
    """规划名单里的人物：直接写库，不依赖哪个世界观指导文件有"派系"。"""
    with db.session(tmp_path, nid) as s:
        s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
        s.add(
            Person(
                id=fake_id("per"), faction_id=fake_id("fac"), position=1, name=name, body="被赶出城的少年，一路向北。"
            )
        )
    return {"id": fake_id("per")}


def _set_card(tmp_path, nid, card, **fields):
    with db.session(tmp_path, nid) as s:
        for key, value in fields.items():
            setattr(s.get(Card, card), key, value)


def test_the_planning_input_carries_the_library_people_resources_endpoint_earlier_cards_and_the_card_page(tmp_path):
    svc, nid, vol, first, fake = book(tmp_path, [plan_reply(3)])
    person = _person(svc, tmp_path, nid)
    # 前一张已认可的卡：卡纲有"故事介绍"，终点已定
    cardstore.write_card(tmp_path, nid, first, "# 入山\n\n## 故事介绍\n\n主角上山拜师，被师父收下。后面还有很长的话。")
    cardstore.set_card_endpoint(tmp_path, nid, first, "他进了山门。")
    second = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, second, "# 下山\n\n主角下山", volume_id=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Volume, vol).tone = "压抑"
    open_line = lines.create_line(tmp_path, nid, "红祭司", "查清仪式")
    chapter = chapterstore.add_planned_chapter(tmp_path, nid, first)
    lines.add_record(tmp_path, nid, open_line["id"], "第二张高背椅", chapter_id=chapter["id"])
    lines.add_record(tmp_path, nid, open_line["id"], "没记位置的原文")
    lines.add_record(tmp_path, nid, open_line["id"], "待确认的记录原文", state="pending")
    closed = lines.create_line(tmp_path, nid, "旧案", "已了结的")
    lines.add_record(tmp_path, nid, closed["id"], "旧案了结", closes_line=True)
    lines.create_line(tmp_path, nid, "待定线", "候选", state="pending")
    resources.set_state(tmp_path, nid, person["id"], "立场", "中立")
    resources.add_resource(tmp_path, nid, person["id"], "银币", "几枚")
    resources.add_resource(tmp_path, nid, person["id"], "待确认的宝剑", state="pending")
    _set_card(
        tmp_path,
        nid,
        second,
        idea="想写下山",
        people=[person["id"]],
        attached_lines=[open_line["id"]],
        questions=[{"q": "师父是谁？", "a": "老陈"}, {"q": "还没答的问题", "a": ""}],
    )

    svc.plan_card_chapters(nid, second)
    system, user = fake.calls[0]
    assert "章数在 2 到 20 之间" in system and "{{" not in system
    assert "作者的一句话想法：想写下山" in user and "作者指定这张卡对应的人物：罗兰" in user
    assert "- 问：师父是谁？\n  答：老陈" in user and "还没答的问题" not in user  # 只带已回答的
    assert "这一卷的基调：压抑" in user
    assert "罗兰：被赶出城的少年，一路向北。；状态：立场：中立；资源：银币［现在：持有］；相关的线：（无）" in user
    assert "待确认的宝剑" not in user  # 待确认的资源不进输入
    assert (
        "- 红祭司；作用：查清仪式；已有记录：" in user
        and "记录 " in user
        and "：入山·全书第 1 章，原文「第二张高背椅」" in user
    )
    assert "：（没记位置），原文「没记位置的原文」" in user
    assert "待确认的记录原文" not in user and "旧案" not in user and "待定线" not in user  # 只含已确认且没完的
    assert "用户指定要推进的线（可为空）：红祭司" in user
    assert "上一张卡的终点（可为空）：他进了山门。" in user
    assert "1. 入山：主角上山拜师，被师父收下。后面还有很长的话。；终点：他进了山门。" in user


def test_the_planning_input_writes_none_for_an_empty_library_and_no_earlier_cards(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "有埋下、收了什么再写一句））\n（无）" in user
    assert "上一张卡的终点（可为空）：\n前面各张卡的故事概要（按顺序，每张一两句话加终点）：\n（无）\n" in user


def test_prev_end_skips_unapproved_cards_and_falls_back_to_the_last_card_of_the_previous_volume(tmp_path):
    _, nid, _, first, _ = book(tmp_path)
    cardstore.set_card_endpoint(tmp_path, nid, first, "上一卷的终点")
    vol2 = shelf.create_volume(tmp_path, nid)
    suggested = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, suggested, "# 建议卡\n\n正文", pending="new", volume_id=vol2)
    cardstore.set_card_endpoint(tmp_path, nid, suggested, "还没认可的终点")
    target = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, target, "# 本卡\n\n正文", volume_id=vol2)
    got = plan_card.earlier_context(tmp_path, nid, card_id=target)
    # 前面的卡按故事的先后算，不管在不在同一卷里；还没认可的建议卡不算
    assert got["prev_end"] == "上一卷的终点" and len(got["earlier_cards"]) == 1
    cardstore.accept_card(tmp_path, nid, suggested)
    again = plan_card.earlier_context(tmp_path, nid, card_id=target)
    assert again["prev_end"] == "还没认可的终点" and [c["title"] for c in again["earlier_cards"]][-1] == "建议卡"
    assert len(again["earlier_cards"]) == 2


def test_the_planned_units_lines_and_candidate_lines_land_in_the_database(tmp_path):
    reply = json.loads(plan_reply(2))
    reply["新线候选"] = [{"名称": "红祭司", "作用": "查清仪式"}]
    reply["单元表"][0]["线"] = [{"线": "红祭司", "说明": "总说"}]
    reply["章表"][1]["线"] = [{"线": "红祭司", "说明": "高背椅"}]
    reply["缺信息的问题"] = ["要不要长期留着红祭司？"]
    svc, nid, _, card, _ = book(tmp_path, [json.dumps(reply, ensure_ascii=False)])
    svc.plan_card_chapters(nid, card)
    with db.session(tmp_path, nid) as s:
        line = s.scalars(select(Line)).one()
        assert (line.name, line.role, line.state) == ("红祭司", "查清仪式", "pending")
        row = s.get(Card, card)
        assert row.candidate_lines == [line.id]
        assert row.questions == [{"q": "要不要长期留着红祭司？", "a": ""}]
        assert units.card_units(s, card)[0].lines == [{"line_id": line.id, "note": "总说", "closes_line": False}]
        assert all(c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == card)))
    # 再规划一次（这回不提这条线）：没人动过的候选线不残留
    svc.model_for = lambda novel_id, job: FakeChat(responses=[plan_reply(2)])
    svc.plan_card_chapters(nid, card)
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Line)).all() == []


def test_a_planned_card_keeps_resource_changes_for_later(tmp_path):
    svc, nid, _, card, fake = book(tmp_path)
    person = _person(svc, tmp_path, nid)
    resources.add_resource(tmp_path, nid, person["id"], "银币")
    reply = plan_reply(
        3,
        资源变化=[
            {"人物": "罗兰", "资源": "银币", "变化": "使用", "发生在章": 2, "说明": "买路"},
            {"人物": "罗兰", "资源": "钥匙", "变化": "获得", "发生在章": 3, "说明": ""},
        ],
    )
    fake.responses, fake.i = [reply], 0
    svc.plan_card_chapters(nid, card)
    with db.session(tmp_path, nid) as s:
        chapters_ = list(s.scalars(select(Chapter).where(Chapter.card_id == card).order_by(Chapter.position)))
        assert s.get(Card, card).planned_resources == [
            {
                "person_id": person["id"],
                "resource": "银币",
                "kind": "使用",
                "chapter_id": chapters_[1].id,
                "note": "买路",
            },
            {"person_id": person["id"], "resource": "钥匙", "kind": "获得", "chapter_id": chapters_[2].id, "note": ""},
        ]
    assert "银币［现在：持有］" in fake.calls[0][1]  # 已有的资源进了输入，所以"使用银币"才合格


# ---- 重问与失败 ----


def test_a_bad_reply_is_asked_again_up_to_three_times_with_the_reason_appended_to_the_user_message(tmp_path, caplog):
    bad = plan_reply(1)  # 章数不够
    svc, nid, _, card, fake = book(tmp_path, [bad, bad, plan_reply(3)])
    with caplog.at_level("WARNING", logger="novel_platform.llm.client"):
        assert svc.plan_card_chapters(nid, card)["chapters"] == 3
    first, second, third = fake.calls
    assert first[0] == second[0] == third[0]  # 系统提示词不变
    assert second[1].startswith(first[1]) and "上次输出不合格：" in second[1] and "至少 2 章" in second[1]
    assert second[1].count("上次输出不合格") == third[1].count("上次输出不合格") == 1
    assert sum("至少 2 章" in r.getMessage() for r in caplog.records) == 2  # 每次重问记一条日志


def test_three_bad_replies_in_a_row_give_up_and_write_nothing(tmp_path):
    bad = plan_reply(1)
    svc, nid, _, card, fake = book(tmp_path, [bad, bad, bad, plan_reply(3)])
    with pytest.raises(AgentOutputError, match="至少 2 章"):
        svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 3
    assert chapters(tmp_path, nid, card) == [] and changes.read_changes(tmp_path, nid) == []


def test_a_failed_call_is_not_retried(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [])  # 假模型一次都答不了：调用本身失败
    with pytest.raises(LLMError):
        svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 1


def test_the_planning_input_sends_the_endpoint_and_summary_of_the_card_before_it(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    earlier = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, earlier, "# 序章\n\n## 故事介绍\n\n主角醒来发现自己在陌生的城里。", volume_id=vol)
    cardstore.set_card_endpoint(tmp_path, nid, earlier, "他走出了旅店。")
    later = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, later, "# 初见\n\n## 核心\n正文一", volume_id=vol)
    svc.plan_card_chapters(nid, later)
    user = fake.calls[0][1]
    assert "上一张卡的终点（可为空）：他走出了旅店。" in user
    assert "序章：主角醒来发现自己在陌生的城里。；终点：他走出了旅店。" in user


def test_people_with_the_same_name_in_two_factions_are_told_apart_by_faction(tmp_path):
    fake = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: fake, CAST_GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    bodies = {"主角派系": "被赶出城的少年。", "敌对派系": "同名的敌人。"}
    made = {}
    for faction, body in bodies.items():
        found = docs.find_by_name(tmp_path, nid, faction, svc.categories)
        made[faction] = docs.add_person(tmp_path, nid, found["id"], {"name": "罗兰", "tags": [], "body": body})["id"]
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 初见\n\n## 核心\n正文一")
    shift = {"人物": "罗兰（敌对派系）", "从": "", "到": "投降", "发生在章": 2}
    fake.refill(plan_reply(2, 人物状态变化=[shift]))
    svc.plan_card_chapters(nid, card)
    assert all(f"罗兰（{faction}）：{body}" in fake.calls[0][1] for faction, body in bodies.items())
    (change,) = cardplan.read_plan(tmp_path, nid, card)["shifts"]
    assert change["person_id"] == made["敌对派系"]


# ---- 作者的意见：原话进规划输入，不进卡 ----


def test_the_opinion_goes_into_the_planning_input_verbatim_and_never_into_the_card(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    opinion = "第二章让他先遇到师兄，\n不要直接见师父。"
    before = cardstore.read_card(tmp_path, nid, card)
    svc.plan_card_chapters(nid, card, opinion=opinion)
    assert f"作者对这次规划的意见（原话）：{opinion}" in fake.calls[0][1]
    after = cardstore.read_card(tmp_path, nid, card)
    assert after["idea"] == before["idea"] and opinion not in after["body"]


def test_no_opinion_means_no_opinion_line(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert "作者对这次规划的意见" not in fake.calls[0][1]


def test_an_opinion_too_long_is_refused_before_calling_the_model(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    with pytest.raises(InvalidInput):
        svc.plan_card_chapters(nid, card, opinion="长" * (checks.IDEA_MAX + 1))
    assert fake.calls == []


def test_the_api_takes_an_optional_opinion(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3), plan_reply(3)])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/cards/{card}/plan/generate"
    assert client.post(url, json={"opinion": "想要更紧凑"}).status_code == 200
    assert "作者对这次规划的意见（原话）：想要更紧凑" in fake.calls[0][1]
    assert client.post(url, json={"opinion": "长" * (checks.IDEA_MAX + 1)}).status_code == 422
    assert client.post(url).status_code == 200  # 不带请求体照旧
    assert "作者对这次规划的意见" not in fake.calls[1][1]


def test_the_chat_tool_passes_the_opinion_through_untouched(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    call = ("plan_card_chapters", {"opinion": "先写师兄"})
    svc, nid, card, _ = chat_book(tmp_path, [ai_message("", call), ai_message("好")], planner)
    list(chat_send(svc, nid, f"card:{card}", "按我说的重新规划"))
    assert "作者对这次规划的意见（原话）：先写师兄" in planner.calls[0][1]
    assert cardstore.read_card(tmp_path, nid, card)["idea"] == ""


def test_an_opinion_does_not_unlock_a_card_with_written_chapters(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    chapterstore.add_card_chapter(tmp_path, nid, card, "一", "正文")
    with pytest.raises(InvalidInput):
        svc.plan_card_chapters(nid, card, opinion="随便")
    assert fake.calls == []


# ---- 资源名带着状态后缀也能对上 ----


def _plan_with_resource(tmp_path, resource_name, existing=("银币",), kind="使用"):
    svc, nid, _, card, fake = book(tmp_path)
    person = _person(svc, tmp_path, nid)
    for name in existing:
        resources.add_resource(tmp_path, nid, person["id"], name)
    change = {"人物": "罗兰", "资源": resource_name, "变化": kind, "发生在章": 2, "说明": ""}
    fake.responses, fake.i = [plan_reply(3, 资源变化=[change])], 0
    svc.plan_card_chapters(nid, card)
    with db.session(tmp_path, nid) as s:
        return [r["resource"] for r in s.get(Card, card).planned_resources], list(s.scalars(select(Resource.name)))


@pytest.mark.parametrize("copied", ["银币［现在：持有］", "银币（持有）", "银币 （持有）", "银币"])
def test_a_resource_name_copied_with_its_status_suffix_still_matches(tmp_path, copied):
    planned, stored = _plan_with_resource(tmp_path, copied)
    assert planned == ["银币"] and stored == ["银币"]


def test_a_real_resource_name_with_brackets_is_matched_exactly_first(tmp_path):
    planned, _ = _plan_with_resource(tmp_path, "怀表（旧）", existing=("怀表（旧）", "怀表"))
    assert planned == ["怀表（旧）"]


def test_a_new_resource_gained_with_a_suffix_is_stored_without_it(tmp_path):
    planned, _ = _plan_with_resource(tmp_path, "钥匙［现在：持有］", kind="获得")
    assert planned == ["钥匙"]


def test_a_resource_that_does_not_exist_is_still_refused(tmp_path):
    with pytest.raises(AgentOutputError, match="不是他已有的"):
        _plan_with_resource(tmp_path, "金币［现在：持有］")


# ---- 设定已变 ----


def _planned_card_needing(tmp_path, kind="人物", name="罗兰"):
    svc, nid, _, card, fake = book(tmp_path)
    person = _person(svc, tmp_path, nid)
    reply = json.loads(plan_reply(3))
    reply["章表"][0]["需要的设定"] = [{"类型": kind, "名称": name}]
    fake.responses, fake.i = [json.dumps(reply, ensure_ascii=False)], 0
    svc.plan_card_chapters(nid, card)
    return svc, nid, card, person, fake


def test_changing_a_needed_person_after_planning_shows_up_in_stale_by_and_replanning_clears_it(tmp_path):
    svc, nid, card, person, fake = _planned_card_needing(tmp_path)
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == []
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == [{"name": "罗兰", "kind": "person"}]
    fake.responses, fake.i = [plan_reply(3)], 0
    svc.plan_card_chapters(nid, card)
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == []


def test_rewriting_a_person_with_the_same_content_is_not_a_change(tmp_path):
    _, nid, card, person, _ = _planned_card_needing(tmp_path)
    same = docs.get_person(tmp_path, nid, person["id"])
    docs.set_person(tmp_path, nid, person["id"], {"name": same["name"], "tags": same["tags"], "body": same["body"]})
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == []


def test_the_people_picked_on_the_card_count_too(tmp_path, monkeypatch):
    # 不依赖系统时钟精度：这台机器的 now() 约 15 毫秒才跳一次，规划时间和改人物的时间会相等（"晚于"就判成没改）
    ticks = iter(f"2026-01-01T00:00:00.{n:06d}+00:00" for n in range(1, 1000))
    monkeypatch.setattr(cardplan, "stamp", lambda: next(ticks))
    monkeypatch.setattr(docs, "stamp", lambda: next(ticks))
    svc, nid, _, card, _ = book(tmp_path, [plan_reply(3)])
    person = _person(svc, tmp_path, nid)
    _set_card(tmp_path, nid, card, people=[person["id"]])
    svc.plan_card_chapters(nid, card)
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "又改了。"})
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == [{"name": "罗兰", "kind": "person"}]


def test_a_card_planned_before_planned_at_existed_shows_no_hint(tmp_path):
    _, nid, card, person, _ = _planned_card_needing(tmp_path)
    _set_card(tmp_path, nid, card, planned_at="")
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == []


def test_rejecting_a_replan_restores_the_old_planned_at(tmp_path):
    svc, nid, card, person, fake = _planned_card_needing(tmp_path)
    svc.accept(nid, card)
    with db.session(tmp_path, nid) as s:
        stamp_before = s.get(Card, card).planned_at
    assert stamp_before
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    fake.responses, fake.i = [plan_reply(3)], 0
    svc.plan_card_chapters(nid, card)
    svc.reject(nid, card)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, card).planned_at == stamp_before
    assert cardplan.read_plan(tmp_path, nid, card)["stale_by"] == [{"name": "罗兰", "kind": "person"}]


def _rec(**over):
    base = {"label": "风起·入山·全书第 3 章", "chapter_gone": False, "start": None, "end": None}
    return base | over


def test_record_place_writes_the_chapter_only_when_the_record_has_one():
    assert plan_card._record_place(_rec()) == "风起·入山·全书第 3 章"
    assert plan_card._record_place(_rec(label="入山")) == "入山"  # 卡不在卷里、记录只挂着卡
    assert plan_card._record_place(_rec(label="入山", start=2, end=5)) == "入山，原文位置 2–5"
    assert plan_card._record_place(_rec(chapter_gone=True)) == "风起·入山·全书第 3 章（章已删）"
    assert plan_card._record_place(_rec(label="")) == "（没记位置）"


# ---- 章表开关和技巧 ----


def _reply_with_switches(*per_chapter):
    """合格的规划回复，第 n 章的「开关」取 per_chapter[n-1]。"""
    data = json.loads(plan_reply(len(per_chapter)))
    for chapter, switches in zip(data["章表"], per_chapter):
        chapter["开关"] = switches
    return json.dumps(data, ensure_ascii=False)


def test_planned_chapter_switches_land_in_the_database(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [_reply_with_switches(["打斗戏"], [], ["谈判戏", "打斗戏"])])
    svc.plan_card_chapters(nid, card)
    got = cardplan.read_plan(tmp_path, nid, card)
    assert [c["switches"] for c in got["chapters"]] == [["打斗戏"], [], ["谈判戏", "打斗戏"]]


def test_a_switch_name_outside_the_list_is_asked_again_with_the_reason(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [_reply_with_switches(["瞎编的戏"], [], []), plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 2
    assert "第 1 章的开关「瞎编的戏」不在开关名单里" in fake.calls[1][1]


def test_the_planning_input_lists_the_switches_and_the_existing_chapters_show_theirs(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    chapter = chapterstore.add_planned_chapter(tmp_path, nid, card, task="老任务")
    chapterstore.update_chapter(tmp_path, nid, card, chapter["id"], {"switches": ["打斗戏"]})
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "## 开关名单" in user and "\n谈判戏\n" in user
    assert "开关：打斗戏" in user


def test_the_planning_input_carries_the_found_skills_and_skips_them_with_an_empty_library(tmp_path, monkeypatch):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, card)  # conftest 把技巧库指向空目录
    assert len(fake.calls) == 1 and "## 可用的写作技巧" not in fake.calls[0][1]

    lib = tmp_path / "lib"
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲", purpose="甲的标志文字")
    write_skill(lib, "技巧乙", purpose="乙的标志文字")
    svc, nid, _, card, fake = book(tmp_path / "b2", [plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    [(_, user)] = fake.calls  # 没有「挑技巧」的那一次调用了
    assert "## 开关名单" in user and "## 可用的写作技巧" in user and "甲的标志文字" in user and "乙的标志文字" in user


def test_the_card_planning_query_has_the_fixed_task_the_genres_and_stays_short(tmp_path, monkeypatch, fake_embedder):
    lib = tmp_path / "lib"
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲")
    svc, nid, _, card, fake = book(tmp_path / "b", [plan_reply(3)])
    novels.set_genres(tmp_path / "b", nid, ["悬疑", "升级流"])
    svc.plan_card_chapters(nid, card)
    [query] = fake_embedder.queries
    assert query.startswith("为故事卡拆章") and "悬疑、升级流" in query  # B15
    assert len(query) <= retrieve.QUERY_CHARS


# ---- 伏笔和线的新字段 ----


def _plant_seed(tmp_path, nid, what, **fields):
    """一笔已经埋下、还没收的伏笔：给它一条线上的伏笔记录。"""
    line = fields.pop("line", None) or lines.create_line(tmp_path, nid, f"{what}的线", "作用")
    record = lines.add_record(tmp_path, nid, line["id"], f"{what}的原文")
    return seeds.add_seed(tmp_path, nid, what, line_id=line["id"], record_id=record["id"], **fields)


def _done_chapters(tmp_path, nid, card, count):
    return [chapterstore.add_card_chapter(tmp_path, nid, card, f"第{n}章", "正文")["id"] for n in range(count)]


def test_the_planning_input_lists_unclosed_seeds_with_codes_and_the_new_line_fields_seed(tmp_path):
    svc, nid, vol, first, fake = book(tmp_path, [plan_reply(3)])
    done = _done_chapters(tmp_path, nid, first, 6)
    main = lines.create_line(
        tmp_path,
        nid,
        "寻亲",
        "找到亲人",
        is_main=True,
        main_impact="就是主线",
        planned_clash="撞红祭司",
        people_note="罗兰变稳重",
    )
    lines.create_line(tmp_path, nid, "魔法学院", "毕业", is_long=True)
    gone = lines.create_line(tmp_path, nid, "离场线", "作用")
    lines.add_record(tmp_path, nid, gone["id"], "离场线的原文", chapter_id=done[0])
    _plant_seed(tmp_path, nid, "猎枪", plan_close="第三卷", line=main)
    _plant_seed(tmp_path, nid, "已收的箱子")
    closed_seed = next(x for x in seeds.list_seeds(tmp_path, nid) if x["what"] == "已收的箱子")
    lines.add_record(tmp_path, nid, gone["id"], "收了箱子", closes_seed_id=closed_seed["id"])  # 收的是伏笔，不是线
    second = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, second, "# 下山\n\n主角下山", volume_id=vol)

    svc.plan_card_chapters(nid, second)
    user = fake.calls[0][1]
    assert "【没收的伏笔】" in user and "- S1：" in user and "猎枪" in user and "打算在哪收：第三卷" in user
    assert "已收的箱子" not in user.split("【没收的伏笔】")[1]  # 已收的不在清单里
    assert "S2" not in user.split("【没收的伏笔】")[1].split("用户指定")[0]  # 只剩一笔没收的
    assert "快该收" not in user
    assert (
        "- 寻亲（主线）；作用：找到亲人；怎么影响主线：就是主线；会和哪条线相撞：撞红祭司；涉及的人物和关系：罗兰变稳重；已有记录："
        in user
    )
    assert "- 魔法学院（长线）；作用：毕业" in user
    assert "- 离场线（已有 5 章没出现）；作用：作用" in user  # 长线不提醒，普通线隔够了章才提醒
    assert "已有主线：寻亲" in user
    assert "- S1：猎枪" in user  # 编号按埋下的先后排


def test_the_planning_input_has_no_main_line_hint_without_a_main_line_and_an_empty_seed_list_says_none_seed(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(2)])
    lines.create_line(tmp_path, nid, "寻亲", "找到亲人")
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "已有主线" not in user
    assert "【没收的伏笔】（编号：埋了什么（埋在哪；挂哪条线；打算在哪收）；只列已经埋下、还没收的）\n（无）" in user


def test_a_reference_line_is_given_to_planning_whole_but_not_to_the_update_reference(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(2)])
    ref = lines.create_line(tmp_path, nid, "史书", "真实历史", is_reference=True)
    for text in ("第一笔", "第二笔", "第三笔"):
        lines.add_record(tmp_path, nid, ref["id"], text)
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "- 史书（参照线）；作用：真实历史" in user
    assert all(f"原文「{t}」" in user for t in ("第一笔", "第二笔", "第三笔"))  # 整条节点都给规划
    library, confirmed = plan_card.line_library(tmp_path, nid, for_update=True)
    assert [x["name"] for x in library] == [] and confirmed == {}  # 写后更新看不到参照线
    assert [x["name"] for x in plan_card.line_library(tmp_path, nid)[0]] == ["史书"]


def test_planned_seeds_and_closes_land_in_the_database_as_planned_seeds_seed(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [])
    old = _plant_seed(tmp_path, nid, "旧箱子")
    reply = json.loads(plan_reply(3))
    reply["新线候选"] = [{"名称": "红祭司", "作用": "查清仪式", "是否长线": "是"}]
    reply["章表"][0]["本章埋伏笔"] = [
        {"内容": "高背椅", "打算在哪收": "第三章", "线": "红祭司"},
        {"内容": "无主的怀表"},
    ]
    reply["章表"][2]["本章收伏笔"] = [{"编号": "S1"}, {"编号": "P1-1"}]
    fake.responses = [json.dumps(reply, ensure_ascii=False)]
    svc.plan_card_chapters(nid, card)
    ids_ = [c["id"] for c in chapters(tmp_path, nid, card)]
    with db.session(tmp_path, nid) as s:
        rows = {x.what: x for x in s.scalars(select(Seed))}
        candidate = s.scalar(select(Line).where(Line.name == "红祭司"))
        assert (candidate.state, candidate.is_long) == ("pending", True)
    chair, watch = rows["高背椅"], rows["无主的怀表"]
    assert (chair.planted, chair.chapter_id, chair.plan_close, chair.line_id) == (
        False,
        ids_[0],
        "第三章",
        candidate.id,
    )
    assert (watch.line_id, watch.chapter_id) == (None, ids_[0])
    assert chair.close_chapter_id == ids_[2]  # P1-1 指第 1 章的第 1 笔
    assert rows["旧箱子"].close_chapter_id == ids_[2]  # S1 指清单里的旧箱子
    assert rows["旧箱子"].id == old["id"] and rows["旧箱子"].close_chapter_id == ids_[2]


def test_a_close_outside_the_list_is_asked_again_with_the_reason_seed(tmp_path):
    bad = json.loads(plan_reply(2))
    bad["章表"][1]["本章收伏笔"] = [{"编号": "S7"}]
    svc, nid, _, card, fake = book(tmp_path, [json.dumps(bad, ensure_ascii=False), plan_reply(2)])
    svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 2 and "不在【没收的伏笔】清单里" in fake.calls[1][1]


def test_a_main_mark_on_a_candidate_is_ignored_when_the_book_already_has_a_main_line_seed(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [])
    lines.create_line(tmp_path, nid, "寻亲", "找到亲人", is_main=True)
    reply = json.loads(plan_reply(2))
    reply["新线候选"] = [
        {"名称": "红祭司", "作用": "x", "是否主线": "是", "怎么影响主线": "拖后腿", "涉及人物关系": "罗兰疑心"}
    ]
    reply["单元表"][0]["线"] = [{"线": "红祭司", "说明": "总说"}]
    fake.responses = [json.dumps(reply, ensure_ascii=False)]
    svc.plan_card_chapters(nid, card)
    assert "已有主线：寻亲" in fake.calls[0][1]
    with db.session(tmp_path, nid) as s:
        candidate = s.scalar(select(Line).where(Line.name == "红祭司"))
        assert (candidate.is_main, candidate.main_impact, candidate.people_note) == (False, "拖后腿", "罗兰疑心")


# ---- 张力分 ----


def _reply_with_tension(*per_chapter):
    """合格的规划回复，第 n 章的「张力」取 per_chapter[n-1]；None 表示这一章不写这一项。"""
    data = json.loads(plan_reply(len(per_chapter)))
    for chapter, score in zip(data["章表"], per_chapter):
        if score is None:
            del chapter["张力"]
        else:
            chapter["张力"] = score
    return json.dumps(data, ensure_ascii=False)


def test_planned_chapter_tension_lands_in_the_database(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [_reply_with_tension(2, 3, 5)])
    svc.plan_card_chapters(nid, card)
    assert [c["tension"] for c in cardplan.read_plan(tmp_path, nid, card)["chapters"]] == [2, 3, 5]


@pytest.mark.parametrize("bad", [None, 6, 0, True, "3"])
def test_a_missing_or_bad_tension_is_asked_again(tmp_path, bad):
    svc, nid, _, card, fake = book(tmp_path, [_reply_with_tension(2, bad, 4), plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 2


def test_a_missing_tension_names_the_chapter_in_the_retry(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [_reply_with_tension(2, None, 4), plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert "第 2 章的张力不能是空的" in fake.calls[1][1]


def test_a_reused_chapter_needs_no_tension_and_keeps_the_stored_one(tmp_path):
    reply = json.loads(plan_reply(2))
    reply["章表"] = [
        {"章号": 1, "单元": 1, "沿用第几章": 1},  # 沿用的章只写这三项：不写张力也合格
        {**reply["章表"][1], "章号": 2, "张力": 5},
    ]
    svc, nid, _, card, _ = book(tmp_path, [json.dumps(reply, ensure_ascii=False)])
    first = chapterstore.add_planned_chapter(tmp_path, nid, card, task="老任务")
    chapterstore.update_chapter(tmp_path, nid, card, first["id"], {"tension": 4})
    svc.plan_card_chapters(nid, card)
    got = cardplan.read_plan(tmp_path, nid, card)["chapters"]
    assert [(c["id"], c["tension"]) for c in got] == [(first["id"], 4), (got[1]["id"], 5)]


def _engine(tmp_path, nid, text="节奏与张力：每三章一个小高潮，卡尾大高潮"):
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id=fake_id("eng"), name="故事引擎", category="故事基础", content=text))


def test_tension_input_carries_the_whole_story_engine_and_old_books_get_no_such_section(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert "## 这本书的故事引擎" not in fake.calls[0][1]
    svc, nid, _, card, fake = book(tmp_path / "b2", [plan_reply(3)])
    _engine(tmp_path / "b2", nid)
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "## 这本书的故事引擎" in user and "每三章一个小高潮，卡尾大高潮" in user


def test_existing_chapters_show_their_tension_in_the_planning_input(tmp_path):
    svc, nid, _, card, fake = book(tmp_path, [plan_reply(3)])
    chapter = chapterstore.add_planned_chapter(tmp_path, nid, card, task="老任务")
    chapterstore.update_chapter(tmp_path, nid, card, chapter["id"], {"tension": 4})
    svc.plan_card_chapters(nid, card)
    assert "张力：4" in fake.calls[0][1]


# ---- 信息账本 ----


def _reply_with_knowings(*per_chapter):
    """合格的规划回复，第 n 章的「谁知道」取 per_chapter[n-1]（[(事实, 谁)]）。"""
    data = json.loads(plan_reply(len(per_chapter)))
    for chapter, items in zip(data["章表"], per_chapter):
        chapter["谁知道"] = [{"事实": f, "谁": w} for f, w in items]
    return json.dumps(data, ensure_ascii=False)


def _reference_line(tmp_path, nid, *nodes):
    line = lines.create_line(tmp_path, nid, "真相", "调包案的真相", is_reference=True)["id"]
    for text in nodes:
        lines.add_record(tmp_path, nid, line, text, "")
    return line


def test_ledger_section_is_in_the_planning_input_only_when_the_book_has_a_reference_line(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, card)
    assert "## 信息账本" not in fake.calls[0][1]
    svc, nid, _, card, fake = book(tmp_path / "b2", [plan_reply(3)])
    _reference_line(tmp_path / "b2", nid, "掌柜夜里调换了账本")
    svc.plan_card_chapters(nid, card)
    user = fake.calls[0][1]
    assert "## 信息账本" in user and "掌柜夜里调换了账本" in user


def test_ledger_planned_knowings_land_as_unconfirmed_entries(tmp_path):
    svc, nid, _, card, _ = book(
        tmp_path, [_reply_with_knowings([("账本被调包", "读者")], [("账本被调包", "罗兰")], [])]
    )
    _reference_line(tmp_path, nid)
    svc.plan_card_chapters(nid, card)
    [fact] = ledger.list_ledger(tmp_path, nid)["facts"]
    assert fact["text"] == "账本被调包"
    assert [(k["who"], k["done"]) for k in fact["knowings"]] == [("读者", False), ("罗兰", False)]


def test_ledger_knowings_are_ignored_without_error_when_the_book_has_no_reference_line(tmp_path):
    bad = {"事实": "", "谁": ""}  # 账本没启用时连格式不对也不报错
    data = json.loads(_reply_with_knowings([("账本被调包", "读者")], [], []))
    data["章表"][1]["谁知道"] = [bad]
    svc, nid, _, card, fake = book(tmp_path, [json.dumps(data, ensure_ascii=False)])
    svc.plan_card_chapters(nid, card)
    assert len(fake.calls) == 1
    assert ledger.list_ledger(tmp_path, nid) == {"facts": []}
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Fact.id)).first() is None


def test_ledger_replanning_rejected_brings_the_old_entries_back(tmp_path):
    svc, nid, _, card, _ = book(tmp_path, [_reply_with_knowings([("甲", "读者")], [], [])])
    _reference_line(tmp_path, nid)
    svc.plan_card_chapters(nid, card)
    cardstore.accept_card(tmp_path, nid, card)
    before = ledger.list_ledger(tmp_path, nid)
    cardplan.replace_plan(
        tmp_path,
        nid,
        card,
        {
            "endpoint": "终",
            "chapters": [{"task": "x", "end_state": "y", "knowings": [{"fact": "乙", "who": "读者"}]}] * 2,
        },
    )
    assert [f["text"] for f in ledger.list_ledger(tmp_path, nid)["facts"]] == ["乙"]
    cardplan.reject_card(tmp_path, nid, card)
    assert ledger.list_ledger(tmp_path, nid) == before


def test_replanning_input_leaves_out_the_ledger_entries_of_chapters_about_to_be_replaced_but_shows_them_on_the_chapter(
    tmp_path,
):
    first = _reply_with_knowings([("甲", "读者")], [], [])
    svc, nid, _, card, fake = book(tmp_path, [first, first])
    _reference_line(tmp_path, nid, "真相节点")
    svc.plan_card_chapters(nid, card)
    svc.plan_card_chapters(nid, card)
    user = fake.calls[1][1]
    assert "甲（谁在哪章知道" not in user  # 账本一段不再列这条，免得模型因为"已登记"而不写
    assert "谁知道：甲—读者" in user  # 现有章表那一行让模型能沿用


def test_ledger_entries_survive_a_whole_reshuffle_when_the_model_writes_them_again(tmp_path):
    first = _reply_with_knowings([("甲", "读者")], [], [])
    svc, nid, _, card, _ = book(tmp_path, [first, first])
    _reference_line(tmp_path, nid)
    svc.plan_card_chapters(nid, card)
    svc.plan_card_chapters(nid, card)  # 整体重排：旧章全被换掉，条目随章删除、新的再登记
    [fact] = ledger.list_ledger(tmp_path, nid)["facts"]
    assert (fact["text"], [k["who"] for k in fact["knowings"]]) == ("甲", ["读者"])


def test_only_the_most_recent_earlier_cards_carry_a_story_the_older_ones_just_title_and_endpoint(tmp_path):
    nid = builders.book(tmp_path)
    for n in range(1, plan_card.EARLIER_WITH_STORY + 4):
        card = builders.card(tmp_path, nid, body=f"# 卡{n}\n\n## 故事介绍\n\n第 {n} 张卡的故事。")
        cardstore.set_card_endpoint(tmp_path, nid, card, f"终点{n}")
    target = builders.card(tmp_path, nid, body="# 本卡\n卡纲")

    got = plan_card.earlier_context(tmp_path, nid, card_id=target)

    earlier = got["earlier_cards"]
    assert [c["title"] for c in earlier] == [f"卡{n}" for n in range(1, plan_card.EARLIER_WITH_STORY + 4)]
    assert [c["story"] for c in earlier[:3]] == [None, None, None] and earlier[0]["endpoint"] == "终点1"
    assert all(c["story"] for c in earlier[3:]) and len(earlier[3:]) == plan_card.EARLIER_WITH_STORY
    text = context._earlier_cards_lines(earlier)
    assert "1. 卡1；终点：终点1\n" in text and "第 1 张卡的故事" not in text
    assert f"{len(earlier)}. 卡{len(earlier)}：第 {len(earlier)} 张卡的故事。；终点：终点{len(earlier)}" in text
