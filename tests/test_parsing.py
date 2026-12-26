"""解析：卷纲草稿和 parse_plan_guide（指导文件，坏了抛 InvalidInput）。

只测 parsing.py，不依赖别的模块：
  python -m pytest tests/test_parsing.py -q
坏输入都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import json
from pathlib import Path

import pytest

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.parsing import (
    parse_outline_draft,
    parse_plan_guide,
)

# ---- parse_plan_guide ----

PLAN_GUIDE_PATH = Path(__file__).resolve().parents[1] / "src" / "novel_platform" / "prompts" / "plan_guide.json"


def make_plan_guide():
    def target(tid):
        return {"id": tid, "title": tid, "spec": "说明"}

    return {"targets": [target("outline"), target("chapter")]}


def plan_text(mutate=None):
    data = make_plan_guide()
    if mutate:
        mutate(data)
    return json.dumps(data, ensure_ascii=False)


def test_plan_guide_real_file_passes():
    guide = parse_plan_guide(PLAN_GUIDE_PATH.read_text(encoding="utf-8"))
    assert sorted(t["id"] for t in guide["targets"]) == ["chapter", "outline"]


def _set_target(i, **kv):
    return lambda d: d["targets"][i].update(kv)


def _targets(*ids):
    def mutate(d):
        base = d["targets"][0]
        d["targets"] = [{**base, "id": i} for i in ids]

    return mutate


PLAN_BAD = {
    "not_json": "{",
    "missing_outline": plan_text(_targets("chapter")),
    "missing_chapter": plan_text(_targets("outline")),
    "duplicate_chapter": plan_text(_targets("outline", "chapter", "chapter")),
    "old_card_target_is_rejected": plan_text(_targets("outline", "chapter", "card")),
    "third_id": plan_text(_targets("outline", "chapter", "extra")),
    "wrong_ids": plan_text(_targets("outline", "other")),
    "no_targets": plan_text(_targets()),
    "target_words_zero": plan_text(_set_target(1, target_words=0)),
    "spec_empty": plan_text(_set_target(0, spec="")),
    "spec_blank": plan_text(_set_target(0, spec="  ")),
}


@pytest.mark.parametrize("text", list(PLAN_BAD.values()), ids=list(PLAN_BAD))
def test_plan_guide_invalid_raises_invalid_input(text):
    with pytest.raises(InvalidInput):
        parse_plan_guide(text)


def test_plan_guide_target_words_is_kept():
    guide = parse_plan_guide(plan_text(_set_target(1, target_words=2500)))
    assert next(t for t in guide["targets"] if t["id"] == "chapter")["target_words"] == 2500
    # 不写 target_words 就是没有字数要求
    assert next(t for t in parse_plan_guide(plan_text())["targets"] if t["id"] == "chapter")["target_words"] is None


def test_plan_guide_error_has_prefix():
    with pytest.raises(InvalidInput, match="规划指导文件："):
        parse_plan_guide(PLAN_BAD["third_id"])


# ---- parse_outline_draft ----


def test_outline_draft_is_stripped_and_kept_whole():
    assert parse_outline_draft("\n  ## 这一卷讲什么\n主角出山\n\n") == "## 这一卷讲什么\n主角出山"


@pytest.mark.parametrize("reply", ["", "\n\t\n", "没有那一节", "## 这一卷讲什么\n"])
def test_outline_draft_without_its_first_section_raises(reply):
    with pytest.raises(AgentOutputError, match="这一卷讲什么"):
        parse_outline_draft(reply)
