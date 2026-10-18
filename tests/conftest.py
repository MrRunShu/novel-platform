from typing import Any

import pytest
from langchain_core.language_models import FakeListChatModel
from pydantic import Field

from novel_platform import storage
from novel_platform.service import Service

CHAPTER = """【标题】初入山门
【正文】
林风走进青云山，见到了陈玄。
【新增事实】
- 林风拜入青云山
- 陈玄收林风为徒
"""
OK = '{"results":[{"id":%d,"verdict":"ok"}]}'


class FakeChat(FakeListChatModel):
    """按顺序返回预设文本（用完即抛错，不循环），并记下每次收到的 (系统提示词, 用户消息)。"""

    calls: list = Field(default_factory=list)

    def _call(self, messages, stop=None, run_manager=None, **kwargs: Any) -> str:
        self.calls.append((messages[0].content, messages[-1].content))
        if self.i >= len(self.responses):
            raise RuntimeError("预设响应已用完")
        return super()._call(messages, stop, run_manager, **kwargs)


def make_service(tmp_path, responses):
    fake = FakeChat(responses=list(responses))
    return Service(tmp_path, lambda: fake), fake


@pytest.fixture
def db(tmp_path):
    novel_id = storage.create(tmp_path, "测试小说")
    with storage.novel(tmp_path, novel_id) as conn:
        yield conn
