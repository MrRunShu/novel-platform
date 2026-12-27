"""给模型看的底子：这本书到某个时候为止的世界、人物、前面的卡、没完的线。推演、想点子、写卷纲共用。"""

from collections.abc import Container
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform.llm.context import joined, section
from novel_platform.skills import library, retrieve
from novel_platform.storage import author_notes, deduction, kinds, lines, novels, setting_view
from novel_platform.storage.models import Chapter, Seed, Step
from novel_platform.storage.setting_view import Settings
from novel_platform.storage.timeline import Moment, Timeline

MAIN_TIERS = ("主角", "主要人物")
WHOLE_KINDS = (kinds.PREMISE, kinds.LAW)  # 这两类每次都给全文，别的只给名单
_CARDS_TOLD = 12  # 前面的卡最多讲这么多张
_TIPS = 3  # 每次最多带几份写作技巧


@dataclass(frozen=True)
class World:
    """一本书到某个时候为止、写成文字的底子。"""

    settings: Settings
    text: str


def open_lines(listed: list[dict], proposed: list[str] = (), *, candidates: bool = False) -> str:
    """还没完的故事线。listed 是 lines.list_lines 的结果，proposed 是这次提出来、还没点头的。candidates：留着以后用的候选也列上。"""
    found = [x for x in listed if (x["state"] == "" and x["open"]) or x["id"] in proposed]
    waiting = [x for x in listed if x["state"] == lines.CANDIDATE] if candidates else []
    told = [f"- {x['name']}：{x['role']}" for x in found]
    told += [f"- {x['name']}（候选，还没开始写，合适就用上，名字照抄）：{x['role']}" for x in waiting]
    return section("还没完的故事线", "\n".join(told))


def world(
    s: Session,
    moment: Moment,
    *,
    before: list[str],
    born: set[str] = frozenset(),
    when: str = "故事卡开头时",
) -> World:
    """when 是 moment 说给模型听是什么时候。before 是排在前面的卡；born 是这张卡自己带出来的设定，不放进这里：它们一步步冒出来，放进来开头就不是每次都一样了。"""
    settings = setting_view.read(s, setting_view.PLAN, moment)
    whole = [x["ref"] for x in settings.entries if x["kind_id"] in WHOLE_KINDS] + [x["ref"] for x in settings.systems]
    people = [x["ref"] for x in settings.people if x["tier"] in MAIN_TIERS]
    shown = {*whole, *people, *born}
    roster = [f"- {x['name']}（{x['kind']}）：{x['line']}" for x in settings.roster() if x["ref"] not in shown]
    cards = deduction.earlier_cards(s, before[-_CARDS_TOLD:])
    text = joined(
        section("作者不想要的", "\n".join(f"- {x.rule or x.words}" for x in author_notes.alive(s, author_notes.NO))),
        section("作者想要的", "\n".join(f"- {x}" for _, x in author_notes.told(s, author_notes.WANT))),
        section("世界的规则", settings.text([x for x in whole if x not in born])),
        section(f"主要人物（{when}的样子）", settings.text([x for x in people if x not in born])),
        section("别的人和设定，只列名单", "\n".join(roster)),
        section("前面的故事卡", "\n".join([*unlisted(len(before) - len(cards), "张更早的"), *map(_card_line, cards)])),
    )
    return World(settings, text)


def unlisted(count: int, what: str) -> list[str]:
    """名单截短了，说一声还有多少没列：不说，模型会以为就这些。"""
    return [f"（还有 {count} {what}没列在这里）"] if count > 0 else []


def _card_line(card: dict) -> str:
    return f"- {card['name']}：{card['story']}" + (f" 停在：{card['endpoint']}" if card["endpoint"] else "")


def planted_in(no: int) -> str:
    """伏笔是第几章埋的，接在它后面说；那一章删了、说不出第几章的是空串。"""
    return f"（第 {no} 章埋的）" if no else ""


def refs_text(s: Session, order: Timeline, settings: Settings, refs: list[str], *, but: Container[str] = ()) -> str:
    """作者在阶段卡上点了名的：人物和设定给全文（but 里的别处已经给过全文，不再给），伏笔、写过的章、写过的一件事说清是什么、
    在哪一章，一样一行。已经删掉的不出现。"""
    out = []
    for kind, _, obj_id in (x.partition(":") for x in refs):
        if kind == "seed" and (seed := s.get(Seed, obj_id)):
            out.append(f"- 伏笔：{seed.what}{planted_in(order.number(seed.chapter_id))}")
        elif kind == "chapter" and (row := s.get(Chapter, obj_id)):
            no = order.number(obj_id)
            out.append(f"- {f'第 {no} 章' if no else '写过的'}「{row.title}」：{row.summary or row.story}")
        elif kind == "step" and (step := s.get(Step, obj_id)):
            out.append(f"- 写过的事：{step.event}")
    return joined(settings.text([x for x in refs if x not in but]), "\n".join(out))


def tips(novel_id: str, root: Path, task: str, *said: tuple[str, str]) -> str:
    """搜写作技巧。没启用、没搜到是空串，照常往下干。"""
    tags = novels.get_meta(root, novel_id)["tags"]
    return library.render(retrieve.find(retrieve.make_query(task, tags=tags, fields=list(said)))[:_TIPS])
