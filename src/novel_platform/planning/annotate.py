"""按批注改一张卡的章计划：作者在聚焦页对某几处写了批注，让 AI 把对应的格子改好。

apply_annotations 拼输入、调模型、写盘、记一条改动记录；撤销靠 storage/plan_undo 里按 change_id 存的"改前值和写入后的值"，
undo_annotations 先核对当前值还等于写入后的值才还原，不覆盖作者之后的手改。
这是 AI 的路径：直接调存储函数，不经过路由上的 UserEdit，所以不触发认可。能改哪些格子只在 planview.editable_cells 定义。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_annotation
from novel_platform.storage import cardplan, changes, docs, plan, plan_undo, planview, refs

TARGET_KINDS = ("chapter_task", "chapter_end", "chapter_actual", "head")  # 批注能指向的四类地方
REFUSED = "这几处在改动之后又被改过，不能直接撤销"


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
    done = chapter["status"] == plan.DONE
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


def _put(root: Path, novel_id: str, volume: str, card_id: str, target: str, fields: dict) -> None:
    kind, _, obj_id = target.partition(":")
    if kind == "chapter":
        plan.update_chapter(root, novel_id, card_id, obj_id, fields, volume=volume)
    elif kind == "shift":
        cardplan.write_shift(root, novel_id, card_id, obj_id, fields, volume=volume)
    else:
        plan.set_card_endpoint(root, novel_id, card_id, fields["endpoint"], volume=volume, by_author=False)


def _write(root: Path, novel_id: str, volume: str, card_id: str, items: list[dict], key: str) -> None:
    """把 items 的 key（old / new）写进各格子。每个存储函数各是一个事务，所以中途失败时把已写的换回另一边，不留一半。"""
    other = "old" if key == "new" else "new"
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault(item["target"], []).append(item)

    def put(target: str, which: str) -> None:
        _put(root, novel_id, volume, card_id, target, {i["field"]: i[which] for i in groups[target]})

    done = []
    try:
        for target in groups:
            put(target, key)
            done.append(target)
    except Exception:
        for target in done:
            put(target, other)
        raise


def _touched_places(items: list[dict]) -> tuple[list[str], bool]:
    """这批改动落在哪些处：([chapter:<章id>, ...], 是否有卡的格子)。终点和人物状态格都算卡的。"""
    targets = list(dict.fromkeys(item["target"] for item in items))
    chapters = [t for t in targets if t.startswith("chapter:")]
    return chapters, len(chapters) < len(targets)


def apply_annotations(
    root: Path, novel_id: str, volume: str, card_id: str, notes: list[dict], model: BaseChatModel
) -> dict:
    """notes 是 [{target: {kind, chapter_id?}, text}]。返回 {change_id, summary, touched}：summary 是模型的一句话，
    touched 是被改的格子所在处（chapter:<章id> 或 card），都已打上"✦ AI 刚改"。调用方先查"这张卡不在写章"。
    模型改的格子都和现在一样（没有真改动）时报错，不记改动。"""
    card_plan = cardplan.read_plan(root, novel_id, card_id, volume=volume)
    cells = planview.editable_cells(card_plan)
    asked = [{"where": _where(n, card_plan), "text": n["text"]} for n in notes]
    text = context.annotate_input(asked, card_plan, cells, _people(root, novel_id, card_plan))
    result = ask(
        model, "annotate_plan", text, lambda reply: parse_annotation(reply, cells), format_retries=2, block="批注"
    )

    # 改前值在写之前才读：模型想的这段时间里作者可能手改过
    before = _values(cardplan.read_plan(root, novel_id, card_id, volume=volume))
    if any((c["target"], c["field"]) not in before for c in result["changes"]):
        raise InvalidInput("AI 想的时候这张卡的章被改动了，请再发一次")
    items = [
        {"target": c["target"], "field": c["field"], "old": before[(c["target"], c["field"])], "new": c["value"]}
        for c in result["changes"]
        if c["value"] != before[(c["target"], c["field"])]
    ]
    if not items:
        raise InvalidInput("AI 看了一遍，觉得这些地方已经符合批注，没有改动。可以把批注写得更具体些再发送")
    _write(root, novel_id, volume, card_id, items, "new")

    after = _values(cardplan.read_plan(root, novel_id, card_id, volume=volume))  # 写进去的是存储校验规整后的值
    for item in items:
        item["new"] = after[(item["target"], item["field"])]
    touched, card_touched = _touched_places(items)
    plan.mark_ai_touched(
        root, novel_id, card_id, volume=volume, chapter_ids=[t.partition(":")[2] for t in touched], card=card_touched
    )
    change_id = changes.append_log(root, novel_id, refs.card_ref(card_id), "ai", result["reply"])
    plan_undo.add(novel_id, change_id, items)
    if card_touched:
        touched.append("card")
    return {"change_id": change_id, "summary": result["reply"], "touched": touched}


def undo_annotations(root: Path, novel_id: str, volume: str, card_id: str, change_id: str) -> None:
    """撤销一次按批注改：这几格现在的值都还等于改后的值才还原，有一格被作者手改过就整体拒绝。"""
    items = plan_undo.get(novel_id, change_id)
    if items is None:
        raise NotFound("找不到这次改动，只有这次启动之后改的才能撤销")
    now = _values(cardplan.read_plan(root, novel_id, card_id, volume=volume))
    if any(now.get((item["target"], item["field"])) != item["new"] for item in items):
        raise InvalidInput(REFUSED)
    _write(root, novel_id, volume, card_id, items, "old")
    plan_undo.remove(novel_id, change_id)
    # 改回去了就不再是"AI 刚改"；只清这次涉及的，别次改动的标记留着
    touched, card_touched = _touched_places(items)
    plan.unmark_ai_touched(
        root, novel_id, card_id, volume=volume, chapter_ids=[t.partition(":")[2] for t in touched], card=card_touched
    )
