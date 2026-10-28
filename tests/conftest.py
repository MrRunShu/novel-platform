import json
from typing import Any

from langchain_core.language_models import FakeListChatModel
from pydantic import Field

from novel_platform.parsing import parse_guide
from novel_platform.service import Service

CHAPTER = """【标题】初入山门
【正文】
林风走进青云山，见到了陈玄。
"""


class FakeChat(FakeListChatModel):
    """按顺序返回预设文本（用完即抛错，不循环），并记下每次收到的 (系统提示词, 用户消息)。"""

    calls: list = Field(default_factory=list)

    def _call(self, messages, stop=None, run_manager=None, **kwargs: Any) -> str:
        self.calls.append((messages[0].content, messages[-1].content))
        if self.i >= len(self.responses):
            raise RuntimeError("预设响应已用完")
        return super()._call(messages, stop, run_manager, **kwargs)


# 测试用的小指导文件：两份设定、一步、一个问题
GUIDE = parse_guide(json.dumps({
    "docs": [{"name": "总纲", "spec": "全书的方向"}, {"name": "主角卡", "spec": "主角的样子"}],
    "steps": [{
        "id": "s1", "title": "故事核", "docs": ["总纲"],
        "questions": [{
            "id": "genre", "header": "题材", "question": "这本书是什么题材？",
            "options": [{"label": "玄幻", "description": "修仙"}], "multi": False,
        }],
        "required": [],
    }],
}, ensure_ascii=False))


def make_service(tmp_path, responses):
    fake = FakeChat(responses=list(responses))
    return Service(tmp_path, lambda: fake, GUIDE), fake
