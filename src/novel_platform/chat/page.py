"""作者发话时在哪一页：世界观、线库、某一卷、某张故事卡。换页只换随这句话带去的东西，提示词和工具都不变。

where 是一两句「他在哪、正在发生什么」，每句话都带；material 是这一页要用的材料，一块一块分开，变了的那块才再带一次。
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform import deduce, inbox, next_step
from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.planning.step_text import step_text
from novel_platform.storage import (
    author_notes,
    cardstore,
    chapterstore,
    deduction,
    ids,
    lines,
    mdsections,
    novels,
    refs,
    route,
    seeds,
    setting_view,
    timeline,
    volumes,
    volumestore,
)
from novel_platform.storage import jobs as job_store

if TYPE_CHECKING:
    from novel_platform.service import Service

WORLD, LINES, VOLUME, CARD = "world", "lines", "volume", "card"
_AIMS = {"opening": "起点", "endpoint": "终点", "pace": "节奏"}
_WAITING_MOST = 5  # 等他定的事最多说这么多件


@dataclass(frozen=True)
class Page:
    kind: str
    id: str = ""  # 哪一卷、哪张卡


def parse(scope: object) -> Page:
    """world / lines / volume:<卷id> / card:<卡id>。只看形状。"""
    kind, _, obj_id = scope.partition(":") if isinstance(scope, str) else ("", "", "")
    if kind in (VOLUME, CARD):
        return Page(kind, ids.check_id(obj_id, "页面"))
    if scope in (WORLD, LINES):
        return Page(kind)
    raise InvalidInput(f"页面必须是 world、lines、volume:<卷id> 或 card:<卡id>：{scope!r}")


def check(service: "Service", novel_id: str, page: Page) -> None:
    """书、卷、卡要在。"""
    novels.novel_dir(service.root, novel_id)
    if page.kind == VOLUME:
        volumestore.read_volume(service.root, novel_id, page.id)
    elif page.kind == CARD:
        cardstore.card_volume(service.root, novel_id, page.id)


# ---- 他在哪、正在发生什么 ----


def where(service: "Service", novel_id: str, page: Page) -> str:
    running = [x["label"] for x in service.jobs.snapshot(novel_id)["jobs"] if x["state"] == job_store.RUNNING]
    waiting = [f"「{x['title']}」" for x in inbox.listing(service, novel_id)][:_WAITING_MOST]
    step = next_step.look(service, novel_id, page.id if page.kind == CARD else None)
    told = [f"他在{_name(service, novel_id, page)}。"]
    if running:
        told.append(f"后台正在做：{'、'.join(running)}。")
    if waiting:
        told.append(f"摆在他面前、等他自己点的：{'、'.join(waiting)}。")
    if step["kind"] not in ("busy", "answer"):
        told.append(f"他让你接着往下做时，下一步是：{step['text']}。")
    return "\n".join(told)


def _name(service: "Service", novel_id: str, page: Page) -> str:
    if page.kind == WORLD:
        return "世界观页"
    if page.kind == LINES:
        return "线库页"
    if page.kind == VOLUME:
        return f"卷「{_volume_name(service, novel_id, page.id)}」的卷纲页（{refs.volume_ref(page.id)}）"
    card = cardstore.read_card(service.root, novel_id, page.id)
    return f"故事卡「{card['title']}」的页面（{refs.card_ref(page.id)}）"


def _volume_name(service: "Service", novel_id: str, volume_id: str) -> str:
    return mdsections.volume_label(volumestore.read_volume(service.root, novel_id, volume_id)["name"])


# ---- 材料 ----


def material(service: "Service", novel_id: str, page: Page) -> dict[str, str]:
    """{哪一块: 全文}。空着的块也在，这样删空了说得出来。"""
    root = service.root
    with novels.session(root, novel_id) as s:
        settings = setting_view.read(s, setting_view.PLAN, timeline.so_far(s), items_of=[]).roster()
        wishes = _wishes(s)
    blocks = {
        "book": context.titled("这本书", context.book_line(novels.get_meta(root, novel_id))),
        "settings": context.titled("设定和人物的目录", context.roster(settings)),
        "lines": context.titled("故事线的目录", context.line_roster(lines.list_lines(root, novel_id))),
        "seeds": context.titled("没收的伏笔", context.seed_lines(seeds.unclosed_seeds(root, novel_id))),
        "wishes": context.titled("作者说过的要求", wishes),
    }
    more = {CARD: _card, VOLUME: _volume}.get(page.kind)
    return blocks | (more(service, novel_id, page.id) if more else {})


def _wishes(s: Session) -> str:
    labels = {
        author_notes.WANT: "想要",
        author_notes.NO: "不要",
        author_notes.THEME: "想表达",
        author_notes.KEEP: "以后用",
    }
    return "\n".join(
        f"- {label}：{x.rule or x.words}" for kind, label in labels.items() for x in author_notes.alive(s, kind)
    )


def _card(service: "Service", novel_id: str, card_id: str) -> dict[str, str]:
    root, held = service.root, service.jobs.holder(novel_id, card_id)
    card = cardstore.read_card(root, novel_id, card_id)
    with novels.session(root, novel_id) as s:
        aims, found = deduction.aims(s, card_id), route.read(s, card_id)
    told = [card["body"], ""]
    told += [f"{label}：{aims[key]}" for key, label in _AIMS.items() if aims[key]]
    if volume_id := card["volume_id"]:
        told.append(f"它在卷「{_volume_name(service, novel_id, volume_id)}」里（{refs.volume_ref(volume_id)}）")
    name = card["title"]
    out = {
        f"card:{card_id}": context.titled(f"故事卡「{name}」", "\n".join(told)),
        f"chapters:{card_id}": context.titled(
            f"「{name}」的章", "\n".join(_chapter(n, c) for n, c in enumerate(found.chapters, 1))
        ),
    }
    if held is None or held["kind"] != deduce.KIND:  # 正推着的时候步一直在变，推完再带
        rows = [row for x in found.stages for row in _stage(x, found.steps_in(x["id"]))]
        out[f"steps:{card_id}"] = context.titled(f"「{name}」推好的剧情，分阶段，一步一行", "\n".join(rows))
    return out


def _stage(x: dict, steps: list[dict]) -> list[str]:
    head = (
        f"### 阶段「{x['name']}」（stage:{x['id']}）{x['intro']}"
        if steps
        else f"### 只写了梗概（stage:{x['id']}）：{x['premise']}"
    )
    return [head, *(f"- 第 {y['n']} 步（step:{y['id']}）{step_text(y)}" for y in steps)]


def _chapter(n: int, c: dict) -> str:
    name = f"第 {n} 章 {c['title']}".rstrip()
    if c["status"] == chapterstore.PLANNED:
        return f"- {name}（{refs.chapter_ref(c['id'])}，还没写）：{c['story'] or '还没定要讲什么'}"
    return f"- {name}（{refs.chapter_ref(c['id'])}{'，没写完' if c['status'] == chapterstore.PARTIAL else ''}）"


def _volume(service: "Service", novel_id: str, volume_id: str) -> dict[str, str]:
    root, name = service.root, _volume_name(service, novel_id, volume_id)
    cards = [
        f"- {c['title']}（{refs.card_ref(c['id'])}）：{c['preview']}"
        for c in cardstore.read_cards(root, novel_id, volume_id)
    ]
    with novels.session(root, novel_id) as s:
        outline = volumes.text(s, volume_id)
    return {
        f"volume:{volume_id}": context.titled(f"卷「{name}」的卷纲", outline),
        f"cards:{volume_id}": context.titled(f"卷「{name}」里的故事卡", "\n".join(cards)),
    }
