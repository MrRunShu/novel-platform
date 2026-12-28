"""写完一段、写完整张卡以后看什么：看的材料怎么拼，回复怎么读，整张卡最后要收的尾。该不该看在 storage/reviews.py，查出来怎么改在 polish。

给模型看的章号就是全书第几章，和页面上的一样：它写在毛病里的「第 5 章」作者看到时不用再换算。
"""

from dataclasses import dataclass
from functools import partial
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import bulleted, joined, section
from novel_platform.llm.loose import Number, Numbers
from novel_platform.llm.parsing import NonEmptyStr, Reply, extract_json, validate
from novel_platform.planning.step_text import stage_text, step_text
from novel_platform.planning.world_text import planted_in
from novel_platform.storage import (
    author_notes,
    chapterstore,
    deduction,
    issues,
    novels,
    paragraphs,
    reviews,
    route,
    route_cells,
    seeds,
    setting_text,
    setting_view,
    tiers,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import SettingChange
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills.offer import Offer
from novel_platform.writing import route_ideas
from novel_platform.writing.check import BLOCK, ask_review, find

_WHOLE_MAX = 40_000  # 整张卡的正文不超过这么多字就全给；再长给每章的概述，要引原句再取那一章
SEED_OPEN = "伏笔没收"  # 问题表里的种类
FLAW = "审核"  # 审一段挑出来的小毛病，记在 rounds 里的类别
_BEFORE, _BEFORE_MOST = 2, 20  # 这一段前面至少讲最后几章；同一个阶段的都讲，最多这么多


def finished_chapters(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡写完的章，按先后；比 chapterstore 的多一格 stage_id，position 换成全书第几章。"""
    chapters = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=(chapterstore.DONE,))
    with novels.session(root, novel_id) as s:
        order, stage_of = Timeline(s), {x["id"]: x["stage_id"] for x in route.look(s, card_id).chapters}
    return [{**x, "stage_id": stage_of[x["id"]], "position": order.shown(x)} for x in chapters if x["id"] in stage_of]


# ---- 一段 ----


@dataclass
class Found:
    """审一段的结果。flaws 是改几段字就好的，形状见 check，sort 是它属于哪一类内容；opinions 是要作者定的
    [{chapter_id, text, how, affects 会影响哪几章, idea 提议怎么改图，不是改图的是 None}]；dropped 是写得不对、丢掉了几条。"""

    flaws: list[dict]
    opinions: list[dict]
    dropped: int


class _Flaw(Reply):
    quote: NonEmptyStr = Field(alias="原句")
    text: NonEmptyStr = Field(alias="毛病")
    how: str = Field("", alias="怎么改")
    sort: str = Field("", alias="哪一类")


class _Opinion(route_ideas.Said):
    number: Number = Field(alias="第几章")
    text: NonEmptyStr = Field(alias="毛病")
    how: str = Field("", alias="怎么改")
    op: str = Field("", alias="改图")
    affects: Numbers = Field([], alias="影响")


def span_problems(
    model: BaseChatModel,
    root: Path,
    novel_id: str,
    card_id: str,
    chapters: list[dict],
    bodies: dict[str, str],
    offer: Offer,
) -> Found:
    """连着读挨着的几章。chapters 是 finished_chapters 里的几项，bodies 是它们现在的正文 {章 id: 正文}。
    几条里有写得不对的先重问一次，还不对就丢掉那几条，别的照收。"""
    every = finished_chapters(root, novel_id, card_id)
    chapters = [x for x in chapters if x["id"] in {y["id"] for y in every}]
    text, tool = _material(root, novel_id, chapters, bodies)
    with novels.session(root, novel_id) as s:
        user = joined(offer.section(), _around(s, card_id, chapters, every), section("要看的几章", f"\n{text}"))
    numbers = {x["position"]: x["id"] for x in every}
    parse = partial(_read_span, bodies=bodies, numbers=numbers)
    tools = [*([tool] if tool else []), *offer.tools()]
    given = {"block": BLOCK, "tools": tools, "looked": offer.again, "lenient": partial(parse, strict=False)}
    return ask(model, "stage_review", user, parse, 1, **given)


def _around(s: Session, card_id: str, chapters: list[dict], every: list[dict]) -> str:
    """正文以外要知道的：阶段卡，写了哪几件事，这一段前面讲了什么，没收的伏笔，作者的要求，已经提过的。"""
    found, mine = route.look(s, card_id), {x["id"] for x in chapters}
    stages = {x["stage_id"] for x in chapters}
    cards = [stage_text(x, {}) for x in found.stages if x["id"] in stages]
    steps_of = {x["id"]: x["step_ids"] for x in found.chapters}
    points = [
        f"第 {chapter['position']} 章：{step_text(found.step(i))}"
        for chapter in chapters
        for i in steps_of.get(chapter["id"], ())
    ]
    ahead = every[: next(n for n, x in enumerate(every) if x["id"] in mine)]
    near = [x for n, x in enumerate(ahead, 1) if x["stage_id"] in stages or n > len(ahead) - _BEFORE][-_BEFORE_MOST:]
    open_seeds = seeds.open_until(s, timeline.after_chapter(chapters[-1]["id"]))
    asked = [f"{label}：{x}" for label, x in author_notes.told(s, author_notes.WANT, author_notes.NO)]
    told = [x["text"] for x in issues.unsolved(s, card_id) if x["chapter_id"] in mine]
    told += [x["text"] for row in reviews.listing(s, card_id) for x in row["ideas"] if x["chapter_id"] in mine]
    return joined(
        section("阶段卡", "\n\n".join(cards)),
        section("这一段写了哪几件事", bulleted(points)),
        section(
            "这一段前面讲了什么", bulleted([f"第 {x['position']} 章：{x['summary']}" for x in near if x["summary"]])
        ),
        section(
            "没收的伏笔",
            bulleted(
                [
                    x["what"] + planted_in(x["chapter_no"])
                    for x in seeds.shortened(open_seeds, set())
                    if not x["closed_later"]
                ]
            ),
        ),
        section("作者的要求", bulleted([*asked, *deduction.wishes(s, card_id)])),
        section("已经提过的意见", bulleted(list(dict.fromkeys(told)))),
    )


def _read_span(reply: str, *, bodies: dict[str, str], numbers: dict[int, str], strict: bool = True) -> Found:
    """「目标的结果」「主角的变化」只为让模型先想清楚再挑，这里不收。"""
    data = extract_json(reply)
    small, big = data.get("小改", []), data.get("要作者定", [])
    if not isinstance(small, list) or not isinstance(big, list) or not {"小改", "要作者定"} & data.keys():
        raise AgentOutputError("要有「小改」「要作者定」这两份列表，没有就写空列表")
    out, wrong = Found([], [], 0), []
    for read, items, into in ((_flaw, small, out.flaws), (_opinion, big, out.opinions)):
        for x in items:
            try:
                into.append(read(x, bodies, numbers, strict))
            except AgentOutputError as exc:
                wrong.append(str(exc))
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    out.dropped = len(wrong)
    return out


def _flaw(data, bodies: dict[str, str], numbers: dict[int, str], strict: bool) -> dict:
    """在哪一章以原句为准：抄了原句就找得到，章号写没写对都一样。"""
    said = validate(_Flaw, data, "一处小改")
    if not (at := find(said.quote, bodies)):
        raise AgentOutputError(f"正文里没有「{said.quote[:30]}」：原句要逐字照抄，只抄一段里的")
    text = f"{said.text.rstrip('。')}。{said.how}" if said.how else said.text
    sort = said.sort if said.sort in (route_ideas.TURNING, *route_cells.POINT_KINDS) else ""
    where = {"chapter_id": at[0], "index": at[1]}
    return {**where, "kind": FLAW, "wrong": True, "quote": said.quote, "text": text, "against": "", "sort": sort}


def _opinion(data, bodies: dict[str, str], numbers: dict[int, str], strict: bool) -> dict:
    """改图的那几格写得不全：最后一次就不当改图的提议，意见照留。"""
    said = validate(_Opinion, data, "一条要作者定的")
    chapter_id = numbers.get(said.number)
    if chapter_id not in bodies:
        raise AgentOutputError(f"「第几章」写了 {said.number}，这一段里没有这一章")
    idea = None
    try:
        idea = route_ideas.read(said.op, said, chapter_id, numbers) if said.op else None
    except AgentOutputError:
        if strict:
            raise
    affects = [numbers[n] for n in dict.fromkeys(said.affects) if n in numbers]
    return {"chapter_id": chapter_id, "text": said.text, "how": said.how, "affects": affects, "idea": idea}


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
    """这几章给模型看的样子，和要不要给它一个看全文的工具：不太长就全给，太长给每章的概述，自己挑着看。"""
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
