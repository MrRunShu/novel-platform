"""开书（新书世界观页的聊天）：判定、随消息带的材料、三个开书工具。用脚本化的假模型驱动真实的聊天流程。"""

import pytest
from conftest import (
    FakeToolChat,
    PLAN_GUIDE,
    ai_message,
    chat_send,
    write_skill,
    usable_tools,
)

from novel_platform import overview
from novel_platform.chat.agent import Page
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import docs, novels, plan, resources, state

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
STEPS = [s["id"] for s in GUIDE["steps"]]
OPENING_TOOLS = {"set_book", "propose_holdings"}


@pytest.fixture
def skills(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    for name, cell in (("卖点一句话", "02_总纲"), ("想卖点候选", "02_总纲"), ("松紧循环", "01_故事引擎")):
        write_skill(root, name, cell=cell, 正文=f"{name}的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script=()):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    return svc, svc.create_novel(""), fake


def system_of(svc, nid, fake, scope="world"):
    fake.script.append(ai_message("好"))
    list(chat_send(svc, nid, scope, "聊聊"))
    return fake.seen[-1][0].content


def said_of(fake) -> str:
    """最近一次请求里最后一条作者消息：开书材料随它带，不在系统提示里。"""
    return [m.content for m in fake.seen[-1] if m.type == "human"][-1]


def tools_of(svc, nid, scope="world", deduce=False):
    page = Page(scope)
    return {t.name: t for t in usable_tools(svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, deduce)))}


def add_card(svc, nid):
    cid = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, cid, "开头", "# 卡", volume=plan.first_volume(svc.root, nid))


def add_hero(svc, nid, name="林默"):
    faction = docs.find_by_name(svc.root, nid, "未分配", svc.categories)
    return docs.add_person(svc.root, nid, faction["id"], {"name": name, "body": "新员工", "tags": []})["id"]


def tool_result(svc, nid, name, **args):
    return tools_of(svc, nid)[name].func(**args)


def is_opening(svc, nid):
    return overview.world_block(svc.root, nid, svc.steps, svc.categories)["opening"]


def test_all_stations_recorded_ends_the_opening_and_the_world_chat_is_the_plain_one(tmp_path, skills):
    svc, nid, fake = make(tmp_path)
    for step in STEPS:
        state.mark_world_done(svc.root, nid, step)
    assert not is_opening(svc, nid)
    system = system_of(svc, nid, fake)
    assert system == load_prompt("chat_world") and "## 开书要用的材料" not in said_of(fake)
    names = set(tools_of(svc, nid))
    assert "start_worldbuild" in names
    assert {"set_book", "propose_holdings"} <= names  # 记完 5 站后照样能改书名和金手指


@pytest.mark.parametrize("written", ["outline", "card"])
def test_a_book_with_volume_content_is_never_opening(tmp_path, written):
    svc, nid, fake = make(tmp_path)
    if written == "outline":
        volume = plan.first_volume(svc.root, nid)
        plan.write_outline(svc.root, nid, "这一卷讲入职第一夜", volume=volume)
    else:
        add_card(svc, nid)
    assert not is_opening(svc, nid)
    system_of(svc, nid, fake)
    assert "## 开书要用的材料" not in said_of(fake)


def test_deduce_sessions_and_other_pages_do_not_enter_the_opening(tmp_path):
    svc, nid, fake = make(tmp_path)
    volume = plan.first_volume(svc.root, nid)
    assert not OPENING_TOOLS & set(tools_of(svc, nid, f"volume:{volume}"))
    system_of(svc, nid, fake, f"volume:{volume}")
    assert "## 开书要用的材料" not in said_of(fake)


def test_set_book_changes_title_and_genres_and_reports_unlisted_ones(tmp_path):
    svc, nid, _ = make(tmp_path)
    text, events = tool_result(svc, nid, "set_book", title=" 下班别回头 ", genres=["悬疑", "克苏鲁", "都市"])
    meta = novels.get_meta(svc.root, nid)
    assert meta["title"] == "下班别回头" and meta["genres"] == ["悬疑", "都市"]
    assert "克苏鲁" in text
    assert events == [
        {"event": "book_changed", "data": {"verb": "已改", "what": "书名《下班别回头》；题材 悬疑、都市"}}
    ]


def test_set_book_keeps_at_most_the_limit_and_never_clears_with_unlisted_words(tmp_path):
    svc, nid, _ = make(tmp_path)
    text, _ = tool_result(svc, nid, "set_book", genres=["悬疑", "都市", "末世", "科幻"])
    assert novels.get_meta(svc.root, nid)["genres"] == ["悬疑", "都市", "末世"] and "科幻" in text
    text, events = tool_result(svc, nid, "set_book", genres=["不存在"])
    assert novels.get_meta(svc.root, nid)["genres"] == ["悬疑", "都市", "末世"]
    assert "什么都没改" in text and events == []


def test_propose_holdings_stores_pending_items_and_tells_the_model_what_it_skipped(tmp_path):
    svc, nid, _ = make(tmp_path)
    hero = add_hero(svc, nid)
    text, events = tool_result(
        svc,
        nid,
        "propose_holdings",
        resources=[{"人物": "林默", "名称": "多出的三页", "说明": "只有他看得见"}, {"人物": "路人", "名称": "钥匙"}],
        states=[{"人物": "林默", "项": "等级", "值": "试用期"}, {"人物": "林默", "项": "", "值": "x"}],
    )
    sheet = resources.read_person_sheet(svc.root, nid, hero)
    assert [(r["name"], r["state"]) for r in sheet["resources"]] == [("多出的三页", "pending")]
    assert [(s["item"], s["value"]) for s in sheet["pending_states"]] == [("等级", "试用期")]
    assert "路人" in text and "起草建好" in text and "状态要有项名和值" in text
    assert events[0]["event"] == "proposed" and len(events[0]["data"]["points"]) == 2


def test_propose_holdings_with_nothing_usable_emits_no_event(tmp_path):
    svc, nid, _ = make(tmp_path)
    text, events = tool_result(svc, nid, "propose_holdings", resources=[{"人物": "路人", "名称": "钥匙"}])
    assert events == [] and "没存" in text
