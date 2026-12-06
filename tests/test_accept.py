"""认可：清 pending 的只有 plan.accept_card，经 Service.mark_accepted（Service.accept 对点子卡先规划再调它）；
只有作者自己的动作触发（采纳、亲手改、开始写），AI 改的路径不触发。cardplan.reject_card 还原 replan 卡时也会清 pending，
那是还原不是认可。"""

import threading

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, FakeToolChat, ai_message, plan_reply, chat_send
from fastapi.testclient import TestClient

import novel_platform.writing.write_chapter as write_module
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.service import Service
from novel_platform.storage import cardplan, novels, plan
from novel_platform.storage.models import Card
from novel_platform.writing.write_chapter import write_chapter

CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"


def make(tmp_path, model=None):
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    cid = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, cid, "开头", "# 初见\n卡的正文", source="ai", volume=vol)
    chapters = [plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task=f"任务{n}")["id"] for n in (1, 2)]
    return svc, nid, vol, cid, chapters


def set_pending(tmp_path, nid, cid, pending, snapshot=None):
    with novels.session(tmp_path, nid) as s:
        card = s.get(Card, cid)
        card.pending, card.snapshot = pending, snapshot


def pending_of(tmp_path, nid, vol, cid):
    return plan.read_card(tmp_path, nid, cid, volume=vol)["pending"]


# ---- Service.accept ----


@pytest.mark.parametrize("before", ["new", "replan"])
def test_accept_clears_a_pending_card_and_its_snapshot(tmp_path, before):
    svc, nid, vol, cid, _ = make(tmp_path)
    set_pending(tmp_path, nid, cid, before, {"endpoint": "旧终点"})
    assert svc.accept(nid, vol, cid)["pending"] == ""
    assert pending_of(tmp_path, nid, vol, cid) == ""
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, cid).snapshot is None


def test_accept_is_idempotent_and_refuses_rejected_cards(tmp_path):
    svc, nid, vol, cid, _ = make(tmp_path)
    assert svc.accept(nid, vol, cid)["pending"] == ""  # 本来就是普通卡：不报错
    assert svc.accept(nid, vol, cid)["pending"] == ""
    set_pending(tmp_path, nid, cid, "rejected")
    with pytest.raises(InvalidInput, match="这张卡已经被拒绝了，先撤销拒绝。"):
        svc.accept(nid, vol, cid)
    assert pending_of(tmp_path, nid, vol, cid) == "rejected"  # 软删除的卡不会被"认可"回来


# ---- 路由 ----


def make_client(tmp_path):
    svc, nid, vol, cid, chapters = make(tmp_path)
    return TestClient(create_app(svc)), svc, nid, vol, cid, chapters


def url(nid, vol, cid, tail=""):
    return f"/api/novels/{nid}/volumes/{vol}/cards/{cid}{tail}"


def test_accept_route_returns_the_card_and_is_allowed_while_writing(tmp_path):
    client, svc, nid, vol, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    handle = svc.writers.start((nid, vol, cid))  # 正在写章：结构修改被拒，采纳不是结构修改
    try:
        response = client.post(url(nid, vol, cid, "/accept"))
    finally:
        svc.writers.release(handle)
    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["pending"], body["source"]) == (cid, "", "ai")
    assert pending_of(tmp_path, nid, vol, cid) == ""


def test_accept_route_404_for_a_missing_card_and_400_for_a_bad_id(tmp_path):
    client, _, nid, vol, *_ = make_client(tmp_path)
    assert client.post(url(nid, vol, "a" * 12, "/accept")).status_code == 404
    assert client.post(url(nid, vol, "AB", "/accept")).status_code == 400


def _calls(client, nid, vol, cid, chapters):
    """作者亲手改的每条写路由：名字 -> 发一次请求。"""
    first = chapters[0]
    shift = cardplan.add_shift(client.app.state.service.root, nid, cid, {"kind": "plot", "content": "转折"}, volume=vol)
    return {
        "put_card": lambda: client.put(url(nid, vol, cid), json={"position": "开头", "body": "改过的卡纲"}),
        "put_endpoint": lambda: client.put(url(nid, vol, cid, "/endpoint"), json={"text": "终点"}),
        "add_chapter": lambda: client.post(url(nid, vol, cid, "/chapters"), json={"task": "新章"}),
        "put_chapter_plan": lambda: client.put(url(nid, vol, cid, f"/chapters/{first}/plan"), json={"task": "改任务"}),
        "add_shift": lambda: client.post(url(nid, vol, cid, "/shifts"), json={"kind": "plot", "content": "又一个"}),
        "put_shift": lambda: client.put(url(nid, vol, cid, f"/shifts/{shift['id']}"), json={"content": "改"}),
        "delete_shift": lambda: client.delete(url(nid, vol, cid, f"/shifts/{shift['id']}")),
        "delete_chapter": lambda: client.delete(url(nid, vol, cid, f"/chapters/{first}")),
    }


