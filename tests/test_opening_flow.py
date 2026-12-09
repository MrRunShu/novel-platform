"""开书用的真实指导文件：五站和各份设定的写法。"""

import json

import pytest

from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.parsing import parse_guide
from novel_platform.skills import library

REAL_GUIDE = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))


def test_real_guide_has_outline_engine_and_no_twist_step():
    assert [s["id"] for s in REAL_GUIDE["steps"]] == ["core", "cast", "power", "world", "engine"]
    assert [d["name"] for d in REAL_GUIDE["docs"][:2]] == ["大纲", "故事引擎"]
    assert {d["category"] for d in REAL_GUIDE["docs"][:2]} == {"故事基础"}
    core, engine = REAL_GUIDE["steps"][0], REAL_GUIDE["steps"][-1]
    assert (core["title"], core["docs"]) == ("故事核", ["大纲"])
    assert engine["docs"] == ["故事引擎"]


def test_outline_spec_names_the_fixed_line_prefixes_and_leaves_out_title_and_style():
    spec = next(d["spec"] for d in REAL_GUIDE["docs"] if d["name"] == "大纲")
    assert "核心定位：" in spec and "卖点" not in spec
    assert "不写书名" in spec and "基调、文风、叙事视角" in spec


def test_engine_spec_requires_only_the_source_of_payoff():
    spec = next(d["spec"] for d in REAL_GUIDE["docs"] if d["name"] == "故事引擎")
    assert "必须有一节“爽点来源：”" in spec and "自己定" in spec


def test_guide_content_has_plain_text_questions_two_rounds_and_known_skills(monkeypatch):
    if not library.DEFAULT_SKILLS_DIR.is_dir():
        pytest.skip("技巧库不在本机（它在 .gitignore 里）")
    monkeypatch.setenv("SKILLS_DIR", str(library.DEFAULT_SKILLS_DIR))
    for step in REAL_GUIDE["steps"]:
        assert step["questions"] and step["max_rounds"] == 2 and step["skills"]
        for q in step["questions"]:
            assert q["options"] == [] and q["multi"] is False
        assert all(library.get(name) for name in step["skills"]), step["id"]
    core = REAL_GUIDE["steps"][0]
    assert (core["title"], core["intro"]) == ("故事核", "这本书讲什么")
    assert "从哪里开始" not in core["questions"][0]["question"]
    assert [len(s["questions"]) for s in REAL_GUIDE["steps"]] == [2, 2, 1, 3, 1]
    assert "卖点" not in json.dumps(REAL_GUIDE, ensure_ascii=False)
