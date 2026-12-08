"""开书（新书世界观页的聊天）：判定、系统提示词、三个开书工具。用脚本化的假模型驱动真实的聊天流程。"""

import pytest
from conftest import (
    FakeToolChat,
    PLAN_GUIDE,
    ai_message,
    chat_answer,
    chat_history,
    chat_send,
    write_skill,
    usable_tools,
)

from novel_platform import overview
from novel_platform.chat.agent import Page
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import docs, novels, plan, resources, state

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
STEPS = [s["id"] for s in GUIDE["steps"]]
OPENING_TOOLS = {"set_book", "propose_holdings", "finish_station"}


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


def test_a_new_book_is_opening_with_the_prompt_two_skills_and_the_material(tmp_path, skills):
    svc, nid, fake = make(tmp_path)
    novels.rename(svc.root, nid, "手册多三页")
    novels.set_genres(svc.root, nid, ["悬疑"])
    assert is_opening(svc, nid)
    system = system_of(svc, nid, fake)
    said = said_of(fake)
    for part in ("现在是开书", "### 卖点一句话", "### 想卖点候选", "想卖点候选的原文"):
        assert part in system
    assert "现在的书名：手册多三页；题材：悬疑" in said
    assert all(f"- {s}：" in said for s in STEPS) and "【已记完】" not in said
    assert all(f"- {d['name']}（{d['category']}）：{d['spec']}" in said for d in GUIDE["docs"])
    assert "不是卖点" in system and "卖点要有差异" in system and "会盖掉还没采纳的旧提议" in system
    names = set(tools_of(svc, nid))
    assert OPENING_TOOLS <= names and "start_worldbuild" not in names
    listed = tools_of(svc, nid)["list_skills"].func()[0]
    assert "松紧循环" in listed and "卖点一句话" in listed


def test_recorded_stations_are_marked_and_all_of_them_end_the_opening(tmp_path, skills):
    svc, nid, fake = make(tmp_path)
    state.mark_world_done(svc.root, nid, STEPS[0])
    system_of(svc, nid, fake)
    assert "（写进：大纲）【已记完】" in said_of(fake)
    for step in STEPS:
        state.mark_world_done(svc.root, nid, step)
    assert not is_opening(svc, nid)
    system = system_of(svc, nid, fake)
    assert "现在是开书" not in system and "卖点一句话的原文" not in system
    names = set(tools_of(svc, nid))
    assert "finish_station" not in names and "start_worldbuild" in names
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
    assert "现在是开书" not in system_of(svc, nid, fake)


def test_deduce_sessions_and_other_pages_do_not_enter_the_opening(tmp_path):
    svc, nid, fake = make(tmp_path)
    volume = plan.first_volume(svc.root, nid)
    assert not OPENING_TOOLS & set(tools_of(svc, nid, f"volume:{volume}"))
    assert "finish_station" not in tools_of(svc, nid, deduce=True)
    assert "现在是开书" not in system_of(svc, nid, fake, f"volume:{volume}")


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


def test_finish_station_records_and_the_last_one_asks_for_the_volume_confirm_card(tmp_path):
    svc, nid, _ = make(tmp_path)
    finish = tools_of(svc, nid)["finish_station"].func
    text, events = finish(step_ids=STEPS[:2])
    assert state.world_done(svc.root, nid) == STEPS[:2] and "还没记的站" in text
    assert events[0]["data"] == {"verb": "聊完了", "what": "故事核与卖点、角色骨架与反派"}
    assert finish(step_ids=STEPS[:1])[1] == []  # 记过的不再发事件
    text, events = finish(step_ids=["nope"])
    assert "不认识的站" in text and events == [] and state.world_done(svc.root, nid) == STEPS[:2]
    text, _ = finish(step_ids=STEPS[2:])
    volume = plan.first_volume(svc.root, nid)
    assert "ask_user" in text and f"target=#/n/{nid}/volume/{volume}" in text


def test_the_confirm_card_cannot_ask_to_open_the_world_chat_during_the_opening(tmp_path):
    card = {"type": "confirm", "text": "补吗", "primary_label": "补", "primary_action": "start_worldbuild"}
    svc, nid, fake = make(tmp_path, [ai_message("", ("ask_user", card)), ai_message("好")])
    events = list(chat_send(svc, nid, "world", "聊聊"))
    assert "card" not in [e["event"] for e in events]
    assert "直接接着聊" in fake.seen[-1][-1].content


def test_a_whole_opening_turn_with_a_question_card_and_history_without_undo(tmp_path):
    question = {"id": "q", "header": "走法", "question": "偏哪一路？", "options": [], "multi": True}
    script = [
        ai_message("先问一下", ("ask_user", {"type": "question", "card": {"questions": [question]}})),
        ai_message("", ("set_book", {"title": "下班别回头"}), ("finish_station", {"step_ids": STEPS[:1]})),
        ai_message("记好了"),
    ]
    svc, nid, _ = make(tmp_path, script)
    first = list(chat_send(svc, nid, "world", "写规则怪谈"))
    assert first[-2]["event"] == "card"
    second = list(chat_answer(svc, nid, "world", {"answers": {"q": {"choices": [], "text": "两种都要"}}}))
    assert [e["event"] for e in second].count("book_changed") == 2
    shown = [m for m in chat_history(svc, nid)["messages"] if m.get("event") == "book_changed"]
    assert [m["data"]["verb"] for m in shown] == ["已改", "聊完了"]
    assert all("change_id" not in m["data"] and "undoable" not in m["data"] for m in shown)
    assert state.world_done(svc.root, nid) == STEPS[:1]
