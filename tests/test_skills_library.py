"""技巧库 skills/library.py：读新格式文件（# 标题 / ## 主旨 / ## 技巧 / ### 小标题）、id、渲染、缓存。"""

import logging

import pytest
from conftest import write_skill

from novel_platform.errors import InvalidInput
from novel_platform.skills import library


def test_parse_skill_file_reads_title_purpose_and_search_text(tmp_path):
    path = write_skill(
        tmp_path,
        "用读者预知堆期待感",
        purpose="让读者先知道后面要发生什么。",
        tips=[("先说结果再写过程", "做法甲", "适用：不对，这是适用的内容"), ("埋一个倒计时", "做法乙", "写紧张的戏")],
    )
    skill = library.parse_skill_file(path, tmp_path)
    assert skill.name == "用读者预知堆期待感"
    assert skill.id == "01_测试/用读者预知堆期待感.md"
    assert skill.text == path.read_text(encoding="utf-8").strip()
    # 被向量化的文字：标题、主旨、各个小标题、「- 适用：」行；「做法」不在里面（太长，会把检索带偏）
    assert "用读者预知堆期待感" in skill.search_text
    assert "让读者先知道后面要发生什么。" in skill.search_text
    assert "先说结果再写过程" in skill.search_text and "埋一个倒计时" in skill.search_text
    assert "- 适用：写紧张的戏" in skill.search_text
    assert "做法甲" not in skill.search_text and "做法乙" not in skill.search_text


def test_parse_skill_file_without_title_raises_with_path(tmp_path):
    path = tmp_path / "没标题.md"
    path.write_text("## 主旨\n有主旨没标题\n", encoding="utf-8")
    with pytest.raises(InvalidInput) as exc:
        library.parse_skill_file(path, tmp_path)
    assert "标题" in str(exc.value) and str(path) in str(exc.value)


@pytest.mark.parametrize("body", ["# 标题\n\n## 技巧\n### 小标题\n", "# 标题\n\n## 主旨\n\n## 技巧\n"])
def test_parse_skill_file_without_purpose_or_with_empty_purpose_raises_with_path(tmp_path, body):
    path = tmp_path / "缺主旨.md"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(InvalidInput) as exc:
        library.parse_skill_file(path, tmp_path)
    assert "主旨" in str(exc.value) and str(path) in str(exc.value)


def test_parse_skill_file_without_tips_still_loads_with_title_and_purpose_only(tmp_path):
    path = tmp_path / "没有小标题.md"
    path.write_text("# 附录\n\n## 主旨\n只有一段话\n", encoding="utf-8")
    assert library.parse_skill_file(path, tmp_path).search_text == "附录\n只有一段话"


def test_load_library_skips_a_bad_file_with_a_warning_and_keeps_the_rest(tmp_path, caplog):
    write_skill(tmp_path, "好条")
    (tmp_path / "坏条.md").write_text("没有任何标题\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        got = library.load_library(tmp_path)
    assert [s.name for s in got] == ["好条"]
    assert any("坏条.md" in r.getMessage() for r in caplog.records)


def test_load_library_missing_directory_is_empty(tmp_path):
    assert library.load_library(tmp_path / "不存在") == []


def test_load_library_ignores_dot_files_and_non_markdown(tmp_path):
    write_skill(tmp_path, "好条")
    (tmp_path / ".编辑器临时.md").write_text("# 临时\n\n## 主旨\n不该读\n", encoding="utf-8")
    (tmp_path / "说明.txt").write_text("# 文本\n\n## 主旨\n不该读\n", encoding="utf-8")
    (tmp_path / ".index.npz").write_bytes(b"cache")
    assert [s.name for s in library.load_library(tmp_path)] == ["好条"]


def test_ids_use_forward_slash_and_equal_the_relative_path(tmp_path):
    write_skill(tmp_path, "甲", folder="来源甲/03_节奏")
    write_skill(tmp_path, "乙", folder="来源乙")
    got = {s.name: s.id for s in library.load_library(tmp_path)}
    assert got == {"甲": "来源甲/03_节奏/甲.md", "乙": "来源乙/乙.md"}
    assert all("\\" not in i and "/" in i for i in got.values())


def test_titles_may_repeat_but_ids_stay_unique(tmp_path):
    write_skill(tmp_path, "同名", folder="来源甲")
    write_skill(tmp_path, "同名", folder="来源乙")
    got = library.load_library(tmp_path)
    assert [s.name for s in got] == ["同名", "同名"] and len({s.id for s in got}) == 2


def test_render_lowers_every_heading_two_levels(tmp_path):
    first = write_skill(tmp_path, "甲", purpose="甲的主旨", tips=[("甲的小标题", "做", "用")])
    skill = library.parse_skill_file(first, tmp_path)
    lines = library.render([skill]).splitlines()
    assert lines[0] == "### 甲"
    assert "#### 主旨" in lines and "##### 甲的小标题" in lines
    heading = [line for line in lines if line.startswith("#")]
    assert all(line.startswith("###") for line in heading)  # 没有以「# 」「## 」开头的行
    assert not any(line.startswith(("# ", "## ")) for line in lines)


def test_render_joins_files_in_order_and_empty_is_empty_string(tmp_path):
    write_skill(tmp_path, "一号")
    write_skill(tmp_path, "二号")
    skills = library.load_library(tmp_path)  # 按文件路径排序
    text = library.render(skills)
    assert text.index("### 一号") < text.index("### 二号")
    assert library.render([]) == ""


def test_load_library_is_cached_until_a_file_changes(tmp_path, monkeypatch):
    write_skill(tmp_path, "甲")
    parsed = []
    real = library.parse_skill_file
    monkeypatch.setattr(library, "parse_skill_file", lambda path, root: parsed.append(path) or real(path, root))
    assert len(library.load_library(tmp_path)) == 1 and len(parsed) == 1
    assert len(library.load_library(tmp_path)) == 1 and len(parsed) == 1  # 没变：不重读
    write_skill(tmp_path, "乙")
    assert len(library.load_library(tmp_path)) == 2 and len(parsed) == 3  # 加了文件：整个重读
    write_skill(tmp_path, "甲", purpose="改过的主旨，字数也变了")
    assert [s for s in library.load_library(tmp_path) if s.name == "甲"][0].text.count("改过的主旨") == 1


def test_load_library_returns_a_copy_so_callers_cannot_damage_the_cache(tmp_path):
    write_skill(tmp_path, "甲")
    library.load_library(tmp_path).clear()
    assert len(library.load_library(tmp_path)) == 1


def test_stamp_changes_when_files_are_added_or_changed_and_is_zero_for_a_missing_directory(tmp_path):
    assert library.stamp(tmp_path / "不存在") == (0, 0, 0)
    write_skill(tmp_path, "甲")
    before = library.stamp(tmp_path)
    write_skill(tmp_path, "乙")
    assert library.stamp(tmp_path) != before


def test_skills_dir_reads_the_environment_each_time(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    assert library.skills_dir() == tmp_path
    monkeypatch.delenv("SKILLS_DIR")
    assert library.skills_dir() == library.DEFAULT_SKILLS_DIR
