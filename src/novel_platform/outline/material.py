"""给三种建议看的材料：每次都是单独的一次调用，不带聊天记录，要用的全在这里拼好。

说的都是这张故事卡写到的最后一章以后（一章都没写就是这张卡开头）的样子：在前面的卡接着写时，后面的卡里的事还没有发生。
会用上的东西带编号（F 伏笔、R 人物、S 势力、Z 写过的章），模型照抄编号，程序换成引用。
"""

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import tell
from novel_platform.planning import volume_text
from novel_platform.planning.world_text import MAIN_TIERS, WHOLE_KINDS, planted_in, refs_text, unlisted, world
from novel_platform.storage import (
    cardstore,
    chapter_notes,
    chapterstore,
    deduction,
    ids,
    kinds,
    novels,
    route,
    seeds,
    setting_edit,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card, Chapter, Character, Seed, Step
from novel_platform.storage.setting_view import Settings
from novel_platform.storage.timeline import Timeline

SEED, CHAPTER, STEP = "seed", "chapter", "step"
_AWAY = 5  # 最近这么多章里没有他，算好久没出场
_AWAY_TOLD = 8
_SEEDS_TOLD = 30  # 程序记的没收的伏笔，最多列最近的这么多个
_CHAPTERS_TOLD = 20  # 这张卡最近的这么多章讲写了什么，更早的只列章名


@dataclass
class Material:
    text: str
    stage: dict | None  # 这张卡的最后一个阶段，形状见 route.Route.stages；一个都没有是 None
    codes: dict[str, str]  # {编号: 引用}
    waiting: set[str]  # 没收的伏笔、好久没出场的人（引用）：有得用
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

    def look_up(self, names: list[str]) -> str:
        """名单上这几样的全文，只给一轮；再点名，给的还是那一轮的。"""
        if self._looked:
            return f"{self._looked}\n\n只能点一次名，照手上有的写。"
        found = [x for x in self._settings.roster() if x["name"] in names]
        missing = [f"名单上没有「{x}」。" for x in names if x not in {y["name"] for y in found}]
        self._looked = joined(self._settings.text([x["ref"] for x in found]), *missing)
        return self._looked


def read(root: Path, novel_id: str, card_id: str) -> Material:
    written = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=(chapterstore.DONE,))
    last = written[-1] if written else _last_before(root, novel_id, card_id)
    with novels.session(root, novel_id) as s:
        return _read(s, card_id, written, last)


def _last_before(root: Path, novel_id: str, card_id: str) -> dict | None:
    """这张卡一章都没写：前面的卡里最近写完的一章，好接着它停下的地方。"""
    for card in reversed(timeline.approved_cards_before(root, novel_id, card_id)):
        if written := chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=(chapterstore.DONE,)):
            return written[-1]
    return None


def _read(s: Session, card_id: str, written: list[dict], last: dict | None) -> Material:
    order = Timeline(s)
    moment = timeline.after_chapter(written[-1]["id"]) if written else timeline.before_card(card_id)
    base = world(s, moment, before=order.approved_before(card_id), when="眼下")
    settings, card = base.settings, cardstore.card_row(s, card_id)
    stages = route.look(s, card_id).stages
    stage = stages[-1] if stages else None

    every_seed, away = seeds.open_until(s, moment), _away(s, order, order.until(moment), settings)
    open_seeds = _seeds_told(every_seed, stage)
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

    told = [
        coded(
            ids.make_ref(CHAPTER, x["id"]),
            f"第 {order.shown(x)} 章「{x['title']}」" + ("" if older else f"：{x['summary'] or x['story']}"),
        )
        for older, x in ((n < len(written) - _CHAPTERS_TOLD, x) for n, x in enumerate(written))
    ]
    if len(written) > _CHAPTERS_TOLD:
        told.insert(0, f"（更早的 {len(written) - _CHAPTERS_TOLD} 章只列章名）")
    text = joined(
        base.text,
        section("作者不要的东西，别再提", "、".join(x["name"] for x in setting_edit.rejected(s))),
        section("这一卷", volume_text.for_cards(s, card.volume_id)),
        section("这张故事卡", card.body),
        section("作者对这张故事卡的要求", "\n".join(f"- {x}" for x in deduction.wishes(s, card_id))),
        section("想看的场景（还没写过的，每个只写一次）", "\n".join(f"- {x}" for x in _unseen(s, card))),
        section("这张卡写过的章", "\n".join(told)),
        section(
            "最近写完的一章，全文",
            f"第 {order.shown(last)} 章「{last['title']}」\n\n{last['body'].strip()}" if last else "",
        ),
        section("更早的一个阶段（写完了）", _ended_text(stages[-2]) if len(stages) > 1 else ""),
        _stage_section(s, order, settings, stage),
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
    return Material(text, stage, codes, {*numbered["F"], *(x["ref"] for x in away)}, settings)


def _seeds_told(every: list[dict], stage: dict | None) -> list[dict]:
    """作者手记的、阶段卡上引用的都列；程序从正文里记的一章就有几个，只列最近的。"""
    named = set(stage["refs"]) if stage else set()
    first = [x["id"] for x in every if not x["noted"] or ids.make_ref(SEED, x["id"]) in named]
    told = {*first, *[x["id"] for x in every if x["id"] not in first][-_SEEDS_TOLD:]}
    return [x for x in every if x["id"] in told]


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
        if not want or x["ref"] in lately or want["chapter_id"] not in present:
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


_STAGE_CELLS = {
    "name": "名字",
    "situation": "处境",
    "goal": "阶段目标",
    "pace": "节奏",
    "before": "主角开始时",
    "after": "主角写完时",
    "last_ending": "上一个阶段的结尾",
    "last_outcome": "上一个阶段的目标",
}


def stage_text(stage: dict, names: dict[str, str]) -> str:
    """一张阶段卡写给模型看，定下的、还没定的都行。names 见 names_of。"""
    told = [f"{title}：{stage[cell]}" for cell, title in _STAGE_CELLS.items() if stage.get(cell)]
    told += _ending_text(stage)
    told += [f"转折点（{'写过了' if x['chapter_id'] else '还没写'}）：{x['text']}" for x in stage["turns"]]
    if names:
        told.append(f"引用内容：{'、'.join(names.values())}")
    return "\n".join(told)


def _ending_text(stage: dict) -> list[str]:
    """结尾这一格写完以后才换成真写出来的；没换以前说清只是打算，不当成已经发生。"""
    outcome = stage.get("outcome")
    title = "结尾" if outcome or stage.get("after") else "打算怎么收尾"
    told = ((title, stage["ending"]), ("目标的结果", outcome))
    return [f"{label}：{text}" for label, text in told if text]


def _ended_text(stage: dict) -> str:
    """写完了、怎么收的尾已经记下的一个阶段：后面的不能当它没发生过。"""
    head = [f"名字：{stage['name']}", f"阶段目标：{stage['goal']}"]
    after = [f"主角写完时：{stage['after']}"] if stage["after"] else []
    return "\n".join([*head, *_ending_text(stage), *after])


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
