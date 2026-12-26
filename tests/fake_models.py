"""llm.models.Models 的替身，给 Service 用：不读设置，要哪项任务的模型都现取一个假的。"""

from collections.abc import Callable
from types import SimpleNamespace

from novel_platform.llm.models import Task

ROOMY = 10**9  # 默认永远不压缩对话


class FakeModels:
    """make 每次要模型时调一次，返回假模型。asked 记下要过哪几项任务的模型。"""

    def __init__(self, make: Callable, compact_at: int = ROOMY, full_at: int = ROOMY):
        self.make = make
        self.compact_at, self.full_at = compact_at, full_at
        self.asked: list[Task] = []

    def get(self, task: Task):
        self.asked.append(task)
        return self.make()

    def info(self, task: Task) -> SimpleNamespace:
        return SimpleNamespace(provider="fake", model="fake", compact_at=self.compact_at, full_at=self.full_at)
