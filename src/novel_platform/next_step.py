"""从现在接着往下干，下一步是什么：世界观 → 第一张故事卡 → 推演 → 分章 → 写 → 下一张故事卡。

decide 只看给它的现状，不碰库；look 从库里取现状。总览、聊天、「交给 AI」用的是同一个结果
{kind, label 按钮的字, text 一句话, target 去哪（引用）}。kind 对应哪个动作见 api/inbox.py。
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import cardstore, changes, chapter_plans, chapterstore, mdsections, novels, refs
from novel_platform.storage.jobs import WAITING
from novel_platform.storage.models import Card, ChapterPlan, Deduction, Step, StepChapter
from novel_platform.storage.timeline import Timeline

if TYPE_CHECKING:
    from novel_platform.service import Service

NO_PLANNED_CHAPTERS = "这张卡没有待写的章。请先分章，或加一章并写明这一章要讲什么。"
WORLD_PAGE = "page:world"

World = Literal["done", "open", "asking", "busy"]  # 定好了 / 还没定完 / 停着等作者答 / AI 正在做


@dataclass(frozen=True)
class CardNow:
    id: str
    title: str
    busy: str = ""  # 占着它的活叫什么
    asking: bool = False  # 那件活停着等作者
    plan_ready: bool = False  # 分好的章等他采纳
    halfway: bool = False  # 推演推到一半停了
    to_write: int = 0  # 下一个要写的是第几章；没有是 0
    unsplit: bool = False  # 有的步还没分进章
    ended: bool = False  # 推到了终点


def decide(card: CardNow | None, *, world: World = "done", notes: bool = False) -> dict:
    """card 是没有故事卡时为 None；notes 是作者有没处理的意见。"""
    if card is None:
        return _before_cards(world)
    here, name = refs.card_ref(card.id), f"「{card.title}」"
    if card.asking:
        return _step("answer", "去回答", f"{card.busy}停着，等你选", here)
    if card.busy:
        return _step("busy", "", f"正在{card.busy}", here)
    if notes:
        return _step("notes", "照意见修改", "先照你写的意见改", here)
    if card.plan_ready:
        return _step("answer", "查看分章方案", f"{name}的分章方案等你采用", here)
    if card.halfway:
        return _step("push", "接着推演", f"{name}推演到一半，接着推", here)
    if card.to_write:
        return _step("write", f"写第 {card.to_write} 章", f"写{name}的第 {card.to_write} 章", here)
    if card.unsplit:
        return _step("plan", "分章", f"把{name}推好的剧情分成章", here)
    if not card.ended:
        return _step("push", "开始推演", f"推演{name}的剧情", here)
    return _step("next_card", "新故事卡", f"{name}写完了，写下一张故事卡", "")


def _before_cards(world: World) -> dict:
    if world == "asking":
        return _step("answer", "去回答", "世界观还有要你定的", WORLD_PAGE)
    if world == "busy":
        return _step("busy", "", "正在定世界观和主角", WORLD_PAGE)
    if world == "open":
        return _step("world", "定世界观", "先定下世界观和主角", WORLD_PAGE)
    return _step("first_card", "新故事卡", "写第一张故事卡", "")


def _step(kind: str, label: str, text: str, target: str) -> dict:
    return {"kind": kind, "label": label, "text": text, "target": target}


# ---- 取现状 ----


def look(service: "Service", novel_id: str, card_id: str | None = None, *, notes: bool = False) -> dict:
    """card_id 不给就看最近动过的那张故事卡。"""
    card = card_now(service, novel_id, card_id)
    return decide(card, world="done" if card else _world(service, novel_id), notes=notes)


def _latest(s: Session) -> Card | None:
    shown = select(Card).where(Card.pending != cardstore.PENDING_REJECTED)
    return s.scalar(shown.order_by(Card.updated_at.desc(), Card.id.desc()).limit(1))


def card_now(service: "Service", novel_id: str, card_id: str | None, *, but: str = "") -> CardNow | None:
    """but 是一件正要收尾的活，当它已经不占着这张卡了。"""
    root = service.root
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id) if card_id else _latest(s)
        if card is None:
            return None
        card_id, title, endpoint = card.id, mdsections.card_title(card.body), card.endpoint
        plan = s.scalar(select(ChapterPlan.state).where(ChapterPlan.card_id == card_id))
        split = select(StepChapter.step_id)
        unsplit = select(Step.id).where(Step.card_id == card_id, Step.draft_of.is_(None), Step.id.not_in(split))
        has_unsplit = s.scalar(unsplit.limit(1)) is not None
        runs = [
            (
                x.id,
                x.account is None,
                bool(x.progress.get("ended")) and x.progress.get("endpoint", endpoint) == endpoint,
            )
            for x in s.scalars(select(Deduction).where(Deduction.card_id == card_id).order_by(Deduction.created))
        ]
    undone = changes.undone_among(root, novel_id, [run_id for run_id, _, _ in runs])
    alive = [(half, ended) for run_id, half, ended in runs if not undone.get(run_id)]
    held = service.jobs.holder(novel_id, card_id)
    if held and held["id"] == but:
        held = None
    chapters = chapterstore.chapter_index(root, novel_id, card_id)
    to_write = 0
    if following := chapterstore.next_to_write(chapters):
        with novels.session(root, novel_id) as s:
            to_write = Timeline(s).shown({"id": following["id"], "position": chapters.index(following) + 1})
    return CardNow(
        id=card_id,
        title=title,
        busy=held["label"] if held else "",
        asking=bool(held) and held["state"] == WAITING,
        plan_ready=plan == chapter_plans.READY,
        halfway=bool(alive) and alive[-1][0],
        to_write=to_write,
        unsplit=has_unsplit,
        ended=any(ended for _, ended in alive),
    )


def _world(service: "Service", novel_id: str) -> World:
    now = service.opening.look(novel_id)
    if not now["step"]:  # 走完了；或者没走开书、自己加了设定
        return "open" if now["fresh"] else "done"
    if now["question"] and now["question"]["question"] and not now["question"]["paused"]:
        return "asking"
    return "busy" if service.jobs.holder(novel_id, novel_id) else "open"
