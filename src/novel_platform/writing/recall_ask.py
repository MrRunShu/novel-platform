"""去前文里搜之前，先让模型想清楚要问哪几件事。整段的章纲、正文拿去搜，要紧的那件事会被别的话盖住；一件一问找得准。"""

import logging

from pydantic import BaseModel, Field

from novel_platform import recall
from novel_platform.errors import AgentOutputError, LLMError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import NonEmptyStr, read_reply
from novel_platform.writing.bundle import Material
from novel_platform.writing.check import BLOCK
from novel_platform.writing.desk import Desk

_MOST = 4  # 最多几问
_log = logging.getLogger(__name__)


class _Asked(BaseModel):
    questions: list[NonEmptyStr] = Field(alias="问话")


def questions(desk: Desk, material: Material, body: str = "") -> list[str]:
    """拿去前文里搜的几句话；用不着搜是空的。动笔前问这一章要用到什么；给了 body（刚写好的正文）就是问它有哪些说法要对。
    没问成的退回拿整段去搜，不挡后面的事。"""
    story = material.chapter["story"]
    if not (body or story) or not recall.searchable(desk.root, desk.novel_id, material.chapter["id"]):
        return []
    role, task = ("recall_check", Task.REVIEW) if body else ("recall_ask", Task.WRITING)
    user = joined(material.gist(), section("要看的正文", body.strip()))
    try:
        return ask(desk.model(task), role, user, _read, 1, block=BLOCK)
    except (AgentOutputError, LLMError):  # 被叫停不在内，照样往外抛
        _log.warning("没问成要去前文里找什么，拿整段去搜", exc_info=True)
        return [body or story]


def _read(reply: str) -> list[str]:
    return read_reply(_Asked, reply, "要问的话").questions[:_MOST]
