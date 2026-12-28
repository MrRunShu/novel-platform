"""「写好了第 N 章」那张卡上的：查过哪几样、改了哪几处。聊天里的交代和页面看的是同一份。"""

from pathlib import Path

from novel_platform.storage import changes, chapterstore, mdsections, novels, refs
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import polish


def card(root: Path, novel_id: str, chapter_id: str) -> dict:
    """{chapter_id, no 全书第几章, title, chars, change_id 写它的那次改动, checks, fixes}。checks 见 chapterstore.NEW_WORK，
    作者自己写的、以前写的是空的；fixes 是写完自己改过的几处 [{index, before, after, why}]，审核改的不在内。"""
    chapter = chapterstore.read_chapter(root, novel_id, chapter_id)
    work = chapterstore.read_work(root, novel_id, chapter["card_id"], chapter_id)
    with novels.session(root, novel_id) as s:
        no = Timeline(s).shown(chapter)
    mine = [y for x in work["rounds"] if x["scope"] == polish.CHAPTER for y in x["edits"]]
    return {
        "chapter_id": chapter_id,
        "no": no,
        "title": chapter["title"],
        "chars": mdsections.count_chars(chapter["body"]),
        "change_id": changes.last_done(root, novel_id, changes.WRITE, refs.chapter_ref(chapter_id)) or "",
        "checks": work["checks"],
        "fixes": [{k: x[k] for k in ("index", "before", "after", "why")} for x in mine],
    }
