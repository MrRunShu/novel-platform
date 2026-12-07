"""正式内容的写盘入口：写内容、记"谁改了什么"（改动记录.jsonl）、标每段的作者（book.db 的 author_marks）、
交撤销仓库，以及按改动记录撤销。依赖是单向的：changes -> undo（只是仓库，不依赖本模块）、refs、marks、plan（切掉章标题行）、docs。

作者标记：每个 ref 一份 [{"h": 段落哈希, "a": "ai"|"user"}, ...]，按段落顺序存。
不用"哈希→作者"的字典：重复的短段落（"……"、短对白）会让作者互相串。
"""

import hashlib
import uuid
from difflib import SequenceMatcher
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, marks, novels, plan, refs, undo
from novel_platform.storage.files import append_jsonl, file_lock, now, read_jsonl

WHO = ("ai", "user")
_LOG_FILE = "改动记录.jsonl"


# ---- 作者标记 ----


def _paragraphs(text: str) -> list[str]:
    """按空行切块、去首尾空白；空块和只含标点符号的块不参与（"#"标题行有文字，算段落）。"""
    blocks = (b.strip() for b in text.replace("\r\n", "\n").split("\n\n"))
    # 连续多个空行会切出带空白的块，strip 后为空，被 isalnum 过滤掉
    return [b for b in blocks if any(ch.isalnum() for ch in b)]


def _marked_paragraphs(ref: str, text: str) -> list[str]:
    """记作者的段落。章文本开头的"# 标题"行不算：章名只是章的名字，改它不该让整章变成"你改过"。"""
    if refs.parse_ref(ref).kind == "chapter":
        text = plan.parse_chapter_text(text)[1]
    return _paragraphs(text)


def _hash(paragraph: str) -> str:
    return hashlib.sha1(paragraph.encode("utf-8")).hexdigest()[:12]


def restore_marks(root: Path, novel_id: str, ref: str, old: list[dict] | None) -> None:
    """把某个 ref 的作者标记还原成改动前的样子；None 表示当时没有记录。给撤销用。"""
    with novels.session(root, novel_id) as s:
        if old is None:
            marks.drop(s, [ref])
        else:
            marks.put(s, ref, old)


def _align(old: list[dict], new_hashes: list[str], default: str) -> list[str]:
    """新段落的作者：和旧标记顺序对位，哈希相同的沿用旧作者，其余记 default。"""
    authors = [default] * len(new_hashes)
    matcher = SequenceMatcher(None, [m["h"] for m in old], new_hashes, autojunk=False)
    for tag, i1, i2, j1, _ in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                authors[j1 + k] = old[i1 + k]["a"]
    return authors


def _marks_for(ref: str, text: str, authors: list[str]) -> list[dict]:
    return [{"h": _hash(p), "a": a} for p, a in zip(_marked_paragraphs(ref, text), authors)]


def paragraph_authors(root: Path, novel_id: str, ref: str, text: str) -> list[dict]:
    """[{text, author}]，供接口给前端着色；没有记录的段（手改文件、旧书）当作者自己写的。"""
    refs.parse_ref(ref)
    paragraphs = _marked_paragraphs(ref, text)
    with novels.session(root, novel_id) as s:
        old = marks.get(s, ref) or []
    authors = _align(old, [_hash(p) for p in paragraphs], "user")
    return [{"text": p, "author": a} for p, a in zip(paragraphs, authors)]


# ---- 改动记录 ----


def _log_path(root: Path, novel_id: str) -> Path:
    return novels.novel_dir(root, novel_id) / _LOG_FILE


def append_log(root: Path, novel_id: str, ref: str, who: str, summary: str) -> str:
    change_id = uuid.uuid4().hex[:12]
    record = {"time": now(), "who": who, "ref": ref, "summary": summary, "change_id": change_id}
    append_jsonl(_log_path(root, novel_id), record)
    return change_id


