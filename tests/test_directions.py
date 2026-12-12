"""卷纲和故事卡的"让 AI 提几个方向"：两步各一次独立调用（提方向、按方向规划）、采纳／拒绝、方向的清除规则、
并发与互斥、两条触发路径（按钮的路由、聊天工具）走同一个 Service 方法。模型一律是假的。"""

import json
import threading

import pytest
from conftest import (
    GUIDE,
    PLAN_GUIDE,
    FakeChat,
    FakeToolChat,
    ai_message,
    plan_reply,
    chat_send,
    usable_tools,
    write_skill,
    unarmed_engine,
)
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from novel_platform import overview
from novel_platform.chat.agent import Page
from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm.parsing import parse_directions, parse_outline_proposal
from novel_platform.planning import plan_outline
from novel_platform.service import Service
from novel_platform.skills import retrieve
from novel_platform.storage import beats, changes, db, lines, novels, outline_plan, plan, seeds, undo
from novel_platform.storage.models import Seed

DIRECTIONS = [
    {"title": "入山拜师", "desc": "主角被山门收留，在试炼里立足。卷末他拿到第一把钥匙。"},
    {"title": "山下风波", "desc": "主角没有入山，在山下小镇卷进一桩案子。卷末案子了结。"},
    {"title": "逃出生天", "desc": "主角被追杀，一路逃进深山。卷末他躲进了山门。"},
]
OUTLINE = (
    "## 这一卷讲什么\n主角入山拜师，在试炼里立足。后面还有别的事。\n\n"
    "## 想要、阻碍、卷末状态\n- 他想要：活下来\n\n"
    "## 主线（✦ AI 建议）\n"
    "- 主角在山门前：想拜入山门；守门弟子刁难；被留下\n"
    "- 主角在后山：想练成第一式；师兄抢灵草；夺了回来\n"
    "- 主角在大殿：想揭穿掌门；掌门反咬；两条线交汇\n"
)


def directions_reply(items=DIRECTIONS) -> str:
    return json.dumps({"directions": items}, ensure_ascii=False)


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def book(tmp_path, responses=(), model=None):
    model = model or FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    return svc, nid, plan.first_volume(tmp_path, nid), model


def add_card(tmp_path, nid, vol, body="# 空卡"):
    cid = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, cid, "开头", body, volume=vol)
    return cid


def state(tmp_path, nid, vol):
    return outline_plan.volume_state(tmp_path, nid, vol)


def feed(tmp_path, nid, vol, kind=None):
    return [i for i in overview.suggestion_feed(tmp_path, nid, vol) if kind in (None, i["kind"])]


# ---- 解析 ----


def test_parse_directions_wants_exactly_three_distinct_ones():
    assert parse_directions(directions_reply()) == DIRECTIONS
    for bad in (
        directions_reply(DIRECTIONS[:2]),
        directions_reply([DIRECTIONS[0]] * 3),
        "没有 JSON",
        '{"directions": 3}',
    ):
        with pytest.raises(AgentOutputError):
            parse_directions(bad)
    with pytest.raises(AgentOutputError):
        parse_directions(directions_reply([{"title": "", "desc": "x"}, *DIRECTIONS[1:]]))


def test_direction_errors_are_plain_chinese():
    cases = {
        '{"x": 1}': "方向不合格：方向列表：模型没有给出这一项",
        '{"directions": 3}': "方向不合格：方向列表：格式不对",
    }
    for bad, expected in cases.items():
        with pytest.raises(AgentOutputError) as caught:
            parse_directions(bad)
        assert str(caught.value) == expected
    with pytest.raises(AgentOutputError) as caught:
        parse_directions(directions_reply([{"title": "", "desc": "x"}, *DIRECTIONS[1:]]))
    assert "标题：太短或是空的" in str(caught.value)
    assert not any(w in str(caught.value) for w in ("directions", "required", "should"))


