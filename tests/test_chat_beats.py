"""聊天里的 propose_beats 工具：只在整卷页有；调用后节拍以待确认落库、事件里有 proposed，作者回答的原话原样进了提议的输入。"""

import json

from conftest import GUIDE, PLAN_GUIDE, FakeToolChat, ai_message, chat_send

from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.service import Service
from novel_platform.storage import beats, plan


def beats_reply(*goals) -> str:
    return json.dumps({"beats": [{"目标": g, "谁": "主角"} for g in goals]}, ensure_ascii=False)


def book(tmp_path, script=()):
    model = FakeToolChat(script=list(script))
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    return svc, nid, plan.first_volume(tmp_path, nid), model


def names(svc, nid, scope):
    return {t.name for t in build_tools(svc.chat._tool_context(nid, Page(scope, card_visible=True)))}


def test_propose_beats_tool_is_only_on_the_volume_page(tmp_path):
    svc, nid, vol, _ = book(tmp_path)
    cid = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, cid, "", "# 卡", volume=vol)
    assert "propose_beats" in names(svc, nid, f"volume:{vol}")
    assert "propose_beats" not in names(svc, nid, f"card:{cid}")
    assert "propose_beats" not in names(svc, nid, "world")


def test_calling_the_tool_saves_pending_beats_and_emits_proposed(tmp_path):
    script = [
        ai_message("先提。", ("propose_beats", {"answers": "核心冲突是师门内斗"})),
        ai_message(beats_reply("拜入山门", "后山夺草")),  # 提节拍那次独立调用拿到的回复
        ai_message("提了两个，去节拍表看。"),
    ]
    svc, nid, vol, model = book(tmp_path, script)
    events = list(chat_send(svc, nid, f"volume:{vol}", "帮我提几个这一卷的关键场景"))
    saved = beats.list_beats(tmp_path, nid, vol)
    assert [(b["goal"], b["state"]) for b in saved] == [("拜入山门", "pending"), ("后山夺草", "pending")]
    assert [e for e in events if e["event"] == "proposed"] == [{"event": "proposed", "data": {"beats": 2}}]
    inner_user = next(
        m.content for call in model.seen for m in call if m.type == "human" and "## 本次要做的事" in str(m.content)
    )
    assert "核心冲突是师门内斗" in inner_user  # 作者回答的原话原样进了提议的输入


def test_a_failed_proposal_is_told_to_the_model_and_saves_nothing(tmp_path):
    script = [ai_message("", ("propose_beats", {})), ai_message("不行。")]
    svc, nid, vol, model = book(tmp_path, script)
    with svc._planning_volume(nid, vol):
        events = list(chat_send(svc, nid, f"volume:{vol}", "提节拍"))
    assert not [e for e in events if e["event"] == "proposed"]
    [text] = [m.content for m in model.seen[-1] if m.type == "tool"]
    assert "没提成" in text and "正在规划" in text
    assert beats.list_beats(tmp_path, nid, vol) == []