@pytest.mark.parametrize(
    "name",
    [
        "put_card",
        "put_endpoint",
        "add_chapter",
        "put_chapter_plan",
        "add_shift",
        "put_shift",
        "delete_shift",
        "delete_chapter",
    ],
)
@pytest.mark.parametrize("before", ["new", "replan"])
def test_every_user_edit_route_accepts_the_card(tmp_path, name, before):
    client, _, nid, vol, cid, chapters = make_client(tmp_path)
    call = _calls(client, nid, vol, cid, chapters)[name]
    set_pending(tmp_path, nid, cid, before)
    assert call().status_code == 200
    assert pending_of(tmp_path, nid, vol, cid) == ""


def test_an_edit_the_backend_rejects_does_not_accept_and_keeps_the_replan_snapshot(tmp_path):
    client, _, nid, vol, cid, _ = make_client(tmp_path)
    snapshot = {"endpoint": "旧终点", "chapters": [], "shifts": []}
    set_pending(tmp_path, nid, cid, "replan", snapshot)
    refused = client.put(url(nid, vol, cid), json={"position": "不是位置", "body": "改过的卡纲"})
    assert refused.status_code == 400
    assert pending_of(tmp_path, nid, vol, cid) == "replan"
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, cid).snapshot == snapshot
    assert client.post(url(nid, vol, cid, "/reject")).status_code == 200  # 拒绝重新规划仍然能还原
    assert pending_of(tmp_path, nid, vol, cid) == ""
    assert plan.read_card(tmp_path, nid, cid, volume=vol)["endpoint"] == "旧终点"


def test_editing_the_idea_of_a_replan_card_does_not_accept_and_rejecting_still_restores(tmp_path):
    client, _, nid, vol, cid, _ = make_client(tmp_path)
    snapshot = {"endpoint": "旧终点", "chapters": [], "shifts": []}
    set_pending(tmp_path, nid, cid, "replan", snapshot)
    console = url(nid, vol, cid, "/console")
    assert client.put(console, json={"idea": "我换个想法"}).status_code == 200
    assert pending_of(tmp_path, nid, vol, cid) == "replan"
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, cid).snapshot == snapshot
    assert client.post(url(nid, vol, cid, "/reject")).status_code == 200
    assert plan.read_card(tmp_path, nid, cid, volume=vol)["endpoint"] == "旧终点"


def test_editing_the_core_of_a_replan_card_still_accepts_it(tmp_path):
    client, _, nid, vol, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "replan", {"endpoint": "旧终点", "chapters": [], "shifts": []})
    assert (
        client.put(url(nid, vol, cid, "/console"), json={"core": "亲手改的核心", "idea": "也改想法"}).status_code == 200
    )
    assert pending_of(tmp_path, nid, vol, cid) == ""


def test_editing_the_idea_of_a_new_pending_card_still_accepts_it(tmp_path):
    client, _, nid, vol, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    assert client.put(url(nid, vol, cid, "/console"), json={"idea": "我的想法"}).status_code == 200
    assert pending_of(tmp_path, nid, vol, cid) == ""


def test_a_structure_edit_refused_because_the_card_is_being_written_does_not_accept(tmp_path):
    client, svc, nid, vol, cid, _ = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    handle = svc.writers.start((nid, vol, cid))
    try:
        refused = client.put(url(nid, vol, cid, "/endpoint"), json={"text": "终点"})
    finally:
        svc.writers.release(handle)
    assert refused.status_code == 400
    assert pending_of(tmp_path, nid, vol, cid) == "new"


def test_read_routes_and_seen_do_not_accept(tmp_path):
    client, _, nid, vol, cid, chapters = make_client(tmp_path)
    set_pending(tmp_path, nid, cid, "new")
    for tail in ("", "/plan", "/chapters", f"/chapters/{chapters[0]}/bundle", "/seen"):
        call = client.post if tail == "/seen" else client.get
        assert call(url(nid, vol, cid, tail)).status_code == 200
    assert pending_of(tmp_path, nid, vol, cid) == "new"


# ---- AI 改的路径 ----