def _check_write(ref: str, who: str) -> None:
    refs.parse_ref(ref)
    if who not in WHO:
        raise InvalidInput(f"who 只能是 {' / '.join(WHO)}：{who!r}")


_CURRENT = object()  # 撤销时还原"记录当下的标记"（默认）；调用方可以改给更早的快照


def _update_marks(s: Session, ref: str, who: str, old_text: str | None, new_text: str) -> list[dict] | None:
    """按新文本更新这个 ref 的标记，返回更新前的标记（None：没有记录）。"""
    previous = marks.get(s, ref)
    old_marks = previous
    if old_marks is None:  # 这份内容在有标记之前就存在：旧段落算作者自己的，不能因为 AI 改了一段就全变成 AI
        old_marks = _marks_for(ref, old_text or "", ["user"] * len(_marked_paragraphs(ref, old_text or "")))
    authors = _align(old_marks, [_hash(p) for p in _marked_paragraphs(ref, new_text)], who)
    marks.put(s, ref, _marks_for(ref, new_text, authors))
    return previous


def marks_snapshot(root: Path, novel_id: str, ref: str) -> list[dict] | None:
    """某个 ref 现在的作者标记；None 表示没有记录。"""
    with novels.session(root, novel_id) as s:
        return marks.get(s, ref)


def mark_authors(root: Path, novel_id: str, ref: str, text: str, who: str) -> None:
    """只更新作者标记，不记改动、不进撤销仓库。给写到一半就存盘的内容用：
    之后正式落笔时，这些段落才不会被当成"没有标记的旧内容"算到作者头上。"""
    _check_write(ref, who)
    with novels.session(root, novel_id) as s:
        _update_marks(s, ref, who, None, text)


def _record(
    root: Path,
    novel_id: str,
    ref: str,
    who: str,
    summary: str,
    old_text: str | None,
    new_text: str,
    undo_marks=_CURRENT,
    old_partial: bool = False,
    old_people: list[dict] | None = None,
) -> str:
    with file_lock:  # 标记、改动记录、撤销仓库三处要一起更新：别的线程的记录不能插进来
        with novels.session(root, novel_id) as s:
            previous = _update_marks(s, ref, who, old_text, new_text)
        saved_marks = previous if undo_marks is _CURRENT else undo_marks
        change_id = append_log(root, novel_id, ref, who, summary)
        undo.add(novel_id, change_id, ref, old_text, new_text, saved_marks, old_partial, old_people)
    return change_id


def record_change(
    root: Path,
    novel_id: str,
    ref: str,
    who: str,
    summary: str,
    old_text: str | None,
    new_text: str,
    undo_marks=_CURRENT,
    old_partial: bool = False,
) -> str:
    """内容已经写好之后调用：更新作者标记、追加改动记录、把旧内容交给撤销仓库。old_text 为 None 表示新建。
    undo_marks：撤销时要还原成的标记；中间用 mark_authors 改过标记时，传改之前的快照，不传就是记录当下的。
    old_partial：改动前这一章是半成品（续写半成品、重写半成品），撤销时章回到未写完。"""
    _check_write(ref, who)
    return _record(root, novel_id, ref, who, summary, old_text, new_text, undo_marks, old_partial)


def apply_write(
    root: Path, novel_id: str, ref: str, new_text: str, who: str, categories: dict[str, str], *, summary: str = ""
) -> str:
    """正式写内容的唯一入口：读旧内容、写、记录，返回 change_id。ref 和 who 先校验，非法时一个字也不写。"""
    _check_write(ref, who)
    with file_lock:
        old = (
            refs.read_ref(root, novel_id, ref, categories) if refs.ref_exists(root, novel_id, ref, categories) else None
        )
        r = refs.parse_ref(ref)
        old_people = (
            docs.people_snapshot(root, novel_id, r.parts[0]) if r.kind == docs.FACTION and old is not None else None
        )
        refs.write_ref(root, novel_id, ref, new_text, categories, by_author=who == "user")
        # 写入会规整文本（卡正文去首尾空白等）；记录和撤销比较都要用实际落盘的内容
        written = refs.read_ref(root, novel_id, ref, categories)
        summary = summary or (f"修改了 {ref}" if old is not None else f"新建了 {ref}")
        return _record(root, novel_id, ref, who, summary, old, written, old_people=old_people)


