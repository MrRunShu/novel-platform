"""解析：聊天问题卡（Card）、卷纲草稿和 parse_guide / parse_plan_guide（指导文件，坏了抛 InvalidInput）。

只测 parsing.py，不依赖别的模块：
  python -m pytest tests/test_parsing.py -q
坏输入都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.parsing import (
    Card,
    parse_check,
    parse_guide,
    parse_outline_proposal,
    parse_plan_guide,
    parse_respond,
)

GUIDE_PATH = Path(__file__).resolve().parents[1] / "src" / "novel_platform" / "prompts" / "worldbuild_guide.json"


# ---- 构造函数 ----


def make_question(qid="q1", **over):
    q = {
        "id": qid,
        "header": "题材",
        "question": "你想写什么题材？",
        "options": [{"label": "玄幻", "description": "修炼体系"}],
        "multi": False,
    }
    q.update(over)
    return q


def make_card(**over):
    card = {"questions": [make_question("q1"), make_question("q2")]}
    card.update(over)
    return card


_QUESTION = {"id": "idea", "header": "想法", "question": "先说说你的想法？", "multi": False}


def make_guide():
    return {
        "docs": [
            {"name": "总纲", "spec": "故事主线", "category": "故事基础"},
            {"name": "主角卡", "spec": "主角设定", "category": "角色设计"},
        ],
        "steps": [
            {"id": "s1", "title": "基础", "intro": "基础说明", "docs": ["总纲"], "questions": [_QUESTION]},
            {"id": "s2", "title": "主角", "intro": "主角说明", "docs": ["总纲", "主角卡"], "questions": [_QUESTION]},
        ],
    }


def guide_text(mutate=None):
    g = make_guide()
    if mutate:
        mutate(g)
    return json.dumps(g, ensure_ascii=False)


def set_doc(i, **kv):
    def f(g):
        g["docs"][i].update(kv)

    return f


def set_top(**kv):
    def f(g):
        g.update(kv)

    return f


def del_top(key):
    def f(g):
        del g[key]

    return f


def set_step(i, **kv):
    def f(g):
        g["steps"][i].update(kv)

    return f


def del_step(i, key):
    def f(g):
        del g["steps"][i][key]

    return f


# ---- 聊天问题卡 ----


def card_of(data):
    """校验后的卡；卡不合格抛 ValidationError。"""
    return Card.model_validate(data).model_dump()


def test_card_valid_returns_questions():
    card = make_card()
    assert card_of(card) == {"questions": card["questions"]}


def test_card_options_may_be_omitted():
    q = make_question()
    del q["options"]
    # 校验后补成统一的形状：缺省的 options 变成空列表，使用方（前端、追问节点）不用再判断有没有这个键
    assert card_of({"questions": [q]})["questions"][0]["options"] == []


def test_card_four_questions_and_four_options_pass():
    q = make_question("q1", options=[{"label": str(i), "description": "d"} for i in range(4)])
    card = {"questions": [make_question(f"x{i}") for i in range(3)] + [q]}
    assert len(card_of(card)["questions"]) == 4


def test_card_header_exactly_12_chars_passes():
    assert card_of({"questions": [make_question(header="一" * 12)]})


def bad_card(mutate):
    card = make_card()
    mutate(card)
    return card


def set_q(i, **kv):
    def f(card):
        card["questions"][i].update(kv)

    return f


def del_q(i, key):
    def f(card):
        del card["questions"][i][key]

    return f


BAD_CARDS = {
    "not_dict_list": [],
    "not_dict_str": "x",
    "not_dict_none": None,
    "missing_questions": {},
    "questions_not_list": {"questions": "x"},
    "zero_questions": {"questions": []},
    "five_questions": {"questions": [make_question(f"q{i}") for i in range(5)]},
    "question_not_dict": {"questions": ["x"]},
    "header_13_chars": bad_card(set_q(0, header="一" * 13)),
    "header_empty": bad_card(set_q(0, header="")),
    "header_missing": bad_card(del_q(0, "header")),
    "id_empty": bad_card(set_q(0, id="")),
    "id_missing": bad_card(del_q(0, "id")),
    "question_blank": bad_card(set_q(0, question="  ")),
    "duplicate_id": bad_card(set_q(1, id="q1")),
    "six_options": bad_card(set_q(0, options=[{"label": str(i), "description": "d"} for i in range(6)])),
    "options_not_list": bad_card(set_q(0, options="x")),
    "option_missing_description": bad_card(set_q(0, options=[{"label": "a"}])),
    "option_missing_label": bad_card(set_q(0, options=[{"description": "a"}])),
    "option_not_dict": bad_card(set_q(0, options=["a"])),
    "multi_string": bad_card(set_q(0, multi="true")),
    "multi_int": bad_card(set_q(0, multi=1)),
    "multi_missing": bad_card(del_q(0, "multi")),
}


@pytest.mark.parametrize("data", list(BAD_CARDS.values()), ids=list(BAD_CARDS))
def test_card_invalid_is_rejected(data):
    with pytest.raises(ValidationError):
        card_of(copy.deepcopy(data))


# ---- parse_guide：合法 ----


def test_guide_real_file_passes():
    g = parse_guide(GUIDE_PATH.read_text(encoding="utf-8"))
    assert [d["name"] for d in g["docs"]] == ["大纲", "故事引擎", "未分配", "世界观", "能力与规则"]
    assert all(d["category"] for d in g["docs"])
    assert [s["id"] for s in g["steps"]] == ["core", "cast", "power", "world", "engine"]
    assert next(s for s in g["steps"] if s["id"] == "cast")["docs"] == ["未分配"]
    assert all(s["intro"] for s in g["steps"])


def test_guide_minimal_passes():
    g = parse_guide(guide_text())
    assert [d["name"] for d in g["docs"]] == ["总纲", "主角卡"]
    assert [d["category"] for d in g["docs"]] == ["故事基础", "角色设计"]
    assert [s["id"] for s in g["steps"]] == ["s1", "s2"]


def test_guide_innocent_names_pass():
    # 看起来像保留名但不是：con 后面还有字符、带点的中间位置、LPT10、以点开头
    for name in ("console", "a.b", "LPT10"):
        parse_guide(guide_text(renamed_doc(name)))


# ---- parse_guide：反例（每个都应抛 InvalidInput）----


def renamed_doc(name):
    # 改第 0 份文件的名字，同时让引用它的步骤跟着改，避免因「引用不存在」而误报
    def f(g):
        g["docs"][0]["name"] = name
        for s in g["steps"]:
            s["docs"] = [name if d == "总纲" else d for d in s["docs"]]

    return f


BAD_TEXTS = {
    "empty_string": "",
    "not_json": "not json {",
    "top_level_array": "[]",
    "top_level_string": '"x"',
    "missing_docs": guide_text(del_top("docs")),
    "docs_empty": guide_text(set_top(docs=[])),
    "docs_not_list": guide_text(set_top(docs="x")),
    "missing_steps": guide_text(del_top("steps")),
    "steps_empty": guide_text(set_top(steps=[])),
    "doc_item_not_dict": guide_text(set_top(docs=["总纲"])),
    "name_empty": guide_text(set_doc(0, name="")),
    "name_missing": guide_text(lambda g: g["docs"][0].pop("name")),
    "name_not_string": guide_text(set_doc(0, name=1)),
    "name_duplicate": guide_text(set_doc(1, name="总纲")),
    "name_colon": guide_text(renamed_doc("总纲:一")),
    "name_slash": guide_text(renamed_doc("总纲/一")),
    "name_backslash": guide_text(renamed_doc("总纲\\一")),
    "name_star": guide_text(renamed_doc("总*纲")),
    "name_question": guide_text(renamed_doc("总纲?")),
    "name_quote": guide_text(renamed_doc('总"纲')),
    "name_angle": guide_text(renamed_doc("总<纲>")),
    "name_pipe": guide_text(renamed_doc("总|纲")),
    "name_control_char": guide_text(renamed_doc("总\x07纲")),
    "name_newline": guide_text(renamed_doc("总\n纲")),
    "name_trailing_dot": guide_text(renamed_doc("总纲.")),
    "name_trailing_space": guide_text(renamed_doc("总纲 ")),
    "name_dot_prefix": guide_text(renamed_doc(".总纲")),
    "name_dotdot": guide_text(renamed_doc("..")),
    "category_dotdot": guide_text(set_doc(0, category="..")),
    "category_slash": guide_text(set_doc(0, category="a/b")),
    "category_too_long": guide_text(set_doc(0, category="类" * 31)),
    "category_trailing_space": guide_text(set_doc(0, category="类别 ")),
    "name_reserved_lower": guide_text(renamed_doc("con")),
    "name_reserved_upper": guide_text(renamed_doc("CON")),
    "name_reserved_mixed": guide_text(renamed_doc("Com1")),
    "name_reserved_lpt9": guide_text(renamed_doc("lpt9")),
    "name_reserved_nul": guide_text(renamed_doc("Nul")),
    "name_com0": guide_text(renamed_doc("COM0")),
    "name_too_long": guide_text(renamed_doc("总" * 300)),
    "category_missing": guide_text(lambda g: g["docs"][0].pop("category")),
    "category_empty": guide_text(set_doc(0, category="")),
    "category_blank": guide_text(set_doc(0, category="  ")),
    "category_not_string": guide_text(set_doc(0, category=1)),
    "spec_empty": guide_text(set_doc(0, spec="")),
    "spec_missing": guide_text(lambda g: g["docs"][0].pop("spec")),
    "step_not_dict": guide_text(set_top(steps=["x"])),
    "step_id_empty": guide_text(set_step(0, id="")),
    "step_id_missing": guide_text(del_step(0, "id")),
    "step_id_duplicate": guide_text(set_step(1, id="s1")),
    "step_title_empty": guide_text(set_step(0, title="")),
    "step_title_missing": guide_text(del_step(0, "title")),
    "step_intro_empty": guide_text(set_step(0, intro="")),
    "step_intro_blank": guide_text(set_step(0, intro="  ")),
    "step_intro_missing": guide_text(del_step(0, "intro")),
    "step_docs_empty": guide_text(set_step(0, docs=[])),
    "step_docs_missing": guide_text(del_step(0, "docs")),
    "step_docs_unknown_name": guide_text(set_step(0, docs=["不存在"])),
    "step_docs_item_not_string": guide_text(set_step(0, docs=[1])),
}


@pytest.mark.parametrize("text", list(BAD_TEXTS.values()), ids=list(BAD_TEXTS))
def test_guide_invalid_raises_invalid_input(text):
    with pytest.raises(InvalidInput):
        parse_guide(text)


# ---- parse_plan_guide ----

PLAN_GUIDE_PATH = GUIDE_PATH.with_name("plan_guide.json")


def make_plan_guide():
    def target(tid):
        return {"id": tid, "title": tid, "spec": "说明"}

    mainline = {
        "id": "mainline",
        "title": "主线",
        "questions": [{"id": "opening", "header": "开头", "question": "开头？", "multi": False}],
    }
    outline = {"id": "outline", "title": "卷纲", "questions": [], "draft_first": True}
    return {"targets": [target("outline"), target("chapter")], "volume_steps": [mainline, outline]}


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
    "no_volume_steps": plan_text(lambda d: d.pop("volume_steps")),
    "mainline_no_questions": plan_text(lambda d: d["volume_steps"][0].update(questions=[])),
    "volume_steps_without_outline": plan_text(lambda d: d["volume_steps"].pop()),
    "volume_steps_in_the_wrong_order": plan_text(lambda d: d["volume_steps"].reverse()),
    "draft_first_with_questions": plan_text(
        lambda d: d["volume_steps"][1].update(questions=d["volume_steps"][0]["questions"])
    ),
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


# ---- parse_outline_proposal ----


def test_outline_proposal_is_stripped_and_kept_whole():
    assert parse_outline_proposal("\n  ## 这一卷讲什么\n主角出山\n\n") == {"body": "## 这一卷讲什么\n主角出山"}


@pytest.mark.parametrize("reply", ["", "\n\t\n", "没有那一节", "## 这一卷讲什么\n"])
def test_outline_proposal_without_its_first_section_raises(reply):
    with pytest.raises(AgentOutputError, match="这一卷讲什么"):
        parse_outline_proposal(reply)


# ---- 最后一章的检查结果 ----


def test_parse_check_reads_reached_and_note():
    assert parse_check('好的 {"reached": false, "note": "  还差村长败露  "}') == {
        "reached": False,
        "note": "还差村长败露",
    }
    assert parse_check('{"reached": true}') == {"reached": True, "note": ""}


@pytest.mark.parametrize(
    "reply", ["没有 json", '{"note": "只有说明"}', '{"reached": "是", "note": "x"}', '{"reached": 1}']
)
def test_parse_check_rejects_unusable_replies(reply):
    with pytest.raises(AgentOutputError):
        parse_check(reply)


# ---- 世界观的回应 ----


def test_parse_respond_reads_all_fields_and_ignores_extras():
    reply = (
        '好 {"say": "明白。", "action": "ask", "question": "主角叫什么？", "fixed": 2, '
        '"skipped": [{"n": 1, "reason": "说过了"}], "跳过整步": true}'
    )
    assert parse_respond(reply) == {
        "say": "明白。",
        "action": "ask",
        "question": "主角叫什么？",
        "fixed": 2,
        "skipped": [{"n": 1, "reason": "说过了"}],
    }


def test_parse_respond_fills_defaults_and_turns_null_text_into_empty():
    assert parse_respond('{"action": "draft", "say": null, "question": null}') == {
        "say": "",
        "action": "draft",
        "question": "",
        "fixed": 0,
        "skipped": [],
    }


@pytest.mark.parametrize(
    "reply",
    [
        "没有 json",
        '{"say": "x"}',  # 没有 action
        '{"action": "skip"}',
        '{"action": "ask", "fixed": -1}',
        '{"action": "ask", "fixed": "2"}',
        '{"action": "ask", "fixed": 1.5}',
        '{"action": "draft", "skipped": [{"n": 1}]}',  # 没有原因
        '{"action": "draft", "skipped": [{"n": 1, "reason": "  "}]}',
        '{"action": "draft", "skipped": [{"n": "1", "reason": "x"}]}',
        '{"action": "draft", "skipped": [{"n": 0, "reason": "x"}]}',
        '{"action": "draft", "skipped": "没有"}',
    ],
)
def test_parse_respond_rejects_bad_shapes(reply):
    with pytest.raises(AgentOutputError):
        parse_respond(reply)


def test_guide_steps_have_no_skills_field_and_a_leftover_one_in_the_file_is_ignored():
    raw = json.loads(GUIDE_PATH.read_text(encoding="utf-8"))
    assert all("skills" not in step for step in parse_guide(json.dumps(raw))["steps"])
    raw["steps"][0]["skills"] = ["旧的技巧名"]  # 旧文件里残留的键不报错，也不进结果
    assert "skills" not in parse_guide(json.dumps(raw))["steps"][0]
