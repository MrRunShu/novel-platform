"""用本机真实技巧库（prompts/skills/，被 git 忽略）检查：394 个文件全能解析、每个都有主旨、没有重复 id。

没有这份库、或者里面还是旧格式时跳过：旧库每个文件开头是 --- 包着的 10 个字段，
没有「# 标题」，换成新库（施工草案第 7 轮 22 步骤 8）之后这些检查才会真正跑。跳过只看「库里还有没有旧格式的文件」，
库里一个旧格式文件都没有时，下面的断言（394 个、每个有主旨、id 不重复）就全部照常检查，不放松。
这里只读文件，不建向量索引：绝不往真库目录里写缓存。"""

import pytest

from novel_platform.skills import library

REAL = library.DEFAULT_SKILLS_DIR
EXPECTED = 394


def _is_new_format() -> bool:
    """真库存在、有文件、且没有任何文件还是旧格式（旧格式的文件以「---」包着的 10 个字段开头）。
    不能用「有没有文件能解析」判断：有些旧文件正文里碰巧有「# 标题」和「## 主旨」，也能解析成功。"""
    if not REAL.is_dir():
        return False
    paths = library._paths(REAL)
    return bool(paths) and not any(p.read_text(encoding="utf-8").startswith("---") for p in paths)


pytestmark = pytest.mark.skipif(not _is_new_format(), reason="本机没有真实技巧库，或真库还不是新格式")


@pytest.fixture(scope="module")
def skills():
    return library.load_library(REAL)


def test_every_file_parses_and_there_are_394(skills):
    files = library._paths(REAL)
    assert len(files) == EXPECTED
    for path in files:
        library.parse_skill_file(path, REAL)  # 缺标题、缺主旨会抛 InvalidInput
    assert len(skills) == EXPECTED


def test_every_skill_has_a_title_a_purpose_and_search_text(skills):
    for skill in skills:
        assert skill.name and skill.search_text.strip(), skill.id
        assert "## 主旨" in skill.text, skill.id


def test_ids_are_unique_relative_paths_with_forward_slashes(skills):
    ids = [s.id for s in skills]
    assert len(set(ids)) == len(ids)
    assert all("\\" not in i and i.endswith(".md") for i in ids)
    assert all((REAL / i).is_file() for i in ids)


def test_render_never_leaves_a_heading_above_the_third_level(skills):
    for skill in skills:
        for line in library.render([skill]).splitlines():
            assert not line.startswith(("# ", "## ")), (skill.id, line)
