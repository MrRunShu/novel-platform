"""从头读到尾的正文：全书写完的章按故事的先后现拼，章号现算（timeline），不复制、不落库。"""

from itertools import groupby
from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import cardstore, chapterstore, novels, shelf, timeline
from novel_platform.storage.models import Chapter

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


def toc(root: Path, novel_id: str) -> list[dict]:
    """正文页的目录，按故事的先后：卷是 {type: "volume", id, name, cards}，卡是 {type: "card", id, name, premise, chapters, missing}。
    chapters 是写完的章 [{id, no 全书章号, card_no 卡里第几章, title}]；missing 是没写完的几段 [{from, to}]，
    两头是全书章号，还没分章的卡两个都是 None。等采纳的新建议卡不算。"""
    with novels.session(root, novel_id) as s:
        number = timeline.Timeline(s).number
        columns = select(Chapter.id, Chapter.card_id, Chapter.title, Chapter.status).order_by(Chapter.position)
        rows = s.execute(columns).all()
        numbers = {row.id: number(row.id) for row in rows}
    of_card: dict[str, list] = {}
    for row in rows:
        of_card.setdefault(row.card_id, []).append(row)

    def card_entry(card: dict) -> dict:
        mine = of_card.get(card["id"], [])
        done = [
            {"id": x.id, "no": numbers[x.id], "card_no": n, "title": x.title}
            for n, x in enumerate(mine, 1)
            if x.status == chapterstore.DONE
        ]
        runs = [list(run) for written, run in groupby(mine, lambda x: x.status == chapterstore.DONE) if not written]
        missing = [{"from": numbers[run[0].id], "to": numbers[run[-1].id]} for run in runs]
        about = {"type": "card", "id": card["id"], "name": card["title"], "premise": card["preview"]}
        return {**about, "chapters": done, "missing": missing if mine else [{"from": None, "to": None}]}

    def cards(rows: list[dict]) -> list[dict]:
        return [card_entry(c) for c in rows if c["pending"] != cardstore.PENDING_NEW]

    out = []
    for entry in shelf.story_order(root, novel_id):
        if entry["kind"] == "volume":
            out.append({"type": "volume", "id": entry["id"], "name": entry["name"], "cards": cards(entry["cards"])})
        else:
            out += cards([entry])
    return out


def about_words(root: Path, novel_id: str) -> int:
    """全书大约多少字：看章文件有多大，不读内容（一个汉字三个字节）。"""
    return sum(x.stat().st_size for x in chapterstore.chapter_files(root, novel_id)) // 3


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
