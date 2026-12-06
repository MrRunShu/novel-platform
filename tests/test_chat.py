"""聊天 agent：用脚本化的假模型（FakeToolChat）驱动真实的 ChatManager 和工具，落到真实的小说目录上。"""

import dataclasses
import gc

import pytest
from conftest import (
    FakeToolChat,
    GUIDE,
    PLAN_GUIDE,
    STREAM_CHUNK,
    ai_message,
    chat_answer,
    chat_history,
    chat_send,
    chat_session,
    fake_id,
    pin_ids,
    plan_reply,
    write_skill,
)
from test_flow_graph import CAST_GUIDE
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from novel_platform.chat import agent as chat_module
from novel_platform.chat import tools as chat_tools_module
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.flow.next_step import NO_PLANNED_CHAPTERS
from novel_platform.chat.scope import parse_chat_scope
from novel_platform.service import Service
from novel_platform.storage import changes, chat_sessions, docs, plan, state, undo
from novel_platform.storage.files import file_lock
from novel_platform.writing.write_chapter import write_chapter

DOC_ID = fake_id("dc01")  # 建书后把"总纲"的 id 固定成它（见 conftest.pin_ids）
DOC = f"doc:{DOC_ID}"
QCARD = {
    "questions": [
        {
            "id": "q1",
            "header": "出身",
            "question": "主角什么出身？",
            "options": [{"label": "孤儿", "description": "无依无靠"}, {"label": "贵族", "description": "锦衣玉食"}],
            "multi": False,
        }
    ]
}
ASK_QUESTION = ("ask_user", {"type": "question", "card": QCARD})
EDIT = ("edit_content", {"ref": DOC, "new_text": "改后的总纲", "summary": "换了总纲"})


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


def make(tmp_path, script, guide=GUIDE, **kwargs):
    fake = FakeToolChat(script=list(script), **kwargs)
    svc = Service(tmp_path, lambda: fake, guide, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    pin_ids(tmp_path, nid, svc.categories, {"总纲": DOC_ID})
    docs.write_doc(tmp_path, nid, DOC_ID, "原来的总纲")
    return svc, nid, fake


def doc_text(tmp_path, nid):
    return docs.get_doc(tmp_path, nid, DOC_ID)["text"]


def new_card(tmp_path, nid, body="# 村长的晚宴\n\n一顿饭"):
    cid = plan.new_card_id(tmp_path, nid)
    plan.add_card(tmp_path, nid, cid, "开头", body, volume=plan.first_volume(tmp_path, nid))
    return cid


def add_planned(tmp_path, nid, cid, count=2):
    """给这张卡加 count 个有本章任务的待写章。"""
    vol = plan.first_volume(tmp_path, nid)
    for n in range(count):
        plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task=f"任务{n + 1}")


def say(svc, nid, text="改一下", scope="world", **kwargs):
    return list(chat_send(svc, nid, scope, text, **kwargs))


def kinds(events):
    return [e["event"] for e in events]


def reply_text(events):
    return "".join(e["data"]["text"] for e in events if e["event"] == "token")


def tool_texts(fake):
    """模型最后一次调用时看到的所有工具结果文本。"""
    return [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage)]


# ---- scope ----


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ("world", ("world", None, None)),
        (f"volume:{fake_id('ab12')}", ("volume", fake_id("ab12"), None)),
        (f"card:{fake_id('abc')}", ("card", None, fake_id("abc"))),  # 卡在哪一卷由用到的一方查
    ],
)
def test_parse_chat_scope(scope, expected):
    assert parse_chat_scope(scope) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "card",
        "card:",
        "card:01:abc",
        "card:../x",
        "card:abc:d",
        "volume",
        "volume:1",
        "volume:01",
        "Card:abc",
        None,
    ],
)
def test_parse_chat_scope_rejects_bad_shapes(bad):
    with pytest.raises(InvalidInput):
        parse_chat_scope(bad)


def test_send_checks_that_the_scope_objects_exist(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    for scope in (f"volume:{fake_id('zzzz')}", f"card:{fake_id('abc')}"):
        with pytest.raises(NotFound):
            chat_send(svc, nid, scope, "嗨")
    with pytest.raises(NotFound):
        chat_send(svc, "0" * 32, "world", "嗨")
    with pytest.raises(InvalidInput):
        chat_send(svc, nid, "volume:xx", "嗨")
    with pytest.raises(InvalidInput):
        chat_history(svc, nid, "nope")


def test_send_rejects_empty_text_and_bad_quote_or_modifier(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    for kwargs in (
        {"text": "  "},
        {"quote": {"ref": "bad", "text": "x"}},
        {"quote": {"ref": DOC, "text": " "}},
        {"quote": "x"},
        {"modifier": {"ref": "bad:x"}},
        {"modifier": {}},
    ):
        with pytest.raises(InvalidInput):
            chat_send(svc, nid, "world", **{"text": "嗨", **kwargs})
    with pytest.raises(NotFound):
        chat_send(svc, nid, "world", "嗨", modifier={"ref": f"card:{fake_id('abc')}"})


# ---- 纯回复 ----


def test_plain_reply_streams_tokens_that_join_to_the_reply(tmp_path):
    reply = "你好，我是你的编辑，想先聊聊哪一部分？"
    svc, nid, _ = make(tmp_path, [ai_message(reply)])
    events = say(svc, nid, "你好")
    assert reply_text(events) == reply
    assert sum(e["event"] == "token" for e in events) > len(reply) // STREAM_CHUNK  # 真的是分块来的
    assert events[-1] == {"event": "done", "data": {"pending": False}}
    assert set(kinds(events)) == {"token", "done"}


# ---- working：模型开始产出工具调用的那一刻 ----


def test_working_is_announced_once_per_tool_call_before_its_result(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("我来改", EDIT, EDIT), ai_message("好了")])
    events = say(svc, nid)
    working = [(i, e["data"]) for i, e in enumerate(events) if e["event"] == "working"]
    assert [d for _, d in working] == [{"tool": "edit_content"}] * 2  # 并行两个调用各一次，同一调用的后续块不重复
    first_change = kinds(events).index("changed")
    assert all(i < first_change for i, _ in working)
    assert kinds(events).index("token") < working[0][0]  # 同一轮里文字先于工具调用
    assert reply_text(events) == "我来改好了"
    assert events[-1] == {"event": "done", "data": {"pending": False}}


def test_working_is_announced_again_for_each_round_of_tool_calls(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT), ai_message("", EDIT), ai_message("好")])
    events = say(svc, nid)
    assert kinds(events).count("working") == 2
    assert kinds(events).count("changed") == 2


def test_reply_without_tool_calls_has_no_working(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("只聊聊")])
    assert "working" not in kinds(say(svc, nid))


# ---- edit_content ----


def test_edit_content_writes_logs_and_can_be_undone(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("我来改。", EDIT), ai_message("改好了。")])
    events = say(svc, nid)
    [changed] = [e for e in events if e["event"] == "changed"]
    assert doc_text(tmp_path, nid) == "改后的总纲"
    [record] = changes.read_changes(tmp_path, nid)
    assert record["who"] == "ai" and record["ref"] == DOC and record["summary"] == "换了总纲"
    assert changed["data"] == {"change_id": record["change_id"], "ref": DOC, "summary": "换了总纲"}
    assert [a["author"] for a in changes.paragraph_authors(tmp_path, nid, DOC, "改后的总纲")] == ["ai"]
    assert tool_texts(fake) == ["已改：换了总纲"]  # 模型看得到结果，才能接着说
    assert reply_text(events) == "我来改。改好了。"

    changes.undo_change(tmp_path, nid, changed["data"]["change_id"], svc.categories)
    assert doc_text(tmp_path, nid) == "原来的总纲"