def test_parse_outline_proposal_wants_the_first_section():
    assert parse_outline_proposal(OUTLINE)["body"].startswith("## 这一卷讲什么")
    with pytest.raises(AgentOutputError):
        parse_outline_proposal("## 想要、阻碍、卷末状态\n只有这一节")
    with pytest.raises(AgentOutputError):
        parse_outline_proposal("   ")


# ---- 第一步：提方向（卷）----


def test_volume_directions_are_stored_and_the_input_is_built_from_stored_data(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [directions_reply()])
    plan.set_volume_console(tmp_path, nid, vol, {"idea": "主角入山", "tone": "热血"})
    assert svc.plan_volume_directions(nid, vol) == {"directions": DIRECTIONS}
    assert state(tmp_path, nid, vol)["directions"] == DIRECTIONS
    [(system, user)] = fake.calls
    assert "三个方向" in system and "主角入山" in user and "热血" in user and "## 总纲" in user
    [item] = feed(tmp_path, nid, vol)
    assert item == {"kind": "directions", "key": vol, "target": "volume", "options": DIRECTIONS}


def test_the_directions_and_outline_calls_search_skills_with_their_fixed_task_words(
    tmp_path, monkeypatch, fake_embedder
):
    lib = tmp_path / "lib"
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲", purpose="甲的标志文字")
    svc, nid, vol, fake = book(tmp_path / "b", [directions_reply(), OUTLINE])
    novels.set_genres(tmp_path / "b", nid, ["悬疑"])
    svc.plan_volume_directions(nid, vol)
    assert fake.calls[0][1].startswith("## 可用的写作技巧") and "甲的标志文字" in fake.calls[0][1]
    svc.plan_volume_outline(nid, vol, 0)
    first, second = fake_embedder.queries
    assert first.startswith("提卷纲方向") and second.startswith("起草卷纲")  # B15
    assert "悬疑" in first and "悬疑" in second
    assert all(len(q) <= retrieve.QUERY_CHARS for q in (first, second))
    assert "甲的标志文字" in fake.calls[1][1]


def test_direction_reply_that_fails_validation_is_asked_again(tmp_path):
    svc, nid, vol, fake = book(tmp_path, ["不是 JSON", directions_reply(DIRECTIONS[:1]), directions_reply()])
    assert svc.plan_volume_directions(nid, vol)["directions"] == DIRECTIONS
    assert len(fake.calls) == 3


def test_a_direction_call_failure_is_not_retried(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [])  # 模型一开口就报错
    with pytest.raises(LLMError):
        svc.plan_volume_directions(nid, vol)
    assert len(fake.calls) == 1 and state(tmp_path, nid, vol)["directions"] is None


def test_asking_again_replaces_the_old_directions(tmp_path):
    other = [{"title": f"新{n}", "desc": "说明"} for n in range(3)]
    svc, nid, vol, _ = book(tmp_path, [directions_reply(), directions_reply(other)])
    svc.plan_volume_directions(nid, vol)
    svc.plan_volume_directions(nid, vol)
    assert state(tmp_path, nid, vol)["directions"] == other


# ---- 第二步：选方向，写卷纲草稿（不落卷纲）----


def stored_directions(svc, tmp_path, nid, vol):
    outline_plan.put(tmp_path, nid, outline_plan.VOLUME, vol, DIRECTIONS, volume=vol)


def test_picking_writes_a_proposal_without_touching_the_outline(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [OUTLINE])
    stored_directions(svc, tmp_path, nid, vol)
    got = svc.plan_volume_outline(nid, vol, 1)
    assert got["proposal"] == {"direction": DIRECTIONS[1], "body": OUTLINE.strip()}
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""
    waiting = state(tmp_path, nid, vol)
    assert waiting["directions"] is None and waiting["proposal"] == got["proposal"]  # 方向已被认领
    [(system, user)] = fake.calls
    assert "选定的方向" in system  # 提示词的输入段新增了这一项
    assert "## 选定的方向\n山下风波：" in user
    [item] = feed(tmp_path, nid, vol)
    assert item["kind"] == "outline" and item["key"] == vol and item["direction"] == DIRECTIONS[1]
    assert item["one_line"] == "主角入山拜师，在试炼里立足。"  # 第一节的首句
    assert item["points"] == ["这一卷讲什么", "想要、阻碍、卷末状态", "主线"]


