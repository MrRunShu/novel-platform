"""每段文字是谁写的：ai 还是 user。存在 book.db 的 author_marks，页面拿它给段落着色。

每个 ref 一份 [{"h": 段落哈希, "a": "ai"|"user"}, ...]，按段落顺序存。
不用"哈希→作者"的字典：重复的短段落（"……"、短对白）会让作者互相串。
"""

import hashlib
from difflib import SequenceMatcher
from pathlib import Path

from novel_platform.errors import InvalidInput
from novel_platform.storage import marks, mdsections, novels, refs

WHO = ("ai", "user")


def check_who(who: str) -> None:
    if who not in WHO:
        raise InvalidInput(f"who 只能是 {' / '.join(WHO)}：{who!r}")


def _paragraphs(text: str) -> list[str]:
    """按空行切块、去首尾空白；空块和只含标点符号的块不参与（"#"标题行有文字，算段落）。"""
    blocks = (b.strip() for b in text.replace("\r\n", "\n").split("\n\n"))
    # 连续多个空行会切出带空白的块，strip 后为空，被 isalnum 过滤掉
    return [b for b in blocks if any(ch.isalnum() for ch in b)]


def _marked_paragraphs(ref: str, text: str) -> list[str]:
    """记作者的段落。章文本开头的"# 标题"行不算：章名只是章的名字，改它不该让整章变成"你改过"。"""
    if refs.parse_ref(ref).kind == "chapter":
        text = mdsections.parse_chapter_text(text)[1]
    return _paragraphs(text)


def _hash(paragraph: str) -> str:
    return hashlib.sha1(paragraph.encode("utf-8")).hexdigest()[:12]


def _align(old: list[dict], new_hashes: list[str], default: str) -> list[str]:
    """新段落的作者：和旧标记顺序对位，哈希相同的沿用旧作者，其余记 default。"""
    authors = [default] * len(new_hashes)
    matcher = SequenceMatcher(None, [m["h"] for m in old], new_hashes, autojunk=False)
    for tag, i1, i2, j1, _ in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                authors[j1 + k] = old[i1 + k]["a"]
    return authors


def paragraph_authors(root: Path, novel_id: str, ref: str, text: str) -> list[dict]:
    """[{text, author}]，供接口给前端着色；没有记录的段（手改文件、旧书）当作者自己写的。"""
    refs.parse_ref(ref)
    paragraphs = _marked_paragraphs(ref, text)
    with novels.session(root, novel_id) as s:
        old = marks.get(s, ref) or []
    authors = _align(old, [_hash(p) for p in paragraphs], "user")
    return [{"text": p, "author": a} for p, a in zip(paragraphs, authors)]


def mark(root: Path, novel_id: str, ref: str, text: str, who: str, *, old_text: str = "") -> None:
    """内容已经写成 text 之后调：没变的段落作者照旧，新的、改过的段落算 who 的。
    old_text 是改之前的全文：这份内容在有标记之前就存在时，它的旧段落算作者自己的，不能因为 AI 改了一段就全变成 AI。"""
    check_who(who)
    refs.parse_ref(ref)
    hashes = [_hash(p) for p in _marked_paragraphs(ref, text)]
    with novels.session(root, novel_id) as s:
        old = marks.get(s, ref)
        if old is None:
            old = [{"h": _hash(p), "a": "user"} for p in _marked_paragraphs(ref, old_text)]
        marks.put(s, ref, [{"h": h, "a": a} for h, a in zip(hashes, _align(old, hashes, who))])
