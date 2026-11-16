"""正式内容的写盘入口：写内容、记"谁改了什么"（改动记录.jsonl）、标每段的作者（作者标记.json）、交撤销仓库，
以及按改动记录撤销。依赖是单向的：changes -> undo（只是仓库，不依赖本模块）、refs。

作者标记：整本书一个文件 {ref: [{"h": 段落哈希, "a": "ai"|"user"}, ...]}，按段落顺序存。
不用"哈希→作者"的字典：重复的短段落（"……"、短对白）会让作者互相串。
"""

import hashlib
import json
import uuid
from difflib import SequenceMatcher
from pathlib import Path

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import refs, undo
from novel_platform.storage.files import append_jsonl, file_lock, now, read_jsonl, write_text
from novel_platform.storage.novels import novel_dir

WHO = ("ai", "user")
_LOG_FILE = "改动记录.jsonl"
_MARKS_FILE = "作者标记.json"


# ---- 作者标记 ----


def _paragraphs(text: str) -> list[str]:
    """按空行切块、去首尾空白；空块和只含标点符号的块不参与（"#"标题行有文字，算段落）。"""
    blocks = (b.strip() for b in text.replace("\r\n", "\n").split("\n\n"))
    # 连续多个空行会切出带空白的块，strip 后为空，被 isalnum 过滤掉
    return [b for b in blocks if any(ch.isalnum() for ch in b)]


def _hash(paragraph: str) -> str:
    return hashlib.sha1(paragraph.encode("utf-8")).hexdigest()[:12]


def _marks_path(root: Path, novel_id: str) -> Path:
    return novel_dir(root, novel_id) / _MARKS_FILE


def _read_marks(root: Path, novel_id: str) -> dict[str, list[dict]]:
    """文件可能被手改：坏文件当没有，坏条目丢掉。"""
    try:
        with file_lock:  # 写入是整文件替换；Windows 上读到正被替换的文件会 PermissionError
            data = json.loads(_marks_path(root, novel_id).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        ref: [m for m in marks if isinstance(m, dict) and isinstance(m.get("h"), str) and m.get("a") in WHO]
        for ref, marks in data.items()
        if isinstance(marks, list)
    }


def _write_marks(root: Path, novel_id: str, marks: dict[str, list[dict]]) -> None:
    write_text(_marks_path(root, novel_id), json.dumps(marks, ensure_ascii=False))


def restore_marks(root: Path, novel_id: str, ref: str, marks: list[dict] | None) -> None:
    """把某个 ref 的作者标记还原成改动前的样子；None 表示当时没有记录。给撤销用。"""
    with file_lock:
        all_marks = _read_marks(root, novel_id)
        if marks is None:
            all_marks.pop(ref, None)
        else:
            all_marks[ref] = marks
        _write_marks(root, novel_id, all_marks)


def _align(old: list[dict], new_hashes: list[str], default: str) -> list[str]:
    """新段落的作者：和旧标记顺序对位，哈希相同的沿用旧作者，其余记 default。"""
    authors = [default] * len(new_hashes)
    matcher = SequenceMatcher(None, [m["h"] for m in old], new_hashes, autojunk=False)
    for tag, i1, i2, j1, _ in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                authors[j1 + k] = old[i1 + k]["a"]
    return authors


def _marks_for(text: str, authors: list[str]) -> list[dict]:
    return [{"h": _hash(p), "a": a} for p, a in zip(_paragraphs(text), authors)]


def forget_marks(root: Path, novel_id: str, ref_prefix: str | None = None) -> None:
    """删这本书全部作者标记，或 ref 等于该前缀、或以"前缀:"开头的标记（删卡、删书时用；带不带结尾冒号都行）。"""
    with file_lock:
        all_marks = _read_marks(root, novel_id)
        if ref_prefix is None:
            kept = {}
        else:
            head = ref_prefix if ref_prefix.endswith(":") else ref_prefix + ":"
            kept = {r: m for r, m in all_marks.items() if r != ref_prefix and not r.startswith(head)}
        if kept != all_marks:
            _write_marks(root, novel_id, kept)


def paragraph_authors(root: Path, novel_id: str, ref: str, text: str) -> list[dict]:
    """[{text, author}]，供接口给前端着色；没有记录的段（手改文件、旧书）当作者自己写的。"""
    refs.parse_ref(ref)
    paragraphs = _paragraphs(text)
    old = _read_marks(root, novel_id).get(ref, [])
    authors = _align(old, [_hash(p) for p in paragraphs], "user")
    return [{"text": p, "author": a} for p, a in zip(paragraphs, authors)]


# ---- 改动记录 ----


def _log_path(root: Path, novel_id: str) -> Path:
    return novel_dir(root, novel_id) / _LOG_FILE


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