def test_chat_edit_content_on_a_card_body_does_not_accept(tmp_path):
    edit = ai_message("", ("edit_content", {"ref": "card:X", "new_text": "# 新卡纲\n改了", "summary": "改卡纲"}))
    fake = FakeToolChat(script=[edit, ai_message("好了")])
    svc, nid, vol, cid, _ = make(tmp_path, fake)
    edit.tool_calls[0]["args"]["ref"] = f"card:{cid}"
    set_pending(tmp_path, nid, cid, "new")
    events = list(chat_send(svc, nid, f"card:{cid}", "改一下"))
    assert any(e["event"] == "changed" for e in events)  # 真的改了
    assert plan.read_card(tmp_path, nid, cid, volume=vol)["body"] == "# 新卡纲\n改了"
    assert pending_of(tmp_path, nid, vol, cid) == "new"


def test_ai_planning_an_existing_card_does_not_accept(tmp_path):
    svc, nid, vol, cid, chapters = make(tmp_path, FakeChat(responses=[plan_reply(3)]))
    for chapter_id in chapters:  # 规划只给没有章的卡做
        plan.delete_chapter(tmp_path, nid, vol, cid, chapter_id)
    set_pending(tmp_path, nid, cid, "new")
    assert svc.plan_card_chapters(nid, vol, cid)["chapters"] == 3
    assert pending_of(tmp_path, nid, vol, cid) == "new"


# ---- 开始写 ----


def test_starting_to_write_accepts_the_card(tmp_path):
    svc, nid, vol, cid, _ = make(tmp_path, FakeChat(responses=[CHAPTER, "概述。"]))
    set_pending(tmp_path, nid, cid, "new")
    stream = write_chapter(svc, nid, vol, cid, mode="new")
    assert pending_of(tmp_path, nid, vol, cid) == ""  # 路由在流开始前就返回：认可不等流跑完
    list(stream)


def test_a_write_refused_at_the_first_prepare_does_not_accept(tmp_path):
    svc, nid, vol, cid, _ = make(tmp_path, FakeChat(responses=[]))
    set_pending(tmp_path, nid, cid, "new")
    with pytest.raises(InvalidInput):
        write_chapter(svc, nid, vol, cid, mode="continue")  # 没给章
    assert pending_of(tmp_path, nid, vol, cid) == "new"


def test_a_write_refused_at_the_second_prepare_does_not_accept(tmp_path, monkeypatch):
    svc, nid, vol, cid, _ = make(tmp_path, FakeChat(responses=[]))
    set_pending(tmp_path, nid, cid, "new")
    real, calls = write_module._prepare, []

    def second_refuses(*args):
        calls.append(1)
        if len(calls) == 2:
            raise InvalidInput("停掉旧任务之后不能写了")
        return real(*args)

    monkeypatch.setattr(write_module, "_prepare", second_refuses)
    with pytest.raises(InvalidInput):
        write_chapter(svc, nid, vol, cid, mode="new")
    assert len(calls) == 2
    assert pending_of(tmp_path, nid, vol, cid) == "new"
    svc.writers.release(svc.writers.start((nid, vol, cid)))  # 登记已释放，不会卡住下一次


# ---- 采纳点子卡：此时才规划 ----


def make_idea(tmp_path, model):
    """一张卷纲放出的点子卡：待采纳、一个章都没有。"""
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    cid = plan.new_card_id(tmp_path, nid)
    body = plan.idea_card_body("初到小镇", "引入主角，不推进主线。")
    plan.add_card(tmp_path, nid, cid, "开头", body, source="ai", pending="new", volume=vol)
    return svc, nid, vol, cid


def test_accepting_an_idea_card_plans_it_and_makes_it_an_ordinary_card(tmp_path):
    model = FakeChat(responses=[plan_reply(3)])
    svc, nid, vol, cid = make_idea(tmp_path, model)
    assert len(model.calls) == 0
    card = svc.accept(nid, vol, cid)
    assert len(model.calls) == 1  # 采纳时才规划，一次调用
    assert card["pending"] == "" and card["source"] == "ai"
    chapters = plan.read_card_chapters(tmp_path, nid, cid, statuses=plan.CHAPTER_STATUSES, volume=vol)
    assert [c["status"] for c in chapters] == ["planned"] * 3
    assert plan.read_card(tmp_path, nid, cid, volume=vol)["endpoint"] == "魔物扑上来的前一刻。"
    assert pending_of(tmp_path, nid, vol, cid) == ""  # 不会变成"重新规划待采纳"
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, cid).snapshot is None


def test_a_failed_plan_keeps_the_idea_card_pending(tmp_path):
    model = FakeChat(responses=[])  # 一次回复都没有：调用会抛错
    svc, nid, vol, cid = make_idea(tmp_path, model)
    with pytest.raises(Exception) as err:
        svc.accept(nid, vol, cid)
    assert "预设响应已用完" in str(err.value)
    assert pending_of(tmp_path, nid, vol, cid) == "new"
    assert plan.read_card_chapters(tmp_path, nid, cid, statuses=plan.CHAPTER_STATUSES, volume=vol) == []


