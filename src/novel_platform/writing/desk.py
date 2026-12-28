"""一件写章的活里，各步都要用的东西：哪张卡、哪个模型、在哪里存盘。"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel

from novel_platform import story_so_far
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.llm.models import Task
from novel_platform.storage import chapterstore
from novel_platform.storage.timeline import Moment, before_chapter
from novel_platform.userskills.offer import Offer
from novel_platform.writing.bundle import Material

if TYPE_CHECKING:
    from novel_platform.service import Service


@dataclass
class Desk:
    """call 是这次活的轨迹：里面的调用记在同一个文件里。auto 是完全不问：拿不准的 AI 自己定，写进交代。"""

    job: Job
    service: "Service"
    card_id: str
    call: trace.Job
    auto: bool = False
    unshrunk: set[str] = field(default_factory=set)  # 这件活里没缩成过的前情，见 story_so_far.read；一件活写几章时共用
    _models: dict[Task, BaseChatModel] = field(default_factory=dict)

    @property
    def root(self) -> Path:
        return self.service.root

    @property
    def novel_id(self) -> str:
        return self.job.novel_id

    @property
    def at(self) -> tuple[Path, str, str]:
        """存储函数的前三个参数。"""
        return self.root, self.novel_id, self.card_id

    def model(self, task: Task) -> BaseChatModel:
        if task not in self._models:
            self._models[task] = self.service.model_for(self.novel_id, task, self.call)
        return self._models[task]

    def offer(self, taken: Iterable[dict] = ()) -> Offer:
        """这一次提问带着的 Skill。taken 见 Offer。"""
        return self.service.book_skills.offer(self.novel_id, taken)

    def so_far(self, moment: Moment) -> story_so_far.Recap:
        """到那时候为止的前情。还没缩过的当场缩，缩到第几段记在活的 so_far 上。"""

        def tell(nth: int, total: int) -> None:
            self.job.progress(so_far={"nth": nth, "total": total})

        return story_so_far.read(self.root, self.novel_id, moment, self.model(Task.AFTER), tell, self.unshrunk)

    def material(self, chapter_id: str, *, so_far: bool = False, **thinking) -> Material:
        """这一章的写章材料；不给 thinking（idea、thought、looked、recalled）就用章上存着的那份。
        so_far 是要不要带前情：只用其中几段的（改稿、合章）不要，拼它可能要问模型；没带又去要整份的会报错。"""
        if not thinking:
            work = chapterstore.read_work(*self.at, chapter_id)
            thinking = {key: work[key] for key in ("idea", "thought", "looked", "recalled")}
        told = self.so_far(before_chapter(chapter_id)) if so_far else None
        return Material(*self.at, chapter_id, so_far=told, **thinking)
