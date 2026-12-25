"""按批注改一张卡的章：作者对某几处写了批注，让 AI 把对应的格子改好。算一次改动，撤销走通用的那一条（storage/changes）。
这是 AI 的路径：直接调存储函数，不经过路由上的 UserEdit，所以不触发认可。"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_annotation
from novel_platform.storage import cardstore, changes, chapterstore, checks, novels, refs

TARGET_KINDS = ("chapter_story", "chapter_actual", "endpoint")  # 批注能指向的三类地方


def _where(note: dict, chapters: list[dict]) -> str:
    """批注指向的地方，写给模型看的说法；指向不存在或不能批注的地方在这里报错（入口只校验一次）。"""
    target = note["target"]
    if target["kind"] == "endpoint":
        return "终点"
    chapter = next((c for c in chapters if c["id"] == target.get("chapter_id")), None)
    if chapter is None:
        raise NotFound("找不到批注指向的章")
    if target["kind"] == "chapter_story":
        return f"第 {chapter['position']} 章 · 章纲"
    if chapter["status"] != chapterstore.DONE:
        raise InvalidInput("这一章还没写完，没有实际结尾可以批注")
    return f"第 {chapter['position']} 章 · 实际结尾"


def _read(root: Path, novel_id: str, card_id: str) -> tuple[list[dict], dict[tuple[str, str], str]]:
    """(这张卡的章, 能改的格子现在的值 {(格子, 字段): 文字})。格子写作 card / chapter:<章id>；哪些能改只在这里定。"""
    chapters = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=chapterstore.CHAPTER_STATUSES)
    cells = {("card", "endpoint"): cardstore.read_card(root, novel_id, card_id)["endpoint"]}
    for c in chapters:
        cells[(f"chapter:{c['id']}", "story")] = c["story"]
        if c["status"] == chapterstore.DONE:
            cells[(f"chapter:{c['id']}", "summary")] = c["summary"]
    return chapters, cells


_LIMITS = {
    "endpoint": checks.TEXT_MAX,
    "story": chapterstore.STORY_MAX,
    "summary": chapterstore.CHAPTER_SUMMARY_MAX,
}


def _put(root: Path, novel_id: str, card_id: str, target: str, field: str, value: str) -> None:
    chapter_id = target.partition(":")[2]
    if field == "endpoint":
        cardstore.set_card_endpoint(root, novel_id, card_id, value, by_author=False)
    elif field == "story":  # 照作者的话改的，算作者定下的：开写前重对停在哪，重新分章不动它
        chapterstore.edit_outline(root, novel_id, card_id, chapter_id, story=value)
    else:
        chapterstore.update_chapter(root, novel_id, card_id, chapter_id, {field: value})


def apply_annotations(root: Path, novel_id: str, card_id: str, notes: list[dict], model: BaseChatModel) -> dict:
    """notes 是 [{target: {kind, chapter_id?}, text}]。返回 {change_id, summary, touched}：summary 是模型的一句话，
    touched 是被改的格子所在处（chapter:<章id> 或 card），都已打上"✦ AI 刚改"。调用方先查"这张卡不在写章"。
    模型改的格子都和现在一样（没有真改动）时报错，不记改动。"""
    chapters, cells = _read(root, novel_id, card_id)
    asked = [{"where": _where(n, chapters), "text": n["text"]} for n in notes]
    limits = {cell: _LIMITS[cell[1]] for cell in cells}
    text = context.annotate_input(asked, cells[("card", "endpoint")], chapters, limits)
    result = ask(
        model, "annotate_plan", text, lambda reply: parse_annotation(reply, limits), format_retries=2, block="批注"
    )

    now = _read(root, novel_id, card_id)[1]  # 模型想的这段时间里作者可能手改过
    wanted = {(c["target"], c["field"]): c["value"] for c in result["changes"]}
    if not wanted.keys() <= now.keys():
        raise InvalidInput("AI 想的时候这张卡的章被改动了，请再发一次")
    changed = {cell: value for cell, value in wanted.items() if value != now[cell]}
    if not changed:
        raise InvalidInput("AI 看了一遍，觉得这些地方已经符合批注，没有改动。可以把批注写得更具体些再发送")
    touched = list(dict.fromkeys(target for target, _ in changed))
    with (
        changes.recording(root, novel_id, who="ai", summary=result["reply"], target=refs.card_ref(card_id)) as change,
        novels.session_with_files(root, novel_id),  # 要么全改，要么一格不改
    ):
        for (target, field), value in changed.items():
            _put(root, novel_id, card_id, target, field, value)
        ids = [t.partition(":")[2] for t in touched if t != "card"]
        chapterstore.mark_ai_touched(root, novel_id, card_id, chapter_ids=ids, card="card" in touched)
    return {"change_id": change.id, "summary": result["reply"], "touched": touched}