def test_accepting_a_card_that_has_chapters_does_not_plan(tmp_path):
    model = FakeChat(responses=[])
    svc, nid, vol, cid, _ = make(tmp_path, model)
    set_pending(tmp_path, nid, cid, "new")
    assert svc.accept(nid, vol, cid)["pending"] == ""
    assert model.calls == []


def test_the_user_edit_and_write_paths_approve_without_planning(tmp_path):
    model = FakeChat(responses=[])
    svc, nid, vol, cid = make_idea(tmp_path, model)
    assert svc.mark_accepted(nid, vol, cid)["pending"] == ""
    assert model.calls == []


def test_a_card_rejected_while_it_is_being_planned_keeps_the_plan_but_is_not_accepted(tmp_path):
    class RejectingChat(FakeChat):
        def _generate(self, *args, **kwargs):
            cardplan.reject_card(tmp_path, nid, cid, volume=vol)  # 作者在规划的几十秒里点了拒绝
            return super()._generate(*args, **kwargs)

    svc, nid, vol, cid = make_idea(tmp_path, RejectingChat(responses=[plan_reply(3)]))
    with pytest.raises(InvalidInput, match="这张卡在规划期间被拒绝了，先撤销拒绝。"):
        svc.accept(nid, vol, cid)
    assert pending_of(tmp_path, nid, vol, cid) == "rejected"
    svc.restore_rejected(nid, vol, cid)
    chapters = plan.read_card_chapters(tmp_path, nid, cid, statuses=plan.CHAPTER_STATUSES, volume=vol)
    assert len(chapters) == 3  # 规划结果还在
    assert svc.accept(nid, vol, cid)["pending"] == ""


def test_accept_route_refuses_a_rejected_card_with_400(tmp_path):
    svc, nid, vol, cid, _ = make(tmp_path)
    set_pending(tmp_path, nid, cid, "rejected")
    res = TestClient(create_app(svc)).post(url(nid, vol, cid, "/accept"))
    assert res.status_code == 400


# ---- 同一张卡同时只规划一次 ----


def test_a_second_accept_or_plan_on_a_card_being_planned_is_refused_and_released_afterwards(tmp_path):
    model = FakeChat(responses=[plan_reply(2)])
    svc, nid, vol, cid = make_idea(tmp_path, model)
    with svc._planning_card(nid, cid):  # 手动占位＝另一个请求正在规划
        with pytest.raises(InvalidInput, match="这张卡正在规划，请稍等。"):
            svc.accept(nid, vol, cid)
        with pytest.raises(InvalidInput, match="这张卡正在规划，请稍等。"):
            svc.plan_card_chapters(nid, vol, cid)
        assert model.calls == []
    assert svc.accept(nid, vol, cid)["pending"] == ""  # 释放后可以


def test_planning_is_released_after_a_failure(tmp_path):
    svc, nid, vol, cid = make_idea(tmp_path, FakeChat(responses=[]))
    with pytest.raises(Exception, match="预设响应已用完"):
        svc.accept(nid, vol, cid)
    with pytest.raises(Exception, match="预设响应已用完"):  # 不是"正在规划"
        svc.plan_card_chapters(nid, vol, cid)


def test_two_threads_accepting_the_same_card_plan_it_only_once(tmp_path):
    entered, release = threading.Event(), threading.Event()

    class SlowChat(FakeChat):
        def _generate(self, *args, **kwargs):
            entered.set()
            release.wait(5)
            return super()._generate(*args, **kwargs)

    model = SlowChat(responses=[plan_reply(2)])
    svc, nid, vol, cid = make_idea(tmp_path, model)
    first = threading.Thread(target=svc.accept, args=(nid, vol, cid))
    first.start()
    assert entered.wait(5)
    with pytest.raises(InvalidInput, match="正在规划"):
        svc.accept(nid, vol, cid)
    release.set()
    first.join(5)
    assert len(model.calls) == 1
    assert pending_of(tmp_path, nid, vol, cid) == ""


def test_accept_route_plans_an_idea_card_and_returns_the_card(tmp_path):
    model = FakeChat(responses=[plan_reply(2)])
    svc, nid, vol, cid = make_idea(tmp_path, model)
    res = TestClient(create_app(svc)).post(url(nid, vol, cid, "/accept"))
    assert res.status_code == 200
    assert res.json()["pending"] == "" and res.json()["planned_chapters"] == 2
