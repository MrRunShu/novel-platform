"""主角的本事靠什么变强：作者提到了、又没说清的，想一句问他的话和两三种选法。"""

from langchain_core.language_models import BaseChatModel
from pydantic import Field

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many, Yes
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.world.build import BLOCK

_LEAST, _MOST = 2, 3


class _Way(Reply):
    text: NonEmptyStr = Field(alias="怎么变强")
    effect: str = Field("", alias="会怎样")


class _Gauge(Reply):
    ask: Yes = Field(alias="要问")
    title: str = Field("", alias="问题")
    options: Many[_Way] = Field([], alias="选法")


def ask_about(model: BaseChatModel, said: str, background: str) -> dict:
    """{title 问什么, options: [{text, effect}]}；不用问是空的。"""

    def parse(reply: str) -> dict:
        x = read_loose(_Gauge, reply, "靠什么变强")
        if not x.ask:
            return {}
        if not x.title.strip() or len(x.options) < _LEAST:
            raise AgentOutputError("要问就写清「问题」，「选法」给两三种")
        return {"title": x.title.strip(), "options": [y.model_dump() for y in x.options[:_MOST]]}

    return ask(model, "growth_ask", joined(background, section("他的话", said)), parse, format_retries=1, block=BLOCK)
