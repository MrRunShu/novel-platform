"""从现在接着往下干，下一步是什么：世界观 → 第一张故事卡 → 阶段卡 → 这一章写什么 → 写 → 下一章，
阶段写完了是下一张阶段卡，作者说这张故事卡结束了是下一张故事卡。

decide 只看给它的现状，不碰库；look 从库里取现状。总览、聊天、做完一件活的交代用的是同一个结果
{kind, label 按钮的字, text 一句话, target 去哪（引用）}。kind 对应哪个动作见 api/inbox.py。
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import card_names, cardstore, chapterstore, drafts, newcomers, novels, refs, route
from novel_platform.storage.jobs import WAITING
from novel_platform.storage.models import Card
from novel_platform.storage.timeline import Timeline

if TYPE_CHECKING:
    from novel_platform.service import Service

NO_PLANNED_CHAPTERS = "这张卡没有待写的章。请先定下一章写什么。"
WORLD_PAGE = "page:world"

World = Literal["done", "open", "asking", "busy"]  # 定好了 / 还没定完 / 停着等作者答 / AI 正在做


@dataclass(frozen=True)
class CardNow:
    id: str
    title: str
    busy: str = ""  # 占着它的活叫什么
    asking: bool = False  # 那件活停着等作者
    fresh: bool = False  # 头一张阶段卡以前，梗概里的新内容等他定；他说先放着的不算
    draft: str = ""  # 等他定的那份草稿是哪一种（drafts.KINDS），没有是空串
    unrecorded: int = 0  # 写完了、变化没记上的是第几章；没有是 0
    to_write: int = 0  # 下一个要写的是第几章；没有、还没定写什么都是 0
    finished: bool = False  # 他说这张卡写完了
    in_stage: bool = False  # 有一个阶段正写着
    next_no: int = 1  # 再定一章，是第几章


_DRAFTS = {
    drafts.STAGE: "阶段卡",
    drafts.CHAPTER: "这一章写什么",
    drafts.TURN: "转折点怎么选",
    drafts.BRIEF: "这一章写什么",
}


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
    if card.unrecorded:
        return _step("answer", "去看看", f"第 {card.unrecorded} 章的变化还没记上，先处理好再往下", here)
    if card.fresh:
        return _step("answer", "去定", f"{name}里有书里还没有的人和东西，等你定", here)
    if card.draft:
        return _step("answer", "去定", f"{name}的{_DRAFTS[card.draft]}等你定", here)
    if card.to_write:
        return _step("write", f"写第 {card.to_write} 章", f"写{name}的第 {card.to_write} 章", here)
    if card.finished:
        return _step("next_card", "新故事卡", f"{name}写完了，写下一张故事卡", "")
    if not card.in_stage:
        return _step("stage", "定阶段卡", f"定{name}的阶段卡，这一段要办成什么", here)
    return _step("chapter", f"定第 {card.next_no} 章", f"定{name}的第 {card.next_no} 章写什么", here)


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
    with novels.session(service.root, novel_id) as s:
        card = cardstore.card_row(s, card_id) if card_id else _latest(s)
        if card is None:
            return None
        card_id, title, finished = card.id, card_names.name_of(s, card.id), card.finished
        order, found, draft = Timeline(s), route.look(s, card_id), drafts.of_card(s, card_id)
        positions = {x["id"]: n for n, x in enumerate(found.chapters, 1)}
        following, blank = chapterstore.next_to_write(found.chapters), chapterstore.blank(found.chapters)
        to_write = (
            order.shown({"id": following["id"], "position": positions[following["id"]]})
            if following and not blank
            else 0
        )
        next_no, unrecorded = order.next_no(card_id, blank), order.number(order.unrecorded(card_id))
        new = None if found.stages or draft else newcomers.of_card(s, card_id)
    held = service.jobs.holder(novel_id, card_id)
    if held and held["id"] == but:
        held = None
    return CardNow(
        id=card_id,
        title=title,
        busy=held["label"] if held else "",
        asking=bool(held) and held["state"] == WAITING,
        fresh=bool(new) and not new["parked"],
        draft=draft["kind"] if draft else "",
        unrecorded=unrecorded,
        to_write=to_write,
        finished=finished,
        in_stage=bool(found.stages) and not found.stages[-1]["ended"],
        next_no=next_no,
    )


def _world(service: "Service", novel_id: str) -> World:
    now = service.opening.look(novel_id)
    if not now["step"]:  # 走完了；或者没走开书、自己加了设定
        return "open" if now["fresh"] else "done"
    if now["question"] and now["question"]["question"] and not now["question"]["paused"]:
        return "asking"
    return "busy" if service.jobs.holder(novel_id, novel_id) else "open"
