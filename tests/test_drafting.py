"""专门起草卷纲（聊天的 draft_outline、save_draft）：起草调用看到什么、空处不能顺手写、看过的稿原样入库。
用脚本化的假模型驱动真实的聊天流程；起草调用的回复也在同一份脚本里。"""

import builders
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    write_skill,
)
from fake_models import FakeModels
from langchain_core.messages import AIMessage, ToolMessage

from novel_platform.chat.tools import build_tools
from novel_platform.llm import context
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.skills import retrieve
from novel_platform.storage import changes, kinds, volumestore

OUTLINE = "## 这一卷讲什么\n熬过试用期\n\n## 主线\n- 大厅：领手册"


def make(tmp_path, script=()):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, FakeModels(lambda: fake), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, f"outline:{builders.volume(tmp_path, nid, '风起')}", fake


def say(svc, nid, fake, text, *script, scope="world"):
    fake.script += script
    return list(chat_send(svc, nid, scope, text))


def draft_call(ref, brief="写吧"):
    return ai_message("", ("draft_outline", {"volume": ref, "brief": brief}))


def save_call(draft_id, times=1):
    return ai_message("", *[("save_draft", {"draft_id": draft_id})] * times)


def drafted(events):
    return next(e["data"] for e in events if e["event"] == "draft")


def draft_inputs(fake):
    """起草调用收到的用户消息，按先后。"""
    system = load_prompt("draft_outline")
    return [seen[1].content for seen in fake.seen if seen[0].content == system]


def tool_texts(fake):
    return [m.content for m in fake.seen[-1] if m.type == "tool"]


def stored(svc, nid, ref):
    return volumestore.read_outline(svc.root, nid, ref.split(":")[1])


def test_the_draft_call_gets_the_authors_words_and_the_found_skills_and_searches_with_them(
    tmp_path, monkeypatch, fake_embedder
):
    library = tmp_path / "skills"
    write_skill(library, "灯塔怎么写", purpose="灯塔故事的做法")
    write_skill(library, "无关的技巧", purpose="完全不相干的内容")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, ref, fake = make(tmp_path)
    builders.entry(tmp_path, nid, kinds.LAW, "多三页的手册", intro="只有新员工看得见")
    say(svc, nid, fake, "我想写一个关于灯塔的故事", ai_message("多久一个高潮？"))
    say(svc, nid, fake, "三章一次", draft_call(ref, "强调翻盘"), ai_message(OUTLINE), ai_message("行吗"))
    [sent] = draft_inputs(fake)
    for part in ("我想写一个关于灯塔的故事", "三章一次", "强调翻盘", "多三页的手册（力量与规则）：只有新员工看得见"):
        assert part in sent
    assert "卷「风起」的卷纲" in sent and PLAN_GUIDE["targets"][0]["spec"] in sent
    assert sent.startswith("## 要照做的写作技巧") and "### 灯塔怎么写" in sent and "灯塔故事的做法" in sent
    query = next(q for q in fake_embedder.queries if q.startswith("起草卷纲"))
    assert "灯塔" in query and "强调翻盘" in query
    assert len(query) <= retrieve.QUERY_CHARS


def test_an_empty_outline_is_refused_but_a_filled_one_is_not(tmp_path):
    svc, nid, ref, _ = make(tmp_path)
    edit = {t.name: t for t in build_tools(svc.chat._tool_context(nid, "world"))}["edit_content"].func
    text, events = edit(ref=ref, new_text=OUTLINE, summary="写")
    assert events == [] and "draft_outline" in text and stored(svc, nid, ref) == ""
    volumestore.write_outline(svc.root, nid, ref.split(":")[1], OUTLINE)
    assert edit(ref=ref, new_text=OUTLINE + "\n\n## 想要、阻碍、卷末状态\n名字", summary="补钩子")[1]


