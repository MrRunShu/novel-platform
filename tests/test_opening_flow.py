"""开书流程的补完部分：真实指导文件的五站（核心与卖点、角色、金手指、世界观、故事引擎）、题材块、起草前挑技巧。模型是假的。"""

import json

import pytest
from conftest import write_skill
from test_service_flow import ANSWER_OUTLINE, DONE, OUTLINE, REAL_GUIDE, make, vol_scope
from test_worldbuild_extras import book, run_step

from novel_platform.llm.pitch import PITCH_LINE, POSITIONING_LINE
from novel_platform.skills.switches import read_genres_whitelist
from novel_platform.storage import docs, novels, state

OUTLINE_DOC = f"【大纲】\n预计篇幅：200 万字\n{PITCH_LINE}末世里开商店的少年\n{POSITIONING_LINE}末世经营流"
ENGINE_DOC = "【故事引擎】\n爽点来源：经营升级\n基调与文风：轻松吐槽"


def with_genres(*words):
    return OUTLINE_DOC + "\n【题材】\n" + json.dumps(list(words), ensure_ascii=False)


def names_reply(*names):
    return json.dumps({"names": list(names)}, ensure_ascii=False)


# ---- 真指导文件的形状 ----


def test_real_guide_has_outline_engine_and_no_twist_step():
    assert [s["id"] for s in REAL_GUIDE["steps"]] == ["core", "cast", "power", "world", "engine"]
    assert [d["name"] for d in REAL_GUIDE["docs"][:2]] == ["大纲", "故事引擎"]
    assert {d["category"] for d in REAL_GUIDE["docs"][:2]} == {"故事基础"}
    core, engine = REAL_GUIDE["steps"][0], REAL_GUIDE["steps"][-1]
    assert (core["title"], core["docs"]) == ("故事核与卖点", ["大纲"])
    assert [q["id"] for q in core["questions"]] == ["idea", "genre"]
    assert (engine["docs"], engine["required"], len(engine["questions"])) == (["故事引擎"], ["idea"], 1)


def test_outline_spec_names_the_fixed_pitch_lines_and_leaves_out_title_and_style():
    spec = next(d["spec"] for d in REAL_GUIDE["docs"] if d["name"] == "大纲")
    assert PITCH_LINE in spec and POSITIONING_LINE in spec
    assert "不写书名" in spec and "基调、文风、叙事视角" in spec


def test_engine_spec_requires_only_the_source_of_payoff():
    spec = next(d["spec"] for d in REAL_GUIDE["docs"] if d["name"] == "故事引擎")
    assert "必须有一节“爽点来源：”" in spec and "自己定" in spec


def test_draft_prompt_lists_every_genre_in_the_whitelist():
    from novel_platform.llm.client import load_prompt

    prompt = load_prompt("worldbuild_draft")
    assert all(word in prompt for word in read_genres_whitelist())
    assert "【题材】" in prompt and "故事引擎" in prompt


# ---- 第 1 站：大纲和题材 ----


def test_core_step_writes_the_outline_and_sets_genres_from_the_block(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, with_genres("悬疑", "升级流")])
    done = run_step(svc, nid, "core")
    assert done["done"] and len(done["results"]) == 1
    assert PITCH_LINE in docs.find_by_name(tmp_path, nid, "大纲", svc.categories)["text"]
    assert novels.get_meta(tmp_path, nid)["genres"] == ["悬疑", "升级流"]
    assert state.world_done(tmp_path, nid) == ["core"]
    assert state.pitch_step(tmp_path, nid) == "point"  # 接着该作者挑卖点和书名


def test_words_outside_the_whitelist_and_beyond_three_are_dropped(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, with_genres("悬疑", "不存在的词", "悬疑", "言情", "都市", "玄幻")])
    run_step(svc, nid, "core")
    assert novels.get_meta(tmp_path, nid)["genres"] == ["悬疑", "言情", "都市"]


@pytest.mark.parametrize("bad", ['["没有这个词"]', "[]", "不是 JSON"])
def test_a_useless_genre_block_keeps_the_old_genres_and_does_not_block_the_step(tmp_path, bad):
    svc, nid, _ = book(tmp_path, [DONE, OUTLINE_DOC + "\n【题材】\n" + bad])
    novels.set_genres(tmp_path, nid, ["恐怖"])
    done = run_step(svc, nid, "core")
    assert done["done"] and novels.get_meta(tmp_path, nid)["genres"] == ["恐怖"]


