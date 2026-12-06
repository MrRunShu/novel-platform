"""用本机真实技巧库（prompts/skills/，被 git 忽略）检查：没有这份库的机器上跳过。"""

import json

import pytest

from novel_platform.skills import library

REAL = library.DEFAULT_SKILLS_DIR
pytestmark = pytest.mark.skipif(not REAL.is_dir(), reason="本机没有真实技巧库")

ALL = frozenset(library.STATUSES)


@pytest.fixture(scope="module")
def skills():
    return library.load_library(REAL)


def test_every_file_has_exactly_the_ten_header_keys_and_loads():
    files = sorted(REAL.rglob("*.md"))
    assert len(files) == 476
    for path in files:
        library.parse_skill_file(path)  # 缺字段、多字段、取值不合法都会抛 InvalidInput
    assert len(library.load_library(REAL)) == 476


def test_every_skill_has_usage_and_no_source_or_note_field(skills):
    for skill in skills:
        assert skill.usage, skill.name
    for path in REAL.rglob("*.md"):
        header = path.read_text(encoding="utf-8").split("---")[1]
        assert "来源:" not in header and "备注:" not in header, path


def test_real_library_has_always_skills_and_every_directory_is_nonempty(monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(REAL))
    always_total = 0
    for stage in ("book", "volume", "card", "chapter"):
        listed, always = library.directory_for(stage, statuses=ALL)
        assert listed, stage
        always_total += len(always)
    assert always_total >= 1


def test_every_switch_entry_name_exists_in_real_library(skills):
    table = json.loads((library.PROMPTS_DIR / "skill_switches.json").read_text(encoding="utf-8"))
    by_name = {s.name: s for s in skills}
    assert len(table["A"]) == 33
    for group in ("A", "B"):
        for switch, entries in table[group].items():
            for entry in entries:
                assert entry in by_name, (switch, entry)
                assert by_name[entry].cell == library.SWITCHED_CELL, entry
