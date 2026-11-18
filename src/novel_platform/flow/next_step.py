"""下一步该做什么：用规则算，不调模型。总览、流程走完、写完一章都用同一个函数，前端把结果画成确认卡。

返回 {'text', 'primary': {'label', 'action', 'target'?}, 'secondary'?: {'label', 'action'}}；
总览另带 'stage'（handoff 或 loop）和一行说明 'note'，给总览的建议位用。
action 取 ACTIONS：goto（target 是前端路由）、write_chapter（target 是卡的 ref）、start_worldbuild、dismiss。
"""

from pathlib import Path

from novel_platform.errors import InvalidInput
from novel_platform.storage import docs, plan, refs, state

ACTIONS = (
    "goto",
    "write_chapter",
    "start_worldbuild",
    "dismiss",
)  # 确认卡主按钮能触发的动作；聊天的 ask_user 也按它校验


def _route(novel_id: str, *parts: str) -> str:
    return "#/" + "/".join(("n", novel_id, *parts))


def _confirm(text: str, primary: dict, secondary: dict | None = None) -> dict:
    return {"text": text, "primary": primary, "secondary": secondary or {"label": "先看看", "action": "dismiss"}}


def _goto(label: str, target: str) -> dict:
    return {"label": label, "action": "goto", "target": target}


# 卡里没有待写章时各处（下一步卡、聊天提示、卡页空状态）共用的这一句
NO_PLANNED_CHAPTERS = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章任务"和"章末情形"，再写这一章。'

# 总览"建议位"：按钮字是具体动作，note 是一行说明；handoff 是阶段交接（出现建议），loop 是写作循环（不出现）
_OVERVIEW_COPY = {
    "world": {"label": "补完这一站", "note": "还差 {left} 站，世界观就写完了"},
    "outline": {"label": "立卷纲", "note": "有了卷纲，AI 写故事卡和章时才知道这一卷要去哪"},
    "card": {"label": "新增故事卡", "note": "卷纲有了，把第一段情节拆成一张故事卡"},
    "chapter": {"label": "写第一章", "note": "故事卡已经建好，让 AI 照着它写出第一章"},
    "plan": {"label": "去加一章", "note": "写章之前要先有本章任务和章末情形"},
    "loop": {"label": "继续创作", "note": ""},
}


def _overview_step(stage: str, text: str, action: dict, **fmt) -> dict:
    copy = _OVERVIEW_COPY[stage]
    return {
        "text": text,
        "note": copy["note"].format(**fmt),
        "stage": "loop" if stage == "loop" else "handoff",
        "primary": {"label": copy["label"], **action},
    }


def _overview(root: Path, novel_id: str, steps: list[dict]) -> dict:
    """总览：按创作的先后顺序找第一件还没做的事；都做了就接着最近动过的卡。"""
    done = set(state.world_done(root, novel_id))
    left = [s for s in steps if s["id"] not in done]
    if left:
        return _overview_step(
            "world",
            f"补完世界观的下一步：{left[0]['title']}",
            {"action": "goto", "target": _route(novel_id, "node", "world")},
            left=len(left),
        )
    volume = plan.list_volumes(root, novel_id)[-1]["id"]
    if not docs.has_content(plan.read_outline(root, novel_id, volume=volume)):
        return _overview_step(
            "outline", "该立这一卷的卷纲了", {"action": "goto", "target": _route(novel_id, "volume", volume)}
        )
    card = plan.latest_card(root, novel_id, volume=volume)
    if card is None:
        return _overview_step(
            "card", "新增一张故事卡", {"action": "goto", "target": _route(novel_id, "card", volume, "new")}
        )
    statuses = {c["status"] for c in plan.chapter_index(root, novel_id, card["id"], volume=volume)}
    if not statuses & set(plan.WRITTEN):
        if plan.PLANNED in statuses:
            return _overview_step(
                "chapter",
                f"写第一章：{card['title']}",
                {"action": "write_chapter", "target": refs.card_ref(card["id"])},
            )
        return _overview_step(
            "plan", NO_PLANNED_CHAPTERS, {"action": "goto", "target": _route(novel_id, "card", volume, card["id"])}
        )
    return _overview_step(
        "loop",
        f"继续写故事卡：{card['title']}",
        {"action": "goto", "target": _route(novel_id, "card", volume, card["id"])},
    )


def _write_chapter(label: str, card_ref: str | None) -> dict:
    return {"label": label, "action": "write_chapter", **({"target": card_ref} if card_ref else {})}


def planned_left(root: Path, novel_id: str, card_ref: str) -> bool:
    """这张卡里还有没有下一章可写（待写的，或写到一半的）；和写章入口选"下一章"用同一个判断。"""
    card_id = refs.parse_ref(card_ref).parts[0]
    volume = plan.card_volume(root, novel_id, card_id)
    return plan.next_to_write(plan.chapter_index(root, novel_id, card_id, volume=volume)) is not None


def next_step(
    root: Path,
    novel_id: str,
    steps: list[dict],
    *,
    event: str | None = None,
    card_ref: str | None = None,
    volume: str | None = None,
) -> dict:
    """steps 是指导文件里的 [{id, title}]；event 为 None 是总览，其余是刚发生的事：
    world_done、outline_done、card_done（card_ref 是 card:<卡id>）、chapter_written。
    volume 是事件发生的那一卷；不给就取最后一卷（世界观补完时还没有"当前卷"）。"""
    if event is None:
        return _overview(root, novel_id, steps)
    volume = volume or plan.list_volumes(root, novel_id)[-1]["id"]
    if event == "world_done":
        primary = _goto("进入正文创作", _route(novel_id, "volume", volume))
        return _confirm("世界观补完了，进入正文创作吗？", primary, {"label": "再看看", "action": "dismiss"})
    if event == "outline_done":
        return _confirm("卷纲有了，先写一张故事卡试一试？", _goto("写故事卡", _route(novel_id, "card", volume, "new")))
    if event == "card_done":
        return _confirm("这张故事卡有了，要写第一章吗？", _write_chapter("写第一章", card_ref))
    if event == "chapter_written":
        if card_ref and not planned_left(root, novel_id, card_ref):
            card_id = refs.parse_ref(card_ref).parts[0]
            page = _goto("回到故事卡", _route(novel_id, "card", plan.card_volume(root, novel_id, card_id), card_id))
            return _confirm(f"这一章写好了。{NO_PLANNED_CHAPTERS}", page)
        return _confirm("要写下一章吗？", _write_chapter("写下一章", card_ref))
    raise InvalidInput(f"不认识的 event：{event!r}")
