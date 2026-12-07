"""聊整卷、聊故事卡：提示词和材料、改卷纲放节拍、create_card 建建议卡。用脚本化的假模型驱动真实的聊天流程。"""

import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    chat_session,
    plan_reply,
    write_skill,
)

from novel_platform.chat.agent import Page
from novel_platform.chat.tools import build_tools
from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import beats, changes, docs, pending, plan, refs

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
OUTLINE = "## 这一卷讲什么\n熬过试用期\n\n## 关键场景\n- 大厅：领手册\n- 档案室：翻记录"
CARD = "# 入职第一夜\n\n## 核心\n手册多出三页\n\n## 故事介绍\n他照着多出来的那页走。"
BUILD = ("create_card", {"outline": CARD, "position": "开头", "idea": "写第一夜"})


def make(tmp_path, script=()):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, lambda: fake, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, plan.first_volume(tmp_path, nid), fake


def write_setting(svc, nid, name, text):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    docs.write_doc(svc.root, nid, found["id"], text)
    return refs.make_ref(found["kind"], found["id"])


def tools_of(svc, nid, scope, *, new_card=False, deduce=False):
    page = Page(scope, new_card=new_card)
    context = svc.chat._tool_context(nid, page, svc.chat._mode(nid, page, deduce))
    return {t.name: t for t in build_tools(context)}


def system_of(svc, nid, fake, scope, **kwargs):
    fake.script.append(ai_message("好"))
    list(chat_send(svc, nid, scope, "聊聊", **kwargs))
    return fake.seen[-1][0].content


def new_card_turn(svc, nid, volume, text="写第一夜"):
    return list(chat_send(svc, nid, f"volume:{volume}", text, new_card_page=True))


def tool_replies(fake):
    return [m.content for m in fake.seen[-1] if m.type == "tool"]


def cards_of(svc, nid, volume):
    return plan.read_cards(svc.root, nid, volume=volume)


def history_of(svc, nid, volume, event):
    return [m["data"] for m in chat_history(svc, nid, f"volume:{volume}")["messages"] if m.get("event") == event]


# ---- 提示词、材料、技巧、工具 ----


