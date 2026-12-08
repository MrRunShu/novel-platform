"""专门起草（聊天的 draft_content、save_draft）：起草调用看到什么、空处不能顺手写、看过的稿原样入库。
用脚本化的假模型驱动真实的聊天流程；起草调用的回复也在同一份脚本里。"""

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_history,
    chat_send,
    quiet_picker,
    write_skill,
)
from langchain_core.messages import AIMessage, ToolMessage

from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm import context
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.planning import drafting
from novel_platform.service import Service
from novel_platform.storage import beats, changes, docs, plan, refs

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
ENGINE = "爽点来源：靠读懂规则翻盘\n节奏：三章一个小高潮（✦ AI 建议）"
OUTLINE = "## 这一卷讲什么\n熬过试用期\n\n## 关键场景\n- 大厅：领手册"


def make(tmp_path, script=()):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, fake


def ref_of(svc, nid, name):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    return refs.make_ref(found["kind"], found["id"])


def say(svc, nid, fake, text, *script, scope="world"):
    fake.script += script
    return list(chat_send(svc, nid, scope, text))


def draft_call(target, brief="写吧", **more):
    return ai_message("", ("draft_content", {"target": target, "brief": brief, **more}))


def save_call(draft_id, times=1):
    return ai_message("", *[("save_draft", {"draft_id": draft_id})] * times)


def drafted(events):
    return next(e["data"] for e in events if e["event"] == "draft")


def draft_inputs(fake):
    """起草调用收到的用户消息，按先后。"""
    system = load_prompt("draft_content")
    return [seen[1].content for seen in fake.seen if seen[0].content == system]


def tool_texts(fake):
    return [m.content for m in fake.seen[-1] if m.type == "tool"]


def test_the_draft_call_gets_the_authors_words_and_only_its_kinds_skills(tmp_path, monkeypatch):
    library = tmp_path / "skills"
    for name in ("松紧循环", "中段燃料", "卖点一句话"):
        write_skill(library, name, cell="01_故事引擎", 层="全书", 保底="是", 正文=f"《{name}》的做法正文")
    for n in range(5):
        write_skill(library, f"另挑{n}", cell="01_故事引擎", 层="全书", 正文=f"《另挑{n}》的做法正文")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, fake = make(tmp_path)
    docs.write_doc(svc.root, nid, ref_of(svc, nid, "大纲").split(":")[1], "卖点一句话：多三页的手册")
    names = '{"names": ["另挑0", "另挑1", "另挑2", "另挑3", "另挑4"]}'
    quiet_picker(svc, '{"names": []}', names)  # 聊天第一句挑一次（答卡不再挑），第二次是起草挑
    question = {"id": "q", "header": "节奏", "question": "多久一个高潮？", "options": [], "multi": False}
    card = ("ask_user", {"type": "question", "card": {"questions": [question]}})
    say(svc, nid, fake, "我想写爽一点", ai_message("", card))
    fake.script += [
        draft_call(ref_of(svc, nid, "故事引擎"), "强调翻盘"),
        ai_message(ENGINE),
        ai_message("行吗"),
    ]
    answer = {"answers": {"q": {"choices": [], "text": "三章一次"}}}
    list(chat_answer(svc, nid, "world", answer))
    [sent] = draft_inputs(fake)
    for part in ("我想写爽一点", "多久一个高潮？：三章一次", "强调翻盘", "卖点一句话：多三页的手册", "爽点来源"):
        assert part in sent
    assert "《松紧循环》的做法正文" in sent and "《中段燃料》的做法正文" in sent
    assert "《卖点一句话》的做法正文" not in sent  # 大纲的固定技巧不进故事引擎
    assert sum(f"《另挑{n}》的做法正文" in sent for n in range(5)) == drafting.MAX_EXTRA_SKILLS


