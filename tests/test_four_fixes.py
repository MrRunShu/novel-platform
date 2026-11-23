"""第 12 节四个实现问题：流程里的想法存进新卡、答问题不算采纳、重新规划更新"故事介绍"、规划失败的原因给前端。模型一律是假的。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, plan_reply
from fastapi.testclient import TestClient
from test_service_flow import ANSWER_CARD, CARD, DONE, plan_book, run_card_flow, vol_scope

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import describe_errors, parse_card_plan
from novel_platform.service import Service
from novel_platform.storage import cardplan, changes, novels, plan, undo
from novel_platform.storage.models import Card


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def _card_row(root, nid, card_id):
    with novels.session(root, nid) as s:
        card = s.get(Card, card_id)
        return card.idea, list(card.touched), card.pending, card.body


# ---- 1. 流程里的想法存进新卡 ----


def test_the_authors_idea_in_a_card_flow_is_kept_on_the_new_card_and_used_when_replanning(tmp_path):
    svc, nid, fake, _ = plan_book(tmp_path, [DONE, CARD, plan_reply(3)])
    scope = vol_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["card"], idea="想要一个出人意料的开头")
    done = svc.reply_flow(nid, scope, ANSWER_CARD)
    card_id = done["results"][0]["card_id"]
    idea, touched, _, _ = _card_row(tmp_path, nid, card_id)
    assert idea == "想要一个出人意料的开头" and "idea" in touched  # 只存那一句，追问的问答不进想法
    vol = plan.first_volume(tmp_path, nid)
    fake.refill(plan_reply(3))
    svc.plan_card_chapters(nid, vol, card_id)
    assert "作者的一句话想法：想要一个出人意料的开头" in fake.calls[-1][1]


def test_no_idea_in_the_flow_leaves_the_card_idea_empty(tmp_path):
    svc, nid, _, _ = plan_book(tmp_path, [DONE, CARD, plan_reply(3)])
    done = run_card_flow(svc, nid, tmp_path)
    assert _card_row(tmp_path, nid, done["results"][0]["card_id"])[:2] == ("", [])


def test_the_flow_idea_has_the_same_limit_as_the_card_idea(tmp_path):
    client = TestClient(create_app(Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    scope = vol_scope(tmp_path, nid)
    base = {"scope": scope, "queue": ["card"]}
    assert (
        client.post(f"/api/novels/{nid}/flows/start", json={**base, "idea": "字" * (plan.IDEA_MAX + 1)}).status_code
        == 422
    )


# ---- 2. 回答缺信息的问题不算采纳 ----


@pytest.fixture
def pending_card(tmp_path):
    client = TestClient(create_app(Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    vol = plan.first_volume(tmp_path, nid)
    card_id = plan.new_card_id(tmp_path, nid)
    plan.add_card(
        tmp_path, nid, card_id, "", "# 新卡\n\n## 核心\n\n旧核心\n\n正文", source="ai", pending="new", volume=vol
    )
    with novels.session(tmp_path, nid) as s:
        s.get(Card, card_id).questions = [{"q": "师父是谁？", "a": ""}]
    url = f"/api/novels/{nid}/volumes/{vol}/cards/{card_id}"
    return client, url, tmp_path, nid, vol, card_id


def _pending(client, url):
    return client.get(url).json()["pending"]


def test_answering_the_question_or_attaching_people_does_not_accept_the_card(pending_card):
    client, url, root, nid, vol, card_id = pending_card
    assert client.put(f"{url}/console", json={"answers": [{"index": 0, "answer": "老剑客"}]}).status_code == 200
    assert client.put(f"{url}/console", json={"people": [], "attached_lines": []}).status_code == 200
    assert _pending(client, url) == "new"
    cardplan.reject_card(root, nid, card_id, volume=vol)  # 仍可拒绝
    assert _pending(client, url) == "rejected"


@pytest.mark.parametrize("fields", [{"idea": "我来定"}, {"core": "新核心"}, {"idea": "x", "answers": []}])
def test_editing_the_idea_or_the_core_accepts_the_card(pending_card, fields):
    client, url, *_ = pending_card
    assert client.put(f"{url}/console", json=fields).status_code == 200
    assert _pending(client, url) == ""


def test_a_refused_idea_edit_does_not_accept_the_card(pending_card):
    client, url, *_ = pending_card
    assert client.put(f"{url}/console", json={"idea": "字" * (plan.IDEA_MAX + 1)}).status_code == 400
    assert _pending(client, url) == "new"


# ---- 3. 重新规划后更新"故事介绍" ----

BODY = "# 入山\n\n## 核心\n\n旧核心\n\n## 故事介绍\n\n旧介绍\n\n## 为什么这样写\n\n理由"


def _replan_book(tmp_path, responses):
    model = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    vol = plan.first_volume(tmp_path, nid)
    card = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, card, "开头", BODY, volume=vol)
    return svc, nid, vol, card, model


def test_replanning_replaces_only_the_story_section_and_rejecting_restores_the_body(tmp_path):
    svc, nid, vol, card, _ = _replan_book(tmp_path, [plan_reply(3, 故事="全新的故事")])
    svc.plan_card_chapters(nid, vol, card)
    body = plan.read_card(tmp_path, nid, card, volume=vol)["body"]
    assert plan.section_text(body, plan.STORY_SECTION) == "全新的故事"
    assert plan.section_text(body, "核心") == "旧核心" and plan.section_text(body, "为什么这样写") == "理由"
    svc.reject(nid, vol, card)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["body"] == BODY.strip()


def test_a_story_section_the_author_edited_is_not_overwritten(tmp_path):
    svc, nid, vol, card, _ = _replan_book(tmp_path, [plan_reply(3, 故事="全新的故事")])
    mine = BODY.replace("旧介绍", "我改的介绍")
    changes.apply_write(tmp_path, nid, f"card:{card}", mine, "user", svc.categories)
    assert "story" in _card_row(tmp_path, nid, card)[1]
    svc.plan_card_chapters(nid, vol, card)
    assert plan.section_text(plan.read_card(tmp_path, nid, card, volume=vol)["body"], "故事介绍") == "我改的介绍"


def test_only_a_real_change_to_the_story_section_marks_it_as_the_authors(tmp_path):
    svc, nid, _vol, card, _ = _replan_book(tmp_path, [])
    ref = f"card:{card}"
    changes.apply_write(tmp_path, nid, ref, BODY.replace("旧核心", "改了核心"), "user", svc.categories)
    changes.apply_write(tmp_path, nid, ref, BODY.replace("旧介绍", "AI 改的介绍"), "ai", svc.categories)
    assert "story" not in _card_row(tmp_path, nid, card)[1]  # 没动介绍、或不是作者写的，都不算


def test_a_card_without_a_story_section_gets_one_appended_and_an_empty_story_changes_nothing(tmp_path):
    svc, nid, vol, card, _ = _replan_book(tmp_path, [plan_reply(3, 故事="补上的故事"), plan_reply(3, 故事="")])
    plan.write_card(tmp_path, nid, card, "开头", "# 入山\n\n## 核心\n\n旧核心", volume=vol)
    svc.plan_card_chapters(nid, vol, card)
    after = plan.read_card(tmp_path, nid, card, volume=vol)["body"]
    assert plan.section_text(after, "故事介绍") == "补上的故事"
    svc.plan_card_chapters(nid, vol, card)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["body"] == after


def test_with_section_replaces_appends_and_keeps_other_sections():
    assert plan.with_section(BODY, "故事介绍", "新") == BODY.replace("旧介绍", "新")
    assert plan.with_section("# T\n\n## 核心\n\na", "故事介绍", " 新 ") == "# T\n\n## 核心\n\na\n\n## 故事介绍\n\n新"
    assert (
        plan.section_text(plan.with_section("# T\n\n## 故事介绍（✦ AI 建议）\n\n旧", "故事介绍", "新"), "故事介绍")
        == "新"
    )


def test_an_old_snapshot_without_a_body_still_restores(tmp_path):
    svc, nid, vol, card, _ = _replan_book(tmp_path, [plan_reply(3, 故事="全新的故事")])
    svc.plan_card_chapters(nid, vol, card)
    with novels.session(tmp_path, nid) as s:
        row = s.get(Card, card)
        row.snapshot = {k: v for k, v in row.snapshot.items() if k != "body"}
    svc.reject(nid, vol, card)  # 旧快照没有正文：不报错，正文留在规划后的样子
    assert plan.section_text(plan.read_card(tmp_path, nid, card, volume=vol)["body"], "故事介绍") == "全新的故事"


# ---- 4. 规划失败的原因 ----


def test_three_bad_plans_give_502_with_the_reason_and_no_pydantic_prefix(tmp_path):
    bad = json.loads(plan_reply(3))
    bad["章表"][0]["需要的设定"] = [{"类型": "设定", "名称": "贝克兰德"}]
    reply = json.dumps(bad, ensure_ascii=False)
    svc, nid, vol, card, _ = _replan_book(tmp_path, [reply] * 3)
    client = TestClient(create_app(svc))
    r = client.post(f"/api/novels/{nid}/volumes/{vol}/cards/{card}/plan/generate")
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert "第 1 章需要的设定「贝克兰德」不在名单里" in detail and "Value error" not in detail


def test_describe_errors_drops_the_english_prefix_of_value_errors():
    with pytest.raises(AgentOutputError) as caught:
        parse_card_plan(plan_reply(1), {"设定": {}, "人物": {}})  # 只有 1 章：章数不在范围内
    assert "Value error" not in str(caught.value)
    from pydantic import BaseModel, ValidationError, field_validator

    class M(BaseModel):
        x: int

        @field_validator("x")
        @classmethod
        def _v(cls, value):
            raise ValueError("不行")

    with pytest.raises(ValidationError) as caught2:
        M(x=1)
    assert describe_errors(caught2.value) == "x：不行"