def test_outline_reply_that_fails_validation_is_asked_again(tmp_path):
    svc, nid, vol, fake = book(tmp_path, ["## 想要、阻碍、卷末状态\n缺第一节", OUTLINE])
    stored_directions(svc, tmp_path, nid, vol)
    assert svc.plan_volume_outline(nid, vol, 0)["proposal"]["body"].startswith("## 这一卷讲什么")
    assert len(fake.calls) == 2


def test_outline_call_failure_is_not_retried_and_gives_the_directions_back(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [])
    stored_directions(svc, tmp_path, nid, vol)
    with pytest.raises(LLMError):
        svc.plan_volume_outline(nid, vol, 0)
    assert len(fake.calls) == 1
    waiting = state(tmp_path, nid, vol)
    assert waiting["directions"] == DIRECTIONS and waiting["proposal"] is None  # 还能再点


def test_validation_failure_after_all_retries_also_gives_the_directions_back(tmp_path):
    svc, nid, vol, fake = book(tmp_path, ["坏", "坏", "坏"])
    stored_directions(svc, tmp_path, nid, vol)
    with pytest.raises(AgentOutputError):
        svc.plan_volume_outline(nid, vol, 0)
    assert len(fake.calls) == 3 and state(tmp_path, nid, vol)["directions"] == DIRECTIONS


@pytest.mark.parametrize("index", [3, -1, True, "0"])
def test_a_bad_index_is_refused_before_the_model_and_keeps_the_directions(tmp_path, index):
    svc, nid, vol, fake = book(tmp_path, [OUTLINE])
    stored_directions(svc, tmp_path, nid, vol)
    with pytest.raises(InvalidInput):
        svc.plan_volume_outline(nid, vol, index)
    assert fake.calls == [] and state(tmp_path, nid, vol)["directions"] == DIRECTIONS


def test_picking_with_no_directions_is_refused(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [OUTLINE])
    with pytest.raises(InvalidInput, match="没有等你选的方向"):
        svc.plan_volume_outline(nid, vol, 0)
    assert fake.calls == []


# ---- 采纳／拒绝 ----


def proposed(tmp_path, responses=(OUTLINE,)):
    svc, nid, vol, fake = book(tmp_path, list(responses))
    stored_directions(svc, tmp_path, nid, vol)
    svc.plan_volume_outline(nid, vol, 0)
    return svc, nid, vol, fake


def test_accept_writes_the_outline_places_pending_beats_and_can_be_undone(tmp_path):
    svc, nid, vol, _ = proposed(tmp_path)
    done = svc.accept_outline(nid, vol)
    assert plan.read_outline(tmp_path, nid, volume=vol) == OUTLINE.strip()
    assert plan.read_cards(tmp_path, nid, volume=vol) == []  # 不再放点子卡
    placed = beats.list_beats(tmp_path, nid, vol)
    assert [(b["goal"], b["state"]) for b in placed] == [
        ("主角在山门前：想拜入山门；守门弟子刁难；被留下", "pending"),
        ("主角在后山：想练成第一式；师兄抢灵草；夺了回来", "pending"),
        ("主角在大殿：想揭穿掌门；掌门反咬；两条线交汇", "pending"),
    ]
    assert done["beat_ids"] == [b["id"] for b in placed]
    assert state(tmp_path, nid, vol)["proposal"] is None and feed(tmp_path, nid, vol, "outline") == []
    changes.undo_change(tmp_path, nid, done["change_id"], svc.categories)
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""


