"""下一步该做什么：用规则算，不调模型。总览、流程走完、写完一章都用同一个函数，前端把结果画成确认卡。

返回 {'text', 'primary': {'label', 'action', 'target'?}, 'secondary'?: {'label', 'action'}}。
action 取 ACTIONS：goto（target 是前端路由）、write_chapter（target 是卡的 ref）、start_worldbuild、dismiss。
"""

from pathlib import Path

from novel_platform.errors import InvalidInput
from novel_platform.storage import docs, plan, state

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


def _overview(root: Path, novel_id: str, steps: list[dict]) -> dict:
    """总览：按创作的先后顺序找第一件还没做的事；都做了就接着最近动过的卡。"""
    done = set(state.world_done(root, novel_id))
    pending = next((s for s in steps if s["id"] not in done), None)
    primary = {"label": "继续创作", "action": "goto"}
    if pending:
        return {
            "text": f"补完世界观的下一步：{pending['title']}",
            "primary": {**primary, "target": _route(novel_id, "node", "world")},
        }
    volume = plan.list_volumes(root, novel_id)[-1]["id"]
    if not docs.has_content(plan.read_outline(root, novel_id, volume=volume)):
        return {
            "text": "该立这一卷的卷纲了",
            "primary": {**primary, "target": _route(novel_id, "volume", volume)},
        }
    card = plan.latest_card(root, novel_id, volume=volume)
    if card is None:
        return {"text": "新增一张故事卡", "primary": {**primary, "target": _route(novel_id, "card", volume, "new")}}
    return {
        "text": f"继续写故事卡：{card['title']}",
        "primary": {**primary, "target": _route(novel_id, "card", volume, card["id"])},
    }


def _write_chapter(label: str, card_ref: str | None) -> dict:
    return {"label": label, "action": "write_chapter", **({"target": card_ref} if card_ref else {})}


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
    world_done、outline_done、card_done（card_ref 是 card:<卷>:<卡>）、chapter_written。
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
        return _confirm("要写下一章吗？", _write_chapter("写下一章", card_ref))
    raise InvalidInput(f"不认识的 event：{event!r}")