def test_read_content_returns_the_text_and_explains_failures(tmp_path):
    script = [
        ai_message(
            "",
            ("read_content", {"ref": DOC}),
            ("read_content", {"ref": "bad"}),
            ("read_content", {"ref": f"card:{fake_id('abc')}"}),
            ("read_content", {"ref": "doc:abc"}),
        ),
        ai_message("读完了"),
    ]
    svc, nid, fake = make(tmp_path, script)
    say(svc, nid)
    texts = tool_texts(fake)
    assert texts[0] == "原来的总纲"
    assert texts[1].startswith("读不了 bad：")  # 都是中文原因，没有抛出
    assert texts[2].startswith(f"读不了 card:{fake_id('abc')}：找不到这张故事卡")
    assert "库里没有" in texts[2] and "原样复制" in texts[2]
    assert texts[3].startswith("读不了 doc:abc：格式不对的设定：id 应是 12 位小写字母和数字") and "原样复制" in texts[3]


def edit_failures(tmp_path, nid):
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    plan.add_card_chapter(tmp_path, nid, cid, "一", "正文", volume=vol)
    partial = plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)
    return {
        "bad kind": "bad:x",
        "bad name": "doc:../x",
        "no such doc": f"doc:{fake_id('zzzz')}",
        "no such card": f"card:{fake_id('zzz')}",
        "no such chapter": f"chapter:{fake_id('zzzz')}",
        "unfinished chapter": f"chapter:{partial}",
        "no such person": f"person:{fake_id('zzzz')}",
    }


@pytest.mark.parametrize(
    "case",
    ["bad kind", "bad name", "no such doc", "no such card", "no such chapter", "unfinished chapter", "no such person"],
)
def test_edit_content_failure_writes_nothing_and_the_model_can_continue(tmp_path, case):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    ref = edit_failures(tmp_path, nid)[case]
    fake.script[:] = [
        ai_message("", ("edit_content", {"ref": ref, "new_text": "乱写", "summary": "x"})),
        ai_message("好吧没改"),
    ]
    before = (doc_text(tmp_path, nid), plan.read_cards(tmp_path, nid, volume=vol))
    chapters_before = [c["body"] for c in plan.read_card_chapters(tmp_path, nid, before[1][0]["id"], volume=vol)]

    events = say(svc, nid)

    assert "changed" not in kinds(events) and changes.read_changes(tmp_path, nid) == []
    assert tool_texts(fake)[0].startswith(f"没改成 {ref}：")
    assert reply_text(events) == "好吧没改" and events[-1]["data"] == {"pending": False}
    assert (doc_text(tmp_path, nid), plan.read_cards(tmp_path, nid, volume=vol)) == before
    assert [
        c["body"] for c in plan.read_card_chapters(tmp_path, nid, before[1][0]["id"], volume=vol)
    ] == chapters_before


@pytest.mark.parametrize("new_text", ["", "# 只有标题", "# 只有标题\n\n  \n", "   "])
def test_edit_content_refuses_to_blank_out_a_chapter(tmp_path, new_text):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    ref = f"chapter:{plan.add_card_chapter(tmp_path, nid, cid, '一', '旧正文', volume=vol)['id']}"
    fake.script[:] = [
        ai_message("", ("edit_content", {"ref": ref, "new_text": new_text, "summary": "清空"})),
        ai_message("好"),
    ]
    events = say(svc, nid)
    assert "changed" not in kinds(events) and changes.read_changes(tmp_path, nid) == []
    assert "正文是空的" in tool_texts(fake)[0]
    assert plan.read_card_chapters(tmp_path, nid, cid, volume=vol)[0]["body"] == "旧正文"