def test_accept_twice_writes_once(tmp_path):
    svc, nid, vol, _ = proposed(tmp_path)
    svc.accept_outline(nid, vol)
    with pytest.raises(InvalidInput, match="没有等你确认的卷纲建议"):
        svc.accept_outline(nid, vol)
    assert len(beats.list_beats(tmp_path, nid, vol)) == 3


def test_accept_over_an_existing_outline_replaces_it_and_skips_beats_when_the_volume_has_some(tmp_path):
    svc, nid, vol, _ = proposed(tmp_path)
    changes.apply_write(tmp_path, nid, f"outline:{vol}", "## 这一卷讲什么\n旧卷纲", "user", svc.categories)
    beats.add_beat(tmp_path, nid, vol, {"goal": "已有的节拍"})
    done = svc.accept_outline(nid, vol)
    assert plan.read_outline(tmp_path, nid, volume=vol) == OUTLINE.strip()
    assert done["beat_ids"] == [] and [b["goal"] for b in beats.list_beats(tmp_path, nid, vol)] == ["已有的节拍"]
    changes.undo_change(tmp_path, nid, done["change_id"], svc.categories)
    assert plan.read_outline(tmp_path, nid, volume=vol) == "## 这一卷讲什么\n旧卷纲"


def test_a_failed_write_gives_the_proposal_back(tmp_path, monkeypatch):
    svc, nid, vol, _ = proposed(tmp_path)

    def boom(*args, **kwargs):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(changes, "apply_write", boom)
    with pytest.raises(InvalidInput, match="写不进去"):
        svc.accept_outline(nid, vol)
    assert state(tmp_path, nid, vol)["proposal"] is not None


def test_a_failed_beat_placement_keeps_the_outline_and_does_not_give_the_proposal_back(tmp_path, monkeypatch):
    svc, nid, vol, _ = proposed(tmp_path)

    def boom(*args, **kwargs):
        raise InvalidInput("放不进去")

    monkeypatch.setattr(plan_outline, "place_idea_beats", boom)
    with pytest.raises(InvalidInput, match="放不进去"):
        svc.accept_outline(nid, vol)
    assert plan.read_outline(tmp_path, nid, volume=vol) == OUTLINE.strip()
    assert state(tmp_path, nid, vol)["proposal"] is None  # 卷纲已经落下，不还回草稿，免得再采纳写第二遍


def test_reject_clears_the_proposal_and_is_harmless_twice(tmp_path):
    svc, nid, vol, _ = proposed(tmp_path)
    svc.reject_outline(nid, vol)
    svc.reject_outline(nid, vol)
    assert state(tmp_path, nid, vol)["proposal"] is None and plan.read_outline(tmp_path, nid, volume=vol) == ""


def test_unprocessed_directions_and_proposal_survive_a_restart(tmp_path):
    _, nid, vol, _ = proposed(tmp_path)
    outline_plan.put(tmp_path, nid, outline_plan.VOLUME, vol, DIRECTIONS, volume=vol)
    again = Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)  # 重启：内存里什么都没有
    kinds = [i["kind"] for i in overview.suggestion_feed(again.root, nid, vol)]
    assert sorted(kinds) == ["directions", "outline"]


# ---- 并发、互斥 ----


def test_a_second_click_while_the_volume_is_planning_is_refused_and_released_afterwards(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [directions_reply()])
    with svc._planning_volume(nid, vol):
        with pytest.raises(InvalidInput, match="这一卷正在规划，请稍等。"):
            svc.plan_volume_directions(nid, vol)
        with pytest.raises(InvalidInput, match="这一卷正在规划，请稍等。"):
            svc.plan_volume_outline(nid, vol, 0)
        assert fake.calls == []
    assert svc.plan_volume_directions(nid, vol)["directions"] == DIRECTIONS


