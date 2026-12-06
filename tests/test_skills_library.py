import logging

import pytest
from conftest import write_skill

from novel_platform.errors import InvalidInput
from novel_platform.skills import library

ALL = frozenset(library.STATUSES)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """6 条小技巧：覆盖层、格子、保底、题材、状态的各种组合。"""
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    write_skill(tmp_path, "全书条", cell="01_故事引擎", 层="全书、卷")
    write_skill(tmp_path, "卡条", cell="04_卡规划", 层="卡")
    write_skill(tmp_path, "章条", cell="06_写章_通用", 层="章")
    write_skill(tmp_path, "开关条", cell="05_写章_按开关", 层="章", 保底="是")
    write_skill(tmp_path, "审核条", cell="08_审核", 层="全书、卷、卡、章")
    write_skill(tmp_path, "保底条", cell="07_常驻规则", 层="全书、卷、卡、章", 保底="是")
    return tmp_path


def names(skills):
    return [s.name for s in skills]


def test_parse_skill_file_reads_all_fields(lib):
    skill = library.parse_skill_file(lib / "01_故事引擎" / "全书条.md")
    assert skill.name == "全书条"
    assert skill.cell == "01_故事引擎"
    assert skill.layers == ("全书", "卷")
    assert skill.always is False
    assert skill.usage == "全书条的用法"
    assert skill.body == "## 做法\n全书条的正文"


def test_parse_skill_file_missing_field_raises_with_path(tmp_path):
    path = write_skill(tmp_path, "缺字段")
    path.write_text(path.read_text(encoding="utf-8").replace("题材: 通用\n", ""), encoding="utf-8")
    with pytest.raises(InvalidInput) as exc:
        library.parse_skill_file(path)
    assert "题材" in str(exc.value) and str(path) in str(exc.value)


def test_parse_skill_file_rejects_line_without_key_and_unknown_key(tmp_path):
    path = write_skill(tmp_path, "坏头")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("轴: 无\n", "一整行没有冒号的话\n"), encoding="utf-8")
    with pytest.raises(InvalidInput):
        library.parse_skill_file(path)
    path.write_text(text.replace("轴: 无\n", "轴: 无\n来源: 某视频\n"), encoding="utf-8")
    with pytest.raises(InvalidInput):
        library.parse_skill_file(path)


def test_parse_skill_file_rejects_bad_values(tmp_path):
    for old, new in (("层: 章", "层: 篇"), ("保底: 否", "保底: 也许"), ("状态: 用户已定", "状态: 乱写")):
        path = write_skill(tmp_path, "坏值")
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        with pytest.raises(InvalidInput):
            library.parse_skill_file(path)


def test_load_library_missing_and_empty_dir(tmp_path):
    assert library.load_library(tmp_path / "不存在") == []
    assert library.load_library(tmp_path) == []


def test_load_library_skips_broken_file_and_logs_its_path(lib, caplog):
    broken = lib / "06_写章_通用" / "坏文件.md"
    broken.write_text("没有字段头的文字\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        loaded = library.load_library(lib)
    assert len(loaded) == 6
    assert str(broken) in caplog.text


def test_directory_for_filters_by_layer(lib):
    listed, _ = library.directory_for("card", statuses=ALL)
    assert names(listed) == ["卡条"]
    listed, _ = library.directory_for("chapter", statuses=ALL)
    assert names(listed) == ["章条"]
    listed, _ = library.directory_for("book", statuses=ALL)
    assert names(listed) == ["全书条"]
    listed, _ = library.directory_for("volume", statuses=ALL)
    assert names(listed) == ["全书条"]


def test_directory_for_never_lists_switch_review_or_author_cells(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    for cell in ("05_写章_按开关", "08_审核", "11_作者相关"):
        write_skill(tmp_path, cell, cell=cell, 层="全书、卷、卡、章")
    for stage in ("book", "volume", "card", "chapter"):
        listed, always = library.directory_for(stage, statuses=ALL)
        assert listed == [] and always == []


def test_directory_for_cells_09_and_10_only_in_book_stage(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    for cell in ("09_推演与节拍表", "10_资料库"):
        write_skill(tmp_path, f"{cell}全书", cell=cell, 层="全书、卷、卡、章")
        write_skill(tmp_path, f"{cell}章", cell=cell, 层="章")
    listed, _ = library.directory_for("book", statuses=ALL)
    assert sorted(names(listed)) == ["09_推演与节拍表全书", "10_资料库全书"]
    for stage in ("volume", "card", "chapter"):
        assert library.directory_for(stage, statuses=ALL) == ([], [])


def test_directory_for_puts_always_skills_in_full_text_list_not_directory(lib):
    listed, always = library.directory_for("chapter", statuses=ALL)
    assert names(always) == ["保底条"]
    assert "保底条" not in names(listed)


def test_directory_for_always_skill_with_specific_genre_goes_to_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    write_skill(tmp_path, "悬疑保底", 保底="是", 题材="悬疑")
    write_skill(tmp_path, "通用保底", 保底="是", 题材="通用（悬疑尤其要查）")
    listed, always = library.directory_for("chapter", statuses=ALL)
    assert names(listed) == ["悬疑保底"]
    assert names(always) == ["通用保底"]


def test_directory_for_filters_by_status(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    write_skill(tmp_path, "已定", 状态="用户已定")
    write_skill(tmp_path, "待看", 状态="待用户看")
    listed, _ = library.directory_for("chapter", statuses=frozenset({"用户已定"}))
    assert names(listed) == ["已定"]


def test_directory_for_unknown_stage_raises(lib):
    with pytest.raises(InvalidInput):
        library.directory_for("别的", statuses=ALL)


def test_allowed_statuses_reads_env(monkeypatch):
    assert library.allowed_statuses() == ALL
    monkeypatch.setenv("SKILL_STATUSES", "用户已定, 待用户看")
    assert library.allowed_statuses() == {"用户已定", "待用户看"}


def test_allowed_statuses_ignores_unknown_ones_and_logs(monkeypatch, caplog):
    monkeypatch.setenv("SKILL_STATUSES", "用户已定,乱写")
    assert library.allowed_statuses() == {"用户已定"}
    assert "乱写" in caplog.text
    monkeypatch.setenv("SKILL_STATUSES", "乱写")
    assert library.allowed_statuses() == ALL  # 全都不认识就三种全开


def test_get_returns_skill_by_name_or_none(lib):
    assert library.get("卡条").cell == "04_卡规划"
    assert library.get("没有这条") is None


def test_render_and_catalog_line(lib):
    skill = library.get("卡条")
    assert library.render([skill]) == "### 卡条\n卡条的用法\n\n## 做法\n卡条的正文"
    assert library.catalog_line(skill) == "- 卡条：卡条的说明（题材：通用）"


def test_library_cache_rereads_after_a_file_changes_or_is_added(tmp_path):
    write_skill(tmp_path, "条一", 正文="旧内容")
    assert library.load_library(tmp_path)[0].body.endswith("旧内容")
    write_skill(tmp_path, "条一", 正文="新内容，字数不同")
    assert library.load_library(tmp_path)[0].body.endswith("新内容，字数不同")
    write_skill(tmp_path, "条二")
    assert [s.name for s in library.load_library(tmp_path)] == ["条一", "条二"]