def test_a_core_reply_without_the_genre_block_still_writes_the_outline(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, OUTLINE_DOC])
    assert run_step(svc, nid, "core")["done"]
    assert novels.get_meta(tmp_path, nid)["genres"] == []


# ---- 第 5 站：故事引擎 ----


def test_engine_step_writes_the_engine_doc_and_marks_the_step_done(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, ENGINE_DOC])
    done = run_step(svc, nid, "engine")
    assert done["done"]
    assert docs.find_by_name(tmp_path, nid, "故事引擎", svc.categories)["text"].startswith("爽点来源：经营升级")
    assert state.world_done(tmp_path, nid) == ["engine"]


def test_engine_reply_without_the_engine_file_is_asked_again(tmp_path):
    svc, nid, fake = book(tmp_path, [DONE, "【大纲】\n写错了文件", ENGINE_DOC])
    assert run_step(svc, nid, "engine")["done"] and len(fake.calls) == 3


# ---- 起草前挑技巧（补完站、卷纲） ----


def small_library(tmp_path, monkeypatch, layer):
    lib = tmp_path / "skills"
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    write_skill(lib, "技巧甲", 层=layer, 正文="甲的标志文字")
    write_skill(lib, "技巧乙", 层=layer, 正文="乙的标志文字")


def test_world_draft_input_carries_the_picked_skills(tmp_path, monkeypatch):
    small_library(tmp_path / "lib", monkeypatch, "全书")
    svc, nid, fake = book(tmp_path / "b", [DONE, names_reply("技巧甲"), ENGINE_DOC])
    assert run_step(svc, nid, "engine")["done"]
    pick_user, draft_user = fake.calls[1][1], fake.calls[2][1]
    assert "- 技巧乙：技巧乙的说明" in pick_user
    assert "## 可用的写作技巧" in draft_user and "甲的标志文字" in draft_user and "乙的标志文字" not in draft_user


def test_the_world_step_pick_call_carries_the_book_genres(tmp_path, monkeypatch):
    small_library(tmp_path / "lib", monkeypatch, "全书")
    svc, nid, fake = book(tmp_path / "b", [DONE, names_reply(), ENGINE_DOC])
    novels.set_genres(tmp_path / "b", nid, ["悬疑"])
    run_step(svc, nid, "engine")
    assert "这本书的题材：悬疑" in fake.calls[1][1]


def test_world_draft_input_has_no_skills_section_and_no_extra_call_when_the_library_is_empty(tmp_path):
    svc, nid, fake = book(tmp_path, [DONE, ENGINE_DOC])
    run_step(svc, nid, "engine")
    assert len(fake.calls) == 2 and "## 可用的写作技巧" not in fake.calls[1][1]


def test_every_world_step_gets_skills_the_same_way(tmp_path, monkeypatch):
    small_library(tmp_path / "lib", monkeypatch, "全书")
    svc, nid, fake = book(tmp_path / "b", [DONE, names_reply("技巧乙"), with_genres("悬疑")])
    run_step(svc, nid, "core")
    assert "乙的标志文字" in fake.calls[2][1]


def test_outline_draft_input_carries_volume_layer_skills(tmp_path, monkeypatch):
    small_library(tmp_path / "lib", monkeypatch, "卷")
    svc, nid, fake = make(tmp_path / "b", [DONE, names_reply("技巧甲"), OUTLINE], guide=REAL_GUIDE)
    scope = vol_scope(tmp_path / "b", nid)
    svc.start_flow(nid, scope, ["outline"])
    svc.reply_flow(nid, scope, ANSWER_OUTLINE)
    assert "## 可用的写作技巧" in fake.calls[2][1] and "甲的标志文字" in fake.calls[2][1]


def test_outline_draft_input_has_no_skills_section_when_the_library_is_empty(tmp_path):
    svc, nid, fake = make(tmp_path, [DONE, OUTLINE], guide=REAL_GUIDE)
    scope = vol_scope(tmp_path, nid)
    svc.start_flow(nid, scope, ["outline"])
    svc.reply_flow(nid, scope, ANSWER_OUTLINE)
    assert len(fake.calls) == 2 and "## 可用的写作技巧" not in fake.calls[1][1]
