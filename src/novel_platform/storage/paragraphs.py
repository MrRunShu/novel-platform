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


def swap(body: str, edits: list[dict]) -> str:
    """换掉几段，别的一字不动。edits 每项 {index, before, after}：before 是改之前那一段的原文，对不上抛 Conflict；after 空着就是删掉。"""
    pieces = body.replace("\r\n", "\n").split("\n\n")
    where = [i for i, x in enumerate(pieces) if x.strip()]
    for edit in edits:
        index = edit["index"]
        if not 0 <= index < len(where) or pieces[where[index]].strip() != edit["before"].strip():
            raise Conflict("这一段后来又改过，和你看到的不一样了。请重新打开这一章")
    after = {where[x["index"]]: x["after"].strip() for x in edits}
    return "\n\n".join(after.get(i, piece) for i, piece in enumerate(pieces) if after.get(i, piece) or i not in after)
