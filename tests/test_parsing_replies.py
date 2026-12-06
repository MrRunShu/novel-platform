"""解析模型回复：parse_followup（追问回复）、parse_docs（按【文件名】分段），以及 world_replies 里流程回复的形状。

解析函数坏了一律抛 AgentOutputError，回复形状不对抛 ValidationError：
  python -m pytest tests/test_parsing_replies.py -q
反例都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import copy
import json

import pytest
from conftest import fake_id, plan_reply
from pydantic import ValidationError

from novel_platform.errors import AgentOutputError
from novel_platform.flow.world_replies import FLOW_REPLY
from novel_platform.llm.parsing import TITLE_MAX, parse_card_plan, parse_docs, parse_followup, parse_title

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


def make_card():
    return {"questions": [make_question("q1"), make_question("q2")]}


def followup_reply(**over):
    data = {"done": False, "card": make_card()}
    data.update(over)
    return json.dumps(data, ensure_ascii=False)


# ---- parse_followup ----


def test_followup_not_done_with_card():
    out = parse_followup(followup_reply())
    assert out["done"] is False
    assert len(out["card"]["questions"]) == 2


def test_followup_surrounding_text_ok():
    out = parse_followup("好的，下面是追问：\n" + followup_reply() + "\n以上。")
    assert out["done"] is False
    assert out["card"] is not None


def test_followup_done_card_null_or_missing():
    out = parse_followup(json.dumps({"done": True, "card": None}))
    assert out == {"done": True, "card": None}
    out = parse_followup(json.dumps({"done": True}))
    assert out["done"] is True
    assert out["card"] is None


def test_followup_returns_only_done_and_card_and_ignores_extra_keys():
    out = parse_followup(followup_reply(suggestions=["模型多给的"]))
    assert set(out) == {"done", "card"}


@pytest.mark.parametrize("reply", ["", "没有任何 JSON", '{"done": false, '])
def test_followup_no_json(reply):
    with pytest.raises(AgentOutputError):
        parse_followup(reply)


@pytest.mark.parametrize("done", ["true", "false", 1, 0, None])
def test_followup_done_must_be_bool(done):
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(done=done))


def test_followup_done_missing_with_card_means_not_done():
    data = {"card": make_card()}
    out = parse_followup(json.dumps(data, ensure_ascii=False))
    assert out["done"] is False
    assert len(out["card"]["questions"]) == 2


def test_followup_done_missing_without_card_means_done():
    out = parse_followup(json.dumps({}))
    assert out["done"] is True
    assert out["card"] is None


def test_followup_explicit_done_beats_card():
    out = parse_followup(followup_reply(done=True))
    assert out["done"] is True


@pytest.mark.parametrize("card", [None, {}, {"questions": []}, {"questions": [make_question("q1")] * 5}])
def test_followup_not_done_needs_valid_card(card):
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(done=False, card=card))


def test_followup_not_done_card_missing():
    with pytest.raises(AgentOutputError):
        parse_followup(json.dumps({"done": False}))


def test_followup_bad_card_rejected():
    card = {"questions": [make_question("q1", header="这个标题实在是太长太长了超过十二个字")]}
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(done=False, card=card))
    # 选项为空是合法的（开放式问题只让作者自己写），不是不合格的问题卡
    card = {"questions": [make_question("q1", options=[])]}
    assert parse_followup(followup_reply(done=False, card=card))["card"]["questions"][0]["options"] == []


# ---- parse_docs ----


NAMES = ["总纲", "主角卡"]


def test_docs_basic_and_order():
    reply = "【总纲】\n总纲全文\n【主角卡】\n主角卡全文"
    out = parse_docs(reply, NAMES)
    assert out == {"总纲": "总纲全文", "主角卡": "主角卡全文"}
    assert list(out) == NAMES


def test_docs_key_order_follows_names_not_reply():
    reply = "【主角卡】\n主角卡全文\n【总纲】\n总纲全文"
    out = parse_docs(reply, NAMES)
    assert list(out) == NAMES
    assert out["总纲"] == "总纲全文"


def test_docs_strip_whitespace():
    reply = "【总纲】\n\n  总纲全文  \n\n【主角卡】\n\n主角卡全文\n\n"
    assert parse_docs(reply, NAMES) == {"总纲": "总纲全文", "主角卡": "主角卡全文"}


def test_docs_md_suffix_accepted():
    reply = "【总纲.md】\n总纲全文\n【主角卡.md】\n主角卡全文"
    assert parse_docs(reply, NAMES) == {"总纲": "总纲全文", "主角卡": "主角卡全文"}


def test_docs_multiline_content_kept():
    reply = "【总纲】\n# 标题\n\n第一段\n第二段\n【主角卡】\n卡"
    assert parse_docs(reply, NAMES)["总纲"] == "# 标题\n\n第一段\n第二段"


def test_docs_foreign_label_in_content_does_not_split():
    reply = "【总纲】\n正文开头\n【注】这是文内的标记\n正文结尾\n【主角卡】\n主角卡全文"
    out = parse_docs(reply, NAMES)
    assert "【注】这是文内的标记" in out["总纲"]
    assert out["总纲"].startswith("正文开头")
    assert out["总纲"].endswith("正文结尾")
    assert out["主角卡"] == "主角卡全文"


def test_docs_preamble_ignored():
    reply = "好的，下面是设定文件：\n\n【总纲】\n总纲全文\n【主角卡】\n主角卡全文"
    assert parse_docs(reply, NAMES) == {"总纲": "总纲全文", "主角卡": "主角卡全文"}


def test_docs_extra_trailing_file_ignored():
    # 多出的文件段放在最后：不报错，也不影响 names 里的文件
    reply = "【总纲】\n总纲全文\n【主角卡】\n主角卡全文\n【别的文件】\n多余"
    out = parse_docs(reply, NAMES)
    assert list(out) == NAMES
    assert out["总纲"] == "总纲全文"


def test_docs_single_name():
    assert parse_docs("【世界观】\n全文", ["世界观"]) == {"世界观": "全文"}


@pytest.mark.parametrize(
    "reply",
    [
        "【总纲】\n总纲全文",  # 缺主角卡
        "【主角卡】\n主角卡全文",  # 缺总纲
        "没有任何标签的文字",
        "",
    ],
)
def test_docs_missing_file(reply):
    with pytest.raises(AgentOutputError):
        parse_docs(reply, NAMES)


@pytest.mark.parametrize(
    "reply",
    [
        "【总纲】\n\n【主角卡】\n主角卡全文",  # 第一份空
        "【总纲】\n总纲全文\n【主角卡】\n   \n",  # 最后一份只有空白
        "【总纲】\n总纲全文\n【主角卡】",  # 最后一份无内容
    ],
)
def test_docs_empty_content(reply):
    with pytest.raises(AgentOutputError):
        parse_docs(reply, NAMES)


def test_docs_inline_label_is_not_a_separator():
    reply = "【总纲】\n他喊出【总纲】两个字\n【主角卡】\n卡"
    assert parse_docs(reply, NAMES)["总纲"] == "他喊出【总纲】两个字"
    # 标签行首尾的空白允许，行内多余文字则不算标签
    assert parse_docs("  【总纲】  \n全文\n\t【主角卡】\t\n卡", NAMES) == {"总纲": "全文", "主角卡": "卡"}
    with pytest.raises(AgentOutputError):
        parse_docs("【总纲】后面跟着字\n全文\n【主角卡】\n卡", NAMES)


def test_docs_taken_names_none_ignores_unknown_labels():
    reply = "【总纲】\n总纲全文\n【食人村】\n村子\n【主角卡】\n卡"
    out = parse_docs(reply, NAMES)
    assert list(out) == NAMES
    assert "【食人村】" in out["总纲"]  # 不认识的标签不当边界


def test_docs_new_file_recognised_and_bounds_previous_file():
    reply = "【总纲】\n总纲全文\n【食人村】\n村子介绍\n## 村长\n【主角卡】\n卡\n【黑市】\n黑市介绍"
    out = parse_docs(reply, NAMES, taken_names=set(NAMES))
    assert list(out) == ["总纲", "主角卡", "食人村", "黑市"]  # names 在前，新文件按出现顺序
    assert out["总纲"] == "总纲全文"  # 新文件标签也是前一份的边界
    assert out["食人村"] == "村子介绍\n## 村长"
    assert out["主角卡"] == "卡"


def test_docs_new_file_name_clashing_with_existing_raises():
    with pytest.raises(AgentOutputError, match="地名"):
        parse_docs("【总纲】\n全\n【主角卡】\n卡\n【地名】\n内容", NAMES, taken_names={"总纲", "主角卡", "地名"})
    # 带 .md 后缀也算同一个名字
    with pytest.raises(AgentOutputError, match="地名"):
        parse_docs("【总纲】\n全\n【主角卡】\n卡\n【地名.md】\n内容", NAMES, taken_names={"地名"})


@pytest.mark.parametrize("bad", ["a:b", "x" * 31, "CON", "a?b"])
def test_docs_new_file_with_illegal_name_is_not_a_separator(bad):
    reply = f"【总纲】\n全\n【{bad}】\n尾巴\n【主角卡】\n卡"
    out = parse_docs(reply, NAMES, taken_names=set(NAMES))
    assert list(out) == NAMES
    assert f"【{bad}】" in out["总纲"]


def test_docs_new_file_empty_or_missing_names_raises():
    with pytest.raises(AgentOutputError):
        parse_docs("【总纲】\n全\n【主角卡】\n卡\n【食人村】\n  \n", NAMES, taken_names=set(NAMES))
    with pytest.raises(AgentOutputError):
        parse_docs("【总纲】\n全\n【食人村】\n村子", NAMES, taken_names=set(NAMES))  # 缺主角卡


def test_docs_long_label_line_in_body_is_not_a_new_file():
    # 新文件名最多 12 字：正文里单独成行的长技能名当正文
    long_name = "一个很长很长很长很长的技能名字"
    assert len(long_name) > 12
    reply = f"【总纲】\n全\n【{long_name}】\n尾巴\n【主角卡】\n卡"
    out = parse_docs(reply, NAMES, taken_names=set(NAMES))
    assert list(out) == NAMES
    assert f"【{long_name}】" in out["总纲"]


def test_docs_new_file_name_of_twelve_characters_is_accepted():
    name = "十二个字的名字也算新文件"
    assert len(name) == 12
    out = parse_docs(f"【总纲】\n全\n【主角卡】\n卡\n【{name}】\n内容", NAMES, taken_names=set(NAMES))
    assert list(out) == [*NAMES, name]


def test_docs_short_skill_name_is_still_taken_as_a_new_file():
    # 已知局限：不超过 12 字的单独成行标签无法和新文件区分，由 Service 和提示词约束
    out = parse_docs("【总纲】\n全\n【火球术】\n烧\n【主角卡】\n卡", NAMES, taken_names=set(NAMES))
    assert "火球术" in out


def test_docs_at_most_five_new_files_the_rest_is_body():
    labels = "".join(f"【新{i}】\n内容{i}\n" for i in range(7))
    out = parse_docs("【总纲】\n全\n【主角卡】\n卡\n" + labels, NAMES, taken_names=set(NAMES))
    assert list(out) == [*NAMES, *(f"新{i}" for i in range(5))]
    assert "【新5】" in out["新4"] and "【新6】" in out["新4"]


def test_docs_repeated_label_keeps_first_occurrence():
    reply = "【总纲】\n一\n【总纲】\n二\n【主角卡】\n卡"
    assert parse_docs(reply, NAMES)["总纲"] == "一\n【总纲】\n二"


# ---- FLOW_REPLY（流程回复的形状） ----


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "answer", "answers": {"q1": {"choices": ["玄幻"], "text": ""}}},
        {"action": "answer", "answers": {"q1": {"text": "自己写的"}}},
        {"action": "answer", "answers": {}},
        {"action": "skip"},
        {"action": "rest_auto"},
        {"action": "back_round"},
        {"action": "discard"},
        {"action": "retry"},
    ],
)
def test_flow_reply_accepts(reply):
    assert FLOW_REPLY.validate_python(reply).action == reply["action"]


def test_flow_reply_answer_fills_defaults():
    item = FLOW_REPLY.validate_python({"action": "answer", "answers": {"q1": {}}}).answers["q1"]
    assert item.choices == [] and item.text == ""


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "approve"},
        {"action": "object", "feedback": "改"},
        {"action": "edit", "body": "x"},
        {"action": "goto", "step": "s1"},
        {"action": "back"},
        {"action": "confirm"},
        {"action": "bogus"},
        {},
        {"action": None},
    ],
)
def test_flow_reply_rejects_unknown_actions(reply):
    with pytest.raises(ValidationError):
        FLOW_REPLY.validate_python(reply)


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "answer"},  # 缺 answers
        {"action": "answer", "answers": ["q1"]},
        {"action": "answer", "answers": {"q1": {"choices": "玄幻"}}},
        {"action": "answer", "answers": {"q1": {"text": 5}}},
        {"action": "answer", "answers": {"q1": {"extra": 1}}},
        {"action": "skip", "extra": 1},
        {"action": "rest_auto", "extra": 1},
        {"action": "back_round", "extra": 1},
        {"action": "discard", "extra": 1},
        {"action": "retry", "extra": 1},
    ],
)
def test_flow_reply_rejects_bad_shape(reply):
    with pytest.raises(ValidationError):
        FLOW_REPLY.validate_python(reply)


# ---- parse_card_plan：规划回复 -> cardplan.replace_plan 的入参 ----

ROSTER = {
    "设定": {"黑森林": f"doc:{fake_id('forest')}", "主角派系": f"faction:{fake_id('hero')}"},
    "人物": {"罗兰": f"person:{fake_id('roland')}", "老陈（甲派）": f"person:{fake_id('chen1')}"},
    "线": {"黑森林的秘密": fake_id("secret")},
    "资源": {"罗兰": ["银币"]},
}


def plan_dict(chapters=4, **over) -> dict:
    return {**json.loads(plan_reply(chapters)), **over}


def with_chapter(data: dict, number: int, **over) -> dict:
    data = copy.deepcopy(data)
    data["章表"][number - 1].update(over)
    return data


def with_unit(data: dict, number: int, **over) -> dict:
    data = copy.deepcopy(data)
    data["单元表"][number - 1].update(over)
    return data


def two_units(chapters=4, **over) -> dict:
    """单元 1 含前两章，单元 2 含其余章。"""
    data = plan_dict(chapters, **over)
    data["单元表"] = [
        {"单元": 1, "名称": "开头", "起承转合": "起", "功能": ["交代背景"], "次要目标": [], "线": []},
        {"单元": 2, "名称": "后面", "功能": ["制造冲突"], "次要目标": ["顺带一提"], "线": []},
    ]
    for n, c in enumerate(data["章表"]):
        c["单元"] = 1 if n < 2 else 2
    return data


def res(person="罗兰", resource="银币", kind="使用", chapter=2, **over) -> dict:
    return {"人物": person, "资源": resource, "变化": kind, "发生在章": chapter, "说明": "", **over}


def parse_plan(data: dict, roster=ROSTER) -> dict:
    return parse_card_plan(json.dumps(data, ensure_ascii=False), roster)


@pytest.mark.parametrize("plot", [{"名称": "真相", "类型": "情节"}, {"名称": "真相", "类型": "情节", "关键词": []}])
def test_card_plan_lets_plot_without_keywords_through_with_name_as_keyword(plot, caplog):
    data = with_chapter(plan_dict(3), 2, 不发的东西=[plot, {"名称": "蕾亚", "类型": "人物"}])
    with caplog.at_level("WARNING"):
        got = parse_plan(data)
    assert got["chapters"][1]["withheld"] == [
        {"name": "真相", "type": "情节", "keywords": ["真相"]},
        {"name": "蕾亚", "type": "人物", "keywords": ["蕾亚"]},
    ]
    assert "第 2 章" in caplog.text and "真相" in caplog.text and "蕾亚" not in caplog.text


def test_plot_without_keywords_checks_by_name_without_error():
    from novel_platform.writing.chapter_check import _withheld_hits

    withheld = parse_plan(with_chapter(plan_dict(3), 2, 不发的东西=[{"名称": "真相", "类型": "情节"}]))["chapters"][1][
        "withheld"
    ]
    assert _withheld_hits("这里没有那个词", withheld) == []
    assert _withheld_hits("真相大白", withheld) == [{"name": "真相", "keywords": ["真相"]}]


def test_card_plan_keeps_one_to_three_plot_keywords_unchanged():
    data = with_chapter(plan_dict(3), 2, 不发的东西=[{"名称": "真相", "类型": "情节", "关键词": ["甲", "乙", "丙"]}])
    assert parse_plan(data)["chapters"][1]["withheld"][0]["keywords"] == ["甲", "乙", "丙"]


def test_card_plan_turns_names_into_ids_and_normalizes_withheld():
    data = with_chapter(
        two_units(
            终点="魔物扑上来的前一刻。",
            人物状态变化=[{"人物": "罗兰", "从": "怕", "到": "不怕", "发生在章": 4}],
            缺信息的问题=["小队几个人？"],
        ),
        1,
        需要的设定=[
            {"类型": "人物", "名称": "罗兰"},
            {"类型": "设定", "名称": "黑森林"},
            {"类型": "人物", "名称": "罗兰"},
        ],
        不发的东西=[
            {"名称": "蕾亚", "类型": "人物", "关键词": []},
            {"名称": "魔物的真相", "类型": "情节", "关键词": ["魔物", " 陷阱 ", "魔物"]},
            {"名称": "回溯", "类型": "设定", "关键词": ["回溯", "死亡回溯"]},
        ],
    )
    got = parse_plan(data)
    assert got["endpoint"] == "魔物扑上来的前一刻。" and got["questions"] == ["小队几个人？"]
    first = got["chapters"][0]
    assert first["needs"] == [ROSTER["人物"]["罗兰"], ROSTER["设定"]["黑森林"]]  # 名字已对成 ref，重复的去掉
    assert first["withheld"] == [
        {"name": "蕾亚", "type": "人物", "keywords": ["蕾亚"]},  # 人物、设定类没给关键词：名字就是关键词
        {"name": "魔物的真相", "type": "情节", "keywords": ["魔物", "陷阱"]},
        {"name": "回溯", "type": "设定", "keywords": ["回溯", "死亡回溯"]},
    ]
    assert [c["task"] for c in got["chapters"]][:2] == ["第1章要做的事", "第2章要做的事"]  # 任务就是章的"功能"
    assert [c["unit"] for c in got["chapters"]] == [1, 1, 2, 2]
    assert got["chapters"][-1]["end_state"] == "魔物扑上来的前一刻。"
    assert got["shifts"] == [  # 规划不再产生情节转折点，只有人物状态变化
        {"kind": "person", "chapter_no": 4, "person_id": fake_id("roland"), "before": "怕", "after": "不怕"}
    ]
    assert got["units"] == [
        {"name": "开头", "phase": "起", "functions": ["交代背景"], "secondary": [], "lines": []},
        {"name": "后面", "phase": "", "functions": ["制造冲突"], "secondary": ["顺带一提"], "lines": []},
    ]
    assert got["planned_resources"] == [] and got["new_lines"] == []


def test_card_plan_keeps_lines_by_name_and_resources_by_person_id():
    data = with_chapter(
        two_units(
            新线候选=[{"名称": "红祭司", "作用": "查清仪式"}, {"名称": "红祭司", "作用": "查清仪式"}],
            资源变化=[
                res(kind="获得", resource="钥匙", chapter=1),
                res(chapter=3),
                res(kind="消耗", resource="钥匙", chapter=2),
            ],
        ),
        2,
        线=[
            {"线": "黑森林的秘密", "种类": "进展", "说明": "第一次"},
            {"线": "红祭司", "种类": "伏笔", "说明": "高背椅"},
        ],
    )
    data["单元表"][0]["线"] = [{"线": "红祭司", "种类": "伏笔", "说明": "总体"}]
    got = parse_plan(data)
    assert got["chapters"][1]["lines"] == [
        {"name": "黑森林的秘密", "kind": "进展", "note": "第一次"},
        {"name": "红祭司", "kind": "伏笔", "note": "高背椅"},
    ]
    assert got["units"][0]["lines"] == [{"name": "红祭司", "kind": "伏笔", "note": "总体"}]
    assert got["new_lines"] == [
        {
            "name": "红祭司",
            "role": "查清仪式",
            "main_impact": "",
            "planned_clash": "",
            "people_note": "",
            "is_main": False,
            "is_long": False,
        }
    ]  # 重复的候选并成一条
    assert got["planned_resources"] == [  # 按章排好，人物已对成 id
        {"person_id": fake_id("roland"), "resource": "钥匙", "kind": "获得", "chapter_no": 1, "note": ""},
        {"person_id": fake_id("roland"), "resource": "钥匙", "kind": "消耗", "chapter_no": 2, "note": ""},
        {"person_id": fake_id("roland"), "resource": "银币", "kind": "使用", "chapter_no": 3, "note": ""},
    ]


def test_card_plan_accepts_json_wrapped_in_prose_and_carries_the_story_field():
    got = parse_card_plan("好的：" + plan_reply(2) + "。以上。", ROSTER)
    assert len(got["chapters"]) == 2 and got["story"] == "一个小故事"


def test_card_plan_works_with_a_roster_that_has_no_lines_or_resources():
    names = {"设定": {}, "人物": {}}
    assert len(parse_card_plan(plan_reply(2), names)["chapters"]) == 2


def _drop(data: dict, key: str) -> dict:
    return {k: v for k, v in data.items() if k != key}


# 每条校验各一个失败用例，编号对应草案附录一 1.4
@pytest.mark.parametrize(
    "data, reason",
    [
        # 1 章数与章号
        (plan_dict(1), "至少 2 章"),
        (plan_dict(21), "最多 20 章"),
        (with_chapter(plan_dict(3), 2, 章号=5), "章号要从 1 开始连续"),
        # 2 末章章末
        (with_chapter(plan_dict(3), 3, 章末情形="  "), "最后一章的章末情形不能是空的"),
        # 3 单元
        (with_unit(plan_dict(3), 1, 单元=2), "单元号要从 1 开始连续"),
        (with_chapter(plan_dict(3), 2, 单元=7), "第 7 个单元，单元表里没有"),
        (with_chapter(with_chapter(two_units(4), 3, 单元=1), 4, 单元=1), "第 2 个单元下没有一章"),
        (with_unit(plan_dict(3), 1, 功能=[]), "第 1 个单元的功能不能是空的"),
        (with_unit(plan_dict(3), 1, 功能=["  "]), "第 1 个单元的功能不能是空的"),
        (with_unit(plan_dict(3), 1, 起承转合="结"), "起承转合只能是"),
        (with_chapter(plan_dict(3), 2, 功能=""), "功能"),
        (_drop(plan_dict(3), "单元表"), "单元表"),
        # 4 需要的设定
        (
            with_chapter(plan_dict(3), 2, 需要的设定=[{"类型": "设定", "名称": "不存在的城"}]),
            "「不存在的城」不在名单里",
        ),
        # 5 情节类关键词
        (
            with_chapter(
                plan_dict(3), 2, 不发的东西=[{"名称": "真相", "类型": "情节", "关键词": ["a", "b", "c", "d"]}]
            ),
            "要 1 到 3 个关键词",
        ),
        # 6 线
        (
            with_chapter(plan_dict(3), 2, 线=[{"线": "不存在的线", "种类": "伏笔", "说明": ""}]),
            "「不存在的线」既不在线库里，也不在新线候选里",
        ),
        (
            with_unit(plan_dict(3), 1, 线=[{"线": "不存在的线", "种类": "伏笔", "说明": ""}]),
            "第 1 个单元的线「不存在的线」既不在线库里",
        ),
        (
            with_chapter(plan_dict(3), 2, 线=[{"线": "黑森林的秘密", "种类": "收尾", "说明": ""}]),
            "种类只能是 伏笔、进展、收束",
        ),
        (plan_dict(3, 新线候选=[{"名称": "黑森林的秘密", "作用": "x"}]), "和线库里已有的线重名"),
        (plan_dict(3, 新线候选=[{"名称": "红祭司", "作用": " "}]), "新线候选「红祭司」的作用不能是空的"),
        # 7 资源变化
        (plan_dict(3, 资源变化=[res(person="路人")]), "资源变化里的人物「路人」不在人物名单里"),
        (plan_dict(3, 资源变化=[res(kind="丢失")]), "种类只能是 获得、使用、消耗、变化"),
        (plan_dict(3, 资源变化=[res(chapter=9)]), "发生在第 9 章，这一章不存在"),
        (plan_dict(3, 资源变化=[res(resource="宝剑")]), "不是他已有的，也不是这张卡前面刚获得的"),
        (  # 后面的章才获得，前面的章先用：不合格
            plan_dict(3, 资源变化=[res(resource="宝剑", chapter=1), res(resource="宝剑", kind="获得", chapter=2)]),
            "不是他已有的",
        ),
        (  # 消耗之后同一样资源再使用：不合格
            plan_dict(3, 资源变化=[res(kind="消耗", chapter=1), res(kind="使用", chapter=2)]),
            "不是他已有的",
        ),
        # 8 人物状态变化
        (plan_dict(3, 人物状态变化=[{"人物": "路人", "从": "", "到": "死", "发生在章": 2}]), "「路人」不在人物名单里"),
        (plan_dict(3, 人物状态变化=[{"人物": "罗兰", "从": "", "到": "死", "发生在章": 9}]), "第 9 章，这一章不存在"),
        # 其余字段的长度、必填
        (plan_dict(3, 终点="字" * 501), "终点"),
        ({k: v for k, v in plan_dict(3).items() if k != "章表"}, "章表"),
    ],
)
def test_card_plan_rejects_each_broken_rule_with_the_reason(data, reason):
    with pytest.raises(AgentOutputError) as exc:
        parse_plan(data)
    assert reason in str(exc.value)


def test_card_plan_resource_acquired_earlier_in_the_card_can_be_used_and_an_existing_one_can_be_reacquired():
    ok = plan_dict(
        3, 资源变化=[res(kind="获得", resource="宝剑", chapter=1), res(resource="宝剑", chapter=2), res(chapter=3)]
    )
    assert len(parse_plan(ok)["planned_resources"]) == 3
    again = plan_dict(
        3, 资源变化=[res(kind="消耗", chapter=1), res(kind="获得", chapter=2), res(kind="使用", chapter=3)]
    )
    assert len(parse_plan(again)["planned_resources"]) == 3  # 消耗后又获得，可以再用


def test_card_plan_reports_every_problem_at_once():
    data = with_chapter(plan_dict(3, 资源变化=[res(chapter=7)]), 1, 需要的设定=[{"类型": "人物", "名称": "鬼"}])
    with pytest.raises(AgentOutputError) as exc:
        parse_plan(data)
    assert "「鬼」不在名单里" in str(exc.value) and "第 7 章，这一章不存在" in str(exc.value)


def test_card_plan_needs_a_type_slip_is_tolerated_but_unknown_names_are_not():
    ok = with_chapter(plan_dict(2), 1, 需要的设定=[{"类型": "设定", "名称": "罗兰"}])  # 名字是真的，类型标错了
    assert parse_plan(ok)["chapters"][0]["needs"] == [ROSTER["人物"]["罗兰"]]


def test_card_plan_people_with_the_same_name_must_be_written_with_their_faction():
    names = {"设定": {}, "人物": {"老陈（甲派）": f"person:{fake_id('c1')}", "老陈（乙派）": f"person:{fake_id('c2')}"}}
    shift = {"人物": "老陈（乙派）", "从": "", "到": "归队", "发生在章": 2}
    got = parse_card_plan(plan_reply(2, 人物状态变化=[shift]), names)
    assert got["shifts"][0]["person_id"] == fake_id("c2")
    for plain in ("老陈", "老陈（丙派）"):
        with pytest.raises(AgentOutputError, match="不在人物名单里"):
            parse_card_plan(plan_reply(2, 人物状态变化=[{**shift, "人物": plain}]), names)


def test_card_plan_carries_chapter_switches_dedupes_them_and_defaults_to_empty():
    data = with_chapter(plan_dict(3), 1, 开关=["打斗戏", "谈判戏", "打斗戏"])
    got = parse_plan(data)
    assert [c["switches"] for c in got["chapters"]] == [["打斗戏", "谈判戏"], [], []]


def test_card_plan_rejects_a_switch_outside_the_list_and_names_the_chapter():
    data = with_chapter(plan_dict(3), 2, 开关=["瞎编的戏"])
    with pytest.raises(AgentOutputError, match="第 2 章的开关「瞎编的戏」不在开关名单里"):
        parse_plan(data)


def test_a_reused_chapter_ignores_the_switches_the_model_wrote():
    existing = {1, 2, 3}
    data = with_chapter(plan_dict(3), 1, 开关=["瞎编的戏"], 沿用第几章=1)
    got = parse_card_plan(json.dumps(data, ensure_ascii=False), ROSTER, existing)
    assert got["chapters"][0] == {"reuse": 1, "unit": 1}


# ---- 伏笔和新线候选的标记 ----

SEED_ROSTER = {**ROSTER, "伏笔": {"S1": fake_id("seed1"), "S2": fake_id("seed2")}}


def parse_seed_plan(data: dict, roster=SEED_ROSTER) -> dict:
    return parse_card_plan(json.dumps(data, ensure_ascii=False), roster)


def test_card_plan_seed_plant_and_close_are_turned_into_the_storage_shape():
    data = with_chapter(
        plan_dict(3),
        1,
        本章埋伏笔=[
            {"内容": "墙上的猎枪", "打算在哪收": "第三章", "线": "黑森林的秘密"},
            {"内容": "断了的钥匙"},
        ],
    )
    data = with_chapter(
        data, 3, 本章收伏笔=[{"编号": "S2"}, {"编号": "P1-1"}], 本章埋伏笔=[{"内容": "新线索", "线": None}]
    )
    got = parse_seed_plan(data)["chapters"]
    assert got[0]["seeds"] == {
        "plant": [
            {"what": "墙上的猎枪", "plan_close": "第三章", "line": "黑森林的秘密"},
            {"what": "断了的钥匙", "plan_close": "", "line": None},
        ],
        "close": [],
    }
    assert got[1]["seeds"] == {"plant": [], "close": []}  # 不写这两项就是没有
    assert got[2]["seeds"] == {
        "plant": [{"what": "新线索", "plan_close": "", "line": None}],
        "close": [{"seed_id": fake_id("seed2")}, {"plant": [1, 1]}],
    }


def test_card_plan_seed_may_hang_on_a_candidate_line():
    data = with_chapter(plan_dict(2), 1, 本章埋伏笔=[{"内容": "红色的门", "线": "红祭司"}])
    data["新线候选"] = [{"名称": "红祭司", "作用": "查清仪式"}]
    assert parse_seed_plan(data)["chapters"][0]["seeds"]["plant"][0]["line"] == "红祭司"


@pytest.mark.parametrize(
    "chapter, message",
    [
        ({"本章埋伏笔": [{"内容": "猎枪", "线": "不存在的线"}]}, "既不在线库里，也不在新线候选里"),
        ({"本章收伏笔": [{"编号": "S9"}]}, "不在【没收的伏笔】清单里"),
        ({"本章收伏笔": [{"编号": "P1-1"}]}, "只能是更早的章自己埋的"),  # 第 1 章不能收自己埋的
        ({"本章埋伏笔": [{"内容": ""}]}, "内容"),
    ],
)
def test_card_plan_seed_problems_are_asked_again(chapter, message):
    with pytest.raises(AgentOutputError, match=message):
        parse_seed_plan(with_chapter(plan_dict(3), 1, **chapter))


def test_card_plan_seed_p_reference_needs_an_earlier_chapter_that_planted_that_many():
    ok = with_chapter(with_chapter(plan_dict(3), 1, 本章埋伏笔=[{"内容": "甲"}]), 2, 本章收伏笔=[{"编号": "P1-1"}])
    assert parse_seed_plan(ok)["chapters"][1]["seeds"]["close"] == [{"plant": [1, 1]}]
    too_far = with_chapter(with_chapter(plan_dict(3), 1, 本章埋伏笔=[{"内容": "甲"}]), 2, 本章收伏笔=[{"编号": "P1-2"}])
    with pytest.raises(AgentOutputError, match="第 1 章没有第 2 笔"):
        parse_seed_plan(too_far)
    later = with_chapter(with_chapter(plan_dict(3), 3, 本章埋伏笔=[{"内容": "甲"}]), 2, 本章收伏笔=[{"编号": "P3-1"}])
    with pytest.raises(AgentOutputError, match="更早的章"):
        parse_seed_plan(later)


def test_card_plan_new_line_marks_and_texts_are_carried_and_default_to_no():
    data = plan_dict(2)
    data["新线候选"] = [
        {"名称": "红祭司", "作用": "查清仪式", "怎么影响主线": "拖慢主角", "是否主线": "是", "是否长线": True},
        {"名称": "旧案", "作用": "了结"},
    ]
    red, old = parse_seed_plan(data)["new_lines"]
    assert (red["is_main"], red["is_long"], red["main_impact"]) == (True, True, "拖慢主角")
    assert (old["is_main"], old["is_long"], old["planned_clash"], old["people_note"]) == (False, False, "", "")


def test_card_plan_main_mark_is_ignored_when_the_book_has_a_main_line_and_only_one_new_line_keeps_it():
    data = plan_dict(2)
    data["新线候选"] = [
        {"名称": "甲线", "作用": "x", "是否主线": "是"},
        {"名称": "乙线", "作用": "y", "是否主线": "是"},
    ]
    first, second = parse_seed_plan(data)["new_lines"]
    assert (first["is_main"], second["is_main"]) == (True, False)  # 全书只有一条主线：后面的忽略
    with_main = parse_seed_plan(data, {**SEED_ROSTER, "主线": "已有的主线"})["new_lines"]
    assert [x["is_main"] for x in with_main] == [False, False]


def test_card_plan_reused_chapter_has_no_seeds_and_its_seed_fields_are_not_checked():
    data = plan_dict(2)
    data["章表"][0] = {"章号": 1, "单元": 1, "沿用第几章": 1, "本章收伏笔": [{"编号": "S99"}]}
    got = parse_card_plan(json.dumps(data, ensure_ascii=False), SEED_ROSTER, {1, 2})
    assert got["chapters"][0] == {"reuse": 1, "unit": 1}


# ---- parse_title ----


@pytest.mark.parametrize(
    ("reply", "title"),
    [
        ("第三卷的结局", "第三卷的结局"),
        ("  「主角的出身」。 \n", "主角的出身"),
        ('"金手指怎么设计"', "金手指怎么设计"),
        ("第一行\n第二行解释", "第一行"),
        ("字" * (TITLE_MAX + 5), "字" * TITLE_MAX),
    ],
)
def test_parse_title_keeps_one_short_line_without_quotes_or_end_punctuation(reply, title):
    assert parse_title(reply) == title


@pytest.mark.parametrize("reply", ["", "  \n ", "「」。"])
def test_parse_title_rejects_empty_replies(reply):
    with pytest.raises(AgentOutputError):
        parse_title(reply)


# ---- 张力分 ----


def test_card_plan_carries_each_chapters_tension():
    data = plan_dict(3)
    for chapter, score in zip(data["章表"], (2, 5, 1)):
        chapter["张力"] = score
    assert [c["tension"] for c in parse_plan(data)["chapters"]] == [2, 5, 1]


@pytest.mark.parametrize("bad", [0, 6, -1, True, "3", 2.5])
def test_card_plan_rejects_a_tension_outside_1_to_5_or_not_an_integer(bad):
    with pytest.raises(AgentOutputError, match="张力"):
        parse_plan(with_chapter(plan_dict(3), 2, 张力=bad))


def test_card_plan_names_every_new_chapter_whose_tension_is_missing():
    data = plan_dict(3)
    del data["章表"][0]["张力"]
    del data["章表"][2]["张力"]
    with pytest.raises(AgentOutputError, match="第 1 章的张力不能是空的.*第 3 章的张力不能是空的"):
        parse_plan(data)


def test_card_plan_a_rewritten_chapter_needs_a_tension_but_a_reused_one_does_not():
    data = plan_dict(3)
    data["章表"][0] = {"章号": 1, "单元": 1, "沿用第几章": 1}  # 沿用：只写这三项
    data["章表"][1]["改写第几章"] = 2
    got = parse_card_plan(json.dumps(data, ensure_ascii=False), ROSTER, {1, 2})
    assert got["chapters"][0] == {"reuse": 1, "unit": 1} and got["chapters"][1]["tension"] == 3
    del data["章表"][1]["张力"]
    with pytest.raises(AgentOutputError, match="第 2 章的张力不能是空的"):
        parse_card_plan(json.dumps(data, ensure_ascii=False), ROSTER, {1, 2})


# ---- 信息账本 ----


def _with_knowings(data: dict) -> dict:
    return with_chapter(data, 2, 谁知道=[{"事实": "账本被调包", "谁": "读者"}, {"事实": "账本被调包", "谁": "罗兰"}])


def test_card_plan_ledger_keeps_the_knowings_when_the_book_has_a_reference_line():
    got = parse_card_plan(json.dumps(_with_knowings(plan_dict(3)), ensure_ascii=False), {**ROSTER, "账本": True})
    assert got["chapters"][1]["knowings"] == [
        {"fact": "账本被调包", "who": "读者"},
        {"fact": "账本被调包", "who": "罗兰"},
    ]
    assert got["chapters"][0]["knowings"] == []


def test_card_plan_ledger_drops_the_knowings_without_error_when_there_is_no_reference_line():
    data = _with_knowings(plan_dict(3))
    data["章表"][0]["谁知道"] = [{"事实": "", "谁": 3}]  # 没启用时连格式不对也只是丢掉
    got = parse_plan(data)
    assert all("knowings" not in c for c in got["chapters"])


@pytest.mark.parametrize(
    "bad", [{"事实": "", "谁": "读者"}, {"事实": "甲", "谁": ""}, {"事实": "长" * 201, "谁": "读者"}]
)
def test_card_plan_ledger_rejects_an_empty_or_overlong_knowing_when_enabled(bad):
    data = with_chapter(plan_dict(3), 1, 谁知道=[bad])
    with pytest.raises(AgentOutputError):
        parse_card_plan(json.dumps(data, ensure_ascii=False), {**ROSTER, "账本": True})
