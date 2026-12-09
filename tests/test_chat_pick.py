"""整卷、故事卡页作者每说一句新话由程序挑一次写作技巧：挑中的全文随这一轮作者的消息带；挑技巧可以单用便宜的模型。"""

import json

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeChat,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_send,
    chat_session,
    write_skill,
)

from novel_platform.config import Settings
from novel_platform.llm import client
from novel_platform.llm.client import PROMPTS_DIR, ModelSelector, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.skills.pick import pick_from
from novel_platform.storage import plan

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
NONE, ONE = '{"names": []}', '{"names": ["卷目录条", "卷常备", "没有这条"]}'


@pytest.fixture
def library(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("skills")
    write_skill(root, "卷常备", 层="卷", 保底="是", 正文="常备的原文")
    write_skill(root, "卷目录条", 层="卷", 正文="目录条的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script, *picks):
    chat, picker = FakeToolChat(script=list(script)), FakeChat(responses=list(picks) or [NONE])
    svc = Service(tmp_path, lambda: chat, GUIDE, plan_guide=PLAN_GUIDE, get_pick_model=lambda: picker)
    nid = svc.create_novel("")
    return svc, nid, f"volume:{plan.first_volume(tmp_path, nid)}", chat, picker


def systems(chat):
    return [seen[0].content for seen in chat.seen]


def said_of(messages) -> str:
    """一次请求里最后一条作者消息的全文。"""
    return [m.content for m in messages if m.type == "human"][-1]


def trace_rows(svc, nid, scope):
    path = svc.root / nid / "轨迹" / f"{chat_session(svc, nid, scope)}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_picked_text_goes_into_this_turns_message_not_the_system_prompt(tmp_path, library):
    script = [ai_message("", ("read_content", {"ref": "doc:x"})), ai_message("第一轮"), ai_message("第二轮")]
    svc, nid, scope, chat, picker = make(tmp_path, script, ONE, NONE)
    list(chat_send(svc, nid, scope, "聊聊这一卷"))
    assert len(picker.calls) == 1  # 工具调用后的续调不再挑
    first, again = systems(chat)
    assert first == again and "目录条的原文" not in first and first.count("常备的原文") == 1
    said = said_of(chat.seen[0])
    assert "目录条的原文" in said and said == said_of(chat.seen[1])  # 续调用收到的是同一条
    assert said.endswith("## 作者说的话\n聊聊这一卷")
    system, asked = picker.calls[0]
    assert system == load_prompt("skill_pick")
    assert "- 卷目录条：" in asked and "卷常备" not in asked and "聊聊这一卷" in asked and "聊这一卷" in asked

    list(chat_send(svc, nid, scope, "接着说"))
    assert systems(chat)[-1] == first  # 系统提示一字不变，对话历史才缓存得上
    assert "卷目录条" not in systems(chat)[-1]  # 其余技巧的目录不放进系统提示
    assert "目录条的原文" not in said_of(chat.seen[-1])  # 这一轮没挑到
    assert said_of([m for m in chat.seen[-1] if m.type == "human"][:1]) == said  # 上一轮的原样留着，压缩时才换占位
    assert "作者：聊聊这一卷" in picker.calls[1][1] and "AI：第一轮" in picker.calls[1][1]

    rows = trace_rows(svc, nid, scope)
    assert [r.get("names") for r in rows if r["kind"] == "skills_picked"] == [["卷目录条"], None]
    assert [r["block"] for r in rows if r.get("role") == "skill_pick"] == ["聊天选技巧"] * 2


def test_answering_a_question_card_does_not_pick_again(tmp_path, library):
    question = {"id": "q", "header": "走向", "question": "怎么收？", "options": [], "multi": False}
    card = ("ask_user", {"type": "question", "card": {"questions": [question]}})
    svc, nid, scope, chat, picker = make(tmp_path, [ai_message("", card), ai_message("好")], NONE, ONE)
    list(chat_send(svc, nid, scope, "聊聊"))
    list(chat_answer(svc, nid, scope, {"answers": {"q": {"choices": [], "text": "决战收"}}}))
    # 恢复时再挑会换掉这一轮的内容，前面算好的缓存就作废了
    assert len(picker.calls) == 1
    assert "目录条的原文" not in str([m.content for m in chat.seen[-1]])


@pytest.mark.parametrize("picks", [(NONE,), ("不是 JSON", "还不是")])
def test_nothing_picked_or_a_failed_pick_still_answers(tmp_path, library, picks):
    svc, nid, scope, chat, _ = make(tmp_path, [ai_message("好")], *picks)
    events = list(chat_send(svc, nid, scope, "聊聊"))
    assert [e["event"] for e in events][-1] == "done" and "error" not in [e["event"] for e in events]
    assert "常备的原文" in systems(chat)[0] and "目录条的原文" not in systems(chat)[0]


def test_a_picker_that_cannot_be_made_does_not_stop_the_reply(tmp_path, library):
    svc, nid, scope, _, _ = make(tmp_path, [ai_message("好")])

    def broken():
        raise RuntimeError("型号建不出来")

    svc.get_pick_model = broken
    assert [e["event"] for e in chat_send(svc, nid, scope, "聊聊")][-1] == "done"


def test_plain_and_deduce_chats_do_not_pick(tmp_path, library):
    svc, nid, scope, _, picker = make(tmp_path, [ai_message("好"), ai_message("好")])
    plan.write_outline(svc.root, nid, "## 这一卷讲什么\n有", volume=scope.split(":")[1])  # 开书结束
    list(chat_send(svc, nid, "world", "聊聊"))
    list(svc.chat.send(nid, chat_session(svc, nid, scope, deduce=True), scope, "推演"))
    assert picker.calls == []


def test_planning_and_writing_picks_use_the_pick_model(tmp_path, library):
    svc, nid, _, chat, picker = make(tmp_path, [], ONE)
    from novel_platform.skills import library as skills

    picked = pick_from(
        svc.model_for(nid, "拆章"), skills.readable(("06_写章_通用",)), "任务", block="故事卡", genres=[]
    )
    assert [s.name for s in picked] == ["卷目录条", "卷常备"] and len(picker.calls) == 1 and chat.seen == []


def test_the_pick_model_comes_from_the_env_option(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "make_model", lambda s: (s.llm_provider, s.deepseek_model, s.google_model))
    settings = Settings(tmp_path, "k", "主型号", "deepseek", "k", "谷歌型号", skill_pick_model="便宜型号")
    selector = ModelSelector(settings, tmp_path)
    assert selector.get_pick_model() == ("deepseek", "便宜型号", "谷歌型号")
    assert selector.get_model() == ("deepseek", "主型号", "谷歌型号")
    selector.choose("google", "谷歌型号")  # 页面换到别家：便宜型号是 deepseek 的，不能拿去给别家
    assert selector.get_pick_model() is selector.get_model()
    plain = ModelSelector(Settings(tmp_path, "k", "主型号", "deepseek", "", ""), tmp_path / "other")
    assert plain.get_pick_model() is plain.get_model()
