"""从头读到尾的正文：全书写完的章按卷、卡、章的排列现拼，章号现算（lines.chapter_order），不复制、不落库。"""

from pathlib import Path

from novel_platform.storage import lines, novels, plan

CHAPTER, GAP = "chapter", "gap"  # 正文页里的一项是什么


def _card_items(root: Path, novel_id: str, volume: str, card: dict, number_of: dict[str, int]) -> list[dict]:
    """一张卡在正文页里的几项：写完的章，加上（有没写完的章，或一章都没有时）一项 gap，放在第一处空缺的位置。"""
    rows = plan.read_card_chapters(root, novel_id, card["id"], statuses=plan.CHAPTER_STATUSES, volume=volume)
    about = {"card_id": card["id"], "card_title": card["title"]}
    gap = {"kind": GAP, **about, "left": sum(c["status"] != plan.DONE for c in rows)}
    if not rows:
        return [gap]
    out = []
    for c in rows:
        if c["status"] == plan.DONE:
            chapter = {"number": number_of[c["id"]], "chapter_id": c["id"], "title": c["title"], "body": c["body"]}
            out.append({"kind": CHAPTER, **about, **chapter})
        elif gap not in out:
            out.append(gap)
    return out


def read_book(root: Path, novel_id: str) -> dict:
    """{title, volumes: [{id, name, position, items}]}。items 每项有 kind、card_id、card_title：
    chapter 是一章写完的正文，另带 number（全书章号）、chapter_id、title、body；
    gap 是中间没写完的一张卡，一张卡只有一项，另带 left（还有几章没写完；0 是一章都没有）。
    没写完的章照样占章号。全书最后一章写完的正文之后不放 gap，没有东西的卷不列；等采纳的新建议卡不算。"""
    title = novels.get_meta(root, novel_id)["title"]
    with novels.session(root, novel_id) as s:
        number_of = {chapter_id: n for n, (_, chapter_id) in enumerate(lines.chapter_order(s), 1)}
    placed = [
        (volume, item)
        for volume in plan.list_volumes(root, novel_id)
        for card in plan.read_cards(root, novel_id, volume=volume["id"])
        if card["pending"] != plan.PENDING_NEW
        for item in _card_items(root, novel_id, volume["id"], card, number_of)
    ]
    while placed and placed[-1][1]["kind"] == GAP:
        placed.pop()
    volumes: dict[str, dict] = {}
    for volume, item in placed:
        volumes.setdefault(volume["id"], {**volume, "items": []})["items"].append(item)
    return {"title": title, "volumes": list(volumes.values())}


def book_txt(data: dict) -> str:
    """read_book 的结果写成纯文本：「第 N 章 标题」加正文；没写完的卡写一行说明。"""
    blocks = []
    for item in (x for v in data["volumes"] for x in v["items"]):
        if item["kind"] == CHAPTER:
            blocks.append(f"第 {item['number']} 章 {item['title']}".rstrip() + f"\n\n{item['body'].strip()}")
        else:
            left = f"还有 {item['left']} 章未写完" if item["left"] else "未写"
            blocks.append(f"（故事卡「{item['card_title']}」{left}）")
    return "".join(b + "\n\n" for b in blocks)
