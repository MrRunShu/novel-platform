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
from novel_platform.llm import trace
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.outline.material import BACK, Material, read
from novel_platform.storage import cardstore, chapterstore, drafts, novels, route
from novel_platform.storage import jobs as job_store
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills import chosen
from novel_platform.userskills.offer import Offer
from novel_platform.writing.draft import GO_ON, UNFINISHED
from novel_platform.writing.write_chapter import KIND as WRITE

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "outline"  # 这种活在 jobs 表里的名字
# 草稿的 body 里另外记着的两格，不是作者能改的：用了哪几个 Skill；其中作者指定的 [{id, name}]，在这张卡上重来时照样带上，不摆出去
SKILLS, CHOSEN = "skills", "chosen_skills"
_BLOCK = "定阶段和章"
_RETRIES = 2


def last_stage(s: Session, card_id: str) -> dict | None:
    """这张卡的最后一个阶段；一个都没有是 None。卡写完了、还有没写完的章、有一章的变化没记上，就还不能往下定，报错说清。"""
    if cardstore.card_row(s, card_id).finished:
        raise InvalidInput("这张故事卡已经结束了")
    found = route.look(s, card_id)
    if chapterstore.next_to_write(found.chapters) and not chapterstore.blank(found.chapters):
        raise InvalidInput("还有一章定好了没写完，先把它写完，再往下定")
    order = Timeline(s)
    if chapter_id := order.unrecorded(card_id):
        broken = job_store.broken(s, card_id, WRITE)
        if broken and broken["detail"].get("chapter_id") == chapter_id:  # 待处理里摆的是那件活，见 inbox
            how = "先在待处理里点「从中断处继续」；不想记了，点「不用了」，再点「不记了，接着往下」"
        else:
            again = GO_ON if s.get_one(Chapter, chapter_id).update_error == UNFINISHED else "重试"
            how = f"先在待处理里点「{again}」；实在记不上，点「不记了，接着往下」"
        no = order.number(chapter_id)
        raise InvalidInput(f"第 {no} 章的变化还没记上，接着定会不知道那一章发生了什么。{how}")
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


def turn_of(stage: dict, text: str) -> dict:
    """阶段卡上写着这一句、还没写的那个转折点。作者看着它定的，后来改掉了就报错，不拿别的顶上。"""
    found = next((x for x in stage["turns"] if x["text"] == text and not x["chapter_id"]), None)
    if found is None:
        raise InvalidInput("阶段卡上的这个转折点后来改掉了，这一份对不上了，请重来一次")
    return found


def start(
    service: "Service",
    novel_id: str,
    card_id: str,
    kind: str,
    label: str,
    think: Callable[[BaseChatModel, Material, list[str], Offer], dict],
    *,
    said: list[str],
    stage_id: str | None,
    again: dict,
) -> dict:
    """在后台起草，马上返回这件活。think 收 (模型, 材料, 清单, Skill)，返回草稿的 body：模型写得不对、没留下的几样加进清单；
    第四样原样交给 question，用上了哪几个 Skill 由这里记进 body.skills，没用就没有这一格；
    存好以后 detail.draft_id 是草稿的 id，detail.dropped 是那几样，由对话里的交代告诉作者（chat/reports.py）。
    again 是 {act 是哪一种起草, given 它的参数}：停了、出错了照它再来一次，见 run.resume。"""
    call = trace.Job(label)
    model, after = (service.model_for(novel_id, x, call) for x in (Task.PLOT, Task.AFTER))

    def work(job: Job) -> None:
        dropped, offer = [], service.book_skills.offer(novel_id)

        def tell(nth: int, total: int) -> None:
            job.progress(so_far={"nth": nth, "total": total})  # 正在缩前情的第几段

        body = think(model, read(service.root, novel_id, card_id, after, tell), dropped, offer)
        if used := list(dict.fromkeys([*body.get(SKILLS, []), *offer.used])):  # 只换一格的，别的格子用过的还算
            body = {**body, SKILLS: used}
        if picked := {x["id"]: x for x in [*body.get(CHOSEN, []), *chosen.current()]}:
            body = {**body, CHOSEN: list(picked.values())}
        with job.saving(dropped=dropped) as detail, novels.session(service.root, novel_id) as s:
            detail["draft_id"] = drafts.put(s, card_id, kind, body, said=said, stage_id=stage_id)

    return service.jobs.start(novel_id, card_id, KIND, label, work, {"draft": kind, **again}, keep=WRITE)


