"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from datetime import date
from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import (
    booktext,
    chapterstore,
    lines,
    novels,
    shelf,
    state,
    timeline,
)
from novel_platform.storage.models import Chapter, Character, Entry
from novel_platform.storage.setting_fields import PENDING, REJECTED

RECENT_LINES = 3


def lines_block(root: Path, novel_id: str) -> dict:
    """总览的故事线：{count 一共几条, open 没完的几条, recent 最近写到的三条没完的 [{id, name, color, serial, chapter_no}], pending 几条新线等确认}。"""
    listed = lines.list_lines(root, novel_id)
    mine = [x for x in listed if x["state"] == ""]
    open_lines = [x for x in mine if x["open"]]
    recent = sorted(open_lines, key=lambda x: (x["last_chapter"], x["serial"]), reverse=True)[:RECENT_LINES]
    return {
        "count": len(mine),
        "open": len(open_lines),
        "recent": [
            {**{k: x[k] for k in ("id", "name", "color", "serial")}, "chapter_no": x["last_chapter"]} for x in recent
        ],
        "pending": sum(x["state"] == lines.PENDING for x in listed),
    }


def _progress(statuses: list[str], finished: bool) -> str:
    """卡的进度三态，规则只在这一处：
    done         作者说这张卡写完了。一章一章写的时候，有的章随时都是写完的，不能从章推算；
    not_started  没有任何写完或在写的章（只有待写章也算）；
    working      其余。"""
    if finished:
        return "done"
    return "working" if any(status in chapterstore.WRITTEN for status in statuses) else "not_started"


def _counted(card: dict, statuses: list[str]) -> dict:
    """卡片加上各状态的章数和进度。待写章只有计划，不算写过的章。"""
    return {
        **card,
        "chapters": statuses.count(chapterstore.DONE),
        "partial_chapters": statuses.count(chapterstore.PARTIAL),
        "planned_chapters": statuses.count(chapterstore.PLANNED),
        "progress": _progress(statuses, card["finished"]),
    }


def story_list(root: Path, novel_id: str) -> list[dict]:
    """书下那一列，按故事的先后：卷是 {kind: "volume", id, name, cards: [卡]}，不属于任何卷的卡是 {kind: "card", **卡}。
    卡带着章数和进度（见 _counted）。"""
    statuses = chapterstore.statuses_by_card(root, novel_id)

    def counted(card: dict) -> dict:
        return _counted(card, statuses.get(card["id"], []))

    return [
        {**x, "cards": [counted(c) for c in x["cards"]]} if x["kind"] == "volume" else counted(x)
        for x in shelf.story_order(root, novel_id)
    ]


def world_block(root: Path, novel_id: str) -> dict:
    """总览的世界观卡：{count: 设定和人物一共几条, pending: 几条等作者点头, last_changed: 最近动过的那一条的名字}。"""
    with novels.session(root, novel_id) as s:
        rows = [
            row
            for model in (Entry, Character)
            for row in s.execute(select(model.updated_at, model.name, model.state).where(model.state != REJECTED))
        ]
    return {
        "count": len(rows),
        "pending": sum(state == PENDING for _, _, state in rows),
        "last_changed": max(rows, default=("", ""))[1],
    }


def _book_totals(root: Path, novel_id: str) -> tuple[int, int, list[int]]:
    """全书的 (故事卡数, 写完的章数, 每卷的章数)，前两项把不属于任何卷的故事卡也算上。
    只查库不读正文：一本书里某章文件坏了，也不影响书架。"""
    entries = story_list(root, novel_id)
    volumes = [x["cards"] for x in entries if x["kind"] == "volume"]
    cards = [x for x in entries if x["kind"] == "card"] + [c for each in volumes for c in each]
    return len(cards), sum(c["chapters"] for c in cards), [sum(c["chapters"] for c in each) for each in volumes]


def _written_to(root: Path, novel_id: str) -> dict | None:
    """写到哪：故事里排在最后的、写完的那一章 {card, chapter_no, chapter_title}。一章都没写完，后两样是空的；没有卡是 None。"""
    with novels.session(root, novel_id) as s:
        order = timeline.Timeline(s)
        names = dict(s.execute(select(Chapter.id, Chapter.title).where(Chapter.status == chapterstore.DONE)).all())
    last = next((chapter for _, chapter in reversed(order.chapters) if chapter in names), None)
    place = order.chapter(last) if last else order.place(next(iter(order.approved), None), None)
    return place and {"card": place.card_name, "chapter_no": place.chapter_no, "chapter_title": names.get(last, "")}


def shelf_item(root: Path, entry: dict) -> dict:
    """书架上的一本书。entry 是 novels.list_all 的一项 {novel_id, title, created_at}。"""
    novel_id = entry["novel_id"]
    cards, chapters, volume_chapters = _book_totals(root, novel_id)
    return {
        **entry,
        "progress": {
            "volumes": len(volume_chapters),
            "cards": cards,
            "chapters": chapters,
        },
        "volume_chapters": volume_chapters,  # 按卷顺序，书架书卡上的迷你书脊用
        "where": _written_to(root, novel_id),
        "last_opened": state.get_last_opened(root, novel_id),
    }


def overview(root: Path, novel_id: str, today: date) -> dict:
    return {
        **novels.get_meta(root, novel_id),  # title（可为空串）和 created_at
        "world": world_block(root, novel_id),
        "words": booktext.about_words(root, novel_id),
        "usage": state.usage_summary(root, novel_id, today),
        "lines": lines_block(root, novel_id),
    }
