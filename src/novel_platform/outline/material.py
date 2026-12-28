"""给三种建议看的材料：每次都是单独的一次调用，不带聊天记录，要用的全在这里拼好。

说的都是这张故事卡写到的最后一章以后（一章都没写就是这张卡开头）的样子：在前面的卡接着写时，后面的卡里的事还没有发生。
会用上的东西带编号（F 伏笔、R 人物、S 势力、Z 写过的章），模型照抄编号，程序换成引用。
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform import story_so_far
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.context import joined, section, unlisted
from novel_platform.llm.loose import tell
from novel_platform.planning import volume_text
from novel_platform.planning.step_text import ending_text, stage_text
from novel_platform.planning.world_text import MAIN_TIERS, WHOLE_KINDS, planted_in, refs_text, world
from novel_platform.storage import (
    author_notes,
    cardstore,
    chapter_notes,
    chapterstore,
    deduction,
    ids,
    kinds,
    mdsections,
    novels,
    reviews,
    route,
    seeds,
    setting_edit,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card, Chapter, Character, Seed, Step
from novel_platform.storage.setting_view import Settings
from novel_platform.storage.timeline import Timeline

SEED, CHAPTER, STEP = "seed", "chapter", "step"
BACK = "back"  # 退回上一步时照它摆回来的那一份 {kind, body, said}，见 drafting.go_back；以前存的没有 kind，都是几条建议
MADE_FROM = "made_from"  # 草稿里记着它是照什么写的，形状见 _marks；不摆出去
_AWAY = 5  # 最近这么多章里没有他，算好久没出场
_AWAY_TOLD = 8


@dataclass
class Material:
    text: str
    stage: dict | None  # 这张卡的最后一个阶段，形状见 route.Route.stages；一个都没有是 None
    codes: dict[str, str]  # {编号: 引用}
    waiting: set[str]  # 没收的伏笔、好久没出场的人（引用）：有得用
    marks: dict[str, list]  # 这份材料里都有什么，存在草稿的 MADE_FROM 里，见 outdated
    _settings: Settings
    _looked: str = field(default="", init=False)

    def refs(self, said: list[str], dropped: list[str] | None = None, *, chapters: bool = False) -> list[str]:
        """回复里的编号 -> 引用。chapters 是能不能写章的编号。认不出的抛 AgentOutputError；dropped 见 parsing.read_loose。"""
        known = {code: ref for code, ref in self.codes.items() if chapters or not ref.startswith(f"{CHAPTER}:")}
        unknown = [x for x in said if x not in known]
        if unknown and dropped is None:
            raise AgentOutputError(f"这里不能写「{'、'.join(unknown)}」，编号要照抄材料里的，没有就空着")
        for x in unknown:
            tell(dropped, "引用的编号", x, "材料里没有")
        return list(dict.fromkeys(known[x] for x in said if x in known))

    @property
    def factions(self) -> dict[str, str]:
        """书里的势力 {名字: 引用}。"""
        return {x["name"]: x["ref"] for x in self._settings.entries if x["kind_id"] == kinds.FACTION}

    def look_up(self, names: list[str]) -> str:
        """名单上这几样的全文，和它们怎么变过来的，只给一轮；再点名，给的还是那一轮的。"""
        if self._looked:
            return f"{self._looked}\n\n只能点一次名，照手上有的写。"
        found = [x for x in self._settings.roster() if x["name"] in names]
        missing = [f"名单上没有「{x}」。" for x in names if x not in {y["name"] for y in found}]
        self._looked = joined(self._settings.text([x["ref"] for x in found], history=True), *missing)
        for x in found:  # 查过全文的，那份全文也是材料
            self.marks[x["ref"]] = [x["name"], _FULL, _mark(self._settings.text([x["ref"]]))]
        return self._looked


def read(
    root: Path, novel_id: str, card_id: str, model: BaseChatModel, tell: Callable[[int, int], None] | None = None
) -> Material:
    """前情还没缩过的当场让 model 缩，tell 见 story_so_far.read。"""
    written = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=(chapterstore.DONE,))
    last = written[-1] if written else _last_before(root, novel_id, card_id)
    so_far = story_so_far.read(root, novel_id, _until(card_id, written), model, tell)
    with novels.session(root, novel_id) as s:
        return _read(s, card_id, written, last, so_far)


def _until(card_id: str, written: list[dict]) -> timeline.Moment:
    return timeline.after_chapter(written[-1]["id"]) if written else timeline.before_card(card_id)


def _last_before(root: Path, novel_id: str, card_id: str) -> dict | None:
    """这张卡一章都没写：前面的卡里最近写完的一章，好接着它停下的地方。"""
    for card in reversed(timeline.approved_cards_before(root, novel_id, card_id)):
        if written := chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=(chapterstore.DONE,)):
            return written[-1]
    return None


def _read(s: Session, card_id: str, written: list[dict], last: dict | None, so_far: story_so_far.Recap) -> Material:
    order = Timeline(s)
    moment = _until(card_id, written)
    before = order.approved_before(card_id)
    if so_far.segments:  # 写过的卡在前情里
        begun = set(s.scalars(select(Chapter.card_id).where(Chapter.status == chapterstore.DONE)))
        before = [x for x in before if x not in begun]
    base = world(s, moment, before=before, when="眼下")
    settings, card = base.settings, cardstore.card_row(s, card_id)
    stages = route.look(s, card_id).stages
    stage = stages[-1] if stages else None

    every_seed, away = seeds.open_until(s, moment), _away(s, order, order.until(moment), settings)
    open_seeds = seeds.shortened(every_seed, seeds.referred(stage["refs"]) if stage else set())
    factions = [x for x in settings.entries if x["kind_id"] == kinds.FACTION]
    numbered = {
        "F": [ids.make_ref(SEED, x["id"]) for x in open_seeds],
        "R": [x["ref"] for x in settings.people],
        "S": [x["ref"] for x in factions],
        "Z": [ids.make_ref(CHAPTER, x["id"]) for x in written],
    }
    code_of = {ref: f"{letter}{n}" for letter, refs in numbered.items() for n, ref in enumerate(refs, 1)}

    def coded(ref: str, text: str) -> str:
        return f"- {code_of[ref]} {text}"

    # 前情没拼成时，最近的几章照旧讲
    near = so_far.one_by_one or {x["id"] for x in written[-story_so_far.RECENT :]}
    told = [
        coded(
            ids.make_ref(CHAPTER, x["id"]),
            f"第 {order.shown(x)} 章「{x['title']}」" + (f"：{x['summary'] or x['story']}" if x["id"] in near else ""),
        )
        for x in written
    ]
    if older := sum(x["id"] not in near for x in written):
        where = "，讲了什么看「前情」" if so_far.segments else ""
        told.insert(0, f"（更早的 {older} 章只列章名{where}）")
    elsewhere = {x["id"] for x in written} | ({last["id"]} if last else set())  # 「写过的章」和全文里有
    text = joined(
        base.text,
        section("作者不要的东西，别再提", "、".join(x["name"] for x in setting_edit.rejected(s))),
        section("这一卷", volume_text.for_cards(s, card.volume_id)),
        section("这张故事卡", card.body),
        section("作者对这张故事卡的要求", "\n".join(f"- {x}" for x in deduction.wishes(s, card_id))),
        section("想看的场景（还没写过的，每个只写一次）", "\n".join(f"- {x}" for x in _unseen(s, card))),
        section("前情", so_far.text(without=elsewhere)),
        section("这张卡写过的章", "\n".join(told)),
        section(
            "最近写完的一章，全文",
            f"第 {order.shown(last)} 章「{last['title']}」\n\n{last['body'].strip()}" if last else "",
        ),
        section("更早的一个阶段（写完了）", _ended_text(stages[-2]) if len(stages) > 1 else ""),
        _stage_section(s, order, settings, stage),
        section("主角眼下", _hero_now(s, order, order.until(moment), last)),
        section(
            "没收的伏笔",
            "\n".join(
                [
                    *unlisted(len(every_seed) - len(open_seeds), "个更早的"),
                    *(coded(ids.make_ref(SEED, x["id"]), x["what"] + planted_in(x["chapter_no"])) for x in open_seeds),
                ]
            ),
        ),
        section(
            "好久没出场的人",
            "\n".join(coded(x["ref"], f"{x['name']}：想要{x['wants']}，还没得到。最后在第 {x['no']} 章") for x in away),
        ),
        section(
            "人物和势力的编号",
            "、".join(f"{code_of[x['ref']]} {x['name']}" for x in [*settings.people, *factions]),
        ),
    )
    codes = {code: ref for ref, code in code_of.items()}
    waiting = {*numbered["F"], *(x["ref"] for x in away)}
    return Material(text, stage, codes, waiting, _marks(s, card_id, settings), settings)


# ---- 写好以后又改过没有 ----

_FULL, _LINE = "full", "line"


def _mark(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _marks(s: Session, card_id: str, settings: Settings) -> dict[str, list]:
    """材料里每一块的记号 {哪一块: [叫什么, 给的是全文还是一句话, 记号]}。前面的章只认是不是那一稿：
    审核会顺手改错字、重写概述，那不算剧情变了。"""
    found = route.look(s, card_id)
    done = [x["id"] for x in found.chapters if x["status"] == chapterstore.DONE]
    stage, card = (found.stages[-1] if found.stages else {}), cardstore.card_row(s, card_id)
    stage = {k: stage.get(k) for k in ("name", "situation", "goal", "pace", "ending", "refs", "turns", "before")}
    whole = {x["ref"] for x in settings.people if x["tier"] in MAIN_TIERS} | {*(stage["refs"] or [])}
    whole |= {x["ref"] for x in [*settings.entries, *settings.systems] if x.get("kind_id") in (None, *WHOLE_KINDS)}
    hero = {x["ref"] for x in settings.people if x["tier"] == MAIN_TIERS[0]}
    out = {
        x["ref"]: [
            "主角" if x["ref"] in hero else x["name"],
            _FULL if x["ref"] in whole else _LINE,
            _mark(settings.text([x["ref"]]) if x["ref"] in whole else x["line"]),
        ]
        for x in settings.roster()
    }
    wants = author_notes.told(s, author_notes.WANT, author_notes.NO)
    blocks = {
        "你的要求": wants,
        "卷纲": volume_text.for_cards(s, card.volume_id),
        "卡纲": mdsections.with_title(card.body, ""),  # 只改了名字不算
        "你对这张卡的要求": deduction.wishes(s, card_id),
        "阶段卡": stage,
        "前面写过的章": [done, reviews.drafts_now(s, done)],
    }
    told = {name: json.dumps(what, ensure_ascii=False, sort_keys=True) for name, what in blocks.items()}
    return out | {name: [name, _FULL, _mark(text)] for name, text in told.items()}


def outdated(s: Session, found: dict) -> list[str]:
    """草稿 found 写好以后，它的材料里改过的叫什么；没有是空的，以前存的草稿没记过，也是空的。
    只在名单上列过一句、草稿里又没写到的，改了不算。"""
    if not (before := found["body"].get(MADE_FROM)):
        return []
    done = [x for x in route.look(s, found["card_id"]).chapters if x["status"] == chapterstore.DONE]
    moment = timeline.after_chapter(done[-1]["id"]) if done else timeline.before_card(found["card_id"])
    settings = setting_view.read(s, setting_view.PLAN, moment)
    now = _marks(s, found["card_id"], settings)
    lines = {x["ref"]: _mark(x["line"]) for x in settings.roster()}
    fulls = {ref for ref, (_, how, _) in before.items() if how == _FULL and ref in lines}
    said = json.dumps({k: v for k, v in found["body"].items() if k not in (MADE_FROM, BACK)}, ensure_ascii=False)
    out = []
    for ref, (name, how, mark) in before.items():
        if ref in fulls:
            same = _mark(settings.text([ref])) == mark
        elif how == _LINE:
            same = name not in said or lines.get(ref) == mark
        else:
            same = ref in now and now[ref][2] == mark
        if not same:
            out.append(name)
    return list(dict.fromkeys(out))


def _hero_now(s: Session, order: Timeline, until: tuple, last: dict | None) -> str:
    """主角最想办成什么、上一章停在哪：下一章从这里长出来。没记过他想要什么的（以前写的章），让模型自己从正文里看。"""
    heroes = s.scalars(select(Character).where(Character.tier == fields.TIERS[-1]))
    wants = {x.name: want["text"] for x in heroes if (want := chapter_notes.want_at(order, x, until))}
    told = [f"- {name}最想办成的：{text}" for name, text in wants.items()]
    if last and not told:
        told = ["- 最想办成的：没有记下来，从最近写完的一章里看"]
    return "\n".join([*told, *([f"- 上一章停在：{last['end_state']}"] if last and last.get("end_state") else [])])


def _unseen(s: Session, card: Card) -> list[str]:
    """写到它的那一章删了，就又算没写过。"""
    return [x["text"] for x in card.scenes if not (x["used_in"] and s.get(Chapter, x["used_in"]))]


def _away(s: Session, order: Timeline, until: tuple, settings: Settings) -> list[dict]:
    """想要的东西还没得到、最近几章没出场的人 [{ref, name, wants, no 最后在全书第几章}]，出场晚的在前。那时以后写的不算。"""
    people = s.scalars(select(Character))
    wants = {fields.ref_of(x): want for x in people if (want := chapter_notes.want_at(order, x, until))}
    if not wants:
        return []
    done = [c for _, c in order.chapters if (at := order.chapter(c).at) < until and at in order.written]
    present = dict(s.execute(select(Chapter.id, Chapter.people).where(Chapter.id.in_(done))).all())
    lately = {ref for c in done[-_AWAY:] for ref in present[c]}
    out = []
    for x in settings.people:
        want = wants.get(x["ref"])
        if not want or x["tier"] == fields.TIERS[-1] or x["ref"] in lately or want["chapter_id"] not in present:
            continue
        seen = [c for c in done if x["ref"] in present[c]] or [want["chapter_id"]]
        out.append({"ref": x["ref"], "name": x["name"], "wants": want["text"], "no": order.number(seen[-1])})
    return sorted(out, key=lambda x: -x["no"])[:_AWAY_TOLD]


# ---- 阶段卡和它的引用内容 ----


def names_of(s: Session, refs: list[str]) -> dict[str, str]:
    """引用内容叫什么 {引用: 名字}，页面上显示也用它。能引用的有伏笔、人物、设定、写过的章、路线图上的一个点；
    不在了的不在返回里，别的种类报错。"""
    ours = {SEED: (Seed, "what"), CHAPTER: (Chapter, "title"), STEP: (Step, "event")}
    out = {}
    for ref in refs:
        kind, _, obj_id = ref.partition(":")
        if kind in (fields.PERSON, fields.ENTRY):
            out |= fields.names(s, [ref])
            continue
        if kind not in ours:
            raise InvalidInput("能引用的只有伏笔、人物、设定、写过的章和写过的一件事")
        model, cell = ours[kind]
        if row := s.get(model, ids.check_id(obj_id, "引用内容")):
            out[ref] = getattr(row, cell)
    return out


def _ended_text(stage: dict) -> str:
    """写完了、怎么收的尾已经记下的一个阶段：后面的不能当它没发生过。"""
    head = [f"名字：{stage['name']}", f"阶段目标：{stage['goal']}"]
    after = [f"主角写完时：{stage['after']}"] if stage["after"] else []
    return "\n".join([*head, *ending_text(stage), *after])


def _stage_section(s: Session, order: Timeline, settings: Settings, stage: dict | None) -> str:
    if stage is None:
        return ""
    names = names_of(s, stage["refs"])
    in_full = {x["ref"] for x in settings.people if x["tier"] in MAIN_TIERS}
    in_full |= {x["ref"] for x in settings.entries if x["kind_id"] in WHOLE_KINDS}
    if stage["ended"]:
        return section("上一个阶段（写完了）", stage_text(stage, names))
    return joined(
        section("眼下的阶段", stage_text(stage, names)),
        section("这个阶段的引用内容，一定要用到", refs_text(s, order, settings, list(names), but=in_full)),
    )