def _update_marks(all_marks: dict[str, list[dict]], ref: str, who: str, old_text: str | None, new_text: str) -> None:
    old_marks = all_marks.get(ref)
    if old_marks is None:  # 这份内容在有标记之前就存在：旧段落算作者自己的，不能因为 AI 改了一段就全变成 AI
        old_marks = _marks_for(old_text or "", ["user"] * len(_paragraphs(old_text or "")))
    authors = _align(old_marks, [_hash(p) for p in _paragraphs(new_text)], who)
    all_marks[ref] = _marks_for(new_text, authors)


def marks_snapshot(root: Path, novel_id: str, ref: str) -> list[dict] | None:
    """某个 ref 现在的作者标记；None 表示没有记录。"""
    return _read_marks(root, novel_id).get(ref)


def mark_authors(root: Path, novel_id: str, ref: str, text: str, who: str) -> None:
    """只更新作者标记，不记改动、不进撤销仓库。给写到一半就存盘的内容用：
    之后正式落笔时，这些段落才不会被当成"没有标记的旧内容"算到作者头上。"""
    _check_write(ref, who)
    with file_lock:
        all_marks = _read_marks(root, novel_id)
        _update_marks(all_marks, ref, who, None, text)
        _write_marks(root, novel_id, all_marks)


def _record(
    root: Path,
    novel_id: str,
    ref: str,
    who: str,
    summary: str,
    old_text: str | None,
    new_text: str,
    undo_marks=_CURRENT,
) -> str:
    with file_lock:
        all_marks = _read_marks(root, novel_id)
        saved_marks = all_marks.get(ref) if undo_marks is _CURRENT else undo_marks
        _update_marks(all_marks, ref, who, old_text, new_text)
        _write_marks(root, novel_id, all_marks)
        change_id = append_log(root, novel_id, ref, who, summary)
        undo.add(novel_id, change_id, ref, old_text, new_text, saved_marks)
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
) -> str:
    """内容已经写好之后调用：更新作者标记、追加改动记录、把旧内容交给撤销仓库。old_text 为 None 表示新建。
    undo_marks：撤销时要还原成的标记；中间用 mark_authors 改过标记时，传改之前的快照，不传就是记录当下的。"""
    _check_write(ref, who)
    return _record(root, novel_id, ref, who, summary, old_text, new_text, undo_marks)


def apply_write(
    root: Path, novel_id: str, ref: str, new_text: str, who: str, categories: dict[str, str], *, summary: str = ""
) -> str:
    """正式写内容的唯一入口：读旧内容、写、记录，返回 change_id。ref 和 who 先校验，非法时一个字也不写。"""
    _check_write(ref, who)
    with file_lock:
        old = (
            refs.read_ref(root, novel_id, ref, categories) if refs.ref_exists(root, novel_id, ref, categories) else None
        )
        refs.write_ref(root, novel_id, ref, new_text, categories)
        # 写入会规整文本（卡正文去首尾空白等）；记录和撤销比较都要用实际落盘的内容
        written = refs.read_ref(root, novel_id, ref, categories)
        summary = summary or (f"修改了 {ref}" if old is not None else f"新建了 {ref}")
        return _record(root, novel_id, ref, who, summary, old, written)


def undo_change(root: Path, novel_id: str, change_id: str, categories: dict[str, str]) -> str:
    """撤销一次改动，返回它的 ref。这之后又被改过的内容不撤销：不能覆盖手改。
    撤销"新建的卡"会连卡下的章一起删：卡与章强绑定，删卡本来就是这个规则（见 refs.delete_ref）。"""
    with file_lock:
        entry = undo.get(novel_id, change_id)
        if entry is None:
            raise NotFound(f"改动 {change_id}")
        current = (
            refs.read_ref(root, novel_id, entry.ref, categories)
            if refs.ref_exists(root, novel_id, entry.ref, categories)
            else None
        )
        if current != entry.new_text:
            raise InvalidInput("这一处在改动之后又被改过，不能直接撤销")
        if entry.old_text is None:
            refs.delete_ref(root, novel_id, entry.ref, categories)
        else:
            refs.write_ref(root, novel_id, entry.ref, entry.old_text, categories)
        restore_marks(root, novel_id, entry.ref, entry.old_authors)
        undo.remove(novel_id, change_id)
        append_log(root, novel_id, entry.ref, "user", f"撤销了对 {entry.ref} 的改动")
        return entry.ref


def read_changes(root: Path, novel_id: str, limit: int = 20) -> list[dict]:
    """新到旧。"""
    records = [r for r in read_jsonl(_log_path(root, novel_id)) if isinstance(r.get("change_id"), str)]
    return records[::-1][:limit]
