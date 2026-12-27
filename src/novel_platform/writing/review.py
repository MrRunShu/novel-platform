"""写完一个阶段、写完整张卡以后看什么：什么时候该看，看的材料怎么拼，整张卡最后要收的尾。查出来怎么改在 polish。"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError
from novel_platform.llm.parsing import NonEmptyStr, validate
from novel_platform.storage import (
    cardstore,
    chapterstore,
    issues,
    novels,
    paragraphs,
    route,
    seeds,
    setting_text,
    setting_view,
    tiers,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import SettingChange
from novel_platform.userskills.offer import Offer
from novel_platform.writing.check import ask_review

_WHOLE_MAX = 40_000  # 整张卡的正文不超过这么多字就全给；再长给每章的概述，要引原句再取那一章
SEED_OPEN = "伏笔没收"  # 问题表里的种类


def due(root: Path, novel_id: str, card_id: str, chapter_id: str) -> tuple[str | None, bool]:
    """刚写完这一章以后该看什么：(写完了的阶段 id, 整张卡是不是写完了)。"""
    with novels.session(root, novel_id) as s:
        found = route.look(s, card_id)
    stage_id = next(x["stage_id"] for x in found.chapters if x["id"] == chapter_id)
    whole = ready(root, novel_id, card_id)
    return stage_id if stage_id and ready(root, novel_id, card_id, stage_id) else None, whole


def ready(root: Path, novel_id: str, card_id: str, stage_id: str | None = None) -> bool:
    """这个阶段（不给就是整张卡）能不能连起来读了：作者定了写到这里结束，章也都写完了。阶段只有一章的不用连起来读。"""
    with novels.session(root, novel_id) as s:
        found, finished = route.look(s, card_id), cardstore.card_row(s, card_id).finished
    if stage_id is None:
        ended, least, chapters = finished, 1, found.chapters
    else:
        ended, least = next(x["ended"] for x in found.stages if x["id"] == stage_id), 2
        chapters = [x for x in found.chapters if x["stage_id"] == stage_id]
    return ended and len(chapters) >= least and all(x["status"] == chapterstore.DONE for x in chapters)


def finished_chapters(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡写完的章，按先后；比 chapterstore 的多一格 stage_id。"""
    with novels.session(root, novel_id) as s:
        stage_of = {x["id"]: x["stage_id"] for x in route.look(s, card_id).chapters}
    chapters = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=(chapterstore.DONE,))
    return [{**x, "stage_id": stage_of[x["id"]]} for x in chapters]


def stage_problems(model: BaseChatModel, chapters: list[dict], bodies: dict[str, str], offer: Offer) -> list[dict]:
    """连着读一个阶段的正文。bodies 是这几章现在的正文 {章 id: 正文}。"""
    return ask_review(model, "stage_check", _whole(chapters, bodies), bodies, offer=offer)[0]


def _whole(chapters: list[dict], bodies: dict[str, str]) -> str:
    return "\n\n".join(f"## 第 {x['position']} 章 {x['title']}\n{bodies[x['id']].strip()}" for x in chapters)


def knock_on(
    model: BaseChatModel, root: Path, novel_id: str, card_id: str, edits: list[dict], offer: Offer
) -> list[dict]:
    """作者要改的几段（{chapter_id, index, before, after}）换掉以后，这张卡里别处因此对不上的 [{chapter_id, index, before, text}]。"""
    chapters = finished_chapters(root, novel_id, card_id)
    bodies = {x["id"]: x["body"] for x in chapters}
    changed = "\n\n".join(f"原来：{x['before']}\n改成：{x['after'] or '（删掉）'}" for x in edits)
    text, tool = _material(root, novel_id, chapters, bodies)
    found, _ = ask_review(model, "rework_check", f"{text}\n\n## 要改的几段\n{changed}", bodies, tool, offer)
    named = {(x["chapter_id"], x["index"]) for x in edits}
    return [
        {"chapter_id": x["chapter_id"], "index": x["index"], "before": block, "text": x["text"]}
        for x in found
        if (x["chapter_id"], x["index"]) not in named
        for block in [paragraphs.split(bodies[x["chapter_id"]])[x["index"]]]
    ]


# ---- 整张卡 ----


class _Raise(BaseModel):
    who: NonEmptyStr = Field(alias="谁")
    tier: NonEmptyStr = Field(alias="升到")
    why: NonEmptyStr = Field(alias="为什么")