def test_two_simultaneous_clicks_call_the_model_once(tmp_path):
    started, release = threading.Event(), threading.Event()

    class Slow(FakeChat):
        def _call(self, messages, stop=None, run_manager=None, **kwargs):
            started.set()
            release.wait(5)
            return super()._call(messages, stop, run_manager, **kwargs)

    svc, nid, vol, fake = book(tmp_path, model=Slow(responses=[directions_reply()]))
    first = threading.Thread(target=lambda: svc.plan_volume_directions(nid, vol))
    first.start()
    assert started.wait(5)
    with pytest.raises(InvalidInput, match="正在规划"):
        svc.plan_volume_directions(nid, vol)
    release.set()
    first.join(5)
    assert len(fake.calls) == 1 and state(tmp_path, nid, vol)["directions"] == DIRECTIONS


def test_picking_twice_calls_the_model_once(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [OUTLINE, OUTLINE])
    stored_directions(svc, tmp_path, nid, vol)
    svc.plan_volume_outline(nid, vol, 0)
    with pytest.raises(InvalidInput, match="没有等你选的方向"):
        svc.plan_volume_outline(nid, vol, 0)
    assert len(fake.calls) == 1


# ---- 两条触发路径走同一个 Service 方法 ----


def test_the_button_route_and_the_chat_tool_call_the_same_service_method(tmp_path):
    chat_model = FakeToolChat(script=[ai_message("我来提。", ("propose_directions", {})), ai_message("列出来了。")])
    svc, nid, vol, _ = book(tmp_path, model=chat_model)
    calls = []
    svc.plan_volume_directions = lambda novel_id, volume: (
        calls.append(("volume", novel_id, volume)) or {"directions": []}
    )
    assert TestClient(create_app(svc)).post(f"/api/novels/{nid}/volumes/{vol}/outline/directions").status_code == 200
    events = list(chat_send(svc, nid, f"volume:{vol}", "帮我想想这一卷"))
    assert calls == [("volume", nid, vol)] * 2
    assert [e for e in events if e["event"] == "directions"] == [{"event": "directions", "data": {}}]
    [text] = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert "三张方向卡" in text and "不要替他选" in text


def test_the_card_tool_and_route_share_the_card_method(tmp_path):
    chat_model = FakeToolChat(script=[ai_message("", ("propose_directions", {})), ai_message("好了。")])
    svc, nid, vol, _ = book(tmp_path, model=chat_model)
    cid = add_card(tmp_path, nid, vol)
    calls = []
    svc.plan_card_directions = lambda novel_id, volume, card_id: calls.append((volume, card_id)) or {"directions": []}
    assert (
        TestClient(create_app(svc)).post(f"/api/novels/{nid}/volumes/{vol}/cards/{cid}/directions").status_code == 200
    )
    list(chat_send(svc, nid, f"card:{cid}", "提几个方向"))
    assert calls == [(vol, cid)] * 2


def test_the_directions_tool_is_registered_only_on_volume_and_card_pages(tmp_path):
    svc, nid, vol, _ = book(tmp_path)
    cid = add_card(tmp_path, nid, vol)

    def names(scope):
        return {t.name for t in usable_tools(svc.chat._tool_context(nid, Page(scope)))}

    assert "propose_directions" in names(f"volume:{vol}") and "propose_directions" in names(f"card:{cid}")
    assert "propose_directions" not in names("world")
    assert "plan_card_chapters" in names(f"card:{cid}") and "plan_card_chapters" not in names(f"volume:{vol}")


def test_the_tool_tells_the_model_why_it_failed(tmp_path):
    chat_model = FakeToolChat(script=[ai_message("", ("propose_directions", {})), ai_message("不行。")])
    svc, nid, vol, _ = book(tmp_path, model=chat_model)
    with svc._planning_volume(nid, vol):
        events = list(chat_send(svc, nid, f"volume:{vol}", "提方向"))
    assert not [e for e in events if e["event"] == "directions"]
    [text] = [m.content for m in chat_model.seen[-1] if m.type == "tool"]
    assert "没提成" in text and "正在规划" in text


