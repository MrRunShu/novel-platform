"""整卷、故事卡页作者每说一句新话由程序搜一次写作技巧：技巧全文只放进这一轮交给模型的消息（只在当次调用里），
不存进检查点（聊天历史）；一轮之内前后一致；答卡恢复那次调用也带技巧。"""

import json

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_memory,
    chat_send,
    chat_session,
    write_skill,
)

from novel_platform.llm import context
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.skills import retrieve
from novel_platform.storage import plan

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
HEADER = context.PICKED_HEADER  # 「## 按这一轮话题挑出的写作技巧（全文）」
TITLES = [f"技巧{n}" for n in range(8)]


@pytest.fixture
def library(tmp_path_factory, monkeypatch):
    """8 个文件的小库；每个文件的主旨里带自己的编号，所以搜「技巧3」时「技巧3」排第一。"""
    root = tmp_path_factory.mktemp("skills")
    for title in TITLES:
        write_skill(root, title, purpose=f"{title}的原文")
    monkeypatch.setenv("SKILLS_DIR", str(root))


def make(tmp_path, script):
    chat = FakeToolChat(script=list(script))
    svc = Service(tmp_path, lambda: chat, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, f"volume:{plan.first_volume(tmp_path, nid)}", chat


def said_of(messages) -> str:
    """一次请求里最后一条作者消息的全文。"""
    return [m.content for m in messages if m.type == "human"][-1]


def humans_of(messages) -> list[str]:
    return [m.content for m in messages if m.type == "human"]


def titles_in(text: str) -> list[str]:
    return [title for title in TITLES if f"### {title}\n" in text]


def trace_rows(svc, nid, scope):
    path = svc.root / nid / "轨迹" / f"{chat_session(svc, nid, scope)}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_skills_go_only_into_this_calls_message_and_never_into_the_checkpoint(tmp_path, library):
    svc, nid, scope, chat = make(tmp_path, [ai_message("第一轮"), ai_message("第二轮")])
    list(chat_send(svc, nid, scope, "聊聊技巧3"))
    list(chat_send(svc, nid, scope, "接着聊技巧5"))
    # 检查点里：两句作者消息都不含技巧一节，也没有 picked
    stored = [m for m in chat_memory(svc, nid, scope) if m.type == "human"]
    assert len(stored) == 2
    for message in stored:
        assert HEADER not in message.content and "picked" not in message.additional_kwargs
    # 第 2 次调用交给模型的：最后一条作者消息带这一节（3 到 5 个技巧），第 1 句作者消息不带
    second = chat.seen[1]
    last = said_of(second)
    assert HEADER in last and 3 <= len(titles_in(last)) <= 5 and "### 技巧5\n" in last
    assert last.endswith("## 作者说的话\n接着聊技巧5")
    assert HEADER not in humans_of(second)[0]
    # 第 1 次调用：同样带着这一轮的技巧
    assert HEADER in said_of(chat.seen[0]) and "### 技巧3\n" in said_of(chat.seen[0])


def test_every_model_call_of_one_turn_gets_the_same_skill_section(tmp_path, library):
    script = [ai_message("", ("read_content", {"ref": "doc:x"})), ai_message("答完")]
    svc, nid, scope, chat = make(tmp_path, script)
    list(chat_send(svc, nid, scope, "聊聊技巧3"))
    first, again = (said_of(seen) for seen in chat.seen)  # 工具调用后的续调
    assert HEADER in first and first == again  # B20：一轮之内前后一致
    assert len(chat.seen) == 2


def test_the_search_runs_once_per_new_message_and_its_query_puts_the_authors_words_first(
    tmp_path, library, fake_embedder
):
    script = [ai_message("", ("read_content", {"ref": "doc:x"})), ai_message("第一轮"), ai_message("第二轮")]
    svc, nid, scope, chat = make(tmp_path, script)
    list(chat_send(svc, nid, scope, "聊聊这一卷"))
    assert len(fake_embedder.queries) == 1  # 工具调用后的续调不再搜
    list(chat_send(svc, nid, scope, "接着说"))
    first, second = fake_embedder.queries
    for query, said in ((first, "聊聊这一卷"), (second, "接着说")):
        assert query.startswith(f"## 作者这句话\n{said}") and query.index(said) < query.index("## 在做什么")
    assert "聊聊这一卷" in second and second.index("## 在做什么") < second.index("## 最近的对话")
    rows = trace_rows(svc, nid, scope)
    names = [r["names"] for r in rows if r["kind"] == "skills_picked"]
    assert len(names) == 2 and all(3 <= len(n) <= 5 and all(isinstance(x, str) for x in n) for n in names)


def test_answering_a_question_card_also_gives_the_resumed_call_the_skills(tmp_path, library, fake_embedder):
    question = {"id": "q", "header": "走向", "question": "怎么收？", "options": [], "multi": False}
    card = ("ask_user", {"type": "question", "card": {"questions": [question]}})
    svc, nid, scope, chat = make(tmp_path, [ai_message("", card), ai_message("好")])
    list(chat_send(svc, nid, scope, "聊聊技巧3"))
    before = said_of(chat.seen[-1])
    list(chat_answer(svc, nid, scope, {"answers": {"q": {"choices": [], "text": "决战收"}}}))
    resumed = said_of(chat.seen[-1])
    assert HEADER in before and HEADER in resumed  # B20：恢复那次调用也带技巧
    assert "### 技巧3\n" in resumed
    assert resumed.endswith("## 作者说的话\n聊聊技巧3") and len(fake_embedder.queries) == 2  # 恢复时多搜一次
    stored = [m for m in chat_memory(svc, nid, scope) if m.type == "human"]
    assert all(HEADER not in m.content for m in stored)


@pytest.mark.parametrize("broken", ["no_library", "embedder_fails"])
def test_finding_nothing_or_failing_to_search_still_answers_without_a_skill_section(
    tmp_path, library, fake_embedder, monkeypatch, broken
):
    if broken == "no_library":
        monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "不存在"))
    else:
        fake_embedder.fail = True
    svc, nid, scope, chat = make(tmp_path / "b", [ai_message("好")])
    events = list(chat_send(svc, nid, scope, "聊聊"))
    assert [e["event"] for e in events][-1] == "done" and "error" not in [e["event"] for e in events]
    assert HEADER not in said_of(chat.seen[0])


