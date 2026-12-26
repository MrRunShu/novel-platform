"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy import select

from novel_platform.next_step import next_step
from novel_platform.storage import (
    booktext,
    card_proposals,
    cardstore,
    chapterstore,
    issues,
    lines,
    mdsections,
    novels,
    shelf,
    state,
    timeline,
    volumestore,
)
from novel_platform.storage.models import Chapter, Character, Entry
from novel_platform.storage.setting_fields import PENDING, REJECTED

RECENT_LINES = 3


def lines_block(root: Path, novel_id: str) -> dict:
    """总览"故事线"卡：{open: 没完的线有几条, recent: 最近建的三条没完的线 [{id, name, serial, is_main, is_long, is_reference}]（后三个是线名旁的标签）, pending: 待确认的新线候选数}。
    待确认的线不算进 open / recent。"""
    open_lines = [x for x in lines.list_lines(root, novel_id) if x["state"] == "" and x["open"]]
    recent = sorted(open_lines, key=lambda x: x["serial"], reverse=True)[:RECENT_LINES]
    return {
        "open": len(open_lines),
        "recent": [{k: x[k] for k in ("id", "name", "serial", *lines.FLAG_FIELDS)} for x in recent],
        "pending": lines.pending_count(root, novel_id),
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


def _waiting(root: Path, novel_id: str) -> Counter:
    """每张卡有几个没处理的问题；写得不够好的只是建议，不数。"""
    with novels.session(root, novel_id) as s:
        return Counter(x["card_id"] for x in issues.unsolved(s) if not x["weak"])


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
    卡的形状同 card_item（带章数和进度），另有 waiting（几个没处理的问题）。"""
    out, waiting = [], _waiting(root, novel_id)

    def item(card: dict) -> dict:
        return {**card_item(root, novel_id, card), "waiting": waiting[card["id"]]}

    for entry in shelf.story_order(root, novel_id):
        if entry["kind"] == "volume":
            out.append({**entry, "cards": [item(c) for c in entry["cards"]]})
        else:
            out.append(item(entry))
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


def _volume_status(has_outline: bool, cards: int, cards_writing: int) -> str:
    """书脊的三种状态：
    done    所有故事卡都完成，且至少有一张卡；
    writing 还有没写完的卡；
    empty   没有卷纲也没有任何故事卡（还没开始）；
    其余（有卷纲、还没有卡）算 writing：已经动手了，只是卡还没拆出来。"""
    if cards and not cards_writing:
        return "done"
    if cards or has_outline:
        return "writing"
    return "empty"


def _volume_summary(root: Path, novel_id: str, volume: dict) -> dict:
    cards = card_items(root, novel_id, volume["id"])
    has_outline = mdsections.has_content(volumestore.read_outline(root, novel_id, volume["id"]))
    cards_done = sum(1 for c in cards if c["progress"] == "done")
    cards_writing = len(cards) - cards_done
    return {
        **volume,
        "has_outline": has_outline,
        "cards": len(cards),
        "cards_done": cards_done,
        "cards_writing": cards_writing,
        "chapters": sum(c["chapters"] for c in cards),
        "status": _volume_status(has_outline, len(cards), cards_writing),
    }


def volume_list(root: Path, novel_id: str) -> list[dict]:
    """[{id, name, has_outline, cards, cards_done, cards_writing, chapters, status}]，按故事的先后；
    chapters 只数写完的；cards_writing 是没完成的卡数；status 见 _volume_status。"""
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
        "next": next_step(root, novel_id),
        "world": world_block(root, novel_id),
        "words": booktext.about_words(root, novel_id),
        "usage": state.usage_summary(root, novel_id, today),
        "lines": lines_block(root, novel_id),
    }