# ---- 故事卡：空卡 -> 方向 -> 规划 -> 建议卡 ----


def card_book(tmp_path, responses):
    svc, nid, vol, fake = book(tmp_path, responses)
    return svc, nid, vol, add_card(tmp_path, nid, vol), fake


def test_card_directions_then_pick_gives_a_replan_suggestion_and_leaves_the_idea_alone(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [directions_reply(), plan_reply(3)])
    plan.set_card_idea(tmp_path, nid, cid, "作者原话：想写一场雨夜", volume=vol)
    assert svc.plan_card_directions(nid, vol, cid) == {"directions": DIRECTIONS, "beats": []}
    [item] = feed(tmp_path, nid, vol)
    assert item == {
        "kind": "directions",
        "key": cid,
        "target": "card",
        "card_id": cid,
        "options": DIRECTIONS,
    }
    done = svc.plan_card_with_direction(nid, vol, cid, 2)
    assert done["chapters"] == 3
    user = fake.calls[-1][1]
    assert "选定的方向：逃出生天：" in user and "作者的一句话想法：作者原话：想写一场雨夜" in user
    assert (
        plan.read_planning_inputs(tmp_path, nid, vol, cid)["idea"] == "作者原话：想写一场雨夜"
    )  # 方向没有进"我的想法"
    assert plan.read_card(tmp_path, nid, cid, volume=vol)["pending"] == "replan"
    assert [i["kind"] for i in feed(tmp_path, nid, vol)] == ["card"]  # 方向没了，建议卡出现
    assert outline_plan.read(tmp_path, nid, outline_plan.CARD, cid, volume=vol) is None


def beat_suggestions_reply(items, directions=DIRECTIONS) -> str:
    return json.dumps({"directions": directions, "节拍建议": items}, ensure_ascii=False)


def planted_seed(tmp_path, nid, what="猎枪"):
    seed = seeds.add_seed(tmp_path, nid, what)
    with db.session(tmp_path, nid) as s:
        s.get(Seed, seed["id"]).planted = True


def test_card_directions_input_has_the_outline_the_beat_table_and_the_open_seeds_beat_sections(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [directions_reply()])
    changes.apply_write(tmp_path, nid, f"outline:{vol}", "## 这一卷讲什么\n主角入山。", "user", svc.categories)
    beats.add_beat(tmp_path, nid, vol, {"goal": "拜入山门", "who": "主角"})
    planted_seed(tmp_path, nid)
    svc.plan_card_directions(nid, vol, cid)
    [(_, user)] = fake.calls
    assert "【卷纲】\n## 这一卷讲什么\n主角入山。" in user
    assert "【这一卷的节拍表】" in user and "第 1 个：谁：主角；目标：拜入山门" in user
    assert "【没收的伏笔】" in user and "S1：猎枪" in user
    assert user.count("主角入山。") == 1  # 卷纲只出现在【卷纲】里，不再另有"所在卷的卷纲"一段


def test_card_directions_input_only_lists_beats_without_a_card_and_says_when_the_table_is_empty(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [directions_reply(), directions_reply()])
    svc.plan_card_directions(nid, vol, cid)
    assert "【这一卷的节拍表】（还没合成卡的节拍，按顺序）\n这一卷还没有节拍表" in fake.calls[0][1]
    a, b, _ = (beats.add_beat(tmp_path, nid, vol, {"goal": g})["id"] for g in ("甲", "乙", "丙"))
    beats.compose_card(tmp_path, nid, vol, [a, b])
    svc.plan_card_directions(nid, vol, cid)
    user = fake.calls[1][1]
    assert "目标：丙" in user and "目标：甲" not in user and "这一卷还没有节拍表" not in user
    assert len(fake.calls) == 2 and beats.list_beats(tmp_path, nid, vol)[2]["state"] == ""  # 没有自动去提节拍