def test_plain_and_deduce_chats_do_not_search_every_turn(tmp_path, library, fake_embedder):
    svc, nid, scope, chat = make(tmp_path, [ai_message("好"), ai_message("好")])
    plan.write_outline(svc.root, nid, "## 这一卷讲什么\n有", volume=scope.split(":")[1])  # 开书结束
    list(chat_send(svc, nid, "world", "聊聊"))
    list(svc.chat.send(nid, chat_session(svc, nid, scope, deduce=True), scope, "推演"))
    assert fake_embedder.queries == []
    assert all(HEADER not in said_of(seen) for seen in chat.seen)


def test_a_card_page_also_searches_every_turn_and_a_failure_is_written_to_the_trace(
    tmp_path, library, fake_embedder, monkeypatch
):
    """故事卡页的 scope 里没有卷 id：以前这里查卡时报错，被吞掉，卡页从来没搜过技巧。"""
    svc, nid, scope, chat = make(tmp_path, [ai_message("好"), ai_message("好")])
    volume = scope.split(":")[1]
    plan.add_card(svc.root, nid, "abcd1234efgh", "", "# 一张卡\n聊聊技巧3", volume=volume)
    card_scope = "card:abcd1234efgh"
    list(chat_send(svc, nid, card_scope, "聊聊技巧3"))
    assert len(fake_embedder.queries) == 1 and "### 技巧3\n" in said_of(chat.seen[0])
    rows = trace_rows(svc, nid, card_scope)
    assert [r["kind"] for r in rows if r["kind"].startswith("skills_")] == ["skills_picked"]
    monkeypatch.setattr(retrieve, "find_scored", lambda query: 1 / 0)
    list(chat_send(svc, nid, card_scope, "再聊"))
    failed = [r for r in trace_rows(svc, nid, card_scope) if r["kind"] == "skills_failed"]
    assert len(failed) == 1 and failed[0]["error"]
