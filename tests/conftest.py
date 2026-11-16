import json
from pathlib import Path
from typing import Any

from langchain_core.language_models import FakeListChatModel
from pydantic import Field

from novel_platform.parsing import parse_guide, parse_plan_guide
from novel_platform.service import Service


class FakeChat(FakeListChatModel):
    """按顺序返回预设文本（用完即抛错，不循环），并记下每次收到的 (系统提示词, 用户消息)。"""

    calls: list = Field(default_factory=list)

    def _call(self, messages, stop=None, run_manager=None, **kwargs: Any) -> str:
        self.calls.append((messages[0].content, messages[-1].content))
        if self.i >= len(self.responses):
            raise RuntimeError("预设响应已用完")
        return super()._call(messages, stop, run_manager, **kwargs)

    def refill(self, *replies: str) -> None:
        """把预设回复整个换掉、下标归零。

        FakeListChatModel 读到最后一条后会把下标绕回 0，所以出错暂停后往 responses 末尾追加的回复读不到。"""
        self.responses[:] = list(replies)
        self.i = 0


# 测试用的小指导文件：两份设定、一步、一个问题
GUIDE = parse_guide(
    json.dumps(
        {
            "docs": [
                {"name": "总纲", "spec": "全书的方向", "category": "故事基础"},
                {"name": "主角卡", "spec": "主角的样子", "category": "故事基础"},
            ],
            "steps": [
                {
                    "id": "s1",
                    "title": "故事核",
                    "docs": ["总纲"],
                    "questions": [
                        {
                            "id": "genre",
                            "header": "题材",
                            "question": "这本书是什么题材？",
                            "options": [{"label": "玄幻", "description": "修仙"}],
                            "multi": False,
                        }
                    ],
                    "required": [],
                }
            ],
        },
        ensure_ascii=False,
    )
)


# 真实的规划指导文件
PLAN_GUIDE_PATH = Path(__file__).resolve().parents[1] / "src" / "novel_platform" / "prompts" / "plan_guide.json"
PLAN_GUIDE = parse_plan_guide(PLAN_GUIDE_PATH.read_text(encoding="utf-8"))


def make_service(tmp_path, responses, plan_guide=PLAN_GUIDE):
    fake = FakeChat(responses=list(responses))
    return Service(tmp_path, lambda: fake, GUIDE, plan_guide=plan_guide), fake