def test_a_draft_is_saved_verbatim_once_and_can_be_undone(tmp_path):
    svc, nid, ref, fake = make(tmp_path)
    fenced = ai_message(f"```markdown\n{OUTLINE}\n```")
    draft = drafted(say(svc, nid, fake, "起草吧", draft_call(ref), fenced, ai_message("行吗")))
    assert draft["text"] == OUTLINE and draft["title"] == "卷「风起」的卷纲" and draft["ref"] == ref
    assert stored(svc, nid, ref) == ""  # 只出稿
    assert OUTLINE in tool_texts(fake)[-1] and "不要复述" in tool_texts(fake)[-1]  # 模型要看得到稿子才答得了追问

    events = say(svc, nid, fake, "就这个", save_call(draft["draft_id"], times=2), ai_message("写好了"))
    [changed] = [e["data"] for e in events if e["event"] == "changed"]
    assert stored(svc, nid, ref) == OUTLINE
    events = say(svc, nid, fake, "再写一次", save_call(draft["draft_id"]), ai_message("好"))
    assert "changed" not in [e["event"] for e in events] and "已经写进去过" in tool_texts(fake)[-1]

    kept = [m["data"] for m in chat_history(svc, nid, "world")["messages"] if m.get("event") == "draft"]
    assert kept == [draft]  # 刷新页面后稿子还在
    changes.undo(svc.root, nid, changed["change_id"])
    assert stored(svc, nid, ref) == ""


def test_a_draft_cannot_be_saved_before_the_author_replies(tmp_path):
    svc, nid, ref, fake = make(tmp_path)
    fake.script += [draft_call(ref), ai_message(OUTLINE), ai_message("", ("save_draft", {"draft_id": "x"}))]
    fake.script += [ai_message("好")]
    draft = drafted(list(chat_send(svc, nid, "world", "起草吧")))
    # 稿号要到出稿后才知道：用出稿那一轮结束时的记忆直接调工具
    tools = {t.name: t for t in build_tools(svc.chat._tool_context(nid, "world"))}
    outcome = ToolMessage("", tool_call_id="1", artifact=[{"event": "draft", "data": draft}])
    text, saved = tools["save_draft"].func(state={"messages": [AIMessage(""), outcome]}, draft_id=draft["draft_id"])
    assert text.startswith("失败，库里什么都没改：") and "不要对作者说已保存" in text
    assert saved == [] and stored(svc, nid, ref) == ""
    assert "没有这个稿号" in tool_texts(fake)[-1]


def test_drafting_again_revises_the_unsaved_draft(tmp_path):
    svc, nid, ref, fake = make(tmp_path)
    say(svc, nid, fake, "起草吧", draft_call(ref), ai_message(OUTLINE), ai_message("行吗"))
    say(svc, nid, fake, "节奏再快点", draft_call(ref, "节奏加快"), ai_message(OUTLINE + "快"), ai_message("行吗"))
    first, second = draft_inputs(fake)
    assert "## 现稿" not in first and f"## 现稿（在它的基础上改写）\n{OUTLINE}" in second
    assert second.index("起草吧") < second.index("节奏再快点")


def test_a_bad_reply_is_asked_again_and_a_second_bad_one_is_reported(tmp_path):
    svc, nid, ref, fake = make(tmp_path)
    events = say(svc, nid, fake, "起草", draft_call(ref), ai_message("没有小节"), ai_message(OUTLINE), ai_message("好"))
    assert drafted(events)["text"] == OUTLINE
    assert "这一卷讲什么" in draft_inputs(fake)[1].split("上次输出不合格：")[1]
    events = say(svc, nid, fake, "再来", draft_call(ref), ai_message("甲"), ai_message("乙"), ai_message("没成"))
    assert "draft" not in [e["event"] for e in events] and "没起草成" in tool_texts(fake)[-1]


def test_only_an_existing_volume_can_be_drafted(tmp_path):
    svc, nid, _, fake = make(tmp_path)
    say(svc, nid, fake, "起草", draft_call("card:" + "0" * 12), ai_message("不行"))
    assert "只有卷纲能起草" in tool_texts(fake)[-1]
    say(svc, nid, fake, "起草", draft_call("outline:" + "0" * 12), ai_message("不行"))
    assert "没起草成" in tool_texts(fake)[-1]


def test_long_author_words_keep_the_most_recent():
    said = ["早" * context.AUTHOR_WORDS_MAX, "最近这句"]
    text = context.draft_input(what="卷纲", spec="s", brief="", said=said, book="", settings="", current="")
    assert "最近这句" in text and "早早" not in text and "只带最近的部分" in text
