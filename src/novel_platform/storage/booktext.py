"""从头读到尾的正文：按卷、卡、章的排列现拼，章号现算（lines.chapter_order），不复制、不落库。"""

from pathlib import Path

from novel_platform.storage import lines, novels, plan

CHAPTER, UNWRITTEN, CARD = "chapter", "unwritten", "card"  # 正文页里的一项是什么


def _shown(card: dict) -> bool:
    """这张卡的章要不要在正文页出现：已并入，或并入过、改了还没重新并入。"""
    return card["status"] == plan.MERGED or card["was_merged"]


def _item(kind: str, card: dict, *, number: int = 0, chapter: dict | None = None, changed: bool = False) -> dict:
    return {
        "kind": kind,
        "card_id": card["id"],
        "card_title": card["title"],
        "changed": changed,
        "number": number,
        "chapter_id": chapter["id"] if chapter else None,
        "title": chapter["title"] if chapter else "",
        "body": chapter["body"] if chapter else "",
    }


def _card_items(root: Path, novel_id: str, volume: str, card: dict, numbered: list[tuple[int, str]]) -> list[dict]:
    """一张卡在正文页里的几项。numbered 是它各章的 (全书章号, 章 id)。"""
    if not _shown(card) or not numbered:
        return [_item(CARD, card)]
    rows = plan.read_card_chapters(root, novel_id, card["id"], statuses=plan.CHAPTER_STATUSES, volume=volume)
    chapters = {c["id"]: c for c in rows}
    changed = card["status"] != plan.MERGED
    out = []
    for number, chapter_id in numbered:
        chapter = chapters.get(chapter_id)
        if chapter and chapter["status"] == plan.DONE:
            out.append(_item(CHAPTER, card, number=number, chapter=chapter, changed=changed))
        else:  # 待写、没写完：占号，不输出空章半章
            item = _item(UNWRITTEN, card, number=number, changed=changed)
            out.append({**item, "chapter_id": chapter_id})
    return out


def read_book(root: Path, novel_id: str) -> dict:
    """{title, volumes: [{id, name, position, items}]}。items 每项 {kind, card_id, card_title, changed, number,
    chapter_id, title, body}：kind 是 chapter（有正文）、unwritten（占号的占位行）、card（没并入的卡，number 为 0、
    chapter_id 为 None）。最后一张要显示的卡之后什么都不放，没有东西的卷不列。"""
    title = novels.get_meta(root, novel_id)["title"]
    with novels.session(root, novel_id) as s:
        order = lines.chapter_order(s)
    numbered: dict[str, list[tuple[int, str]]] = {}
    for number, (card_id, chapter_id) in enumerate(order, 1):
        numbered.setdefault(card_id, []).append((number, chapter_id))
    cards = [
        (volume, card)
        for volume in plan.list_volumes(root, novel_id)
        for card in plan.read_cards(root, novel_id, volume=volume["id"])
        if card["pending"] != plan.PENDING_NEW
    ]
    end = max((i for i, (_, card) in enumerate(cards, 1) if _shown(card)), default=0)
    volumes: dict[str, dict] = {}
    for volume, card in cards[:end]:
        entry = volumes.setdefault(volume["id"], {**volume, "items": []})
        entry["items"] += _card_items(root, novel_id, volume["id"], card, numbered.get(card["id"], []))
    return {"title": title, "volumes": list(volumes.values())}


def book_txt(data: dict) -> str:
    """read_book 的结果写成纯文本：「第 N 章 标题」加正文，占位行照写。"""
    blocks = []
    for item in (x for v in data["volumes"] for x in v["items"]):
        if item["kind"] == CHAPTER:
            blocks.append(f"第 {item['number']} 章 {item['title']}".rstrip() + f"\n\n{item['body'].strip()}")
        elif item["kind"] == UNWRITTEN:
            blocks.append(f"第 {item['number']} 章（这一章还没写完）")
        else:
            blocks.append(f"（这里还有一张没并入的故事卡：{item['card_title']}）")
    return "".join(b + "\n\n" for b in blocks)