def test_volume_directions_do_not_get_the_card_only_sections(tmp_path):
    svc, nid, vol, fake = book(tmp_path, [directions_reply()])
    svc.plan_volume_directions(nid, vol)
    assert "【这一卷的节拍表】" not in fake.calls[0][1] and "【没收的伏笔】" not in fake.calls[0][1]


def test_beat_suggestions_come_back_when_the_table_is_empty_and_are_not_saved(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [])
    line = lines.create_line(tmp_path, nid, "盗笔记", "作用")
    items = [
        {
            "谁": "主角",
            "地点": "山门前",
            "线": "盗笔记",
            "目标": "拜入山门",
            "冲突": "被刁难",
            "结果": "被留下",
        },
        {"目标": "后山夺草", "线": "不存在的线"},  # 线名对不上：只丢掉挂线，不重问
        {"谁": "没写目标"},  # 不合格的建议：丢掉，方向不重问
    ]
    fake.refill(beat_suggestions_reply(items))
    got = svc.plan_card_directions(nid, vol, cid)
    assert got["directions"] == DIRECTIONS and len(fake.calls) == 1
    assert [(b["goal"], b["line_id"]) for b in got["beats"]] == [("拜入山门", line["id"]), ("后山夺草", None)]
    assert got["beats"][0]["who"] == "主角" and got["beats"][0]["outcome"] == "被留下"
    assert beats.list_beats(tmp_path, nid, vol) == []  # 只在响应里，不写库
    assert "节拍建议" in fake.calls[0][0]  # 提示词告诉模型这时可以给


def test_beat_suggestions_are_capped_at_four_and_ignored_when_the_table_is_not_empty(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [])
    many = [{"目标": f"场景{n}"} for n in range(6)]
    fake.refill(beat_suggestions_reply(many), beat_suggestions_reply(many))
    assert [b["goal"] for b in svc.plan_card_directions(nid, vol, cid)["beats"]] == ["场景0", "场景1", "场景2", "场景3"]
    beats.add_beat(tmp_path, nid, vol, {"goal": "已有"})
    assert svc.plan_card_directions(nid, vol, cid)["beats"] == []  # 节拍表不空，模型多给的也不要


def test_beat_suggestions_route_returns_them_and_adding_one_goes_through_the_beats_route(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [beat_suggestions_reply([{"目标": "拜入山门", "谁": "主角"}])])
    client = TestClient(create_app(svc))
    got = client.post(f"/api/novels/{nid}/volumes/{vol}/cards/{cid}/directions").json()
    [suggested] = got["beats"]
    assert beats.list_beats(tmp_path, nid, vol) == []
    fields = {
        "goal": suggested["goal"],
        "who": suggested["who"],
        "place": suggested["place"],
    }
    added = client.post(f"/api/novels/{nid}/volumes/{vol}/beats", json=fields).json()  # 前端「加进节拍表」调的接口
    assert added["state"] == "" and [b["goal"] for b in beats.list_beats(tmp_path, nid, vol)] == ["拜入山门"]


def test_the_direction_is_a_separate_input_not_part_of_the_plain_plan(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [plan_reply(3)])
    svc.plan_card_chapters(nid, vol, cid)
    assert "选定的方向" not in fake.calls[0][1]


def test_card_pick_failure_gives_the_directions_back_and_a_second_pick_is_refused(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [directions_reply()])
    svc.plan_card_directions(nid, vol, cid)
    fake.refill()  # 规划那次调用失败：预设用完
    with pytest.raises(LLMError):
        svc.plan_card_with_direction(nid, vol, cid, 0)
    assert outline_plan.read(tmp_path, nid, outline_plan.CARD, cid, volume=vol) == DIRECTIONS
    fake.refill(plan_reply(3))
    svc.plan_card_with_direction(nid, vol, cid, 0)
    with pytest.raises(InvalidInput, match="没有等你选的方向"):
        svc.plan_card_with_direction(nid, vol, cid, 0)