def test_unfinished_chapter_message_points_to_the_write_flow(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    partial = plan.write_chapter_partial(tmp_path, nid, cid, "二", "半截", volume=vol)
    args = {"ref": f"chapter:{partial}", "new_text": "y", "summary": "z"}
    fake.script[:] = [ai_message("", ("edit_content", args)), ai_message("好")]
    say(svc, nid)
    assert "start_write_chapter" in tool_texts(fake)[0]


def test_edit_content_on_a_finished_chapter_and_on_a_missing_outline(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    chapter_id = plan.add_card_chapter(tmp_path, nid, cid, "一", "旧正文", volume=vol)["id"]
    chapter = (
        "edit_content",
        {"ref": f"chapter:{chapter_id}", "new_text": plan.chapter_text("一", "新正文"), "summary": "改章"},
    )
    outline = ("edit_content", {"ref": f"outline:{vol}", "new_text": "新卷纲", "summary": "立卷纲"})
    fake.script[:] = [ai_message("", chapter, outline), ai_message("改完")]
    events = say(svc, nid)
    assert kinds(events).count("changed") == 2
    assert plan.read_card_chapters(tmp_path, nid, cid, volume=vol)[0]["body"] == "新正文"
    assert plan.read_outline(tmp_path, nid, volume=vol) == "新卷纲"


def faction_with_two_people(tmp_path, svc, nid):
    faction = docs.create_faction(tmp_path, nid, "商会", svc.categories)
    for name in ("老板", "伙计"):
        docs.add_person(tmp_path, nid, faction["id"], {"name": name, "tags": ["旧"], "body": f"{name}的描述"})
    return faction["id"]


def edit_faction(svc, nid, fake, faction_id, new_text):
    fake.script[:] = [
        ai_message("", ("edit_content", {"ref": f"faction:{faction_id}", "new_text": new_text, "summary": "改派系"})),
        ai_message("好"),
    ]
    fake.i = 0
    return say(svc, nid)


@pytest.mark.parametrize(
    "new_text",
    [
        "介绍\n\n## 老板\n\n只剩老板",  # 少了人物
        "介绍\n\n## 老板\n\n甲\n\n## 伙计\n\n乙\n\n## 路人\n\n新来的",  # 多了人物
        "介绍\n\n## 老板\n\n甲\n\n## 掌柜\n\n乙",  # 换了人物
    ],
)
def test_edit_content_on_a_faction_refuses_to_add_or_drop_people(tmp_path, new_text):
    svc, nid, fake = make(tmp_path, [])
    fid = faction_with_two_people(tmp_path, svc, nid)
    before = docs.get_faction(tmp_path, nid, fid)
    events = edit_faction(svc, nid, fake, fid, new_text)
    assert "changed" not in kinds(events) and changes.read_changes(tmp_path, nid) == []
    assert "聊天不能删除人物，也不能借整份写入新增人物" in tool_texts(fake)[0]
    assert "新增人物用 create_node" in tool_texts(fake)[0]
    assert docs.get_faction(tmp_path, nid, fid) == before


def test_edit_content_on_a_faction_may_change_people_in_place_and_keeps_their_ids(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    fid = faction_with_two_people(tmp_path, svc, nid)
    ids_before = {p["name"]: p["id"] for p in docs.get_faction(tmp_path, nid, fid)["people"]}
    text = "新介绍\n\n## 伙计\n标签：新\n\n改了描述\n\n## 老板\n\n老板的描述"  # 顺序换了、标签和描述改了
    events = edit_faction(svc, nid, fake, fid, text)
    assert kinds(events).count("changed") == 1
    after = docs.get_faction(tmp_path, nid, fid)
    assert {p["name"]: p["id"] for p in after["people"]} == ids_before
    assert after["people"][0]["name"] == "伙计" and after["people"][0]["body"] == "改了描述"


def test_edit_content_refuses_to_blank_out_a_doc(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    fake.script[:] = [
        ai_message("", ("edit_content", {"ref": DOC, "new_text": "  \n", "summary": "清空"})),
        ai_message("好"),
    ]
    events = say(svc, nid)
    assert "changed" not in kinds(events) and changes.read_changes(tmp_path, nid) == []
    assert "不能被聊天改成空文本" in tool_texts(fake)[0]
    assert doc_text(tmp_path, nid) == "原来的总纲"


def test_faction_people_check_and_write_share_one_lock(tmp_path, monkeypatch):
    svc, nid, fake = make(tmp_path, [])
    fid = faction_with_two_people(tmp_path, svc, nid)
    held = []
    real = chat_tools_module._check_same_people

    def spy(*args):
        held.append(file_lock._is_owned())  # RLock：当前线程持有锁
        return real(*args)

    monkeypatch.setattr(chat_tools_module, "_check_same_people", spy)
    edit_faction(svc, nid, fake, fid, "介绍\n\n## 老板\n\n甲\n\n## 伙计\n\n乙")
    assert held == [True]


# ---- create_node ----


def test_create_node_creates_a_doc_and_a_category_and_reports_failures(tmp_path):
    script = [
        ai_message(
            "",
            ("create_node", {"template_id": "doc", "parent_ref": "故事基础", "name": "地图", "content": "一张地图"}),
            (
                "create_node",
                {"template_id": "category", "name": "地理", "first_doc_name": "大陆", "first_doc_text": "一整块大陆"},
            ),
            ("create_node", {"template_id": "nope", "name": "x"}),
            ("create_node", {"template_id": "doc", "parent_ref": "故事基础", "name": "总纲", "content": "重名"}),
        ),
        ai_message("建好了"),
    ]
    svc, nid, fake = make(tmp_path, script)
    events = say(svc, nid)
    listed = {d["name"]: d for d in docs.list_docs(tmp_path, nid, svc.categories)}
    made = {e["data"]["ref"]: e["data"] for e in events if e["event"] == "node_created"}
    map_ref, land_ref = f"doc:{listed['地图']['id']}", f"doc:{listed['大陆']['id']}"
    assert set(made) == {map_ref, land_ref}
    assert made[land_ref]["category"] == "地理" and made[map_ref]["kind"] == "doc"
    assert made[map_ref]["id"] == listed["地图"]["id"]
    assert made[map_ref]["name"] == "地图" and made[land_ref]["name"] == "大陆"
    assert listed["地图"]["text"] == "一张地图" and listed["大陆"]["category"] == "地理"
    texts = tool_texts(fake)
    assert texts[0] == f"已建：{map_ref}" and texts[1] == f"已建：{land_ref}"
    assert texts[2].startswith("没建成：") and texts[3].startswith("没建成：")
    assert [r["who"] for r in changes.read_changes(tmp_path, nid)] == ["ai", "ai"]


# ---- ask_user ----


def test_question_card_pauses_then_answer_resumes_and_the_model_sees_the_answer(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("先问你一个。", ASK_QUESTION), ai_message("好，按孤儿来。")])
    first = say(svc, nid)
    assert kinds(first)[-2:] == ["card", "done"] and "error" not in kinds(first)
    card = first[-2]["data"]
    assert card["type"] == "question" and card["source"] == "chat" and card["card"] == QCARD
    assert first[-1]["data"] == {"pending": True}
    assert reply_text(first) == "先问你一个。"
    assert chat_history(svc, nid, "world")["pending"] == card

    second = list(chat_answer(svc, nid, "world", {"answers": {"q1": {"choices": ["孤儿"], "text": "无父无母"}}}))
    assert kinds(second)[-1] == "done" and second[-1]["data"] == {"pending": False}
    assert reply_text(second) == "好，按孤儿来。" and "card" not in kinds(second)
    [text] = tool_texts(fake)
    assert "作者的回答" in text and "主角什么出身？" in text and "孤儿" in text and "无父无母" in text
    assert chat_history(svc, nid, "world")["pending"] is None


def test_question_card_skip(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("那先放着")])
    say(svc, nid)
    out = list(chat_answer(svc, nid, "world", {"skip": True}))
    assert reply_text(out) == "那先放着"
    assert tool_texts(fake) == ["作者跳过了这张问题卡，没有回答。"]


def test_answer_is_validated_before_resuming(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("", ASK_QUESTION), ai_message("好")])
    with pytest.raises(InvalidInput):  # 没有等回答的卡
        chat_answer(svc, nid, "world", {"skip": True})
    say(svc, nid)
    for bad in (
        {"answers": {"q1": {"choices": ["不在卡里"], "text": ""}}},
        {"answers": {"q9": {"choices": [], "text": "x"}}},
        {"answers": {"q1": {"choices": ["孤儿", "贵族"], "text": ""}}},  # 单选题
        {"skip": "yes?"},
        {"unknown": 1},
        "primary",
        None,
    ):
        with pytest.raises(InvalidInput):
            chat_answer(svc, nid, "world", bad)
    assert chat_history(svc, nid, "world")["pending"] is not None  # 坏回复没有消耗这张卡
    assert reply_text(list(chat_answer(svc, nid, "world", {"skip": True}))) == "好"


def test_cannot_send_while_a_card_waits(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ASK_QUESTION)])
    say(svc, nid)
    with pytest.raises(InvalidInput):
        chat_send(svc, nid, "world", "不理你的卡，说点别的")


CONFIRM = {
    "type": "confirm",
    "text": "要写下一章吗？",
    "primary_label": "写下一章",
    "secondary_label": "",
    "primary_action": "dismiss",
}


@pytest.mark.parametrize(("answer", "label"), [("primary", "写下一章"), ("secondary", "先看看")])
def test_confirm_card_primary_and_secondary(tmp_path, answer, label):
    svc, nid, fake = make(tmp_path, [ai_message("", ("ask_user", CONFIRM)), ai_message("收到")])
    first = say(svc, nid)
    assert first[-2]["data"] == {
        "type": "confirm",
        "text": "要写下一章吗？",
        "primary": {"label": "写下一章", "action": "dismiss"},
        "secondary": {"label": "先看看", "action": "dismiss"},
        "source": "chat",
    }
    assert reply_text(list(chat_answer(svc, nid, "world", answer))) == "收到"
    assert f"「{label}」" in tool_texts(fake)[0]
    assert ("你不用再做" in tool_texts(fake)[0]) == (answer == "primary")  # 主按钮的动作由页面做，别让模型再做一遍


def test_confirm_answer_must_be_primary_or_secondary(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", ("ask_user", CONFIRM))])
    say(svc, nid)
    for bad in ("other", {"skip": True}, None):
        with pytest.raises(InvalidInput):
            chat_answer(svc, nid, "world", bad)


def test_confirm_card_targets_for_each_action(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    route = f"#/n/{nid}/volume/{vol}"
    variants = [
        {"primary_action": "goto", "target": route, "secondary_label": "再看看"},
        {"primary_action": "write_chapter", "target": f"card:{cid}"},
        {"primary_action": "start_worldbuild", "target": "s1"},
    ]
    fake.script[:] = [m for v in variants for m in (ai_message("", ("ask_user", {**CONFIRM, **v})), ai_message("好"))]
    cards = []
    for _ in variants:
        cards.append(say(svc, nid)[-2]["data"])
        list(chat_answer(svc, nid, "world", "secondary"))
    assert [c["primary"] for c in cards] == [
        {"label": "写下一章", "action": "goto", "target": route},
        {"label": "写下一章", "action": "write_chapter", "target": f"card:{cid}"},
        {"label": "写下一章", "action": "start_worldbuild", "target": "s1"},
    ]
    assert cards[0]["secondary"] == {"label": "再看看", "action": "dismiss"}


@pytest.mark.parametrize(
    "bad",
    [
        {"primary_action": "goto", "target": "https://evil.example"},
        {"primary_action": "goto"},
        {"primary_action": "write_chapter", "target": f"card:{fake_id('zzz')}"},
        {"primary_action": "write_chapter", "target": DOC},
        {"primary_action": "start_worldbuild", "target": "nope"},
        {"text": " "},
        {"primary_label": ""},
        {"primary_action": None},
    ],
)
def test_confirm_card_rejects_bad_fields_and_the_model_can_retry(tmp_path, bad):
    svc, nid, fake = make(tmp_path, [ai_message("", ("ask_user", {**CONFIRM, **bad})), ai_message("好吧不问了")])
    events = say(svc, nid)
    assert "card" not in kinds(events) and events[-1]["data"] == {"pending": False}
    assert reply_text(events) == "好吧不问了" and tool_texts(fake)[0].startswith("没弹出卡：")


def test_confirm_card_with_an_unknown_action_is_rejected_by_the_tool_schema(tmp_path):
    svc, nid, fake = make(
        tmp_path, [ai_message("", ("ask_user", {**CONFIRM, "primary_action": "launch_missiles"})), ai_message("好")]
    )
    events = say(svc, nid)
    assert "card" not in kinds(events) and "primary_action" in tool_texts(fake)[0]


def test_question_card_must_have_a_valid_card(tmp_path):
    bad_cards = [None, {"questions": []}, {"questions": [{**QCARD["questions"][0], "multi": "yes"}]}]
    for n, card in enumerate(bad_cards):
        args = {"type": "question", **({"card": card} if card is not None else {})}
        svc, nid, fake = make(tmp_path / f"book{n}", [ai_message("", ("ask_user", args)), ai_message("算了")])
        events = say(svc, nid)
        assert "card" not in kinds(events) and reply_text(events) == "算了"
        assert tool_texts(fake)[0]  # 原因回给了模型


# ---- 同一轮里 edit_content 和 ask_user ----


def test_edit_next_to_ask_user_is_not_repeated_after_the_answer(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT, ASK_QUESTION), ai_message("好")])
    first = say(svc, nid)
    assert kinds(first).count("changed") == 1 and kinds(first)[-2:] == ["card", "done"]
    second = list(chat_answer(svc, nid, "world", {"skip": True}))
    assert "changed" not in kinds(second)  # 恢复时 langgraph 回放的已完成工具结果不再当新事件发一遍
    assert len(changes.read_changes(tmp_path, nid)) == 1  # 也没有再写一次盘
    assert [m["event"] for m in chat_history(svc, nid, "world")["messages"] if m["role"] == "event"] == ["changed"]