def question(
    model: BaseChatModel,
    role: str,
    m: Material,
    text: str,
    parse: Callable[[str, list[str] | None], Any],
    dropped: list[str],
    offer: Offer,
    *,
    system: str | None = None,
):
    """问一次，带上 Skill。回答以前能点名看一轮全文。parse 收 (回复, 最后一次才有的 dropped)，见 parsing.read_loose。"""

    @tool
    def look_up(names: list[str]) -> str:
        """看几样设定、人物现在的全文，和怎么变过来的。names 照抄材料里的名字，给了全文的也能查；只能点一次，要看的一次写全。"""
        return m.look_up(names)

    look_up.handle_validation_error = True
    return ask(
        model,
        role,
        text,
        lambda reply: parse(reply, None),
        _RETRIES,
        block=_BLOCK,
        system=system,
        tools=[look_up],
        offer=offer,
        lenient=lambda reply: parse(reply, dropped),
    )


def opinions(said: list[str], wish: str) -> list[str]:
    return [*said, wish.strip()] if wish.strip() else list(said)


# ---- 退回上一步 ----


def back_of(s: Session, card_id: str, picked: dict | None) -> dict | None:
    """这一份存下以前，卡上摆着的就是上一步的那一份，picked 是他在上面写的、挑的；什么都没摆的，是他写了字的空框。
    重来的，是原来记着的那一份。"""
    now = drafts.of_card(s, card_id)
    if picked is None:
        return now["body"].get(BACK) if now else None
    if now and now["kind"] in (drafts.CHAPTER, drafts.TURN):
        return {"kind": now["kind"], "body": now["body"] | picked, "said": now["said"]}
    return {"kind": drafts.CHAPTER, "body": {"ideas": [], "given": [], "turn": ""} | picked, "said": []}


def go_back(s: Session, found: dict) -> None:
    """先不定：把上一步的那一份摆回来，写过的、挑过的、改过的字都在。found 是刚丢掉的那一份。"""
    if not (back := found["body"].get(BACK)):
        return
    kind, body = back.get("kind", drafts.CHAPTER), back["body"]
    if kind == drafts.CHAPTER:
        stage = next(x for x in route.look(s, found["card_id"]).stages if x["id"] == found["stage_id"])
        turn = next_turn(stage)
        body = body | {"turn": turn["text"] if turn else ""}
    drafts.put(s, found["card_id"], kind, body, said=back["said"], stage_id=found["stage_id"])


def unfinished_words(s: Session, card_id: str) -> dict | None:
    """这张卡上停了、没补成的那一次，他写在框里的 {own, goal, write_turn}；没有是 None。"""
    job = job_store.broken(s, card_id, KIND, job_store.UNFINISHED)
    picked = job and job["detail"]["act"] in (drafts.TURN, drafts.BRIEF) and job["detail"]["given"].get("picked")
    if not picked or not (picked.get("own") or picked.get("write_turn")):
        return None
    return {k: picked[k] for k in ("own", "goal", "write_turn") if k in picked}


class Answer(BaseModel):
    """作者的回答。"""

    model_config = ConfigDict(extra="forbid")


def read_answer(shape: type[Answer], given: dict) -> Any:
    try:
        return shape.model_validate(given)
    except ValidationError as exc:
        raise fields.refusal(shape, exc) from exc
