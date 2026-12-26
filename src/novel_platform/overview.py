"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from datetime import date
from pathlib import Path

from sqlalchemy import select

from novel_platform.next_step import next_step
from novel_platform.storage import (
    card_proposals,
    cardstore,
    changes,
    chapterstore,
    lines,
    novels,
    shelf,
    state,
    volumestore,
)
from novel_platform.storage.models import Character, Entry
from novel_platform.storage.setting_fields import PENDING, REJECTED

RECENT_CHANGES = 10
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


def _progress(statuses: list[str]) -> str:
    """卡的进度三态，按各章的状态现算，规则只在这一处：
    done         有章，而且全写完了；
    not_started  没有任何写完或在写的章（只有待写章也算）；
    working      其余。"""
    if not any(status in chapterstore.WRITTEN for status in statuses):
        return "not_started"
    return "done" if all(status == chapterstore.DONE for status in statuses) else "working"


def card_item(root: Path, novel_id: str, card: dict) -> dict:
    """卡片加上各状态的章数、"有新章"（有写完的章不在作者看过的集合里）和进度。待写章只有计划，不算写过的章。"""
    chapters = chapterstore.chapter_index(root, novel_id, card["id"])
    by_status = {st: {c["id"] for c in chapters if c["status"] == st} for st in chapterstore.CHAPTER_STATUSES}
    return {
        **card,
        "chapters": len(by_status[chapterstore.DONE]),
        "partial_chapters": len(by_status[chapterstore.PARTIAL]),
        "planned_chapters": len(by_status[chapterstore.PLANNED]),
        "has_new": bool(by_status[chapterstore.DONE] - state.get_seen(root, novel_id, card["id"])),
        "progress": _progress([c["status"] for c in chapters]),
    }


def card_items(root: Path, novel_id: str, volume_id: str | None) -> list[dict]:
    """一列里的卡：volume_id 是卷就是这一卷的卡，None 是不属于任何卷的卡。"""
    return [card_item(root, novel_id, c) for c in cardstore.read_cards(root, novel_id, volume_id)]


def _cards(root: Path, novel_id: str, volume_id: str | None) -> list[dict]:
    """volume_id 给了：这一卷的卡；没给：全书的卡，按故事的先后（不属于任何卷的也在内）。"""
    if volume_id is not None:
        return cardstore.read_cards(root, novel_id, volume_id)
    return [
        c
        for entry in shelf.story_order(root, novel_id)
        for c in (entry["cards"] if entry["kind"] == "volume" else [entry])
    ]


def story_list(root: Path, novel_id: str) -> list[dict]:
    """书下那一列，按故事的先后：卷是 {kind: "volume", id, name, cards: [卡]}，不属于任何卷的卡是 {kind: "card", **卡}。
    卡的形状同 card_item（带章数和进度）。"""
    out = []
    for entry in shelf.story_order(root, novel_id):
        if entry["kind"] == "volume":
            out.append({**entry, "cards": [card_item(root, novel_id, c) for c in entry["cards"]]})
        else:
            out.append(card_item(root, novel_id, entry))
    return out


def suggestions(root: Path, novel_id: str, volume_id: str | None = None) -> list[dict]:
    """待采纳的卡，聊天里的建议卡从它现算。volume_id 给了只看这一卷，没给看全书：
    {card_id, title, one_line, chapters: [每章一行：章名], endpoint}。"""
    out = []
    for card in _cards(root, novel_id, volume_id):
        if card["pending"] != cardstore.PENDING_NEW:
            continue
        chapters = chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=chapterstore.CHAPTER_STATUSES)
        out.append(
            {
                "card_id": card["id"],
                "title": card["title"],
                "one_line": card["story"] or card["preview"],
                "chapters": [c["title"] for c in chapters],
                "endpoint": card["endpoint"],
            }
        )
    return out


def suggestion_feed(root: Path, novel_id: str, volume_id: str | None = None) -> list[dict]:
    """聊天里所有的建议项，从库现算：{kind, key, …}。volume_id 给了只看这一卷，没给看全书。
    kind 是 card（待采纳的卡，见 suggestions）、
    lines（聊天里提的、已挂在某张卡上等作者确认的新线，一条线一项：{target: card, card_id, name, one_line: 作用}，key 是线 id）。
    key 在同一种 kind 里唯一。"""
    feed = [{**item, "kind": "card", "key": item["card_id"]} for item in suggestions(root, novel_id, volume_id)]
    for card in _cards(root, novel_id, volume_id):
        for line in card_proposals.pending_lines(root, novel_id, card["id"]):
            if line["attached"]:  # 没挂在卡上的候选线（写完后提的）在章页确认，不在聊天里
                feed.append(
                    {
                        "kind": "lines",
                        "key": line["id"],
                        "target": "card",
                        "card_id": card["id"],
                        "name": line["name"],
                        "one_line": line["role"],
                    }
                )
    return feed


def _volume_summary(root: Path, novel_id: str, volume: dict) -> dict:
    """status 是书脊的三种状态：done 有卡而且全写完了；empty 一张卡都没有；其余是 writing。"""
    cards = card_items(root, novel_id, volume["id"])
    done = sum(c["progress"] == "done" for c in cards)
    status = "empty" if not cards else "done" if done == len(cards) else "writing"
    counts = {"cards": len(cards), "cards_done": done, "cards_writing": len(cards) - done}
    return {**volume, **counts, "chapters": sum(c["chapters"] for c in cards), "status": status}


def volume_list(root: Path, novel_id: str) -> list[dict]:
    """[{id, name, cards, cards_done, cards_writing, chapters, status}]，按故事的先后；
    chapters 只数写完的；cards_writing 是没完成的卡数；status 见 _volume_summary。"""
    return [_volume_summary(root, novel_id, v) for v in volumestore.list_volumes(root, novel_id)]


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
    volumes = volume_list(root, novel_id)
    loose = card_items(root, novel_id, None)
    cards = len(loose) + sum(v["cards"] for v in volumes)
    chapters = sum(c["chapters"] for c in loose) + sum(v["chapters"] for v in volumes)
    return cards, chapters, [v["chapters"] for v in volumes]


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
        "last_opened": state.get_last_opened(root, novel_id),
    }


def overview(root: Path, novel_id: str, today: date) -> dict:
    return {
        **novels.get_meta(root, novel_id),  # title（可为空串）和 created_at
        "next": next_step(root, novel_id),
        "world": world_block(root, novel_id),
        "volumes": volume_list(root, novel_id),
        "loose_cards": card_items(root, novel_id, None),  # 不属于任何卷的故事卡，按先后
        "changes": changes.read_changes(root, novel_id, RECENT_CHANGES),
        "usage": state.usage_summary(root, novel_id, today),
        "lines": lines_block(root, novel_id),
    }