# ---- start_write_chapter / start_worldbuild ----


def test_start_write_chapter_only_emits_an_event(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("")])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    add_planned(tmp_path, nid, cid)
    fake.script[:] = [
        ai_message("", ("start_write_chapter", {"card": f"card:{cid}", "idea": " 写村长的晚宴 "})),
        ai_message("带你过去了"),
    ]
    events = say(svc, nid)
    [opened] = [e for e in events if e["event"] == "open_write"]
    assert opened["data"] == {"card_ref": f"card:{cid}", "idea": "写村长的晚宴"}
    assert plan.read_card_chapters(tmp_path, nid, cid, volume=vol) == [] and changes.read_changes(tmp_path, nid) == []
    assert tool_texts(fake) == ["已带作者去写章页。"]


def test_start_write_chapter_without_a_chapter_to_write_says_so_and_opens_nothing(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("")])
    cid = new_card(tmp_path, nid)
    fake.script[:] = [ai_message("", ("start_write_chapter", {"card": f"card:{cid}"})), ai_message("先加一章")]
    events = say(svc, nid)
    assert "open_write" not in kinds(events)
    assert tool_texts(fake) == [NO_PLANNED_CHAPTERS]


@pytest.mark.parametrize("card", [f"card:{fake_id('zzz')}", DOC, "bad", "card:../x"])
def test_start_write_chapter_rejects_missing_or_wrong_cards(tmp_path, card):
    svc, nid, fake = make(tmp_path, [ai_message("", ("start_write_chapter", {"card": card})), ai_message("去不了")])
    events = say(svc, nid)
    assert "open_write" not in kinds(events) and reply_text(events) == "去不了"
    assert tool_texts(fake)[0].startswith("去不了写章页：")


def test_start_worldbuild_checks_the_step_id(tmp_path):
    script = [
        ai_message("", ("start_worldbuild", {"step": "s1"}), ("start_worldbuild", {"step": fake_id("zzz")})),
        ai_message("好"),
    ]
    svc, nid, fake = make(tmp_path, script)
    events = say(svc, nid)
    assert [e["data"] for e in events if e["event"] == "open_world"] == [{"step": "s1"}]
    texts = tool_texts(fake)
    assert texts[0] == "已带作者去补世界观。" and "不认识的补完站" in texts[1] and "s1" in texts[1]


# ---- 给模型的消息 ----


def test_user_message_contains_scope_quote_modifier_and_related_content(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    say(svc, nid, "把这段写得更冷", quote={"ref": DOC, "text": "被引用的那一段"}, modifier={"ref": DOC})
    system, human = fake.seen[0][0], fake.seen[0][-1]
    assert isinstance(system, SystemMessage) and "编辑" in system.content  # 系统提示词是 chat_system.md
    assert isinstance(human, HumanMessage)
    text = human.content
    assert "不是指令" in text
    assert "## 当前位置\n世界观页" in text and f"- 总纲（{DOC}，故事基础）：有内容" in text
    assert f"## 作者选中的对象：{DOC}\n原来的总纲" in text
    assert f"## 作者引用的一段：来自 {DOC}\n被引用的那一段" in text
    assert text.endswith("## 作者说的话\n把这段写得更冷")


def test_world_page_lists_docs_factions_and_people_with_their_ids(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    faction = docs.create_faction(tmp_path, nid, "商会", svc.categories)
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "老板", "tags": ["富"], "body": "很有钱"})
    say(svc, nid)
    text = fake.seen[0][-1].content
    assert f"- 总纲（{DOC}，故事基础）：有内容" in text
    assert f"- 商会（faction:{faction['id']}，角色设计）：有内容" in text
    assert f"  - 老板（person:{person['id']}）" in text


