"""解析：问题卡（经 parse_followup，模型输出，坏了抛 AgentOutputError）和 parse_guide / parse_plan_guide（指导文件，坏了抛 InvalidInput）。

只测 parsing.py，不依赖别的模块：
  python -m pytest tests/test_parsing.py -q
坏输入都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import copy
import json
from pathlib import Path

import pytest

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.parsing import (
    extract_json,
    parse_check,
    parse_followup,
    parse_guide,
    parse_outline,
    parse_plan_guide,
    parse_taskcard,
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


def make_guide():
    return {
        "docs": [
            {"name": "总纲", "spec": "故事主线", "category": "故事基础"},
            {"name": "主角卡", "spec": "主角设定", "category": "角色设计"},
        ],
        "steps": [
            {
                "id": "s1",
                "title": "基础",
                "intro": "基础说明",
                "docs": ["总纲"],
                "questions": [make_question("a1"), make_question("a2")],
                "required": ["a1"],
            },
            {
                "id": "s2",
                "title": "主角",
                "intro": "主角说明",
                "docs": ["总纲", "主角卡"],
                "questions": [make_question("b1")],
                "required": [],
            },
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


# ---- 问题卡（追问回复里的 card）----


def card_of(data):
    """让模型的追问回复带上这张卡，取回校验后的卡；卡不合格抛 AgentOutputError。"""
    return parse_followup(json.dumps({"done": False, "card": data}, ensure_ascii=False))["card"]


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
def test_card_invalid_raises_agent_output_error(data):
    with pytest.raises(AgentOutputError):
        card_of(copy.deepcopy(data))


# ---- parse_guide：合法 ----


def test_guide_real_file_passes():
    g = parse_guide(GUIDE_PATH.read_text(encoding="utf-8"))
    assert [d["name"] for d in g["docs"]] == ["大纲", "故事引擎", "未分配", "世界观", "能力与规则"]
    assert all(d["category"] for d in g["docs"])
    assert [s["id"] for s in g["steps"]] == ["core", "cast", "power", "world", "engine"]
    assert g["max_rounds"] == 2
    assert next(s for s in g["steps"] if s["id"] == "cast")["docs"] == ["未分配"]
    assert all(s["intro"] for s in g["steps"])


def test_guide_minimal_gets_default_max_rounds():
    g = parse_guide(guide_text())
    assert g["max_rounds"] == 2
    assert [d["name"] for d in g["docs"]] == ["总纲", "主角卡"]
    assert [d["category"] for d in g["docs"]] == ["故事基础", "角色设计"]
    assert [s["id"] for s in g["steps"]] == ["s1", "s2"]


def test_guide_explicit_max_rounds_kept():
    assert parse_guide(guide_text(set_top(max_rounds=3)))["max_rounds"] == 3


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
    "step_questions_missing": guide_text(del_step(0, "questions")),
    "step_questions_empty": guide_text(set_step(0, questions=[])),
    "step_card_header_too_long": guide_text(set_step(0, questions=[make_question("a1", header="一" * 13)])),
    "step_card_multi_not_bool": guide_text(set_step(0, questions=[make_question("a1", multi="true")])),
    "step_card_five_questions": guide_text(set_step(0, questions=[make_question(f"a{i}") for i in range(5)])),
    "required_unknown_id": guide_text(set_step(0, required=["nope"])),
    "required_id_from_other_step": guide_text(set_step(0, required=["b1"])),
    "required_not_list": guide_text(set_step(0, required="a1")),
    "required_item_not_string": guide_text(set_step(0, required=[1])),
    "required_missing": guide_text(del_step(0, "required")),
    "max_rounds_true": guide_text(set_top(max_rounds=True)),
    "max_rounds_zero": guide_text(set_top(max_rounds=0)),
    "max_rounds_negative": guide_text(set_top(max_rounds=-1)),
    "max_rounds_string": guide_text(set_top(max_rounds="2")),
    "max_rounds_float": guide_text(set_top(max_rounds=2.5)),
}


@pytest.mark.parametrize("text", list(BAD_TEXTS.values()), ids=list(BAD_TEXTS))
def test_guide_invalid_raises_invalid_input(text):
    with pytest.raises(InvalidInput):
        parse_guide(text)


def test_guide_bad_card_is_invalid_input_not_agent_output_error():
    text = guide_text(set_step(0, questions=[make_question("a1", header="一" * 13)]))
    with pytest.raises(InvalidInput) as info:
        parse_guide(text)
    assert not isinstance(info.value, AgentOutputError)


# ---- parse_plan_guide ----

PLAN_GUIDE_PATH = GUIDE_PATH.with_name("plan_guide.json")


def make_plan_guide():
    def target(tid):
        # 章直接按故事卡写，不问作者问题
        questions, required = ([], []) if tid == "chapter" else ([make_question("q1")], ["q1"])
        return {"id": tid, "title": tid, "spec": "说明", "questions": questions, "required": required}

    return {"targets": [target("outline"), target("card"), target("chapter")]}


def plan_text(mutate=None):
    data = make_plan_guide()
    if mutate:
        mutate(data)
    return json.dumps(data, ensure_ascii=False)


def test_plan_guide_real_file_passes():
    guide = parse_plan_guide(PLAN_GUIDE_PATH.read_text(encoding="utf-8"))
    assert guide["max_rounds"] == 3
    targets = {t["id"]: t for t in guide["targets"]}
    assert sorted(targets) == ["card", "chapter", "outline"]
    assert targets["chapter"]["questions"] == [] and targets["chapter"]["target_words"] == 2500
    assert targets["outline"]["questions"] and targets["card"]["questions"]


def test_plan_guide_default_max_rounds_is_1():
    assert parse_plan_guide(plan_text())["max_rounds"] == 1


def test_plan_guide_explicit_max_rounds_kept():
    assert parse_plan_guide(plan_text(lambda d: d.update(max_rounds=3)))["max_rounds"] == 3


def _set_target(i, **kv):
    return lambda d: d["targets"][i].update(kv)


def _targets(*ids):
    def mutate(d):
        base = d["targets"][0]
        d["targets"] = [{**base, "id": i} for i in ids]

    return mutate


PLAN_BAD = {
    "not_json": "{",
    "missing_outline": plan_text(_targets("card", "chapter")),
    "missing_card": plan_text(_targets("outline", "chapter")),
    "missing_chapter": plan_text(_targets("outline", "card")),
    "duplicate_card": plan_text(_targets("outline", "card", "chapter", "card")),
    "duplicate_chapter": plan_text(_targets("outline", "card", "chapter", "chapter")),
    "old_card_edit_target_is_rejected": plan_text(_targets("outline", "card", "chapter", "card_edit")),
    "fourth_id": plan_text(_targets("outline", "card", "chapter", "extra")),
    "wrong_ids": plan_text(_targets("outline", "card", "chapter", "other")),
    "no_targets": plan_text(_targets()),
    "required_unknown": plan_text(_set_target(0, required=["nope"])),
    "outline_without_questions": plan_text(_set_target(0, questions=[], required=[])),
    "card_without_questions": plan_text(_set_target(1, questions=[], required=[])),
    "target_words_zero": plan_text(_set_target(2, target_words=0)),
    "max_rounds_zero": plan_text(lambda d: d.update(max_rounds=0)),
    "max_rounds_string": plan_text(lambda d: d.update(max_rounds="a")),
    "spec_empty": plan_text(_set_target(1, spec="")),
    "spec_blank": plan_text(_set_target(1, spec="  ")),
    "duplicate_question_id": plan_text(_set_target(0, questions=[make_question("q1"), make_question("q1")])),
}


@pytest.mark.parametrize("text", list(PLAN_BAD.values()), ids=list(PLAN_BAD))
def test_plan_guide_invalid_raises_invalid_input(text):
    with pytest.raises(InvalidInput):
        parse_plan_guide(text)


def test_plan_guide_chapter_may_have_no_questions_and_target_words_is_kept():
    guide = parse_plan_guide(plan_text(_set_target(2, target_words=2500)))
    chapter = next(t for t in guide["targets"] if t["id"] == "chapter")
    assert chapter["questions"] == [] and chapter["target_words"] == 2500
    # 不写 target_words 就是没有字数要求
    assert next(t for t in parse_plan_guide(plan_text())["targets"] if t["id"] == "chapter")["target_words"] is None


def test_plan_guide_error_has_prefix():
    with pytest.raises(InvalidInput, match="规划指导文件："):
        parse_plan_guide(PLAN_BAD["fourth_id"])


def test_guide_required_not_in_questions_still_invalid_input():
    # QuestionSet 基类抽出后，世界观步骤的校验不变
    with pytest.raises(InvalidInput, match="required 里有不是本步问题的 id"):
        parse_guide(guide_text(set_step(0, required=["nope"])))


# ---- parse_outline ----


def test_outline_normal():
    assert parse_outline("# 第一卷\n\n主角出山") == {"body": "# 第一卷\n\n主角出山"}


def test_outline_strips_surrounding_whitespace():
    assert parse_outline("\n  正文内容  \n\n")["body"] == "正文内容"


def test_outline_without_tags_is_fine():
    assert parse_outline("没有任何标签的一段话")["body"] == "没有任何标签的一段话"


@pytest.mark.parametrize("reply", ["", "   ", "\n\t\n"])
def test_outline_empty_raises(reply):
    with pytest.raises(AgentOutputError, match="卷纲回复是空的"):
        parse_outline(reply)


# ---- parse_taskcard ----


def test_taskcard_with_position():
    assert parse_taskcard("【建议位置】\n卷中部\n【故事卡】\n这一轮要打赢") == {
        "position": "卷中部",
        "body": "这一轮要打赢",
    }


def test_taskcard_new_section_format_is_kept_whole():
    body = "# 初到小镇\n## 核心\n躺平。\n## 故事介绍\n他穿越了。\n## 这张卡的作用\n引入。\n## 冲突\n热情。\n## 为什么这样写\n先看清处境。"
    assert parse_taskcard(f"【建议位置】\n开头\n【故事卡】\n{body}") == {"position": "开头", "body": body}


def test_taskcard_position_unspecified_gives_empty():
    assert parse_taskcard("【建议位置】不指定\n【故事卡】\n内容")["position"] == ""


def test_taskcard_missing_position_tag_gives_empty():
    assert parse_taskcard("【故事卡】\n内容") == {"position": "", "body": "内容"}


def test_taskcard_empty_position_gives_empty():
    assert parse_taskcard("【建议位置】\n\n【故事卡】\n内容")["position"] == ""


def test_taskcard_invalid_position_raises():
    with pytest.raises(AgentOutputError, match="建议位置不合法"):
        parse_taskcard("【建议位置】中间\n【故事卡】\n内容")


def test_taskcard_missing_card_tag_raises():
    with pytest.raises(AgentOutputError):
        parse_taskcard("【建议位置】开头\n只有这些")


def test_taskcard_empty_body_raises():
    with pytest.raises(AgentOutputError):
        parse_taskcard("【建议位置】开头\n【故事卡】\n  \n")


def test_taskcard_multiline_body_kept():
    body = "第一段\n\n- 要点一\n- 要点二\n\n第三段"
    assert parse_taskcard(f"【建议位置】卷末尾\n【故事卡】\n{body}\n")["body"] == body


@pytest.mark.parametrize("pos", ["开头", "卷中部", "卷末尾"])
def test_taskcard_all_valid_positions(pos):
    assert parse_taskcard(f"【建议位置】{pos}\n【故事卡】x")["position"] == pos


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


def test_outline_guide_has_an_optional_framework_question_with_recommend_plus_four_options():
    guide = parse_plan_guide(PLAN_GUIDE_PATH.read_text(encoding="utf-8"))
    outline = next(t for t in guide["targets"] if t["id"] == "outline")
    assert [q["id"] for q in outline["questions"]] == ["want", "block", "end", "framework"]
    framework = outline["questions"][3]
    assert framework["multi"] is False
    assert [o["label"] for o in framework["options"]] == [
        "让 AI 按这一卷的情况推荐",
        "起承转合",
        "救猫咪节拍",
        "英雄之旅",
        "三线并行",
    ]
    assert "framework" not in outline["required"]  # 可以跳过
    assert "别的结构" in framework["question"]  # 问题里说明可以问还有没有别的结构


def test_extract_json_can_ask_for_an_array_and_ignores_objects_then():
    assert extract_json('好的：["悬疑", "升级流"] 完', list) == ["悬疑", "升级流"]
    assert extract_json('{"a": 1} ["x"]') == {"a": 1}
    with pytest.raises(AgentOutputError):
        extract_json('{"a": 1}', list)
