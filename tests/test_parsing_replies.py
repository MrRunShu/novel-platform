"""解析模型回复：parse_followup（追问回复）、parse_docs（按【文件名】分段），以及 world_replies 里流程回复的形状。

解析函数坏了一律抛 AgentOutputError，回复形状不对抛 ValidationError：
  python -m pytest tests/test_parsing_replies.py -q
反例都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import copy
import json

import pytest
from pydantic import ValidationError

from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import parse_docs, parse_followup
from novel_platform.flow.world_replies import FLOW_REPLY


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