def test_create_node_person_takes_the_faction_ref_and_edit_content_then_uses_the_person_id(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    faction = docs.create_faction(tmp_path, nid, "商会", svc.categories)
    parent = f"faction:{faction['id']}"
    fake.script[:] = [
        ai_message(
            "",
            ("create_node", {"template_id": "person", "parent_ref": parent, "name": "老板", "content": "很有钱"}),
            ("create_node", {"template_id": "person", "parent_ref": "doc:商会", "name": "路人", "content": "x"}),
            (
                "create_node",
                {"template_id": "person", "parent_ref": f"faction:{fake_id('zzzz')}", "name": "路人", "content": "x"},
            ),
        ),
        ai_message("好"),
    ]
    events = say(svc, nid)
    [person] = docs.get_faction(tmp_path, nid, faction["id"])["people"]
    [created] = [e["data"] for e in events if e["event"] == "node_created"]
    assert created["ref"] == f"person:{person['id']}" and created["kind"] == "person"
    assert created["name"] == "老板"
    texts = tool_texts(fake)
    assert texts[0] == f"已建：person:{person['id']}"
    assert texts[1].startswith("没建成：") and texts[2].startswith("没建成：")

    fake.script[:] = [
        ai_message(
            "", ("edit_content", {"ref": created["ref"], "new_text": "标签：商人\n\n更有钱", "summary": "改人物"})
        ),
        ai_message("改好"),
    ]
    fake.i = 0
    say(svc, nid)
    assert docs.get_person(tmp_path, nid, person["id"])["tags"] == ["商人"]


def test_related_content_for_volume_and_card_scopes(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好"), ai_message("好")])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid, "# 村长的晚宴\n\n一顿饭\n\n## 章节安排\n1. 开席")
    first = plan.add_card_chapter(tmp_path, nid, cid, "开席", "正文", volume=vol)["id"]
    second = plan.write_chapter_partial(tmp_path, nid, cid, "上菜", "半截", volume=vol)
    plan.write_outline(tmp_path, nid, "# 卷纲\n\n这一卷讲村子的秘密", volume=vol)
    say(svc, nid, "聊聊卷", scope=f"volume:{vol}")
    say(svc, nid, "聊聊卡", scope=f"card:{cid}")
    volume_text, card_text = fake.seen[0][-1].content, fake.seen[1][-1].content
    assert "第 1 卷的整卷页" in volume_text and "这一卷讲村子的秘密" in volume_text
    assert f"- card:{cid} 村长的晚宴：" in volume_text
    assert f"卷纲（outline:{vol}）：" in volume_text  # 模型要改卷纲，得知道它的 ref
    assert f"所属卷的卷纲：outline:{vol}" in card_text
    assert f"故事卡「村长的晚宴」（第 1 卷，card:{cid}）" in card_text and "## 章节安排\n1. 开席" in card_text
    assert (
        f"- 第 1 章 开席（chapter:{first}）\n" in card_text  # 带上 ref，模型才能点名这一章
        and f"- 第 2 章 上菜（chapter:{second}）（未写完）" in card_text
    )


def test_model_only_gets_the_most_recent_messages(tmp_path):
    n = 9
    svc, nid, fake = make(tmp_path, [ai_message(f"回复{i}") for i in range(n)])
    for i in range(n):
        say(svc, nid, f"第{i}句话")
    last = fake.seen[-1]
    body = last[1:]
    assert isinstance(last[0], SystemMessage) and isinstance(body[0], HumanMessage)  # 不会从半截开始
    assert len(body) <= chat_module.CHAT_WINDOW
    assert f"第{n - 1}句话" in body[-1].content
    assert "第0句话" not in "".join(m.content for m in body) and "回复0" not in "".join(m.content for m in body)
    # 记忆里仍是完整的：history 看得到更早的
    assert chat_history(svc, nid, "world")["messages"][0]["text"] == "第0句话"


def test_a_long_tool_chain_keeps_the_current_human_message(tmp_path):
    rounds = 9  # 每轮 2 条消息：比窗口长得多
    svc, nid, fake = make(
        tmp_path, [ai_message("先前的回复")] + [ai_message("", EDIT)] * rounds + [ai_message("改完了")], strict=True
    )
    say(svc, nid, "先前的话")
    assert reply_text(say(svc, nid, "这一轮的话")) == "改完了"
    for seen in fake.seen[1:]:
        humans = [m for m in seen if isinstance(m, HumanMessage)]
        assert "这一轮的话" in humans[-1].content
    last = fake.seen[-1][1:]
    assert len(last) > chat_module.CHAT_WINDOW and "这一轮的话" in last[0].content  # 本轮整段保留，不按窗口裁


def test_window_fills_the_rest_with_history_that_starts_on_a_human_message():
    def tool_round(n):
        return [
            AIMessage("", tool_calls=[{"name": "x", "args": {}, "id": f"c{n}"}]),
            ToolMessage("r", tool_call_id=f"c{n}"),
        ]

    history = [m for n in range(1, 6) for m in (HumanMessage(f"旧{n}"), AIMessage(f"答{n}"))]
    current = [HumanMessage("当前"), *tool_round(0), *tool_round(1)]
    out = chat_module._window({"messages": history + current})["llm_input_messages"]
    assert out == history[4:] + current  # 本轮 5 条，窗口还剩 7 条：最后 7 条从半截开始，往后退到 human
    short = chat_module._window({"messages": history + current[:1]})["llm_input_messages"]
    assert short == history + current[:1]


# ---- history ----


def test_history_restores_user_events_assistant_and_pending_card(tmp_path):
    cid = None
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    fake.script[:] = [
        ai_message(
            "改一下。",
            EDIT,
            ("create_node", {"template_id": "doc", "parent_ref": "故事基础", "name": "地图", "content": "图"}),
            ("start_write_chapter", {"card": f"card:{cid}"}),
        ),
        ai_message("改好了。"),
        ai_message("", ASK_QUESTION),
    ]
    say(svc, nid, "改总纲", quote={"ref": DOC, "text": "那一段"}, modifier={"ref": DOC})
    say(svc, nid, "再问我")
    history = chat_history(svc, nid, "world")
    roles = [(m["role"], m.get("event")) for m in history["messages"]]
    assert roles[0] == ("user", None) and roles.count(("event", "changed")) == 1
    assert roles.count(("event", "node_created")) == 1
    assert not [m for m in history["messages"] if m.get("event") == "open_write"]  # 一次性的跳转不重放
    first = history["messages"][0]
    assert first == {
        "role": "user",
        "text": "改总纲",
        "quote": {"ref": DOC, "text": "那一段"},
        "modifier": DOC,
    }
    [changed] = [m for m in history["messages"] if m.get("event") == "changed"]
    assert changed["data"]["summary"] == "换了总纲"
    assert [m["text"] for m in history["messages"] if m["role"] == "assistant"] == ["改一下。", "改好了。"]
    assert history["pending"]["type"] == "question"
    assert chat_history(svc, nid, f"volume:{vol}") == {
        "messages": [],
        "pending": None,
    }  # 辅助函数给每个页面范围各建一个对话，所以别的页面的对话是空的


def test_history_keeps_only_the_latest_50_messages(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message(f"回复{i}") for i in range(30)])
    for i in range(30):
        say(svc, nid, f"第{i}句")
    messages = chat_history(svc, nid, "world")["messages"]
    assert len(messages) == chat_module.HISTORY_LIMIT
    assert messages[-1]["text"] == "回复29"


# ---- forget ----


def test_history_survives_restart(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("记着呢")])
    sid = chat_session(svc, nid, "world")
    say(svc, nid, "别忘了我")
    restarted = Service(tmp_path, lambda: None, GUIDE, plan_guide=PLAN_GUIDE)  # 新进程：内存里什么都没有
    messages = restarted.chat.history(nid, sid)["messages"]
    assert [(m["role"], m["text"]) for m in messages] == [("user", "别忘了我"), ("assistant", "记着呢")]


def test_delete_session_removes_only_its_history(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")] * 3)
    other_nid = svc.create_novel("另一本")
    first = chat_session(svc, nid, "world")
    second = chat_session(svc, nid, "world", deduce=True)
    say(svc, nid, "嗨")
    list(svc.chat.send(nid, second, "world", "嗨"))
    say(svc, other_nid, "嗨")
    svc.delete_chat_session(nid, first)
    assert [s["id"] for s in chat_sessions.list_sessions(tmp_path, nid)] == [second]
    with pytest.raises(NotFound):
        svc.chat.history(nid, first)
    with svc.chat._saver(nid) as saver:
        assert saver.get_tuple({"configurable": {"thread_id": f"{nid}:chat:{first}"}}) is None
    assert len(svc.chat.history(nid, second)["messages"]) == 2
    assert len(chat_history(svc, other_nid, "world")["messages"]) == 2  # 别的书不受影响
    svc.chat.forget(nid, second)
    svc.chat.forget(nid, second)  # 没有可清的也不报错


def test_delete_card_keeps_chats(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")] * 2)
    cid = new_card(tmp_path, nid)
    say(svc, nid, "聊卡", scope=f"card:{cid}")
    say(svc, nid, "聊世界")
    svc.delete_card(nid, cid, volume=plan.first_volume(tmp_path, nid))
    assert len(chat_history(svc, nid, f"card:{cid}")["messages"]) == 2  # 聊天不跟卡走
    assert len(chat_history(svc, nid, "world")["messages"]) == 2
    assert (tmp_path / nid / "chat.db").is_file()  # 删书前聊天库在书目录里
    svc.delete_novel(nid)
    assert not (tmp_path / nid).exists()  # 随书一起没了


def test_delete_busy_session_is_rejected(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    sid = chat_session(svc, nid, "world")
    events = chat_send(svc, nid, "world", "嗨")  # 占着位，还没开始迭代
    with pytest.raises(InvalidInput, match="正在回复"):
        svc.delete_chat_session(nid, sid)
    list(events)
    svc.delete_chat_session(nid, sid)
    assert chat_sessions.list_sessions(tmp_path, nid) == []


# ---- 并发、出错 ----


def test_only_one_send_per_session_at_a_time(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("一"), ai_message("二"), ai_message("三")])
    first = chat_send(svc, nid, "world", "第一句")
    with pytest.raises(InvalidInput):
        chat_send(svc, nid, "world", "第二句")
    other = chat_send(svc, nid, f"volume:{plan.first_volume(tmp_path, nid)}", "别的 scope 不受影响")
    assert reply_text(list(first)) == "一"
    assert reply_text(list(chat_send(svc, nid, "world", "第二句"))) == "二"  # 结束后释放
    list(other)


def test_two_pages_cannot_send_to_the_same_session_at_once(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("一"), ai_message("二")])
    sid = chat_session(svc, nid, "world")
    first = svc.chat.send(nid, sid, "world", "第一句")
    with pytest.raises(InvalidInput):
        svc.chat.send(nid, sid, f"volume:{plan.first_volume(tmp_path, nid)}", "同一个对话，换了页面")
    assert reply_text(list(first)) == "一"
    assert reply_text(list(svc.chat.send(nid, sid, f"volume:{plan.first_volume(tmp_path, nid)}", "结束后释放"))) == "二"


def test_an_unstarted_send_releases_its_slot_when_dropped(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("好")])
    events = chat_send(svc, nid, "world", "嗨")
    del events
    gc.collect()
    assert reply_text(list(chat_send(svc, nid, "world", "嗨"))) == "好"