def card_problems(
    model: BaseChatModel,
    root: Path,
    novel_id: str,
    card_id: str,
    chapters: list[dict],
    bodies: dict[str, str],
    offer: Offer,
) -> tuple[list[dict], list[dict]]:
    """(问题, 该升档的人 [{ref, name, tier, why}])。"""
    people = _people(root, novel_id, chapters, bodies)
    cast = "\n".join(f"- {x['name']}（{x['tier'] or '没定档'}）：出现在第 {x['where']} 章" for x in people.values())
    text, tool = _material(root, novel_id, chapters, bodies)
    user = f"{text}\n\n## 出场的人\n{cast}" if cast else text
    problems, reply = ask_review(model, "card_check", user, bodies, tool, offer)
    return problems, _raised(reply.get("该升档"), people)


def _material(root: Path, novel_id: str, chapters: list[dict], bodies: dict[str, str]) -> tuple[str, BaseTool | None]:
    """整张卡给模型看的样子，和要不要给它一个看全文的工具：不太长就全给，太长给每章的概述，自己挑着看。"""
    if sum(map(len, bodies.values())) <= _WHOLE_MAX:
        return _whole(chapters, bodies), None
    by_number = {x["position"]: bodies[x["id"]] for x in chapters}

    @tool
    def read_chapter(number: int) -> str:
        """看第几章的正文全文。要引原句的章，先看过再引。"""
        return by_number.get(number, "没有这一章")

    read_chapter.handle_validation_error = True
    return _digest(root, novel_id, chapters), read_chapter


def _digest(root: Path, novel_id: str, chapters: list[dict]) -> str:
    """每章的概述，和那一章记下的变化。"""
    with novels.session(root, novel_id) as s:
        told = {
            x["id"]: ["：".join(filter(None, setting_text.told(s, c))) for c in _changes(s, x["id"])] for x in chapters
        }
    return "\n\n".join(
        "\n".join([f"## 第 {x['position']} 章 {x['title']}（概述）", x["summary"], *(f"- {y}" for y in told[x["id"]])])
        for x in chapters
    )


def _changes(s: Session, chapter_id: str) -> list[SettingChange]:
    mine = SettingChange.chapter_id == chapter_id, SettingChange.field != fields.BORN
    return list(s.scalars(select(SettingChange).where(*mine).order_by(SettingChange.created)))


def _people(root: Path, novel_id: str, chapters: list[dict], bodies: dict[str, str]) -> dict[str, dict]:
    """正文里出场的人 {名字: {ref, name, tier, where}}，主角不列：没有更高的档了。重名的分不清，也不列。"""
    with novels.session(root, novel_id) as s:
        view = setting_view.read(s, setting_view.CHECK, timeline.after_chapter(chapters[-1]["id"]), items_of=[])
    names = [x["name"] for x in view.people]
    out = {}
    for x in view.people:
        where = [str(c["position"]) for c in chapters if x["name"] in bodies[c["id"]]]
        if where and x["tier"] != fields.TIERS[-1] and names.count(x["name"]) == 1:
            out[x["name"]] = {"ref": x["ref"], "name": x["name"], "tier": x["tier"], "where": "、".join(where)}
    return out


def _raised(said, people: dict[str, dict]) -> list[dict]:
    """名单上的人、真的往上升的才要。只是提醒，写得不对就不要这一条，不为它重问。"""
    out = []
    for data in said if isinstance(said, list) else []:
        try:
            x = validate(_Raise, data, "升档")
        except AgentOutputError:
            continue
        person = people.get(x.who)
        if person and tiers.rank(x.tier) > tiers.rank(person["tier"]):
            out.append({"ref": person["ref"], "name": x.who, "tier": x.tier, "why": x.why})
    return out


def wrap_up(root: Path, novel_id: str, card_id: str, raised: list[dict], *, auto: bool) -> list[str]:
    """整张卡写完的收尾：该升档的人、打算在这张卡收却没收的伏笔，记进问题表等作者定。
    完全不问时直接升档，返回要写进交代的话。"""
    notes = []
    with novels.session(root, novel_id) as s:
        for x in raised:
            issue_id = tiers.suggest(s, card_id, x["ref"], x["tier"], x["why"])
            if auto and issue_id:
                tiers.raise_tier(s, issue_id)
                notes.append(f"{x['name']}升为{x['tier']}：{x['why'].rstrip('。')}。")
        for chapter in route.look(s, card_id).chapters:
            for seed in seeds.planned_in(s, chapter["id"]):
                if not seed["closes"] or seed["closed"]:
                    continue
                text = f"打算在这张卡收的伏笔还没有收：{seed['what']}"
                if auto:
                    notes.append(text + "，留到后面。")
                else:
                    issues.add(s, SEED_OPEN, text, card_id=card_id, about=[f"seed:{seed['id']}"])
    return list(dict.fromkeys(notes))
