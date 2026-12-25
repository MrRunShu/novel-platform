"""聊整卷、聊故事卡：提示词和材料、整卷页的基调和涉及的线。用脚本化的假模型驱动真实的聊天流程。"""

import builders
import pytest
from conftest import (
    PLAN_GUIDE,
    FakeToolChat,
    ai_message,
    chat_send,
    usable_tools,
    write_skill,
)
from fake_models import FakeModels

from novel_platform.llm.client import PROMPTS_DIR, load_prompt
from novel_platform.llm.parsing import parse_guide
from novel_platform.service import Service
from novel_platform.storage import docs, lines, refs, volumestore

GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
OUTLINE = "## 这一卷讲什么\n熬过试用期\n\n## 主线\n- 大厅：领手册\n- 档案室：翻记录"
CARD = "# 入职第一夜\n\n## 核心\n手册多出三页\n\n## 故事介绍\n他照着多出来的那页走。"


def make(tmp_path, script=()):
    fake = FakeToolChat(script=list(script))
    svc = Service(tmp_path, FakeModels(lambda: fake), GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("")
    return svc, nid, builders.volume(tmp_path, nid), fake


def write_setting(svc, nid, name, text):
    found = docs.find_by_name(svc.root, nid, name, svc.categories)
    docs.write_doc(svc.root, nid, found["id"], text)
    return refs.make_ref(found["kind"], found["id"])


def add_card(svc, nid, volume=None) -> str:
    """一张卡，返回它的页面范围。不给卷就不属于任何卷。"""
    return f"card:{builders.card(svc.root, nid, volume, CARD)}"


def tools_of(svc, nid, scope):
    context = svc.chat._tool_context(nid, scope, svc.chat._mode(nid, scope))
    return {t.name: t for t in usable_tools(context)}


def system_of(svc, nid, fake, scope, **kwargs):
    fake.script.append(ai_message("好"))
    list(chat_send(svc, nid, scope, "聊聊", **kwargs))
    return fake.seen[-1][0].content


def said_of(fake) -> str:
    """最近一次请求里最后一条作者消息：材料和目录随它带，不在系统提示里。"""
    return [m.content for m in fake.seen[-1] if m.type == "human"][-1]


# ---- 提示词、材料、技巧、工具 ----


def test_the_volume_page_gets_its_prompt_and_material(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    outline_ref = write_setting(svc, nid, "大纲", "大纲正文在这里")
    write_setting(svc, nid, "故事引擎", "爽点来源：翻盘")
    volumestore.write_outline(svc.root, nid, volume, OUTLINE)
    system = system_of(svc, nid, fake, f"volume:{volume}")
    said = said_of(fake)
    assert load_prompt("chat_volume").strip() in system and "现在在聊故事卡" not in system
    for part in ("大纲正文在这里", "爽点来源：翻盘", outline_ref, "- 大厅：领手册", f"outline:{volume}"):
        assert part in said and part not in system
    assert PLAN_GUIDE["targets"][0]["spec"] in said and f"#/n/{nid}/card/new?volume={volume}" in said
    people_doc = docs.find_by_name(svc.root, nid, "未分配", svc.categories)
    assert f"- 未分配（faction:{people_doc['id']}）" in said


def test_the_card_page_gets_the_card_prompt_with_the_whole_volume_outline(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    write_setting(svc, nid, "大纲", "大纲正文在这里")
    volumestore.write_outline(svc.root, nid, volume, OUTLINE)
    scope = add_card(svc, nid, volume)
    system = system_of(svc, nid, fake, scope)
    said = said_of(fake)
    assert load_prompt("chat_card").strip() in system and "现在在聊这一卷" not in system
    assert "大纲正文在这里" in said and "- 档案室：翻记录" in said
    assert "卷纲各节的写法" not in said
    assert "plan_card_chapters" in tools_of(svc, nid, scope)


def test_the_volume_and_card_pages_search_the_same_skill_library(tmp_path, tmp_path_factory, monkeypatch):
    library = tmp_path_factory.mktemp("skills")
    write_skill(library, "卷的技巧", purpose="卷的主旨")
    write_skill(library, "卡的技巧", purpose="卡的主旨")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, volume, fake = make(tmp_path)
    scope = f"volume:{volume}"
    on_volume = tools_of(svc, nid, scope)["find_skills"].func(query="卷的主旨")[0]
    on_card = tools_of(svc, nid, add_card(svc, nid))["find_skills"].func(query="卡的主旨")[0]
    assert "### 卷的技巧" in on_volume and "### 卡的技巧" in on_volume  # 不再按页面分格子：库里有就搜得到
    assert on_card.index("### 卡的技巧") < on_card.index("### 卷的技巧")  # 搜的话题不同，排序跟着变


def edit_outline(volume, text, summary="写卷纲"):
    return ai_message("", ("edit_content", {"ref": f"outline:{volume}", "new_text": text, "summary": summary}))


FIRST_SECTION = "## 这一卷讲什么\n熬过试用期"  # 空卷纲不能直接 edit_content：先有一版没写主线几步的


# ---- 整卷页的基调和涉及的线 ----


def test_the_volume_page_sees_and_writes_the_tone_and_the_volume_lines(tmp_path):
    svc, nid, volume, fake = make(tmp_path)
    debt = lines.create_line(svc.root, nid, "欠债", role="逼着主角接活")
    maybe = lines.create_line(svc.root, nid, "还没认的线", state="pending")
    ref = refs.make_ref(refs.LINE, debt["id"])
    scope = f"volume:{volume}"
    system_of(svc, nid, fake, scope)
    assert "本卷基调" in said_of(fake)

    fake.script += [ai_message("", ("set_volume_notes", {"tone": "紧、闷", "line_refs": [ref]})), ai_message("记了")]
    events = list(chat_send(svc, nid, scope, "就这个基调"))
    assert volumestore.read_volume_console(svc.root, nid, volume) == {
        "idea": "",
        "tone": "紧、闷",
        "line_ids": [debt["id"]],
    }
    row = next(e["data"] for e in events if e["event"] == "book_changed")  # 这一行没有撤销
    assert row == {"verb": "已改", "what": "本卷基调「紧、闷」；本卷涉及的线加上欠债"}
    system_of(svc, nid, fake, scope)
    said = said_of(fake)  # 材料变了，这一轮重新带上
    assert "紧、闷" in said and f"- 欠债（{ref}）" in said

    tool = tools_of(svc, nid, scope)["set_volume_notes"]
    refused = tool.func(tone="热血")
    assert "基调没改" in refused[0] and refused[1] == []
    assert volumestore.read_volume_console(svc.root, nid, volume)["tone"] == "紧、闷"
    assert "没改成" in tool.func(line_refs=[refs.make_ref(refs.LINE, maybe["id"])])[0]
    tool.func(tone="热血", replace_tone=True)
    assert volumestore.read_volume_console(svc.root, nid, volume)["tone"] == "热血"


def test_only_the_volume_page_can_write_the_volume_notes(tmp_path):
    svc, nid, volume, _ = make(tmp_path)
    assert "set_volume_notes" in tools_of(svc, nid, f"volume:{volume}")
    assert "set_volume_notes" not in tools_of(svc, nid, add_card(svc, nid))
    assert "set_volume_notes" not in tools_of(svc, nid, "world")


# ---- 整卷、故事卡带着写作技巧聊（世界观页先想后答，见 test_chat_thinking.py）----


@pytest.mark.parametrize("page", ["volume", "card"])
def test_the_volume_and_card_chats_explain_that_skills_come_with_each_turn_and_keep_them_out_of_the_system_prompt(
    tmp_path, tmp_path_factory, monkeypatch, page
):
    library = tmp_path_factory.mktemp("skills")
    write_skill(library, "卷的技巧", purpose="卷的主旨")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, volume, fake = make(tmp_path)
    scope = f"volume:{volume}" if page == "volume" else add_card(svc, nid)
    system = system_of(svc, nid, fake, scope)
    assert load_prompt("chat_skills").strip() in system  # 说明每轮会附技巧、怎么再搜
    assert "卷的主旨" not in system and "卷的技巧" not in system  # 技巧全文不在系统提示里，也没有「常备」
    assert "卷的主旨" in said_of(fake)  # 作者这一轮的消息里有（只在这次调用里，见 test_chat_pick.py）
    assert "find_skills" in set(tools_of(svc, nid, scope))


def test_the_world_page_system_prompt_carries_no_skills(tmp_path, tmp_path_factory, monkeypatch):
    library = tmp_path_factory.mktemp("skills")
    write_skill(library, "卷保底", purpose="卷保底的原文")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    svc, nid, volume, _ = make(tmp_path)
    volumestore.write_outline(svc.root, nid, volume, OUTLINE)  # 开书结束，世界观页是普通聊天
    system = svc.chat._system_prompt(nid, svc.chat._mode(nid, "world"))
    assert system == load_prompt("chat_world")