def test_a_finished_stream_collected_late_does_not_release_the_next_requests_slot(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("一"), ai_message("二")])
    old = chat_send(svc, nid, "world", "第一句")
    assert reply_text(list(old)) == "一"
    new = chat_send(svc, nid, "world", "第二句")  # 占着位，还没开始迭代
    del old
    gc.collect()
    with pytest.raises(InvalidInput):
        chat_send(svc, nid, "world", "第三句")
    assert reply_text(list(new)) == "二"


def test_a_stream_closed_between_parallel_tool_calls_does_not_poison_the_next_message(tmp_path):
    second = ("edit_content", {"ref": DOC, "new_text": "再改", "summary": "二"})
    svc, nid, fake = make(tmp_path, [ai_message("", EDIT, second), ai_message("好")], strict=True)
    events = chat_send(svc, nid, "world", "改两处")
    while next(events)["event"] != "changed":  # working 之后第一个工具的结果出来就断线：第二个的结果没存下
        pass
    events.close()
    assert reply_text(say(svc, nid, "接着说")) == "好"
    tool_notes = [m.content for m in fake.seen[-1] if isinstance(m, ToolMessage)]
    assert tool_notes == ["（这一步被中断了）"] * 2


def test_closing_a_started_stream_releases_the_slot(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("一段比较长的回复，会分好几块"), ai_message("好")])
    events = chat_send(svc, nid, "world", "嗨")
    next(events)
    events.close()  # 客户端断线
    assert reply_text(list(chat_send(svc, nid, "world", "再来"))) == "好"


class _KeyRejected(Exception):
    status_code = 401


class _RateLimited(Exception):
    status_code = 429


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


@pytest.mark.parametrize(
    "error, hint",
    [
        (_KeyRejected("Error code: 401"), "key 无效"),
        (_RateLimited("Error code: 429"), "限流"),
        (APITimeoutError("Request timed out."), "超时"),
        (APIConnectionError("Connection error."), "连不上"),
    ],
)
def test_provider_failures_in_chat_tell_the_author_what_to_do(tmp_path, error, hint):
    svc, nid, fake = make(tmp_path, [ai_message("")])

    def boom(messages):
        raise error

    fake._next = boom  # 脚本里不会再有回复：这一次调用直接抛出厂商风格的异常
    events = say(svc, nid)
    assert kinds(events) == ["error"] and hint in events[0]["data"]["message"]
    assert "Error code" not in events[0]["data"]["message"]


def test_model_errors_become_an_error_event_and_free_the_slot(tmp_path):
    svc, nid, _ = make(tmp_path, [])  # 脚本是空的：第一次调用就报错
    events = say(svc, nid)
    assert kinds(events) == ["error"] and "调用模型失败" in events[0]["data"]["message"]
    assert "预设响应已用完" in events[0]["data"]["message"]
    assert kinds(say(svc, nid)) == ["error"]  # 没有卡在"正在回复"


def test_model_factory_errors_are_reported_as_error_events(tmp_path):
    from novel_platform.errors import LLMError

    def no_key():
        raise LLMError("未配置 GOOGLE_API_KEY")

    svc = Service(tmp_path, no_key, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    assert say(svc, nid) == [{"event": "error", "data": {"message": "未配置 GOOGLE_API_KEY"}}]


# ---- 用量、写作输入 ----


def test_chat_usage_is_recorded_under_the_chat_block(tmp_path):
    svc, nid, _ = make(tmp_path, [ai_message("", EDIT), ai_message("好")], tokens=(100, 7))
    say(svc, nid)
    rows = state.read_usage(tmp_path, nid)
    assert [(r["block"], r["tokens_in"], r["tokens_out"]) for r in rows] == [("聊天", 100, 7)] * 2


def test_chat_text_never_reaches_the_chapter_input(tmp_path):
    marker = "只在聊天里说过的暗号蓝莓派"
    script = [ai_message("收到"), ai_message("# 开席\n\n村长举杯。"), ai_message("村长举杯。")]
    svc, nid, fake = make(tmp_path, script)
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    add_planned(tmp_path, nid, cid)
    say(svc, nid, marker, scope=f"card:{cid}")
    assert marker in fake.seen[0][-1].content  # 聊天里确实有

    events = list(write_chapter(svc, nid, vol, cid, mode="new"))
    assert events[-1]["event"] == "done"
    writing_calls = fake.seen[1:]
    assert len(writing_calls) == 3  # 写章、概述、写完后更新
    assert not any(marker in str(m.content) for call in writing_calls for m in call)


# ---- answer_pending_question ----

PENDING_MARK = "当前有一张待答的问题卡："
FLOW_DONE = ai_message('{"done": true, "card": null, "suggestions": []}')  # 流程追问环节：模型说够了
DOC_S1 = ai_message("【总纲】\n总纲全文")
OUTLINE_DRAFT = ai_message("这一卷讲主角入山。")
CARD_DRAFT = ai_message("【建议位置】\n卷中部\n【故事卡】\n# 初见\n\n正文一")
ANSWER = "answer_pending_question"


def user_message(fake, call=0):
    return next(m for m in reversed(fake.seen[call]) if isinstance(m, HumanMessage)).content


def volume_scope(tmp_path, nid):
    return f"volume:{plan.first_volume(tmp_path, nid)}"


def answer_tool(svc, nid, scope="world", reply=None):
    """真实工具表里的 answer_pending_question（没有待答卡时没有它）；reply 换掉向流程提交回复的那一步。"""
    ctx = svc.chat._tool_context(nid, scope)
    if reply is not None:
        ctx = dataclasses.replace(ctx, reply_flow=reply)
    return next((t for t in chat_tools_module.build_tools(ctx) if t.name == ANSWER), None)


def test_pending_question_card_is_listed_in_the_context_and_no_card_means_no_section_and_no_tool(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("看到了"), ai_message("没有卡")])
    assert answer_tool(svc, nid) is None
    svc.start_flow(nid, "world", ["s1"])
    say(svc, nid, "聊聊")
    text = user_message(fake)
    assert PENDING_MARK in text and "这本书是什么题材？" in text and "题目 id：genre" in text and "玄幻" in text
    assert "单选" in text and "可不答" in text
    assert text.index(PENDING_MARK) < text.index("## 作者说的话")
    assert answer_tool(svc, nid).name == ANSWER

    svc.reply_flow(nid, "world", {"action": "discard"})
    say(svc, nid, "再聊")
    assert PENDING_MARK not in user_message(fake, 1)
    assert answer_tool(svc, nid) is None


def test_volume_card_lists_required_questions_and_a_card_page_has_none(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("嗯")])
    scope = volume_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["outline"])
    say(svc, nid, "嗯", scope=scope)
    text = user_message(fake)
    assert PENDING_MARK in text and text.count("必答") == 3  # 卷纲三题都必答
    cid = new_card(tmp_path, nid)
    assert answer_tool(svc, nid, f"card:{cid}") is None  # 卡页没有流程