@pytest.mark.parametrize("target", ["故事引擎", "大纲", "世界观"])
def test_an_empty_setting_cannot_be_written_directly(tmp_path, target):
    svc, nid, fake = make(tmp_path)
    ref = ref_of(svc, nid, target)
    edit = ("edit_content", {"ref": ref, "new_text": "爽点来源：顺手写", "summary": "写"})
    events = say(svc, nid, fake, "写进去", ai_message("", edit), ai_message("好"))
    assert "changed" not in [e["event"] for e in events] and "draft_content" in tool_texts(fake)[0]
    assert refs.read_ref(svc.root, nid, ref, svc.categories) == ""


def test_an_empty_outline_and_a_faction_with_new_people_are_refused_but_filled_content_is_not(tmp_path):
    svc, nid, _ = make(tmp_path)
    volume = plan.first_volume(svc.root, nid)
    page = Page("world")
    tools = {t.name: t for t in build_tools(svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, False)))}
    edit, create = tools["edit_content"].func, tools["create_node"].func
    text, events = edit(ref=f"outline:{volume}", new_text=OUTLINE, summary="写")
    assert events == [] and "draft_content" in text
    text, events = create(template_id="faction", parent_ref="角色设计", name="商会", content="介绍\n\n## 老板\n\n有钱")
    assert events == [] and "draft_content" in text
    assert create(template_id="faction", parent_ref="角色设计", name="商会", content="一个商会")[1]
    plan.write_outline(svc.root, nid, OUTLINE, volume=volume)
    assert edit(ref=f"outline:{volume}", new_text=OUTLINE + "\n\n## 卷末钩子\n名字", summary="补钩子")[1]
    abilities_doc = ref_of(svc, nid, "能力与规则")  # 不走起草的设定照常直接写
    assert edit(ref=abilities_doc, new_text="力量来自手册", summary="写")[1]


def test_a_draft_is_saved_verbatim_once_and_can_be_undone(tmp_path):
    svc, nid, fake = make(tmp_path)
    ref = ref_of(svc, nid, "故事引擎")
    events = say(
        svc, nid, fake, "起草吧", draft_call(ref), ai_message(f"```markdown\n{ENGINE}\n```"), ai_message("行吗")
    )
    draft = drafted(events)
    assert draft["text"] == ENGINE and draft["title"] == "故事引擎"
    assert refs.read_ref(svc.root, nid, ref, svc.categories) == ""  # 只出稿
    assert ENGINE in tool_texts(fake)[-1] and "不要复述" in tool_texts(fake)[-1]  # 模型要看得到稿子才答得了追问

    events = say(svc, nid, fake, "就这个", save_call(draft["draft_id"], times=2), ai_message("写好了"))
    [changed] = [e["data"] for e in events if e["event"] == "changed"]
    assert refs.read_ref(svc.root, nid, ref, svc.categories) == ENGINE
    events = say(svc, nid, fake, "再写一次", save_call(draft["draft_id"]), ai_message("好"))
    assert "changed" not in [e["event"] for e in events] and "已经写进去过" in tool_texts(fake)[-1]

    kept = [m["data"] for m in chat_history(svc, nid, "world")["messages"] if m.get("event") == "draft"]
    assert kept == [draft]  # 刷新页面后稿子还在
    changes.undo_change(svc.root, nid, changed["change_id"], svc.categories)
    assert refs.read_ref(svc.root, nid, ref, svc.categories) == ""


def test_a_draft_cannot_be_saved_before_the_author_replies(tmp_path):
    svc, nid, fake = make(tmp_path)
    ref = ref_of(svc, nid, "故事引擎")
    fake.script += [draft_call(ref), ai_message(ENGINE), ai_message("", ("save_draft", {"draft_id": "x"}))]
    fake.script += [ai_message("好")]
    events = list(chat_send(svc, nid, "world", "起草吧"))
    draft = drafted(events)
    # 稿号要到出稿后才知道：用出稿那一轮结束时的记忆直接调工具
    tools = {t.name: t for t in build_tools(svc.chat._tool_context(nid, Page("world")))}
    state = {
        "messages": [AIMessage(""), ToolMessage("", tool_call_id="1", artifact=[{"event": "draft", "data": draft}])]
    }
    text, saved = tools["save_draft"].func(state=state, draft_id=draft["draft_id"])
    assert (
        text.startswith("失败，库里什么都没改：")
        and "不要对作者说已保存" in text
        and saved == []
        and refs.read_ref(svc.root, nid, ref, svc.categories) == ""
    )
    assert "没有这个稿号" in tool_texts(fake)[-1]


