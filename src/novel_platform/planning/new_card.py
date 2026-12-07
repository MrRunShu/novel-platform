"""新建一张建议故事卡：先按卡纲拆章，再把卡和章表一起落库（pending=new，作者采纳才算数）。

聊天的 create_card 工具走 create_card；补完流程（flow/tasks）起草和写盘分两步，各用其中一半。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import InvalidInput
from novel_platform.planning.plan_card import earlier_context, questions_note, request_plan
from novel_platform.storage import cardplan, changes, plan, refs

_CORE_SECTION = "核心"
_NO_SLOT = "不指定"


def plan_new_card(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    model: BaseChatModel,
    *,
    body: str,
    position: str,
    idea: str,
    answers: list = (),
) -> dict:
    """卡还没落库时拆章：返回 request_plan 的结果，不写盘。"""
    return request_plan(
        root,
        novel_id,
        volume,
        categories,
        model,
        card_body=body,
        idea=idea,
        answers=list(answers),
        **earlier_context(root, novel_id, volume, slot=position),
    )


def save_new_card(
    root: Path,
    novel_id: str,
    volume: str,
    *,
    card_id: str,
    position: str,
    body: str,
    idea: str,
    card_plan: dict,
    source: str = "ai",
) -> dict:
    """卡、卡上的想法、章表一起落库，返回 {card_id, ref, change_id, title, note}。note 是 AI 规划时没法定的事。"""
    card = plan.add_card(
        root, novel_id, card_id, position, body, source=source, pending=plan.PENDING_NEW, volume=volume
    )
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
) -> dict:
    """按给定的卡纲建卡并拆章，返回 save_new_card 的结果另加 chapters（章数）。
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
    card_plan = plan_new_card(root, novel_id, volume, categories, model, body=body, position=position, idea=idea)
    made = save_new_card(
        root,
        novel_id,
        volume,
        card_id=plan.new_card_id(root, novel_id),
        position=position,
        body=body,
        idea=idea,
        card_plan=card_plan,
    )
    return {**made, "chapters": len(card_plan["chapters"])}
