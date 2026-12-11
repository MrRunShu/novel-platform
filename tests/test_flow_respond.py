"""回应的程序裁定（flow/respond）：模型的打算只是建议，程序按状态决定真正做什么。"""

import logging

import pytest

from conftest import write_skill
from novel_platform.flow.respond import first_question_only, settle, step_skills, strip_questions

QUESTIONS = [
    {"id": "a", "question": "第一题？"},
    {"id": "b", "question": "第二题？"},
    {"id": "c", "question": "第三题？"},
]


def reply(action="draft", say="", question="", fixed=0, skipped=()):
    return {"say": say, "action": action, "question": question, "fixed": fixed, "skipped": list(skipped)}


def why(*numbers):
    return [{"n": n, "reason": "说过了"} for n in numbers]


@pytest.mark.parametrize(
    "say, expected",
    [
        ("好的。主角开什么车？", "好的。"),
        ("好的。", "好的。"),
        ("是这样吗?", ""),
        ("先说这个，再问你：叫什么名字？好吧。", "好吧。"),
        ("第一句。\n第二句？\n第三句。", "第一句。\n第三句。"),
        ("", ""),
        ("他说「你叫什么？」好吧。", "好吧。"),
        ("你确定吗？）还有。", "还有。"),
        ("“真的吗？”他问。", "他问。"),
        ("什么？！好。", "好。"),
    ],
)
def test_strip_questions(say, expected):
    assert strip_questions(say) == expected


def test_followup_counts_and_stops_at_the_limit():
    first = settle(reply("ask", question="再说说？"), QUESTIONS, asked=1, followups=0, max_rounds=2, entry=False)
    assert (first["question"], first["question_id"], first["followups"], first["asked"]) == (
        "再说说？",
        "followup",
        1,
        1,
    )
    capped = settle(reply("ask", question="再说说？"), QUESTIONS, 1, 2, 2, entry=False)
    assert capped["question"] == "第二题？" and capped["followups"] == 2  # 要追问被改成起草，起草前还有固定题没给原因


def test_followup_without_a_question_text_is_treated_as_drafting():
    out = settle(reply("ask"), QUESTIONS, 3, 0, 2, entry=False)
    assert out["question"] is None


def test_draft_needs_a_reason_for_every_unasked_fixed_question():
    assert settle(reply(skipped=why(2)), QUESTIONS, 1, 0, 2, entry=False)["question"] == "第二题？"
    out = settle(reply(skipped=why(2, 3)), QUESTIONS, 1, 0, 2, entry=False)
    assert out["question"] is None and out["skipped"] == why(2, 3)
    assert settle(reply(), QUESTIONS, 3, 0, 2, entry=False)["skipped"] == []  # 都问完了：不需要原因


def test_ask_fixed_must_be_ahead_and_skipped_ones_need_reasons():
    ok = settle(reply("ask", question="改写的第三题", fixed=3, skipped=why(2)), QUESTIONS, 1, 0, 2, entry=False)
    assert (ok["question"], ok["question_id"], ok["asked"], ok["skipped"]) == ("改写的第三题", "c", 3, why(2))
    for fixed, skipped in ((3, []), (1, []), (0 + 4, []), (2, why(1))):
        out = settle(reply("ask", question="x", fixed=fixed, skipped=skipped), QUESTIONS, 1, 0, 2, entry=False)
        if fixed == 2:
            assert (out["question"], out["asked"]) == ("x", 2)  # 紧接着的下一题不用原因
        else:
            assert (out["question"], out["asked"]) == ("第二题？", 2)  # 不合格：改问下一题原文


def test_ask_fixed_with_blank_text_uses_the_original():
    out = settle(reply("ask", fixed=2), QUESTIONS, 1, 0, 2, entry=False)
    assert out["question"] == "第二题？"


def test_entry_can_rewrite_or_skip_the_first_but_never_follow_up_or_draft():
    skipped_first = settle(reply("ask", question="改", fixed=2, skipped=why(1)), QUESTIONS, 1, 0, 2, entry=True)
    assert (skipped_first["question"], skipped_first["asked"], skipped_first["skipped"]) == ("改", 2, why(1))
    for bad in (reply("ask", question="追问"), reply(skipped=why(1, 2, 3)), reply("ask", fixed=2)):
        out = settle(bad, QUESTIONS, 1, 0, 2, entry=True)
        assert (out["question"], out["asked"]) == ("第一题？", 1)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("你叫什么？", "你叫什么？"),
        ("你叫什么？几岁？", "你叫什么？"),
        ("先说一句。你叫什么？一句话也行。几岁？「住哪？」", "先说一句。你叫什么？一句话也行。"),
        ("没有问句。", "没有问句。"),
    ],
)
def test_first_question_only_drops_the_later_questions(text, expected):
    assert first_question_only(text) == expected


def test_a_followup_with_two_questions_keeps_only_the_first():
    out = settle(reply("ask", question="主角叫什么？几岁？"), QUESTIONS, 1, 0, 2, entry=False)
    assert out["question"] == "主角叫什么？"


def test_step_skills_searches_with_the_step_title_the_answer_and_the_genres(tmp_path, monkeypatch, fake_embedder):
    library = tmp_path / "skills"
    write_skill(library, "悬疑故事核", purpose="悬疑的故事核怎么定")
    monkeypatch.setenv("SKILLS_DIR", str(library))
    text = step_skills("我想写悬疑", step_title="故事核", genres=["悬疑"])
    [query] = fake_embedder.queries
    assert "故事核" in query and "我想写悬疑" in query and "悬疑" in query  # B17
    assert "### 悬疑故事核" in text


def test_step_skills_with_nothing_found_is_an_empty_string_and_not_an_error(caplog):
    with caplog.at_level(logging.WARNING):
        assert step_skills("x", step_title="故事核", genres=[]) == ""  # conftest 把技巧库指向空目录
    assert "技巧库是空的" in caplog.text
