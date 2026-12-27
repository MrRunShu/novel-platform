"""起草的公用部分：这张卡现在能不能往下定、在后台问模型、做成了存成草稿、读作者的回答。

起草只在模型想的那几秒占着这张卡；草稿存下以后就放开，作者爱改左边的什么都行。失败、停了什么都不存，原来的草稿还在，能接着来。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.jobs import Job
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.outline.material import Material
from novel_platform.storage import cardstore, chapterstore, drafts, novels, route
from novel_platform.storage import setting_fields as fields

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "outline"  # 这种活在 jobs 表里的名字
_BLOCK = "定阶段和章"
_RETRIES = 2


def last_stage(s: Session, card_id: str) -> dict | None:
    """这张卡的最后一个阶段；一个都没有是 None。卡写完了、还有没写完的章，就还不能往下定，报错说清。"""
    if cardstore.card_row(s, card_id).finished:
        raise InvalidInput("这张故事卡已经结束了")
    found = route.look(s, card_id)
    if any(x["status"] != chapterstore.DONE for x in found.chapters):
        raise InvalidInput("还有一章定好了没写完，先把它写完，再往下定")
    return found.stages[-1] if found.stages else None


def open_stage(s: Session, card_id: str) -> dict:
    """正在写的那个阶段；要定这一章时用。"""
    stage = last_stage(s, card_id)
    if stage is None or stage["ended"]:
        raise InvalidInput("先定阶段卡，再定这一章")
    return stage


def next_turn(stage: dict) -> dict | None:
    """阶段卡上头一个还没写的转折点 {text, chapter_id}；没有是 None。"""
    return next((x for x in stage["turns"] if not x["chapter_id"]), None)


def start(
    service: "Service",
    novel_id: str,
    card_id: str,
    kind: str,
    label: str,
    think: Callable[[BaseChatModel], dict],
    *,
    said: list[str],
    stage_id: str | None,
    again: dict,
) -> dict:
    """在后台起草，马上返回这件活。think 问模型、返回草稿的 body；存好以后 detail.draft_id 是它的 id。
    again 是 {act 是哪一种起草, given 它的参数}：停了、出错了照它再来一次，见 run.resume。"""
    model = service.model_for(novel_id, Task.PLOT, label)

    def work(job: Job) -> None:
        body = think(model)
        with job.saving() as detail, novels.session(service.root, novel_id) as s:
            detail["draft_id"] = drafts.put(s, card_id, kind, body, said=said, stage_id=stage_id)

    return service.jobs.start(novel_id, card_id, KIND, label, work, {"draft": kind, **again})


def question(
    model: BaseChatModel,
    role: str,
    m: Material,
    text: str,
    parse: Callable[[str], Any],
    *,
    system: str | None = None,
    lenient: Callable[[str], Any] | None = None,
):
    """问一次。回答以前能点名看一轮全文。"""

    @tool
    def look_up(names: list[str]) -> str:
        """看几样设定、人物的全文。names 照抄名单上的名字；只能点一次，要看的一次写全。"""
        return m.look_up(names)

    look_up.handle_validation_error = True
    return ask(model, role, text, parse, _RETRIES, block=_BLOCK, system=system, tool=look_up, lenient=lenient)


def opinions(said: list[str], wish: str) -> list[str]:
    return [*said, wish.strip()] if wish.strip() else list(said)


class Answer(BaseModel):
    """作者的回答。"""

    model_config = ConfigDict(extra="forbid")


def read_answer(shape: type[Answer], given: dict) -> Any:
    try:
        return shape.model_validate(given)
    except ValidationError as exc:
        raise fields.refusal(shape, exc) from exc