def test_the_volume_page_gets_its_prompt_and_material(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    outline_ref = write_setting(svc, nid, "大纲", "大纲正文在这里")
    write_setting(svc, nid, "故事引擎", "爽点来源：翻盘")
    plan.write_outline(svc.root, nid, OUTLINE, volume=volume)
    system = system_of(svc, nid, fake, f"volume:{volume}")
    assert load_prompt("chat_volume").strip() in system and "现在在聊故事卡" not in system
    for part in ("大纲正文在这里", "爽点来源：翻盘", outline_ref, "- 大厅：领手册", f"outline:{volume}"):
        assert part in system
    assert PLAN_GUIDE["targets"][0]["spec"] in system and f"#/n/{nid}/card/{volume}/new" in system
    people_doc = docs.find_by_name(svc.root, nid, "未分配", svc.categories)
    assert f"- 未分配（faction:{people_doc['id']}）" in system


@pytest.mark.parametrize("new_card", [True, False])
def test_card_pages_get_the_card_prompt_with_the_whole_volume_outline(tmp_path, new_card):
    svc, nid, volume, fake = make(tmp_path)
    write_setting(svc, nid, "大纲", "大纲正文在这里")
    plan.write_outline(svc.root, nid, OUTLINE, volume=volume)
    scope = f"volume:{volume}"
    if not new_card:
        made = plan.add_card(svc.root, nid, plan.new_card_id(svc.root, nid), "", CARD, volume=volume)
        scope = f"card:{made['id']}"
    system = system_of(svc, nid, fake, scope, new_card_page=new_card)
    assert load_prompt("chat_card").strip() in system and "现在在聊这一卷" not in system
    assert "大纲正文在这里" in system and "- 档案室：翻记录" in system
    assert "卷纲各节的写法" not in system
    names = set(tools_of(svc, nid, scope, new_card=new_card))
    assert ("create_card" in names) is new_card
    assert ("plan_card_chapters" in names) is not new_card


def test_each_page_reads_its_own_skill_cell_and_deduce_wins(tmp_path, tmp_path_factory, monkeypatch):
    library = tmp_path_factory.mktemp("skills")
    write_skill(library, "卷的技巧", cell="03_卷纲")
    write_skill(library, "卡的技巧", cell="04_卡规划")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, volume, fake = make(tmp_path)
    scope = f"volume:{volume}"
    on_volume = tools_of(svc, nid, scope)["list_skills"].func()[0]
    on_card = tools_of(svc, nid, scope, new_card=True)["list_skills"].func()[0]
    assert "卷的技巧" in on_volume and "卡的技巧" not in on_volume
    assert "卡的技巧" in on_card and "卷的技巧" not in on_card
    assert "create_card" not in tools_of(svc, nid, scope)
    session = svc.chat.create_session(nid, deduce=True, started_on=scope)
    fake.script += [ai_message("好"), ai_message("推演名")]
    list(svc.chat.send(nid, session["id"], scope, "推演"))
    system = fake.seen[0][0].content
    assert "这是一次推演" in system and "现在在聊这一卷" not in system


# ---- 改卷纲放节拍 ----


def edit_outline(volume, text, summary="写卷纲"):
    return ai_message("", ("edit_content", {"ref": f"outline:{volume}", "new_text": text, "summary": summary}))


def test_writing_the_outline_in_chat_places_pending_beats_only_the_first_time(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    scope = f"volume:{volume}"
    fake.script += [edit_outline(volume, OUTLINE), ai_message("写好了")]
    events = list(chat_send(svc, nid, scope, "写进去"))
    placed = next(e["data"] for e in events if e["event"] == "beats_placed")
    table = beats.list_beats(svc.root, nid, volume)
    assert [(b["goal"], b["state"]) for b in table] == [("大厅：领手册", "pending"), ("档案室：翻记录", "pending")]
    assert placed == {"volume": volume, "beat_ids": [b["id"] for b in table]}
    assert "2 个待确认的节拍" in tool_replies(fake)[-1]
    assert history_of(svc, nid, volume, "beats_placed") == [{**placed, "undoable": True}]

    for beat in table:
        pending.reject(svc.root, nid, beat["id"])
    assert history_of(svc, nid, volume, "beats_placed")[0]["undoable"] is False
    fake.script += [edit_outline(volume, OUTLINE + "\n\n## 卷末钩子\n名字"), ai_message("好")]
    events = list(chat_send(svc, nid, scope, "加个钩子"))
    assert "beats_placed" not in [e["event"] for e in events]
    assert beats.list_beats(svc.root, nid, volume) == []


def test_a_volume_that_already_has_beats_gets_none(tmp_path):
    svc, nid, volume, _ = make(tmp_path)
    beats.add_beat(svc.root, nid, volume, {"goal": "作者自己写的"})
    text, events = tools_of(svc, nid, f"volume:{volume}")["edit_content"].func(
        ref=f"outline:{volume}", new_text=OUTLINE, summary="写"
    )
    assert [e["event"] for e in events] == ["changed"] and "节拍" not in text
    assert len(beats.list_beats(svc.root, nid, volume)) == 1


# ---- create_card ----


def test_create_card_makes_a_suggested_card_with_chapters_and_an_undoable_row(tmp_path):
    svc, nid, volume, fake = make(tmp_path, [ai_message("", BUILD), ai_message(plan_reply(2)), ai_message("建好了")])
    events = new_card_turn(svc, nid, volume)
    made = next(e["data"] for e in events if e["event"] == "card_created")
    card = plan.read_card(svc.root, nid, made["card_id"], volume=volume)
    assert (card["pending"], card["source"], card["position"], card["idea"]) == ("new", "ai", "开头", "写第一夜")
    chapters = plan.read_card_chapters(svc.root, nid, card["id"], statuses=plan.CHAPTER_STATUSES, volume=volume)
    assert len(chapters) == 2
    assert (made["volume"], made["title"], made["note"]) == (volume, "入职第一夜", "")
    assert "采纳" in tool_replies(fake)[-1]
    assert history_of(svc, nid, volume, "card_created") == [{**made, "undoable": True}]

    assert changes.undo_change(svc.root, nid, made["change_id"], svc.categories) == refs.card_ref(card["id"])
    assert cards_of(svc, nid, volume) == []
    assert history_of(svc, nid, volume, "card_created")[0]["undoable"] is False


@pytest.mark.parametrize(
    "broken, told",
    [
        ({"outline": "没有标题\n\n## 核心\n有"}, "第一行要是标题"),
        ({"outline": "# 只有标题"}, "“## 核心”"),
        ({"outline": "# 题\n\n## 核心\n\n## 故事介绍\n有"}, "“## 核心”"),
        ({"position": "最后"}, "建议位置只能是"),
        ({"idea": "长" * (plan.IDEA_MAX + 1)}, "想法最长"),
    ],
)
def test_create_card_rejects_bad_input_before_calling_the_model(tmp_path, broken, told):
    svc, nid, volume, fake = make(tmp_path)
    create = tools_of(svc, nid, f"volume:{volume}", new_card=True)["create_card"].func
    text, events = create(state={"messages": []}, **{"outline": CARD, **broken})
    assert told in text and events == [] and fake.seen == [] and cards_of(svc, nid, volume) == []


def test_unspecified_position_is_stored_empty(tmp_path):
    svc, nid, volume, _ = make(tmp_path, [ai_message(plan_reply(2))])
    create = tools_of(svc, nid, f"volume:{volume}", new_card=True)["create_card"].func
    create(state={"messages": []}, outline=CARD, position="不指定")
    assert [c["position"] for c in cards_of(svc, nid, volume)] == [""]


def test_a_failed_chapter_plan_leaves_no_card_and_can_be_tried_again(tmp_path):
    bad = [ai_message("不是章表")] * 3  # 首次加两次格式重问
    script = [ai_message("", BUILD), *bad, ai_message("", BUILD), ai_message(plan_reply(2)), ai_message("好")]
    svc, nid, volume, fake = make(tmp_path, script)
    events = new_card_turn(svc, nid, volume)
    assert [e["event"] for e in events].count("card_created") == 1
    assert "没建成" in tool_replies(fake)[0] and len(cards_of(svc, nid, volume)) == 1


def test_two_parallel_create_card_calls_make_one_card(tmp_path):
    script = [ai_message("", BUILD, BUILD), ai_message(plan_reply(2)), ai_message("好")]
    svc, nid, volume, fake = make(tmp_path, script)
    events = new_card_turn(svc, nid, volume)
    assert [e["event"] for e in events].count("card_created") == 1
    assert len(cards_of(svc, nid, volume)) == 1
    assert sum("一次只建一张" in text for text in tool_replies(fake)) == 1


def test_one_card_per_author_turn_even_after_answering_a_card(tmp_path):
    ask = ("ask_user", {"type": "confirm", "text": "再来吗", "primary_label": "来", "primary_action": "dismiss"})
    script = [
        ai_message("", BUILD),
        ai_message(plan_reply(2)),
        ai_message("", ask),
        ai_message("", BUILD),
        ai_message("好"),
        ai_message("", BUILD),
        ai_message(plan_reply(2)),
        ai_message("又一张"),
    ]
    svc, nid, volume, fake = make(tmp_path, script)
    new_card_turn(svc, nid, volume)
    list(answer_confirm(svc, nid, volume))
    assert len(cards_of(svc, nid, volume)) == 1 and "一次只建一张" in tool_replies(fake)[-1]
    new_card_turn(svc, nid, volume, "再建一张")  # 作者又说了话：是新的一轮
    assert len(cards_of(svc, nid, volume)) == 2


def answer_confirm(svc, nid, volume):
    scope = f"volume:{volume}"
    waiting = chat_history(svc, nid, scope)["pending"]
    return svc.chat.answer(
        nid,
        chat_session(svc, nid, scope),
        scope,
        "primary",
        new_card_page=True,
        interrupt_id=waiting["interrupt_id"],
    )
