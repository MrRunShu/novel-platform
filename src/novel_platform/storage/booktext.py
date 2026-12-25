"""从头读到尾的正文：全书写完的章按故事的先后现拼，章号现算（timeline），不复制、不落库。"""

from pathlib import Path

from novel_platform.storage import cardstore, chapterstore, novels, shelf, timeline

CHAPTER, GAP = "chapter", "gap"  # 正文页里的一项是什么


def _card_items(root: Path, novel_id: str, card: dict, number_of: dict[str, int]) -> list[dict]:
    """一张卡在正文页里的几项：写完的章，加上（有没写完的章，或一章都没有时）一项 gap，放在第一处空缺的位置。"""
    rows = chapterstore.read_card_chapters(root, novel_id, card["id"], statuses=chapterstore.CHAPTER_STATUSES)
    about = {"card_id": card["id"], "card_title": card["title"]}
    gap = {"kind": GAP, **about, "left": sum(c["status"] != chapterstore.DONE for c in rows)}
    if not rows:
        return [gap]
    out = []
    for c in rows:
        if c["status"] == chapterstore.DONE:
            chapter = {"number": number_of[c["id"]], "chapter_id": c["id"], "title": c["title"], "body": c["body"]}
            out.append({"kind": CHAPTER, **about, **chapter})
        elif gap not in out:
            out.append(gap)
    return out


def read_book(root: Path, novel_id: str) -> dict:
    """{title, groups: [{volume, items}]}，按故事的先后。一卷是一组，volume 是 {id, name}；
    挨在一起、不属于任何卷的故事卡合成一组，volume 是 None。items 每项有 kind、card_id、card_title：
    chapter 是一章写完的正文，另带 number（全书章号）、chapter_id、title、body；
    gap 是中间没写完的一张卡，一张卡只有一项，另带 left（还有几章没写完；0 是一章都没有）。
    没写完的章照样占章号。全书最后一章写完的正文之后不放 gap，没有东西的组不列；等采纳的新建议卡不算。"""
    title = novels.get_meta(root, novel_id)["title"]
    number_of = timeline.chapter_numbers(root, novel_id)
    placed = []  # (所在的卷或 None, 一项)
    for entry in shelf.story_order(root, novel_id):
        volume = {"id": entry["id"], "name": entry["name"]} if entry["kind"] == "volume" else None
        for card in entry["cards"] if volume else [entry]:
            if card["pending"] != cardstore.PENDING_NEW:
                placed += [(volume, item) for item in _card_items(root, novel_id, card, number_of)]
    while placed and placed[-1][1]["kind"] == GAP:
        placed.pop()
    groups: list[dict] = []
    for volume, item in placed:
        if not groups or groups[-1]["volume"] != volume:
            groups.append({"volume": volume, "items": []})
        groups[-1]["items"].append(item)
    return {"title": title, "groups": groups}


def book_txt(data: dict) -> str:
    """read_book 的结果写成纯文本：「第 N 章 标题」加正文；没写完的卡写一行说明。"""
    blocks = []
    for item in (x for g in data["groups"] for x in g["items"]):
        if item["kind"] == CHAPTER:
            blocks.append(f"第 {item['number']} 章 {item['title']}".rstrip() + f"\n\n{item['body'].strip()}")
        else:
            left = f"还有 {item['left']} 章未写完" if item["left"] else "未写"
            blocks.append(f"（故事卡「{item['card_title']}」{left}）")
    return "".join(b + "\n\n" for b in blocks)
