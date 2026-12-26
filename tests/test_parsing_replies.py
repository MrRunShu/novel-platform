"""解析模型回复：parse_title（对话起名）。"""

import pytest

from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import TITLE_MAX, parse_title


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