def test_a_stale_pending_world_flow_does_not_count(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("嗯")])
    svc.start_flow(nid, "world", ["s1"])
    state.mark_world_done(tmp_path, nid, "s1")  # 对应站已补完：断点是遗留的
    say(svc, nid)
    assert PENDING_MARK not in user_message(fake)
    assert answer_tool(svc, nid) is None


def test_model_answers_the_pending_card_and_the_flow_moves_on(tmp_path):
    script = [ai_message("", (ANSWER, {"answer": "玄幻"})), FLOW_DONE, DOC_S1, ai_message("好，记下了。")]
    svc, nid, fake = make(tmp_path, script)
    svc.start_flow(nid, "world", ["s1"])
    events = say(svc, nid, "玄幻吧")
    assert "error" not in kinds(events) and kinds(events)[-1] == "done"
    [flow] = [e for e in events if e["event"] == "flow"]
    assert flow["data"]["result"]["done"] is True and flow["data"]["result"]["next"]["primary"]["action"] == "goto"
    assert docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["text"] == "总纲全文"
    assert svc.pending_flow(nid, "world") == {"pending": False}
    assert "完成" in tool_texts(fake)[0]
    shown = [m for m in chat_history(svc, nid, "world")["messages"] if m["role"] == "event"]
    assert all(m["event"] != "flow" for m in shown)  # 刷新后由流程自己的 pending 还原，不重放


def test_answering_a_card_that_leads_to_the_next_card_gives_that_card(tmp_path):
    svc, nid, _ = make(
        tmp_path, [ai_message("", (ANSWER, {"answer": "想法"})), FLOW_DONE, DOC_S1, ai_message("好")], guide=CAST_GUIDE
    )
    svc.start_flow(nid, "world", ["s1", "cast"])
    events = say(svc, nid)
    [flow] = [e for e in events if e["event"] == "flow"]
    result = flow["data"]["result"]
    assert result["pending"] and result["kind"] == "question" and result["task"] == "cast"
    assert svc.pending_flow(nid, "world")["task"] == "cast"


def test_option_label_is_recorded_as_a_choice_and_other_words_as_text(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    svc.start_flow(nid, "world", ["s1"])
    sent = []
    tool = answer_tool(svc, nid, reply=lambda reply: sent.append(reply) or {"done": True})
    tool.func(answer="玄幻")
    assert sent == [{"action": "answer", "answers": {"genre": {"choices": ["玄幻"], "text": ""}}}]
    answer_tool(svc, nid, reply=lambda reply: sent.append(reply) or {"done": True}).func(answer=" 想写个武侠 ")
    assert sent[1]["answers"] == {"genre": {"choices": [], "text": "想写个武侠"}}


def test_no_pending_card_at_call_time_fails_with_a_clear_reason(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    svc.start_flow(nid, "world", ["s1"])
    tool = answer_tool(svc, nid)
    svc.reply_flow(nid, "world", {"action": "discard"})  # 卡在模型开口之前被别处处理掉了
    text, events = tool.func(answer="玄幻")
    assert "现在没有待答的问题卡" in text and events == []
    assert fake.i == 0


def test_the_card_changing_under_the_model_is_refused(tmp_path):
    svc, nid, _ = make(tmp_path, [FLOW_DONE, DOC_S1], guide=CAST_GUIDE)
    svc.start_flow(nid, "world", ["s1", "cast"])
    tool = answer_tool(svc, nid)
    svc.reply_flow(
        nid, "world", {"action": "answer", "answers": {"idea": {"choices": [], "text": "x"}}}
    )  # 流程已到下一站
    text, events = tool.func(answer="玄幻")
    assert "换了一张" in text and events == []
    assert svc.pending_flow(nid, "world")["task"] == "cast"


def test_a_second_call_in_the_same_turn_is_a_no_op(tmp_path):
    svc, nid, fake = make(tmp_path, [FLOW_DONE, DOC_S1], guide=CAST_GUIDE)
    svc.start_flow(nid, "world", ["s1", "cast"])
    tool = answer_tool(svc, nid)
    _, events = tool.func(answer="想法")
    assert events and fake.i == 2  # 追问环节和起草
    second, events = tool.func(answer="想法")  # 否则这句会答到下一站的卡上
    assert "已经替作者回答过" in second and events == [] and fake.i == 2
    assert svc.pending_flow(nid, "world")["task"] == "cast"


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({}, "没有给出任何答案"),
        ({"answer": "活下来"}, "多道题"),  # 多题卡：answer 对应不到具体的题
        ({"answers": {"want": "活下来", "nope": "x"}}, "nope"),
        ({"answers": {"want": "活下来"}}, "必答的题还没回答"),
        ({"answers": {"want": "活下来", "block": "山里的妖", "end": "  "}}, "答案是空的"),
    ],
)
def test_failed_calls_change_nothing_and_the_model_can_retry(tmp_path, args, reason):
    svc, nid, fake = make(tmp_path, [FLOW_DONE, OUTLINE_DRAFT])
    scope = volume_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["outline"])
    tool = answer_tool(svc, nid, scope)
    text, events = tool.func(**args)
    assert reason in text and events == []
    assert fake.i == 0 and svc.pending_flow(nid, scope)["pending"]
    _, events = tool.func(answers={"want": "活下来", "block": "山里的妖", "end": "入宗"})  # 失败不占这一轮的那一次
    assert events and plan.read_outline(tmp_path, nid, volume=plan.first_volume(tmp_path, nid)) == "这一卷讲主角入山。"


def test_partial_answers_are_enough_when_the_required_ones_are_there(tmp_path):
    svc, nid, _ = make(tmp_path, [FLOW_DONE, CARD_DRAFT, ai_message(plan_reply())])
    scope = volume_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["card"])
    _, events = answer_tool(svc, nid, scope).func(answers={"function": "推动主线"})  # core、idea 可以不答
    assert events and events[0]["data"]["result"]["done"] is True
    assert len(plan.read_cards(tmp_path, nid, volume=plan.first_volume(tmp_path, nid))) == 1


