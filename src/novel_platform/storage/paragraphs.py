"""一章正文的一段段：切开、认出谁写的、换掉其中几段。空一行是分段，第几段从 0 数。"""

from pathlib import Path

from novel_platform.errors import Conflict
from novel_platform.storage import authors, mdsections, refs


def split(body: str) -> list[str]:
    return [x.strip() for x in body.replace("\r\n", "\n").split("\n\n") if x.strip()]


def written_by(root: Path, novel_id: str, chapter: dict) -> list[str]:
    """每一段是谁写的（ai / user），先后同 split。chapter 是 chapterstore 读出来的一章。
    只有标点的段落没有记号，算作者写的：说不准的，AI 不许动。"""
    text = mdsections.chapter_text(chapter["title"], chapter["body"])
    known = iter(authors.paragraph_authors(root, novel_id, refs.chapter_ref(chapter["id"]), text))
    marked = (any(ch.isalnum() for ch in x) for x in split(chapter["body"]))
    return [next(known)["author"] if has_words else "user" for has_words in marked]


def hand_edited(root: Path, novel_id: str, chapter: dict) -> bool:
    """这一章有没有作者亲手写过、改过的段。只有标点的段（分隔用的「……」）说不准是谁的，不算。"""
    blocks = zip(split(chapter["body"]), written_by(root, novel_id, chapter), strict=True)
    return any(author == "user" and any(ch.isalnum() for ch in text) for text, author in blocks)


def locate(blocks: list[str], index: int, before: str) -> int | None:
    """作者看到的第 index 段现在是第几段：前面多出、少了几段也找得到。改过了、有好几段一模一样说不准，是 None。"""
    if index < len(blocks) and blocks[index] == before.strip():
        return index
    same = [i for i, x in enumerate(blocks) if x == before.strip()]
    return same[0] if len(same) == 1 else None


def swap(body: str, edits: list[dict]) -> str:
    """换掉几段，别的一字不动。edits 每项 {index, before, after}：before 是改之前那一段的原文，找不到抛 Conflict；after 空着就是删掉。"""
    pieces = body.replace("\r\n", "\n").split("\n\n")
    where = [i for i, x in enumerate(pieces) if x.strip()]
    blocks = [pieces[i].strip() for i in where]
    places = [locate(blocks, x["index"], x["before"]) for x in edits]
    if None in places or len(set(places)) < len(places):
        raise Conflict("这一段后来又改过，和你看到的不一样了。请重新打开这一章")
    after = {where[at]: x["after"].strip() for at, x in zip(places, edits, strict=True)}
    return "\n\n".join(after.get(i, piece) for i, piece in enumerate(pieces) if after.get(i, piece) or i not in after)
