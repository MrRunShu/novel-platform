"""对一张已有的故事卡让 AI 规划章表：函数、Service、HTTP 接口、聊天工具。模型一律是假的。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, FakeToolChat, ai_message, fake_id, plan_reply
from fastapi.testclient import TestClient
from sqlalchemy import select

from novel_platform.app import create_app
from novel_platform.chat.tools import build_tools
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.planning import plan_card
from novel_platform.service import Service
from novel_platform.storage import cardplan, changes, db, docs, lines, plan, resources, undo, units
from novel_platform.storage.models import Card, Chapter, Faction, Line, Person, Resource, Volume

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
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", "# 入山\n\n主角入山拜师", volume=vol)
    return svc, nid, vol, card, model


def chapters(tmp_path, nid, vol, card):
    return plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)


def test_plans_an_existing_card_and_logs_the_open_questions(tmp_path):
    reply = plan_reply(4, 缺信息的问题=["师父是谁？", "入山为什么？"])
    svc, nid, vol, card, fake = book(tmp_path, [reply])
    done = svc.plan_card_chapters(nid, vol, card)
    assert done["chapters"] == 4 and "AI 规划了 4 章" in done["summary"]
    got = cardplan.read_plan(tmp_path, nid, card, volume=vol)
    assert [(c["position"], c["status"]) for c in got["chapters"]] == [(n, "planned") for n in (1, 2, 3, 4)]
    assert got["endpoint"] == "魔物扑上来的前一刻。"
    assert "主角入山拜师" in fake.calls[0][1]  # 用卡纲当故事想法
    [record] = changes.read_changes(tmp_path, nid)
    assert record["who"] == "ai" and record["ref"] == f"card:{card}"
    assert "AI 规划了 4 章" in record["summary"]
    assert "AI 规划时有 2 个问题没法定：1. 师父是谁？；2. 入山为什么？" in record["summary"]
    assert "没法定" in done["summary"]


def test_no_questions_means_no_question_note(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path, [plan_reply(3)])
    assert "没法定" not in svc.plan_card_chapters(nid, vol, card)["summary"]


@pytest.mark.parametrize("kind", ["partial", "done"])
def test_refuses_when_the_card_has_a_written_chapter_and_never_calls_the_model(tmp_path, kind):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    if kind == "partial":
        plan.write_chapter_partial(tmp_path, nid, card, "半", "半截", volume=vol)
    else:
        plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)
    before = chapters(tmp_path, nid, vol, card)
    with pytest.raises(InvalidInput) as caught:
        svc.plan_card_chapters(nid, vol, card)
    assert str(caught.value) == cardplan.HAS_WRITTEN and "先把这些章删掉" in cardplan.HAS_WRITTEN
    assert fake.calls == [] and chapters(tmp_path, nid, vol, card) == before
    assert changes.read_changes(tmp_path, nid) == []


def test_replans_a_card_with_only_planned_chapters_and_rejecting_restores_it(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path, [plan_reply(4)])
    plan.set_card_endpoint(tmp_path, nid, card, "老终点", volume=vol)
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="老任务")
    old = cardplan.read_plan(tmp_path, nid, card, volume=vol)
    assert svc.plan_card_chapters(nid, vol, card)["chapters"] == 4
    assert plan.read_card(tmp_path, nid, card, volume=vol)["pending"] == "replan"
    assert len(chapters(tmp_path, nid, vol, card)) == 4
    svc.reject(nid, vol, card)
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol) == old


def test_refuses_while_the_card_is_being_written(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    handle = svc.writers.start((nid, vol, card))
    with pytest.raises(InvalidInput, match="正在写章"):
        svc.plan_card_chapters(nid, vol, card)
    assert fake.calls == []
    svc.writers.release(handle)
    assert svc.plan_card_chapters(nid, vol, card)["chapters"] == 3


def test_api_generates_and_refuses(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path, [plan_reply(3)])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/volumes/{vol}/cards/{card}/plan/generate"
    ok = client.post(url)
    assert ok.status_code == 200 and ok.json()["chapters"] == 3
    plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)
    again = client.post(url)
    assert again.status_code == 400 and "先把这些章删掉" in json.dumps(again.json(), ensure_ascii=False)
    assert client.post(f"/api/novels/{nid}/volumes/{vol}/cards/{'0' * 12}/plan/generate").status_code == 404


def test_api_refuses_while_writing(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path, [plan_reply(3)])
    client = TestClient(create_app(svc))
    handle = svc.writers.start((nid, vol, card))
    assert client.post(f"/api/novels/{nid}/volumes/{vol}/cards/{card}/plan/generate").status_code == 400
    svc.writers.release(handle)


def chat_book(tmp_path, script, planner):
    """聊天用的假模型和规划用的假模型是两个：规划那次调用走 get_model，这里让它返回聊天模型，所以把规划回复接在脚本后面不行；
    改为替换 Service.plan_card_chapters 的模型来源——直接给 model_for 换成规划假模型。"""
    chat_model = FakeToolChat(script=list(script))
    svc, nid, vol, card, _ = book(tmp_path, model=chat_model)
    svc.model_for = lambda novel_id: planner  # 规划调用用它
    return svc, nid, vol, card, chat_model


def test_chat_tool_plans_the_card_and_tells_the_model(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    svc, nid, vol, card, chat_model = chat_book(
        tmp_path, [ai_message("我来规划。", TOOL), ai_message("规划了 3 章。")], planner
    )
    events = list(svc.chat.send(nid, f"card:{card}", "重新帮我规划一下这个故事卡"))
    assert [e["event"] for e in events if e["event"] != "token"][-1] == "done"
    assert len(chapters(tmp_path, nid, vol, card)) == 3
    texts = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert len(texts) == 1 and "AI 规划了 3 章" in texts[0] and "聚焦模式" in texts[0] and "采纳" in texts[0]
    [planned] = [e for e in events if e["event"] == "planned"]
    assert planned["data"] == {"chapters": 3} and not [e for e in events if e["event"] == "changed"]
    # 刷新页面后不重放
    assert all(m.get("event") != "planned" for m in svc.chat.history(nid, f"card:{card}")["messages"])


def test_chat_tool_reports_existing_chapters_to_the_model(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    svc, nid, vol, card, chat_model = chat_book(tmp_path, [ai_message("", TOOL), ai_message("已经有章了。")], planner)
    plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)
    events = list(svc.chat.send(nid, f"card:{card}", "重新规划"))
    assert not [e for e in events if e["event"] == "planned"]
    texts = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert len(texts) == 1 and "先把这些章删掉" in texts[0]
    assert planner.calls == [] and len(chapters(tmp_path, nid, vol, card)) == 1


def test_the_tool_exists_only_on_card_pages(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path)

    def names(scope):
        return {t.name for t in build_tools(svc.chat._tool_context(nid, scope))}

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
    plan.write_card(
        tmp_path,
        nid,
        first,
        "开头",
        "# 入山\n\n## 故事介绍\n\n主角上山拜师，被师父收下。后面还有很长的话。",
        volume=vol,
    )
    plan.set_card_endpoint(tmp_path, nid, first, "他进了山门。", volume=vol)
    second = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, second, "卷末尾", "# 下山\n\n主角下山", volume=vol)
    with db.session(tmp_path, nid) as s:
        s.get(Volume, vol).tone = "压抑"
    open_line = lines.create_line(tmp_path, nid, "红祭司", "查清仪式")
    chapter = plan.add_planned_chapter(tmp_path, nid, first, volume=vol)
    lines.add_record(tmp_path, nid, open_line["id"], "伏笔", "第二张高背椅", chapter_id=chapter["id"])
    lines.add_record(tmp_path, nid, open_line["id"], "进展", "没记位置的原文")
    lines.add_record(tmp_path, nid, open_line["id"], "进展", "待确认的记录原文", state="pending")
    closed = lines.create_line(tmp_path, nid, "旧案", "已了结的")
    lines.add_record(tmp_path, nid, closed["id"], "收束", "旧案了结")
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
        attached_lines=[{"line_id": open_line["id"], "kind": "进展"}],
        questions=[{"q": "师父是谁？", "a": "老陈"}, {"q": "还没答的问题", "a": ""}],
    )

    svc.plan_card_chapters(nid, vol, second)
    system, user = fake.calls[0]
    assert "章数在 2 到 20 之间" in system and "{{" not in system
    assert "作者的一句话想法：想写下山" in user and "作者指定这张卡对应的人物：罗兰" in user
    assert "- 问：师父是谁？\n  答：老陈" in user and "还没答的问题" not in user  # 只带已回答的
    assert "这一卷的基调：压抑" in user
    assert "罗兰：被赶出城的少年，一路向北。；状态：立场：中立；资源：银币［现在：持有］；相关的线：（无）" in user
    assert "待确认的宝剑" not in user  # 待确认的资源不进输入
    assert (
        "- 红祭司；作用：查清仪式；已有记录：" in user and "伏笔，第 1 卷第 1 张卡第 1 章，原文「第二张高背椅」" in user
    )
    assert "进展，（没记位置），原文「没记位置的原文」" in user
    assert "待确认的记录原文" not in user and "旧案" not in user and "待定线" not in user  # 只含已确认且没完的
    assert "用户指定要推进的线（可为空；每条写线名和动作：伏笔／进展／收束）：红祭司（进展）" in user
    assert "上一张卡的终点（可为空）：他进了山门。" in user
    assert "1. 入山：主角上山拜师，被师父收下。后面还有很长的话。；终点：他进了山门。" in user


def test_the_planning_input_writes_none_for_an_empty_library_and_no_earlier_cards(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, vol, card)
    user = fake.calls[0][1]
    assert "和章、原文位置））\n（无）" in user
    assert "上一张卡的终点（可为空）：\n前面各张卡的故事概要（按顺序，每张一两句话加终点）：\n（无）\n" in user


def test_prev_end_skips_unapproved_cards_and_falls_back_to_the_last_card_of_the_previous_volume(tmp_path):
    _, nid, vol, first, _ = book(tmp_path)
    plan.set_card_endpoint(tmp_path, nid, first, "上一卷的终点", volume=vol)
    vol2 = plan.create_volume(tmp_path, nid)
    suggested = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, suggested, "开头", "# 建议卡\n\n正文", pending="new", volume=vol2)
    plan.set_card_endpoint(tmp_path, nid, suggested, "还没认可的终点", volume=vol2)
    target = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, target, "卷中部", "# 本卡\n\n正文", volume=vol2)
    got = plan_card.earlier_context(tmp_path, nid, vol2, card_id=target)
    assert got == {"prev_end": "上一卷的终点", "earlier_cards": []}  # 同卷没有已认可的前一张
    # 新建卡（没落库）按要放的位置算：放在"开头"时前面没有同卷的卡
    assert plan_card.earlier_context(tmp_path, nid, vol2, slot="开头")["earlier_cards"] == []
    plan.accept_card(tmp_path, nid, suggested, volume=vol2)
    again = plan_card.earlier_context(tmp_path, nid, vol2, card_id=target)
    assert again["prev_end"] == "还没认可的终点" and [c["title"] for c in again["earlier_cards"]] == ["建议卡"]


def test_a_new_card_is_planned_after_the_cards_of_its_own_slot_group(tmp_path):
    _, nid, vol, first, _ = book(tmp_path)  # first 在"开头"
    plan.set_card_endpoint(tmp_path, nid, first, "开头卡的终点", volume=vol)
    late = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, late, "卷末尾", "# 末\n\n正文", volume=vol)
    plan.set_card_endpoint(tmp_path, nid, late, "末尾卡的终点", volume=vol)
    assert plan_card.earlier_context(tmp_path, nid, vol, slot="卷中部")["prev_end"] == "开头卡的终点"
    assert plan_card.earlier_context(tmp_path, nid, vol, slot="")["prev_end"] == "末尾卡的终点"  # 不指定排在最后


def test_the_planned_units_lines_and_candidate_lines_land_in_the_database(tmp_path):
    reply = json.loads(plan_reply(2))
    reply["新线候选"] = [{"名称": "红祭司", "作用": "查清仪式"}]
    reply["单元表"][0]["线"] = [{"线": "红祭司", "种类": "伏笔", "说明": "总说"}]
    reply["章表"][1]["线"] = [{"线": "红祭司", "种类": "伏笔", "说明": "高背椅"}]
    reply["缺信息的问题"] = ["要不要长期留着红祭司？"]
    svc, nid, vol, card, _ = book(tmp_path, [json.dumps(reply, ensure_ascii=False)])
    svc.plan_card_chapters(nid, vol, card)
    with db.session(tmp_path, nid) as s:
        line = s.scalars(select(Line)).one()
        assert (line.name, line.role, line.state) == ("红祭司", "查清仪式", "pending")
        row = s.get(Card, card)
        assert row.candidate_lines == [line.id]
        assert row.questions == [{"q": "要不要长期留着红祭司？", "a": ""}]
        assert units.card_units(s, card)[0].lines == [{"line_id": line.id, "kind": "伏笔", "note": "总说"}]
        assert all(c.unit_id for c in s.scalars(select(Chapter).where(Chapter.card_id == card)))
    # 再规划一次（这回不提这条线）：没人动过的候选线不残留
    svc.model_for = lambda novel_id: FakeChat(responses=[plan_reply(2)])
    svc.plan_card_chapters(nid, vol, card)
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(Line)).all() == []


def test_a_planned_card_keeps_resource_changes_for_later(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path)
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
    svc.plan_card_chapters(nid, vol, card)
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
    svc, nid, vol, card, fake = book(tmp_path, [bad, bad, plan_reply(3)])
    with caplog.at_level("WARNING", logger="novel_platform.llm.client"):
        assert svc.plan_card_chapters(nid, vol, card)["chapters"] == 3
    first, second, third = fake.calls
    assert first[0] == second[0] == third[0]  # 系统提示词不变
    assert second[1].startswith(first[1]) and "上次输出不合格：" in second[1] and "至少 2 章" in second[1]
    assert second[1].count("上次输出不合格") == third[1].count("上次输出不合格") == 1
    assert sum("至少 2 章" in r.getMessage() for r in caplog.records) == 2  # 每次重问记一条日志


def test_three_bad_replies_in_a_row_give_up_and_write_nothing(tmp_path):
    bad = plan_reply(1)
    svc, nid, vol, card, fake = book(tmp_path, [bad, bad, bad, plan_reply(3)])
    with pytest.raises(AgentOutputError, match="至少 2 章"):
        svc.plan_card_chapters(nid, vol, card)
    assert len(fake.calls) == 3
    assert chapters(tmp_path, nid, vol, card) == [] and changes.read_changes(tmp_path, nid) == []


def test_a_failed_call_is_not_retried(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [])  # 假模型一次都答不了：调用本身失败
    with pytest.raises(LLMError):
        svc.plan_card_chapters(nid, vol, card)
    assert len(fake.calls) == 1


def test_the_new_card_flow_also_sends_the_endpoint_and_summary_of_the_cards_before_it(tmp_path):
    from test_service_flow import CARD as CARD_REPLY
    from test_service_flow import DONE, plan_book, run_card_flow

    svc, nid, fake, _ = plan_book(tmp_path, [DONE, CARD_REPLY, plan_reply(3)])
    vol = plan.first_volume(tmp_path, nid)
    earlier = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, earlier, "开头", "# 序章\n\n## 故事介绍\n\n主角醒来发现自己在陌生的城里。", volume=vol)
    plan.set_card_endpoint(tmp_path, nid, earlier, "他走出了旅店。", volume=vol)
    run_card_flow(svc, nid, tmp_path)
    user = fake.calls[2][1]  # 规划那次调用（卡草稿的调用前面还有两次）
    assert "上一张卡的终点（可为空）：他走出了旅店。" in user
    assert "1. 序章：主角醒来发现自己在陌生的城里。；终点：他走出了旅店。" in user


# ---- 作者的意见：原话进规划输入，不进卡 ----


def test_the_opinion_goes_into_the_planning_input_verbatim_and_never_into_the_card(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    opinion = "第二章让他先遇到师兄，\n不要直接见师父。"
    before = plan.read_card(tmp_path, nid, card, volume=vol)
    svc.plan_card_chapters(nid, vol, card, opinion=opinion)
    assert f"作者对这次规划的意见（原话）：{opinion}" in fake.calls[0][1]
    after = plan.read_card(tmp_path, nid, card, volume=vol)
    assert after["idea"] == before["idea"] and opinion not in after["body"]


def test_no_opinion_means_no_opinion_line(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, vol, card)
    assert "作者对这次规划的意见" not in fake.calls[0][1]


def test_an_opinion_too_long_is_refused_before_calling_the_model(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    with pytest.raises(InvalidInput):
        svc.plan_card_chapters(nid, vol, card, opinion="长" * (plan.IDEA_MAX + 1))
    assert fake.calls == []


def test_the_api_takes_an_optional_opinion(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3), plan_reply(3)])
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/volumes/{vol}/cards/{card}/plan/generate"
    assert client.post(url, json={"opinion": "想要更紧凑"}).status_code == 200
    assert "作者对这次规划的意见（原话）：想要更紧凑" in fake.calls[0][1]
    assert client.post(url, json={"opinion": "长" * (plan.IDEA_MAX + 1)}).status_code == 422
    assert client.post(url).status_code == 200  # 不带请求体照旧
    assert "作者对这次规划的意见" not in fake.calls[1][1]


def test_the_chat_tool_passes_the_opinion_through_untouched(tmp_path):
    planner = FakeChat(responses=[plan_reply(3)])
    call = ("plan_card_chapters", {"opinion": "先写师兄"})
    svc, nid, vol, card, _ = chat_book(tmp_path, [ai_message("", call), ai_message("好")], planner)
    list(svc.chat.send(nid, f"card:{card}", "按我说的重新规划"))
    assert "作者对这次规划的意见（原话）：先写师兄" in planner.calls[0][1]
    assert plan.read_card(tmp_path, nid, card, volume=vol)["idea"] == ""


def test_an_opinion_does_not_unlock_a_card_with_written_chapters(tmp_path):
    svc, nid, vol, card, fake = book(tmp_path, [plan_reply(3)])
    plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)
    with pytest.raises(InvalidInput):
        svc.plan_card_chapters(nid, vol, card, opinion="随便")
    assert fake.calls == []


# ---- 资源名带着状态后缀也能对上 ----


def _plan_with_resource(tmp_path, resource_name, existing=("银币",), kind="使用"):
    svc, nid, vol, card, fake = book(tmp_path)
    person = _person(svc, tmp_path, nid)
    for name in existing:
        resources.add_resource(tmp_path, nid, person["id"], name)
    change = {"人物": "罗兰", "资源": resource_name, "变化": kind, "发生在章": 2, "说明": ""}
    fake.responses, fake.i = [plan_reply(3, 资源变化=[change])], 0
    svc.plan_card_chapters(nid, vol, card)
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
    svc, nid, vol, card, fake = book(tmp_path)
    person = _person(svc, tmp_path, nid)
    reply = json.loads(plan_reply(3))
    reply["章表"][0]["需要的设定"] = [{"类型": kind, "名称": name}]
    fake.responses, fake.i = [json.dumps(reply, ensure_ascii=False)], 0
    svc.plan_card_chapters(nid, vol, card)
    return svc, nid, vol, card, person, fake


def test_changing_a_needed_person_after_planning_shows_up_in_stale_by_and_replanning_clears_it(tmp_path):
    svc, nid, vol, card, person, fake = _planned_card_needing(tmp_path)
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == []
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == [{"name": "罗兰", "kind": "person"}]
    fake.responses, fake.i = [plan_reply(3)], 0
    svc.plan_card_chapters(nid, vol, card)
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == []


def test_rewriting_a_person_with_the_same_content_is_not_a_change(tmp_path):
    _, nid, vol, card, person, _ = _planned_card_needing(tmp_path)
    same = docs.get_person(tmp_path, nid, person["id"])
    docs.set_person(tmp_path, nid, person["id"], {"name": same["name"], "tags": same["tags"], "body": same["body"]})
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == []


def test_the_people_picked_on_the_card_count_too(tmp_path):
    svc, nid, vol, card, _ = book(tmp_path, [plan_reply(3)])
    person = _person(svc, tmp_path, nid)
    _set_card(tmp_path, nid, card, people=[person["id"]])
    svc.plan_card_chapters(nid, vol, card)
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "又改了。"})
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == [{"name": "罗兰", "kind": "person"}]


def test_a_card_planned_before_planned_at_existed_shows_no_hint(tmp_path):
    _, nid, vol, card, person, _ = _planned_card_needing(tmp_path)
    _set_card(tmp_path, nid, card, planned_at="")
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == []


def test_rejecting_a_replan_restores_the_old_planned_at(tmp_path):
    svc, nid, vol, card, person, fake = _planned_card_needing(tmp_path)
    svc.accept(nid, vol, card)
    with db.session(tmp_path, nid) as s:
        stamp_before = s.get(Card, card).planned_at
    assert stamp_before
    docs.set_person(tmp_path, nid, person["id"], {"name": "罗兰", "tags": [], "body": "改过的描述。"})
    fake.responses, fake.i = [plan_reply(3)], 0
    svc.plan_card_chapters(nid, vol, card)
    svc.reject(nid, vol, card)
    with db.session(tmp_path, nid) as s:
        assert s.get(Card, card).planned_at == stamp_before
    assert cardplan.read_plan(tmp_path, nid, card, volume=vol)["stale_by"] == [{"name": "罗兰", "kind": "person"}]


def _rec(**over):
    base = {"vol_no": 1, "card_no": 18, "chap_no": 3, "chapter_gone": False, "start": None, "end": None}
    return base | over


def test_record_place_writes_the_chapter_only_when_the_record_has_one():
    assert plan_card._record_place(_rec()) == "第 1 卷第 18 张卡第 3 章"
    assert plan_card._record_place(_rec(chap_no=0)) == "第 1 卷第 18 张卡"
    assert "第 0 章" not in plan_card._record_place(_rec(chap_no=0, start=2, end=5))
    assert plan_card._record_place(_rec(vol_no=0, chap_no=0)) == "（没记位置）"
