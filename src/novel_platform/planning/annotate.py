"""按批注改一张卡的章计划：作者在聚焦页对某几处写了批注，让 AI 把对应的格子改好。

apply_annotations 拼输入、调模型、写盘，算一次改动，撤销走通用的那一条（storage/changes）。
这是 AI 的路径：直接调存储函数，不经过路由上的 UserEdit，所以不触发认可。能改哪些格子只在 planview.editable_cells 定义。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_annotation
from novel_platform.storage import cardplan, cardstore, changes, chapterstore, docs, planview, refs

TARGET_KINDS = ("chapter_task", "chapter_end", "chapter_actual", "head")  # 批注能指向的四类地方


def _where(note: dict, card_plan: dict) -> str:
    """批注指向的地方，写给模型看的说法；指向不存在或不能批注的地方在这里报错（入口只校验一次）。
    最后一章的章末就是卡的终点，批注它改的是终点；已写完的章只有实际结尾能批注。"""
    target = note["target"]
    if target["kind"] == "head":
        return "终点和人物状态变化"
    chapters = card_plan["chapters"]
    index = next((i for i, c in enumerate(chapters) if c["id"] == target.get("chapter_id")), None)
    if index is None:
        raise NotFound("找不到批注指向的章")
    chapter, kind = chapters[index], target["kind"]
    if kind == "chapter_end" and index == len(chapters) - 1:
        return "终点（最后一章的章末）"
    done = chapter["status"] == chapterstore.DONE
    if kind == "chapter_actual":
        if not done:
            raise InvalidInput("这一章还没写完，没有实际结尾可以批注")
        return f"第 {chapter['position']} 章 · 实际结尾"
    if done:
        raise InvalidInput("已经写完的章，任务和章末不能批注，只能批注实际结尾")
    return f"第 {chapter['position']} 章 · {'本章任务' if kind == 'chapter_task' else '章末'}"


def _people(root: Path, novel_id: str, card_plan: dict) -> dict[str, str]:
    """计划里出现的人物 {id: 名字}；已经被删掉的人物不在里面。"""
    out = {}
    for person_id in {s["person_id"] for s in card_plan["shifts"] if s["person_id"]}:
        try:
            out[person_id] = docs.find_object(root, novel_id, person_id)[1]["name"]
        except NotFound:
            continue
    return out


def _values(card_plan: dict) -> dict[tuple[str, str], str]:
    """计划里所有文字格现在的值 {(格子, 字段): 文字}，格子和字段的写法同 planview.editable_cells。"""
    out = {("card", "endpoint"): card_plan["endpoint"]}
    for c in card_plan["chapters"]:
        out.update({(f"chapter:{c['id']}", f): c[f] for f in ("task", "end_state", "summary")})
    for s in card_plan["shifts"]:
        out.update({(f"shift:{s['id']}", f): s[f] for f in ("before", "after")})
    return out


def _put(root: Path, novel_id: str, card_id: str, target: str, fields: dict) -> None:
    kind, _, obj_id = target.partition(":")
    if kind == "chapter":
        chapterstore.update_chapter(root, novel_id, card_id, obj_id, fields)
    elif kind == "shift":
        cardplan.write_shift(root, novel_id, card_id, obj_id, fields)
    else:
        cardstore.set_card_endpoint(root, novel_id, card_id, fields["endpoint"], by_author=False)


def apply_annotations(root: Path, novel_id: str, card_id: str, notes: list[dict], model: BaseChatModel) -> dict:
    """notes 是 [{target: {kind, chapter_id?}, text}]。返回 {change_id, summary, touched}：summary 是模型的一句话，
    touched 是被改的格子所在处（chapter:<章id> 或 card），都已打上"✦ AI 刚改"。调用方先查"这张卡不在写章"。
    模型改的格子都和现在一样（没有真改动）时报错，不记改动。"""
    card_plan = cardplan.read_plan(root, novel_id, card_id)
    editable = planview.editable_cells(card_plan)
    asked = [{"where": _where(n, card_plan), "text": n["text"]} for n in notes]
    text = context.annotate_input(asked, card_plan, editable, _people(root, novel_id, card_plan))
    result = ask(
        model, "annotate_plan", text, lambda reply: parse_annotation(reply, editable), format_retries=2, block="批注"
    )

    # 改前值在写之前才读：模型想的这段时间里作者可能手改过
    before = _values(cardplan.read_plan(root, novel_id, card_id))
    if any((c["target"], c["field"]) not in before for c in result["changes"]):
        raise InvalidInput("AI 想的时候这张卡的章被改动了，请再发一次")
    cells: dict[str, dict[str, str]] = {}  # 格子 -> {字段: 新值}，没真改动的不算
    for c in result["changes"]:
        if c["value"] != before[(c["target"], c["field"])]:
            cells.setdefault(c["target"], {})[c["field"]] = c["value"]
    if not cells:
        raise InvalidInput("AI 看了一遍，觉得这些地方已经符合批注，没有改动。可以把批注写得更具体些再发送")
    chapters = [target for target in cells if target.startswith("chapter:")]
    on_card = len(chapters) < len(cells)  # 终点和人物状态格都算卡的
    card_ref = refs.card_ref(card_id)
    with changes.recording(root, novel_id, who="ai", summary=result["reply"], target=card_ref) as change:
        try:
            for target, fields in cells.items():
                _put(root, novel_id, card_id, target, fields)
            chapterstore.mark_ai_touched(
                root, novel_id, card_id, chapter_ids=[t.partition(":")[2] for t in chapters], card=on_card
            )
        except Exception:
            changes.discard(root, novel_id, change)  # 每样东西各是一个事务：中途失败把已写的倒回去，不留一半
            raise
    touched = [*chapters, "card"] if on_card else chapters
    return {"change_id": change.id, "summary": result["reply"], "touched": touched}
