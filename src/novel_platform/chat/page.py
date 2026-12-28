"""作者发话时在哪一页：世界观、线库、某一卷、某张故事卡。换页只换随这句话带去的东西，提示词和工具都不变。

where 是一两句「他在哪、正在发生什么」，每句话都带；material 是这一页要用的材料，一块一块分开，变了的那块才再带一次。
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform import next_step, outline
from novel_platform.errors import InvalidInput
from novel_platform.llm import context
from novel_platform.planning.step_text import step_text
from novel_platform.storage import (
    author_notes,
    card_names,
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
_WAITING_MOST = 5  # 等他定的事最多说这么多件
_ITEMS_MOST = 30  # 一批里最多写出这么多样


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


def where(service: "Service", novel_id: str, page: Page, waiting: list[dict]) -> str:
    """waiting 是待处理清单（inbox.listing）。"""
    running = [x["label"] for x in service.jobs.snapshot(novel_id)["jobs"] if x["state"] == job_store.RUNNING]
    step = next_step.look(service, novel_id, page.id if page.kind == CARD else None)
    told = [f"他在{_name(service, novel_id, page)}。"]
    if running:
        told.append(f"后台正在做：{'、'.join(running)}。")
    drafts, others = [x for x in waiting if "draft" in x], [x for x in waiting if "draft" not in x]
    if others:
        told.append(f"摆在他面前、等他自己点的：{_titles(others)}。")
    if drafts:
        told.append(f"摆着等他定的建议：{_titles(drafts)}。点卡上的、嘴上跟你说定都行。")
    if step["kind"] not in ("busy", "answer"):
        told.append(f"他让你接着往下做时，下一步是：{step['text']}。")
    return "\n".join(told)


def _titles(waiting: list[dict]) -> str:
    return "、".join(f"「{x['title']}」" for x in waiting[:_WAITING_MOST])


def _name(service: "Service", novel_id: str, page: Page) -> str:
    if page.kind == WORLD:
        return "世界观页"
    if page.kind == LINES:
        return "线库页"
    if page.kind == VOLUME:
        return f"卷「{_volume_name(service, novel_id, page.id)}」的卷纲页（{refs.volume_ref(page.id)}）"
    with novels.session(service.root, novel_id) as s:
        return f"故事卡「{card_names.name_of(s, page.id)}」的页面（{refs.card_ref(page.id)}）"


def _volume_name(service: "Service", novel_id: str, volume_id: str) -> str:
    return mdsections.volume_label(volumestore.read_volume(service.root, novel_id, volume_id)["name"])


def _facing(waiting: list[dict], page: Page) -> str:
    """摆在他面前的那一件写全：这一页的那件，没有就最要紧的那件。别的只在 where 里报个名字；AI 起草的建议另写，见 _draft。"""
    waiting = [x for x in waiting if "draft" not in x]
    here = [x for x in waiting if page.id and page.id in (x["card_id"], ids.id_of(x.get("link", "")))]
    x = next(iter(here or waiting), None)
    if x is None:
        return ""
    rows = [f"{x['label']}：{x['title']}", x.get("body", "")]
    rows += [f"- {o['text']}" + (f"：{o['effect']}" if o["effect"] else "") for o in x.get("options", [])]
    rows += [f"- {d['label']}：{d['text']}" for d in x.get("details", [])]
    rows += [f"- {d['name']}\n  改前：{d['before']}\n  改后：{d['after'] or '（删掉）'}" for d in x.get("diff", [])]
    items = [(g.get("of", ""), i) for g in x.get("groups", []) for i in g["items"]]
    rows += [f"- {of and of + '的'}{i['name']}：{i['text']}" for of, i in items[:_ITEMS_MOST]]
    if len(items) > _ITEMS_MOST:
        rows.append(f"- 还有 {len(items) - _ITEMS_MOST} 样")
    buttons = [x.get("yes"), x.get("no"), x.get("skippable") and "跳过（由你来定）"]
    if any(buttons):
        rows.append(f"他还可以点：{'、'.join(filter(None, buttons))}")
    return "\n".join(filter(None, rows))


def _draft(waiting: list[dict], page: Page) -> str:
    """AI 起草、等他定的那一份，写全：这张卡上的；不在故事卡页时是头一份。别的事排在它前面也照样写。"""
    found = [x for x in waiting if "draft" in x and (page.kind != CARD or x["card_id"] == page.id)]
    if not found:
        return ""
    x = found[0]
    where = "" if page.kind == CARD else f"（故事卡 {refs.card_ref(x['card_id'])}）"
    buttons = [x["yes"], x["no"], *(["结束这张故事卡"] if x["draft"]["can_finish"] else [])]
    return "\n".join(
        [f"{x['label']}：{x['title']}{where}", outline.told(x["draft"]), f"卡上的按钮：{'、'.join(buttons)}"]
    )


# ---- 材料 ----


def material(service: "Service", novel_id: str, page: Page, waiting: list[dict]) -> dict[str, str]:
    """{哪一块: 全文}。空着的块也在，这样删空了说得出来。waiting 是待处理清单（inbox.listing）。"""
    root = service.root
    with novels.session(root, novel_id) as s:
        settings = setting_view.read(s, setting_view.TALK, timeline.so_far(s), items_of=[]).roster()
        wishes = _wishes(s)
    blocks = {
        "book": context.titled(
            "这本书", "\n".join([context.book_line(novels.get_meta(root, novel_id)), *_template(service, novel_id)])
        ),
        "settings": context.titled("设定和人物的目录", context.roster(settings)),
        "lines": context.titled("故事线的目录", context.line_roster(lines.list_lines(root, novel_id))),
        "seeds": context.titled("没收的伏笔", context.seed_lines(seeds.unclosed_seeds(root, novel_id))),
        "wishes": context.titled("作者说过的要求", wishes),
        "facing": context.titled("摆在他面前、等他点的那一件", _facing(waiting, page)),
        "draft": context.titled("摆着等他定的建议（点卡上的、嘴上说定都行）", _draft(waiting, page)),
    }
    more = {CARD: _card, VOLUME: _volume}.get(page.kind)
    return blocks | (more(service, novel_id, page.id) if more else {})


def _template(service: "Service", novel_id: str) -> list[str]:
    """用的是哪份世界模板：他会问「你给我用了哪个」。"""
    found = service.opening.template(novel_id)
    if found is None:
        return []
    why = f"，选它是因为：{found['why']}" if found["why"] else ""
    return [f"世界模板：{found['name']}（{'设定已经写进书里' if found['laid'] else '选好了，设定还没写进书里'}{why}）"]


def _wishes(s: Session) -> str:
    return "\n".join(f"- {label}：{x}" for label, x in author_notes.told(s, *author_notes.LABELS))


def _card(service: "Service", novel_id: str, card_id: str) -> dict[str, str]:
    root = service.root
    card = cardstore.read_card(root, novel_id, card_id)
    with novels.session(root, novel_id) as s:
        found, name = route.look(s, card_id), card_names.name_of(s, card_id)
        wishes = deduction.wishes(s, card_id)
        rows = [row for x in found.stages for row in _stage(s, x, found.steps_in(x["id"]))]
    told = [card["body"], ""]
    if volume_id := card["volume_id"]:
        told.append(f"它在卷「{_volume_name(service, novel_id, volume_id)}」里（{refs.volume_ref(volume_id)}）")
    if card["finished"]:
        told.append("他说这张故事卡写完了。")
    if wishes:
        told += ["他对这张故事卡的要求（定阶段、定这一章、写正文都照着）：", *(f"- {x}" for x in wishes)]
    if card["scenes"]:
        told.append("他想看的场景：")
        told += [f"- {x['text']}{'（写过了）' if x['used_in'] else ''}" for x in card["scenes"]]
    return {
        f"card:{card_id}": context.titled(f"故事卡「{name}」", "\n".join(told)),
        f"chapters:{card_id}": context.titled(
            f"「{name}」的章", "\n".join(_chapter(n, c) for n, c in enumerate(found.chapters, 1))
        ),
        f"steps:{card_id}": context.titled(f"「{name}」的路线图，分阶段，一件事一行", "\n".join(rows)),
    }


def _stage(s: Session, x: dict, steps: list[dict]) -> list[str]:
    head = f"### 阶段「{x['name']}」（{ids.make_ref('stage', x['id'])}，{'写完了' if x['ended'] else '还没写完'}）"
    cells = outline.stage_text({**x, "name": ""}, outline.names_of(s, x["refs"]))
    return [
        *filter(None, [head, x["intro"], cells]),
        *(f"- 第 {y['n']} 步（step:{y['id']}）{step_text(y)}" for y in steps),
    ]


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