def test_a_flow_that_refuses_the_reply_comes_back_to_the_model_as_text(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    svc.start_flow(nid, "world", ["s1"])
    tool = answer_tool(svc, nid, reply=lambda reply: svc.reply_flow(nid, "world", {"action": "bogus"}))
    text, events = tool.func(answer="玄幻")
    assert text.startswith("没答成") and events == []


def test_chat_gets_a_clear_message_when_it_reads_or_edits_a_planned_chapter(tmp_path):
    svc, nid, fake = make(tmp_path, [])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    ref = f"chapter:{plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task='入席')['id']}"
    edit = {"ref": ref, "new_text": "# 标题\n\n正文", "summary": "写"}
    fake.script[:] = [ai_message("", ("read_content", {"ref": ref}), ("edit_content", edit)), ai_message("好")]
    events = say(svc, nid)
    read_text, edit_text = tool_texts(fake)
    assert "这一章还没写" in read_text and "找不到" not in read_text
    assert "这一章还没写" in edit_text and "start_write_chapter" in edit_text and "找不到" not in edit_text
    assert "changed" not in kinds(events) and changes.read_changes(tmp_path, nid) == []


def test_card_context_lists_planned_chapters_with_task_and_end_state_but_no_ref(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好")])
    vol = plan.first_volume(tmp_path, nid)
    cid = new_card(tmp_path, nid)
    done = plan.add_card_chapter(tmp_path, nid, cid, "开席", "正文", volume=vol)["id"]
    planned = plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="出逃")["id"]
    plan.update_chapter(tmp_path, nid, cid, planned, {"end_state": "进森林"}, volume=vol)
    say(svc, nid, "聊聊卡", scope=f"card:{cid}")
    text = fake.seen[0][-1].content
    assert f"- 第 1 章 开席（chapter:{done}）\n" in text
    assert "- 第 2 章（待写，还没有内容）功能：出逃；章末情形：进森林" in text
    assert f"chapter:{planned}" not in text  # 待写章没有内容可读可改，不给 ref


# ---- 对话（session）和页面范围（page_scope）----


def test_page_scope_decides_the_tools(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    cid = new_card(tmp_path, nid)
    svc.start_flow(nid, "world", ["s1"])  # 世界观停在问题卡上

    def names(page_scope):
        return {t.name for t in chat_tools_module.build_tools(svc.chat._tool_context(nid, page_scope))}

    assert ANSWER in names("world")
    assert ANSWER not in names(f"card:{cid}")  # 同一本书、同一个对话，换到卡页，工具就跟着页面变
    assert "plan_card_chapters" in names(f"card:{cid}") and "plan_card_chapters" not in names("world")


def test_one_session_follows_the_author_across_pages(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("世界观回复"), ai_message("卡页回复")])
    cid = new_card(tmp_path, nid)
    sid = chat_session(svc, nid, "world")
    list(svc.chat.send(nid, sid, "world", "先聊世界观"))
    list(svc.chat.send(nid, sid, f"card:{cid}", "再聊这张卡"))
    assert [m["text"] for m in svc.chat.history(nid, sid)["messages"] if m["role"] == "user"] == [
        "先聊世界观",
        "再聊这张卡",
    ]
    assert "世界观页" in user_message(fake, 0) and "故事卡" in user_message(fake, 1)  # 上下文跟当前页面走


def test_send_checks_the_session_and_the_page_scope_separately(tmp_path):
    svc, nid, _ = make(tmp_path, [])
    sid = chat_session(svc, nid, "world")
    with pytest.raises(NotFound):
        svc.chat.send(nid, "0" * 12, "world", "嗨")
    with pytest.raises(NotFound):
        svc.chat.send(nid, sid, f"card:{fake_id('abc')}", "嗨")
    with pytest.raises(InvalidInput):
        svc.chat.send(nid, sid, "nope", "嗨")


def test_deduce_session_gets_the_deduce_prompt_and_normal_one_does_not(tmp_path):
    svc, nid, fake = make(tmp_path, [ai_message("好"), ai_message("好")])
    assert "这是一次推演" in svc.chat._system_prompt(nid, deduce=True)
    assert "这是一次推演" not in svc.chat._system_prompt(nid)
    list(svc.chat.send(nid, chat_session(svc, nid, "world", deduce=True), "world", "嗨"))
    list(svc.chat.send(nid, chat_session(svc, nid, "world"), "world", "嗨"))
    assert "这是一次推演" in fake.seen[0][0].content and "这是一次推演" not in fake.seen[1][0].content


@pytest.fixture
def skill_lib(tmp_path, monkeypatch):
    """四个格子各一条：10 资料库、11 作者相关（每个对话可读）、09 推演（只有推演对话可读）、05 按开关（谁都不可读）。"""
    lib = tmp_path / "skills_lib"
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "资料条", cell="10_资料库", 正文="资料条的原文")
    write_skill(lib, "作者条", cell="11_作者相关", 正文="作者条的原文")
    write_skill(lib, "推演条", cell="09_推演与节拍表", 正文="推演条的原文")
    write_skill(lib, "开关条", cell="05_写章_按开关", 正文="开关条的原文")
    write_skill(lib, "待审条", cell="10_资料库", 状态="设计线建议待确认", 正文="待审条的原文")
    return lib


def skill_tools(svc, nid, cells):
    return {t.name: t for t in chat_tools_module.build_tools(svc.chat._tool_context(nid, "world", cells))}


def test_read_skill_cells(tmp_path, skill_lib):
    svc, nid, _ = make(tmp_path, [])
    normal = skill_tools(svc, nid, chat_module.SKILL_CELLS)
    deduce = skill_tools(svc, nid, chat_module.DEDUCE_SKILL_CELLS)
    for name in ("资料条", "作者条"):
        text, events = normal["read_skill"].func(name=name)
        assert f"{name}的原文" in text and events == [{"event": "skill_read", "data": {"names": [name]}}]
    for name in ("推演条", "开关条", "不存在"):
        text, events = normal["read_skill"].func(name=name)
        assert "没有这条技巧" in text and events == []
    assert "推演条的原文" in deduce["read_skill"].func(name="推演条")[0]
    assert "没有这条技巧" in deduce["read_skill"].func(name="开关条")[0]
    assert "推演条" not in normal["list_skills"].func()[0] and "推演条" in deduce["list_skills"].func()[0]
    assert "开关条" not in deduce["list_skills"].func()[0]
    assert "read_skill" not in skill_tools(svc, nid, ())  # 没有可查的格子就没有这两个工具


def test_read_skill_honours_the_allowed_statuses(tmp_path, skill_lib, monkeypatch):
    svc, nid, _ = make(tmp_path, [])
    monkeypatch.setenv("SKILL_STATUSES", "用户已定")
    tools = skill_tools(svc, nid, chat_module.SKILL_CELLS)
    assert "没有这条技巧" in tools["read_skill"].func(name="待审条")[0]
    monkeypatch.delenv("SKILL_STATUSES")
    assert "待审条的原文" in skill_tools(svc, nid, chat_module.SKILL_CELLS)["read_skill"].func(name="待审条")[0]


def test_session_kind_decides_which_skill_cells_the_model_can_read(tmp_path, skill_lib):
    call = ("read_skill", {"name": "推演条"})
    svc, nid, fake = make(tmp_path, [ai_message("", call), ai_message("好"), ai_message("", call), ai_message("好")])
    list(svc.chat.send(nid, chat_session(svc, nid, "world"), "world", "查"))
    assert "没有这条技巧" in tool_texts(fake)[0]
    list(svc.chat.send(nid, chat_session(svc, nid, "world", deduce=True), "world", "查"))
    assert "推演条的原文" in tool_texts(fake)[0]


def test_window_replaces_old_read_skill(tmp_path, skill_lib):
    svc, nid, fake = make(
        tmp_path,
        [
            ai_message("", ("read_skill", {"name": "资料条"}), ("list_skills", {})),
            ai_message("第一轮答完"),
            ai_message("第二轮答完"),
        ],
    )
    sid = chat_session(svc, nid, "world")
    list(svc.chat.send(nid, sid, "world", "第一轮"))
    in_turn = [m.content for m in fake.seen[1] if isinstance(m, ToolMessage)]
    assert any("资料条的原文" in c for c in in_turn)  # 本轮内还看得到原文
    list(svc.chat.send(nid, sid, "world", "第二轮"))
    later = [m.content for m in fake.seen[2] if isinstance(m, ToolMessage)]
    assert "（查过技巧「资料条」，原文已省略，需要时再查）" in later and "（看过技巧目录，原文已省略）" in later
    assert not any("资料条的原文" in c for c in later)
    with svc.chat._saver(nid) as saver:  # 记忆里的原消息不变
        found = saver.get_tuple({"configurable": {"thread_id": f"{nid}:chat:{sid}"}})
    stored = [m.content for m in found.checkpoint["channel_values"]["messages"] if isinstance(m, ToolMessage)]
    assert any("资料条的原文" in c for c in stored)


def test_window_leaves_other_tool_messages_and_failed_lookups_alone():
    keep = ToolMessage("改好了", tool_call_id="c1", name="edit_content")
    miss = ToolMessage("没有这条技巧：x", tool_call_id="c2", name="read_skill", artifact=[])
    out = chat_module._window({"messages": [HumanMessage("旧"), keep, miss, HumanMessage("当前")]})
    assert out["llm_input_messages"][1:3] == [keep, miss]


def test_read_skill_shows_up_in_history_as_a_note_without_the_original_text(tmp_path, skill_lib):
    svc, nid, _ = make(tmp_path, [ai_message("", ("read_skill", {"name": "资料条"})), ai_message("讲完了")])
    list(chat_send(svc, nid, "world", "查一下"))
    events = [m for m in chat_history(svc, nid, "world")["messages"] if m["role"] == "event"]
    assert events == [{"role": "event", "event": "skill_read", "data": {"names": ["资料条"]}}]
