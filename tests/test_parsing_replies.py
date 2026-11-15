"""解析模型回复：parse_followup（追问回复）、parse_issues（审查问题）、parse_docs（按【文件名】分段）。

只测 parsing.py 这三个函数，坏了一律抛 AgentOutputError：
  python -m pytest tests/test_parsing_replies.py -q
反例都用「改一处」的办法从合法样例生成，保证每个反例只坏一个地方。
"""

import copy
import json

import pytest
from pydantic import ValidationError

from novel_platform.errors import AgentOutputError
from novel_platform.parsing import parse_docs, parse_followup, parse_issues
from novel_platform.world_replies import PLAN_REPLY, STEP_EDIT_REPLY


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
    data = {"done": False, "card": make_card(), "suggestions": ["再加一个反派"]}
    data.update(over)
    return json.dumps(data, ensure_ascii=False)


DOCS = {
    "总纲": "主角在雨夜离开村庄。\r\n他发誓复仇。",
    "主角卡": "林远，十九岁，左手有旧伤。",
}


def issues_reply(issues):
    return json.dumps({"issues": issues}, ensure_ascii=False)


def make_issue(**over):
    issue = {"doc": "总纲", "problem": "动机不足", "quote": "他发誓复仇"}
    issue.update(over)
    return issue


# ---- parse_followup ----


def test_followup_not_done_with_card():
    out = parse_followup(followup_reply())
    assert out["done"] is False
    assert len(out["card"]["questions"]) == 2
    assert out["suggestions"] == ["再加一个反派"]


def test_followup_surrounding_text_ok():
    out = parse_followup("好的，下面是追问：\n" + followup_reply() + "\n以上。")
    assert out["done"] is False
    assert out["card"] is not None


def test_followup_done_card_null_or_missing():
    out = parse_followup(json.dumps({"done": True, "card": None, "suggestions": []}))
    assert out == {"done": True, "card": None, "suggestions": []}
    out = parse_followup(json.dumps({"done": True}))
    assert out["done"] is True
    assert out["card"] is None


def test_followup_suggestions_default_empty():
    data = {"done": False, "card": make_card()}
    assert parse_followup(json.dumps(data, ensure_ascii=False))["suggestions"] == []


def test_followup_returns_three_keys():
    out = parse_followup(followup_reply())
    assert {"done", "card", "suggestions"} <= set(out)


@pytest.mark.parametrize("reply", ["", "没有任何 JSON", '{"done": false, '])
def test_followup_no_json(reply):
    with pytest.raises(AgentOutputError):
        parse_followup(reply)


@pytest.mark.parametrize("done", ["true", "false", 1, 0, None])
def test_followup_done_must_be_bool(done):
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(done=done))


def test_followup_done_missing_with_card_means_not_done():
    data = {"card": make_card(), "suggestions": []}
    out = parse_followup(json.dumps(data, ensure_ascii=False))
    assert out["done"] is False
    assert len(out["card"]["questions"]) == 2


def test_followup_done_missing_without_card_means_done():
    out = parse_followup(json.dumps({"suggestions": []}))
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
        parse_followup(json.dumps({"done": False, "suggestions": []}))


def test_followup_bad_card_rejected():
    card = {"questions": [make_question("q1", header="这个标题实在是太长太长了超过十二个字")]}
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(done=False, card=card))
    # 选项为空是合法的（开放式问题只让作者自己写），不是不合格的问题卡
    card = {"questions": [make_question("q1", options=[])]}
    assert parse_followup(followup_reply(done=False, card=card))["card"]["questions"][0]["options"] == []


@pytest.mark.parametrize("suggestions", ["不是列表", [1, 2], ["好", 3], {"a": "b"}])
def test_followup_suggestions_must_be_str_list(suggestions):
    with pytest.raises(AgentOutputError):
        parse_followup(followup_reply(suggestions=suggestions))


# ---- parse_issues ----


def test_issues_valid_kept():
    out = parse_issues(issues_reply([make_issue()]), DOCS)
    assert out == [make_issue()]


def test_issues_surrounding_text_ok():
    out = parse_issues("审查结果：\n" + issues_reply([make_issue()]) + "\n完毕", DOCS)
    assert len(out) == 1


def test_issues_empty_or_missing():
    assert parse_issues(issues_reply([]), DOCS) == []
    assert parse_issues("{}", DOCS) == []