def test_drafting_again_revises_the_unsaved_draft(tmp_path):
    svc, nid, fake = make(tmp_path)
    ref = ref_of(svc, nid, "故事引擎")
    say(svc, nid, fake, "起草吧", draft_call(ref), ai_message(ENGINE), ai_message("行吗"))
    say(svc, nid, fake, "节奏再快点", draft_call(ref, "节奏加快"), ai_message(ENGINE + "快"), ai_message("行吗"))
    first, second = draft_inputs(fake)
    assert "## 现稿" not in first and f"## 现稿（在它的基础上改写）\n{ENGINE}" in second
    assert second.index("起草吧") < second.index("节奏再快点")


def test_a_bad_reply_is_asked_again_and_a_second_bad_one_is_reported(tmp_path):
    svc, nid, fake = make(tmp_path)
    ref = ref_of(svc, nid, "故事引擎")
    events = say(svc, nid, fake, "起草", draft_call(ref), ai_message("节奏：快"), ai_message(ENGINE), ai_message("好"))
    assert drafted(events)["text"] == ENGINE and "爽点来源" in draft_inputs(fake)[1].split("上次输出不合格：")[1]
    events = say(svc, nid, fake, "再来", draft_call(ref), ai_message("甲"), ai_message("乙"), ai_message("没成"))
    assert "draft" not in [e["event"] for e in events] and "没起草成" in tool_texts(fake)[-1]


def test_a_new_person_and_an_outline_are_stored_exactly_as_shown(tmp_path):
    svc, nid, fake = make(tmp_path)
    faction = ref_of(svc, nid, "未分配")
    events = say(
        svc,
        nid,
        fake,
        "主角叫林默",
        draft_call(faction, name="林默"),
        ai_message("## 林默\n标签：主角, 新人\n新员工，话少。"),
        ai_message("行吗"),
    )
    person = drafted(events)
    assert person["text"] == "标签：主角、新人\n\n新员工，话少。"
    events = say(svc, nid, fake, "行", save_call(person["draft_id"]), ai_message("好"))
    made = next(e["data"] for e in events if e["event"] == "node_created")
    assert refs.read_ref(svc.root, nid, made["ref"], svc.categories) == person["text"]

    volume = plan.first_volume(svc.root, nid)
    scope = f"volume:{volume}"
    events = say(
        svc, nid, fake, "写卷纲", draft_call(f"outline:{volume}"), ai_message(OUTLINE), ai_message("行吗"), scope=scope
    )
    outline = drafted(events)
    assert outline["title"] == "第 1 卷卷纲" and "新员工，话少。" in draft_inputs(fake)[-1]
    events = say(svc, nid, fake, "行", save_call(outline["draft_id"]), ai_message("好"), scope=scope)
    assert "beats_placed" in [e["event"] for e in events]
    assert plan.read_outline(svc.root, nid, volume=volume) == OUTLINE
    assert [b["state"] for b in beats.list_beats(svc.root, nid, volume)] == ["pending"]


def test_long_author_words_keep_the_most_recent():
    said = ["早" * context.AUTHOR_WORDS_MAX, "最近这句"]
    text = context.draft_input(
        what="大纲", spec="s", brief="", said=said, title="", genres=[], docs={}, abilities="", current=""
    )
    assert "最近这句" in text and "早早" not in text and "只带最近的部分" in text
