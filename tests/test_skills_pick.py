import json

import pytest
from conftest import FakeChat, write_skill

from novel_platform.skills.pick import pick_skills


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    write_skill(tmp_path, "技巧甲", 正文="甲的标志文字")
    write_skill(tmp_path, "技巧乙", 题材="悬疑", 正文="乙的标志文字")
    write_skill(tmp_path, "常驻丙", 保底="是", 正文="丙的标志文字")
    return tmp_path


def names_reply(*names):
    return json.dumps({"names": list(names)}, ensure_ascii=False)


def test_pick_returns_chosen_and_always_full_text(lib):
    fake = FakeChat(responses=[names_reply("技巧甲")])
    text = pick_skills(fake, "chapter", "写一场打戏", block="写章", genres=[])
    assert "### 技巧甲" in text and "甲的标志文字" in text
    assert "丙的标志文字" in text
    assert "乙的标志文字" not in text


def test_pick_sends_catalog_with_genre_but_not_always_or_body(lib):
    fake = FakeChat(responses=[names_reply()])
    pick_skills(fake, "chapter", "写一场打戏", block="写章", genres=[])
    user = fake.calls[0][1]
    assert "写一场打戏" in user
    assert "- 技巧乙：技巧乙的说明（题材：悬疑）" in user
    assert "常驻丙" not in user and "甲的标志文字" not in user


def test_pick_drops_names_not_in_directory_and_duplicates(lib):
    fake = FakeChat(responses=[names_reply("不存在", "技巧甲", "技巧甲", "常驻丙")])
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert text.count("### 技巧甲") == 1
    assert text.count("### 常驻丙") == 1  # 保底条目不在目录里，模型点名也不重复放
    assert "不存在" not in text


def test_pick_keeps_at_most_eight(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    all_names = [f"条{i}" for i in range(10)]
    for n in all_names:
        write_skill(tmp_path, n)
    fake = FakeChat(responses=[names_reply(*all_names)])
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert text.count("### ") == 8


def test_pick_retries_once_on_bad_format(lib):
    fake = FakeChat(responses=["不是 JSON", names_reply("技巧甲")])
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert len(fake.calls) == 2
    assert "甲的标志文字" in text
    assert "上次输出不合格" in fake.calls[1][1]


def test_pick_falls_back_to_always_when_model_keeps_failing(lib):
    fake = FakeChat(responses=["坏", "还是坏"])
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert "丙的标志文字" in text and "甲的标志文字" not in text


def test_pick_falls_back_to_always_when_call_raises(lib):
    fake = FakeChat(responses=[])  # 一条预设都没有：调用即抛 RuntimeError，被包成 LLMError
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert text == pick_skills(None, "chapter", "任务", block="写章", genres=[])
    assert "丙的标志文字" in text


def test_pick_without_model_or_empty_directory_does_not_call_model(lib, tmp_path_factory, monkeypatch):
    assert "丙的标志文字" in pick_skills(None, "chapter", "任务", block="写章", genres=[])
    only_always = tmp_path_factory.mktemp("only_always")
    write_skill(only_always, "常驻", 保底="是", 正文="常驻正文")
    monkeypatch.setenv("SKILLS_DIR", str(only_always))
    fake = FakeChat(responses=[])
    assert "常驻正文" in pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert fake.calls == []


def test_pick_with_empty_library_returns_empty_and_no_call(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path_factory.mktemp("empty")))
    fake = FakeChat(responses=[])
    assert pick_skills(fake, "chapter", "任务", block="写章", genres=[]) == ""
    assert fake.calls == []


def test_pick_respects_status_switch(lib, monkeypatch):
    write_skill(lib, "待看条", 状态="待用户看", 正文="待看的标志文字")
    monkeypatch.setenv("SKILL_STATUSES", "用户已定")
    fake = FakeChat(responses=[names_reply("技巧甲", "待看条")])
    text = pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert "甲的标志文字" in text and "待看的标志文字" not in text


def test_always_text_is_the_one_place_that_decides_what_an_always_skill_sends(lib):
    from novel_platform.skills import library
    from novel_platform.skills.pick import always_text

    text = always_text(library.get("常驻丙"))
    assert text.startswith("### 常驻丙") and "丙的标志文字" in text
    assert always_text(library.get("常驻丙")) in pick_skills(None, "chapter", "任务", block="写章", genres=[])


def test_skill_section_returns_the_named_skill_or_nothing(lib):
    from novel_platform.skills.pick import skill_section

    assert "### 技巧甲" in skill_section("技巧甲") and "甲的标志文字" in skill_section("技巧甲")
    assert skill_section("不存在") == ""


def test_pick_tells_the_model_the_book_genres_first(lib):
    fake = FakeChat(responses=[names_reply()])
    pick_skills(fake, "chapter", "写一场打戏", block="写章", genres=["悬疑", "升级流"])
    user = fake.calls[0][1]
    assert "这本书的题材：悬疑、升级流" in user
    assert user.index("这本书的题材") < user.index("写一场打戏")


def test_pick_says_genre_undecided_when_the_book_has_none(lib):
    fake = FakeChat(responses=[names_reply()])
    pick_skills(fake, "chapter", "任务", block="写章", genres=[])
    assert "这本书的题材：未定" in fake.calls[0][1]