def test_card_directions_are_refused_once_the_card_has_chapters_and_are_hidden_then(tmp_path):
    svc, nid, vol, cid, fake = card_book(tmp_path, [directions_reply()])
    svc.plan_card_directions(nid, vol, cid)
    plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="任务")
    assert feed(tmp_path, nid, vol, "directions") == []
    assert outline_plan.read(tmp_path, nid, outline_plan.CARD, cid, volume=vol) is None  # 读到时顺手清了
    with pytest.raises(InvalidInput, match="已经有章"):
        svc.plan_card_directions(nid, vol, cid)
    assert len(fake.calls) == 1


def test_card_routes_refuse_while_the_card_is_being_written(tmp_path):
    svc, nid, vol, cid, _ = card_book(tmp_path, [directions_reply()])
    client = TestClient(create_app(svc))
    handle = svc.writers.start((nid, vol, cid))
    base = f"/api/novels/{nid}/volumes/{vol}/cards/{cid}/directions"
    assert client.post(base).status_code == 400
    assert client.post(base + "/pick", json={"index": 0}).status_code == 400
    assert client.post(base + "/clear").status_code == 400
    svc.writers.release(handle)
    assert client.post(base).status_code == 200


def test_clear_routes_remove_directions_for_both_kinds(tmp_path):
    svc, nid, vol, cid, _ = card_book(tmp_path, [])
    client = TestClient(create_app(svc))
    outline_plan.put(tmp_path, nid, outline_plan.CARD, cid, DIRECTIONS, volume=vol)
    outline_plan.put(tmp_path, nid, outline_plan.VOLUME, vol, DIRECTIONS, volume=vol)
    assert client.post(f"/api/novels/{nid}/volumes/{vol}/cards/{cid}/directions/clear").status_code == 200
    assert client.post(f"/api/novels/{nid}/volumes/{vol}/outline/directions/clear").status_code == 200
    assert feed(tmp_path, nid, vol) == []


def test_the_feed_route_returns_every_kind_and_survives_a_new_app(tmp_path):
    svc, nid, vol, cid, _ = card_book(tmp_path, [])
    outline_plan.put(tmp_path, nid, outline_plan.CARD, cid, DIRECTIONS, volume=vol)
    outline_plan.put_proposal(tmp_path, nid, vol, {"direction": DIRECTIONS[0], "body": OUTLINE})
    for _ in range(2):  # 第二次是"刷新后"：新建的应用从库里现算
        got = TestClient(create_app(svc)).get(f"/api/novels/{nid}/volumes/{vol}/suggestions").json()
        assert sorted(i["kind"] for i in got) == ["directions", "outline"]


def test_all_new_post_routes_report_clear_errors(tmp_path):
    svc, nid, vol, _, _ = card_book(tmp_path, [])
    client = TestClient(create_app(svc))
    base = f"/api/novels/{nid}/volumes/{vol}/outline"
    assert client.post(base + "/accept").status_code == 400
    assert client.post(base + "/propose", json={"index": 0}).status_code == 400
    assert client.post(base + "/propose", json={}).status_code == 422
    assert client.post(base + "/reject").json() == {"ok": True}
    assert client.post(f"/api/novels/{nid}/volumes/{'0' * 12}/outline/directions").status_code == 404


def test_old_databases_get_the_new_columns_and_the_upgrade_is_idempotent(tmp_path):
    _, nid, _, _ = book(tmp_path)
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE volumes DROP COLUMN outline_directions"))
        conn.execute(text("ALTER TABLE volumes DROP COLUMN outline_proposal"))
        conn.execute(text("ALTER TABLE cards DROP COLUMN directions"))
        conn.execute(text("UPDATE schema_info SET version = 8"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:

        def names(table):
            return {c["name"] for c in inspect(conn).get_columns(table)}

        assert {"outline_directions", "outline_proposal"} <= names("volumes") and "directions" in names("cards")
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
