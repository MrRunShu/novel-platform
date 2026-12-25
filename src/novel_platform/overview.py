"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from datetime import date
from pathlib import Path

from novel_platform.flow.view import flow_summary
from novel_platform.llm.context import first_sentence
from novel_platform.next_step import is_opening, next_step, undone_steps, world_steps_done
from novel_platform.storage import (
    authors,
    cardplan,
    cardstore,
    changes,
    chapterstore,
    docs,
    lines,
    novels,
    refs,
    resources,
    shelf,
    state,
    volumestore,
)

RECENT_CHANGES = 10
RECENT_LINES = 3


def doc_items(root: Path, novel_id: str, categories: dict[str, str]) -> list[dict]:
    """设定和派系；派系多带结构化的 people，每个人物再带 {line_ids, resource_count, stance}：
    相关的线（线色点）、没用完的资源数、立场（人物状态里"立场"一项的当前值）。"""
    extras = resources.people_summary(root, novel_id)
    out = []
    for d in docs.list_docs(root, novel_id, categories):
        item = {
            **d,
            "has_content": docs.has_content(d["text"]),
            "authors": authors.paragraph_authors(root, novel_id, refs.make_ref(d["kind"], d["id"]), d["text"]),
        }
        if d["kind"] == docs.FACTION:
            item["people"] = [{**p, **extras[p["id"]]} for p in d["people"]]
        out.append(item)
    return out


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
    """待采纳（新建的、或重新规划过的）的卡，聊天里的建议卡从它现算。volume_id 给了只看这一卷，没给看全书：
    {card_id, title, one_line, chapters: [每章一行：章的任务], endpoint, state: new | replan,
    planned_at（认得出是不是重新规划过的另一份建议）}。"""
    out = []
    for card in _cards(root, novel_id, volume_id):
        if card["pending"] not in (cardstore.PENDING_NEW, cardstore.PENDING_REPLAN):
            continue
        chapters = chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=chapterstore.CHAPTER_STATUSES)
        out.append(
            {
                "card_id": card["id"],
                "title": card["title"],
                "one_line": card["story"] or card["preview"],
                "chapters": [c["task"] for c in chapters],
                "endpoint": card["endpoint"],
                "state": card["pending"],
                "planned_at": card["planned_at"],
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
        for line in cardplan.pending_lines(root, novel_id, card["id"]):
            if line["attached"]:  # 没挂在卡上的候选线（规划、写完后提的）在控制台和章页确认，不在聊天里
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
    has_outline = docs.has_content(volumestore.read_outline(root, novel_id, volume["id"]))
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


def _opening_question(steps: list[dict], done: set[str]) -> dict | None:
    """流程还没启动时页面空对话里放的第一问：第一个没完成的站的第 1 个固定问题。
    index/total 和流程启动后 step 事件的口径一致：队列是还没完成的站（chat/opening.py 启动流程时用同一个 undone_steps），
    序号是它在队列里的位置。站里没有 questions（调用方没带）就没有，页面退回不显示问题。"""
    queue = undone_steps(steps, done)
    if not queue or not queue[0].get("questions"):
        return None
    first = queue[0]
    return {
        "step_id": first["id"],
        "title": first["title"],
        "index": 0,
        "total": len(queue),
        "question": first["questions"][0]["question"],
    }


def world_block(
    root: Path, novel_id: str, steps: list[dict], categories: dict[str, str], flow: dict | None = None
) -> dict:
    """世界观补完的站清单（是否做完）和各份设定有没有内容、第一句摘要。steps 是指导文件里的 [{id, title, intro, docs}]。
    flow 是 Service.pending_flow 的返回：开书流程现在停在哪一步、问什么、有没有待存的稿；没给或没有进行中的流程是 None。"""
    done = world_steps_done(root, novel_id, steps, categories)
    found = docs.list_docs(root, novel_id, categories)
    opening = is_opening(root, novel_id, steps)
    flow_view = flow_summary(flow) if flow else None
    return {
        "steps": [{"id": s["id"], "title": s["title"], "intro": s["intro"], "done": s["id"] in done} for s in steps],
        "docs": [
            {
                "id": d["id"],
                "kind": d["kind"],
                "name": d["name"],
                "category": d["category"],
                "has_content": docs.has_content(d["text"]),
                "summary": first_sentence(d["text"]),
            }
            for d in found
        ],
        # 开书中：世界观页的聊天放开场白（判断见 is_opening）
        "opening": opening,
        "flow": flow_view,
        # 开书中、流程还没启动（flow 为空）时，空对话要先问的第一个固定问题；其余时候为空
        "opening_question": _opening_question(steps, done) if opening and flow_view is None else None,
        # 全新的书：设定、派系、人物都没写，也没补完过任何一站。总览的世界观卡按它决定画哪种样子
        "empty": not done and not any(docs.has_content(d["text"]) or d.get("people") for d in found),
    }


def _book_totals(root: Path, novel_id: str) -> tuple[int, int, list[int]]:
    """全书的 (故事卡数, 写完的章数, 每卷的章数)，前两项把不属于任何卷的故事卡也算上。
    只查库不读正文：一本书里某章文件坏了，也不影响书架。"""
    volumes = volume_list(root, novel_id)
    loose = card_items(root, novel_id, None)
    cards = len(loose) + sum(v["cards"] for v in volumes)
    chapters = sum(c["chapters"] for c in loose) + sum(v["chapters"] for v in volumes)
    return cards, chapters, [v["chapters"] for v in volumes]


def shelf_item(root: Path, entry: dict, steps: list[dict], categories: dict[str, str]) -> dict:
    """书架上的一本书。entry 是 novels.list_all 的一项 {novel_id, title, created_at}。"""
    novel_id = entry["novel_id"]
    done = world_steps_done(root, novel_id, steps, categories)
    cards, chapters, volume_chapters = _book_totals(root, novel_id)
    return {
        **entry,
        "progress": {
            "world_done": len(done),
            "world_total": len(steps),
            "volumes": len(volume_chapters),
            "cards": cards,
            "chapters": chapters,
        },
        "volume_chapters": volume_chapters,  # 按卷顺序，书架书卡上的迷你书脊用
        "last_opened": state.get_last_opened(root, novel_id),
    }


def overview(
    root: Path,
    novel_id: str,
    steps: list[dict],
    categories: dict[str, str],
    today: date,
    flow: dict | None = None,
) -> dict:
    return {
        **novels.get_meta(root, novel_id),  # title（可为空串）和 created_at
        "next": next_step(root, novel_id, steps, categories),
        "world": world_block(root, novel_id, steps, categories, flow),
        "volumes": volume_list(root, novel_id),
        "loose_cards": card_items(root, novel_id, None),  # 不属于任何卷的故事卡，按先后
        "changes": changes.read_changes(root, novel_id, RECENT_CHANGES),
        "usage": state.usage_summary(root, novel_id, today),
        "lines": lines_block(root, novel_id),
    }
