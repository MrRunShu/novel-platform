"""新建一张建议故事卡：先按卡纲拆章，再把卡和章表一起落库（pending=new，作者采纳才算数）。

聊天的 create_card 工具走这里。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput
from novel_platform.planning.plan_card import earlier_context, questions_note, request_plan
from novel_platform.storage import cardplan, changes, plan, refs

_CORE_SECTION = "核心"
_NO_SLOT = "不指定"


def _save(root: Path, novel_id: str, volume: str, *, position: str, body: str, idea: str, card_plan: dict) -> dict:
    """卡、卡上的想法、章表一起落库，返回 {card_id, ref, change_id, title, note}。note 是 AI 规划时没法定的事。"""
    card_id = plan.new_card_id(root, novel_id)
    card = plan.add_card(root, novel_id, card_id, position, body, source="ai", pending=plan.PENDING_NEW, volume=volume)
    try:
        if idea:  # 作者那句原话留在卡上，重新规划时才带得上
            plan.set_card_idea(root, novel_id, card_id, idea, volume=volume, by_author=True)
        cardplan.replace_plan(root, novel_id, card_id, card_plan, volume=volume)
    except BaseException:  # 章计划落不了就不留一张没有章的卡：新卡没有章也就写不了
        plan.delete_card(root, novel_id, card_id, volume=volume)
        raise
    ref = refs.card_ref(card_id)
    note = questions_note(card_plan["questions"])
    summary = f"新建故事卡：{card['title']}" + (f"。{note}" if note else "")
    change_id = changes.record_change(root, novel_id, ref, "ai", summary, None, card["body"])
    return {"card_id": card_id, "ref": ref, "change_id": change_id, "title": card["title"], "note": note}


def create_card(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    model: BaseChatModel,
    *,
    outline: str,
    position: str = "",
    idea: str = "",
    before_id: str | None = None,
) -> dict:
    """按给定的卡纲建卡并拆章，返回 {card_id, ref, change_id, title, note, chapters（章数）}。
    before_id 是要插在它前面的卡：规划看到的前情只到它之前（挪位置由调用方做）。
    不合格的输入在调模型前就拒绝；拆章失败什么都不留。"""
    first = next((line.strip() for line in outline.splitlines() if line.strip()), "")
    if not (first.startswith("# ") and plan.card_title(first)):
        raise InvalidInput("卡纲第一行要是标题，写成“# 标题”")
    if not plan.section_text(outline, _CORE_SECTION):
        raise InvalidInput(f"卡纲要有“## {_CORE_SECTION}”一节，并写上内容")
    position = position.strip()
    position = "" if position == _NO_SLOT else position
    if position and position not in plan.POSITIONS:
        raise InvalidInput(f"建议位置只能是 {'、'.join(plan.POSITIONS)} 或 {_NO_SLOT}：{position!r}")
    idea = plan.check_text(idea, "想法", plan.IDEA_MAX)
    body = outline.strip()
    card_plan = request_plan(
        root,
        novel_id,
        volume,
        categories,
        model,
        card_body=body,
        idea=idea,
        before_id=before_id,
        **earlier_context(root, novel_id, volume, card_id=before_id, slot=position),
    )
    made = _save(root, novel_id, volume, position=position, body=body, idea=idea, card_plan=card_plan)
    return {**made, "chapters": len(card_plan["chapters"])}