def _current_text(root: Path, novel_id: str, ref: str, categories: dict[str, str]) -> str | None:
    if not refs.ref_exists(root, novel_id, ref, categories):
        return None
    return refs.read_ref(root, novel_id, ref, categories)


def _card_in_use(root: Path, novel_id: str, card_id: str) -> str | None:
    """撤销"新建的卡"是把卡、章表、正文整个删掉：作者认可过或已经有正文就不能撤。返回原因。"""
    volume = plan.card_volume(root, novel_id, card_id)
    card = plan.read_card(root, novel_id, card_id, volume=volume)
    # AI 的卡认可后 pending 清空（replan 也只从认可过的卡来）；作者自己建的卡一开始就是空串，不能算
    if card["source"] == "ai" and card["pending"] in (plan.NO_PENDING, plan.PENDING_REPLAN):
        why = "已经采纳了"
    elif plan.read_card_chapters(root, novel_id, card_id, volume=volume):
        why = "下面已经有写好或写到一半的章"
    else:
        return None
    return f"这张故事卡{why}，撤销会把卡、章表和正文一起删掉，所以不能撤销。确实要删，请到整卷页删这张卡"


def _refusal(root: Path, novel_id: str, entry: undo.Entry, categories: dict[str, str]) -> str | None:
    """这次改动现在为什么不能撤；能撤返回 None。"""
    current = _current_text(root, novel_id, entry.ref, categories)
    r = refs.parse_ref(entry.ref)
    if r.kind == "card" and entry.old_text is None and current is not None:
        reason = _card_in_use(root, novel_id, r.parts[0])
        if reason:
            return reason
    return None if current == entry.new_text else "这一处在改动之后又被改过，不能直接撤销"


def can_undo(root: Path, novel_id: str, change_id: str, categories: dict[str, str]) -> bool:
    """这次改动现在还能不能撤：撤销记录还在（没撤过、服务没重启过），并且 _refusal 没有拦。"""
    with file_lock:
        entry = undo.get(novel_id, change_id)
        return entry is not None and _refusal(root, novel_id, entry, categories) is None


def undo_change(root: Path, novel_id: str, change_id: str, categories: dict[str, str]) -> str:
    """撤销一次改动，返回它的 ref。这之后又被改过的内容不撤销：不能覆盖手改。
    撤销"新建的卡"会连卡下的章一起删（见 refs.delete_ref），所以卡被用起来之后不放行（见 _card_in_use）。
    撤销"新写的章"：有本章任务的章回到待写，不删行，免得带走作者的计划（同在 refs.delete_ref）。"""
    with file_lock:
        entry = undo.get(novel_id, change_id)
        if entry is None:
            raise NotFound("找不到这次改动")
        reason = _refusal(root, novel_id, entry, categories)
        if reason:
            raise InvalidInput(reason)
        if entry.old_text is None:
            refs.delete_ref(root, novel_id, entry.ref, categories)
        else:
            refs.write_ref(
                root,
                novel_id,
                entry.ref,
                entry.old_text,
                categories,
                partial=entry.old_partial,
                restore=entry.old_people,
            )
        restore_marks(root, novel_id, entry.ref, entry.old_authors)
        undo.remove(novel_id, change_id)
        append_log(root, novel_id, entry.ref, "user", f"撤销了对 {entry.ref} 的改动")
        return entry.ref


def read_changes(root: Path, novel_id: str, limit: int = 20) -> list[dict]:
    """新到旧。"""
    records = [r for r in read_jsonl(_log_path(root, novel_id)) if isinstance(r.get("change_id"), str)]
    return records[::-1][:limit]