def test_issues_crlf_normalized():
    # docs 里是 \r\n，quote 里是 \n（反过来也一样）
    out = parse_issues(issues_reply([make_issue(quote="主角在雨夜离开村庄。\n他发誓复仇。")]), DOCS)
    assert len(out) == 1
    docs = {"总纲": "第一行\n第二行"}
    out = parse_issues(issues_reply([make_issue(quote="第一行\r\n第二行")]), docs)
    assert len(out) == 1


def test_issues_drop_unknown_doc():
    out = parse_issues(issues_reply([make_issue(doc="不存在的文件"), make_issue()]), DOCS)
    assert len(out) == 1
    assert out[0]["doc"] == "总纲"


def test_issues_drop_quote_not_substring():
    out = parse_issues(issues_reply([make_issue(quote="原文里没有的话"), make_issue()]), DOCS)
    assert len(out) == 1
    assert out[0]["quote"] == "他发誓复仇"


def test_issues_quote_must_belong_to_its_doc():
    # quote 在别的文件里，不在 doc 指的文件里
    out = parse_issues(issues_reply([make_issue(doc="主角卡", quote="他发誓复仇")]), DOCS)
    assert out == []


def test_issues_all_dropped_gives_empty_list():
    assert parse_issues(issues_reply([make_issue(doc="x")]), DOCS) == []


def test_issues_keep_at_most_eight():
    out = parse_issues(issues_reply([make_issue() for _ in range(10)]), DOCS)
    assert len(out) == 8


@pytest.mark.parametrize("reply", ["", "没有 JSON", '{"issues": ['])
def test_issues_no_json(reply):
    with pytest.raises(AgentOutputError):
        parse_issues(reply, DOCS)


@pytest.mark.parametrize("field", ["doc", "problem", "quote"])
@pytest.mark.parametrize("bad", ["", "   ", "\n\t", None, 5, ["总纲"]])
def test_issues_bad_field_fails_whole_reply(field, bad):
    # 一条格式不合格，整个回复抛错（哪怕另一条是好的）
    issues = [make_issue(), make_issue(**{field: bad})]
    with pytest.raises(AgentOutputError):
        parse_issues(issues_reply(issues), DOCS)


@pytest.mark.parametrize("field", ["doc", "problem", "quote"])
def test_issues_missing_field(field):
    issue = make_issue()
    del issue[field]
    with pytest.raises(AgentOutputError):
        parse_issues(issues_reply([issue]), DOCS)


def test_issues_bad_format_beats_drop():
    # 对不上文件的条目也要先过格式校验：problem 为空就抛错，不是丢弃
    with pytest.raises(AgentOutputError):
        parse_issues(issues_reply([make_issue(doc="不存在", problem="")]), DOCS)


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


# ---- PLAN_REPLY（章节规划的回复形状） ----


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "answer", "answers": {"q1": {"choices": ["玄幻"], "text": ""}}},
        {"action": "skip"},
        {"action": "back_round"},
        {"action": "approve"},
        {"action": "object", "feedback": "节奏太慢"},
        {"action": "edit", "body": "新的正文"},
        {"action": "edit", "body": "新的正文", "position": "3"},
        {"action": "discard"},
        {"action": "retry"},
    ],
)
def test_plan_reply_accepts(reply):
    assert PLAN_REPLY.validate_python(reply).action == reply["action"]


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "goto", "step": "x"},
        {"action": "save", "docs": {}},
        {"action": "cancel"},
        {"action": "rest_auto"},
        {"action": "back"},
        {"action": "confirm"},
        {"action": "redo", "step": "x"},
    ],
)
def test_plan_reply_rejects_world_only_actions(reply):
    with pytest.raises(ValidationError):
        PLAN_REPLY.validate_python(reply)


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "edit", "body": ""},
        {"action": "edit", "body": "  \n\t"},
        {"action": "edit"},
        {"action": "discard", "extra": 1},
        {"action": "object", "feedback": ""},
    ],
)
def test_plan_reply_rejects_bad_shape(reply):
    with pytest.raises(ValidationError):
        PLAN_REPLY.validate_python(reply)


@pytest.mark.parametrize(
    "reply",
    [
        {"action": "object", "docs": {"a": "x"}},
        {"action": "object", "feedback": "改"},
        {"action": "object", "feedback": "", "docs": {}},
    ],
)
def test_step_edit_object_requires_feedback_and_docs(reply):
    with pytest.raises(ValidationError):
        STEP_EDIT_REPLY.validate_python(reply)


def test_step_next_takes_no_fields():
    assert STEP_EDIT_REPLY.validate_python({"action": "next"}).action == "next"
    with pytest.raises(ValidationError):
        STEP_EDIT_REPLY.validate_python({"action": "next", "x": 1})
