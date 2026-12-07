"""下一步该做什么：用规则算，不调模型。总览、流程走完、写完一章都用同一个函数，前端把结果画成确认卡。

返回 {'text', 'primary': {'label', 'action', 'target'?}, 'secondary'?: {'label', 'action'}}；
总览另带 'stage'（handoff 或 loop）和一行说明 'note'，给总览的建议位用。
action 取 ACTIONS：goto（target 是前端路由）、write_chapter（target 是卡的 ref）、start_worldbuild、dismiss；
卷纲落笔后的确认卡另有 adopt_card（target 是卡页路由）：前端先采纳这张点子卡（采纳时才规划），再进卡页。
新建卡完成、写完一章不再发确认卡：聊天里已有建议卡和"交给 AI"，再问一遍是冗余的。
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


def new_card_route(novel_id: str, volume: str) -> str:
    return _route(novel_id, "card", volume, "new")


def _confirm(text: str, primary: dict, secondary: dict | None = None) -> dict:
    return {"text": text, "primary": primary, "secondary": secondary or {"label": "先看看", "action": "dismiss"}}


def _goto(label: str, target: str) -> dict:
    return {"label": label, "action": "goto", "target": target}


ADOPT_CARD = "adopt_card"  # 只有流程走完的"下一步"卡用，不在 ACTIONS 里：聊天的 ask_user 不能发它

# 卡里没有待写章时各处（下一步卡、聊天提示、卡页空状态）共用的这一句
NO_PLANNED_CHAPTERS = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。'

# 总览"建议位"：按钮字是具体动作，note 是一行说明；handoff 是阶段交接（出现建议），loop 是写作循环（不出现）
_OVERVIEW_COPY = {
    "world": {"label": "补完这一站", "note": "还差 {left} 站，世界观就写完了"},
    "outline": {"label": "立卷纲", "note": "有了卷纲，AI 写故事卡和章时才知道这一卷要去哪"},
    "card": {"label": "新增故事卡", "note": "卷纲有了，把第一段情节拆成一张故事卡"},
    "chapter": {"label": "写第一章", "note": "故事卡已经建好，让 AI 照着它写出第一章"},
    "plan": {"label": "去加一章", "note": "写章之前要先有本章功能和章末情形"},
    "loop": {"label": "继续创作", "note": ""},
}


def _is_idea(root: Path, novel_id: str, volume: str, card: dict) -> bool:
    """点子卡：卷纲放出、还没采纳、没有章。"""
    return card["pending"] == plan.PENDING_NEW and not plan.chapter_index(root, novel_id, card["id"], volume=volume)


def _adopt_idea(novel_id: str, volume: str, idea: dict) -> dict:
    """ "先写哪一张？"确认卡：主按钮先采纳这张点子卡（采纳时才规划）再进卡页。卷纲落笔后和总览共用。"""
    title = idea["title"]
    route = _route(novel_id, "card", volume, idea["id"])
    return _confirm(
        f"先写哪一张？从「{title}」开始？", {"label": f"写「{title}」", "action": ADOPT_CARD, "target": route}
    )


def _overview_step(stage: str, text: str, action: dict, **fmt) -> dict:
    copy = _OVERVIEW_COPY[stage]
    return {
        "text": text,
        "note": copy["note"].format(**fmt),
        "stage": "loop" if stage == "loop" else "handoff",
        "primary": {"label": copy["label"], **action},
    }


def world_steps_done(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> set[str]:
    """世界观补完里算"完成"的站 id。总览、书架、"下一步"共用这一个判断。
    一站完成，满足任一条：补完流程里记过；或它对应的设定（step["docs"]）都有内容。
    对应"未分配"的站（角色骨架、金手指）：人物常建在别的派系里，所以取"任何派系里有人物"。
    没有对应设定的站只认流程记录。"""
    recorded = set(state.world_done(root, novel_id))
    found = docs.list_docs(root, novel_id, categories)
    written = {d["name"] for d in found if docs.has_content(d["text"])}
    if any(d["kind"] == docs.FACTION and d["people"] for d in found):
        written.add(docs.UNASSIGNED)
    return {s["id"] for s in steps if s["id"] in recorded or (s["docs"] and set(s["docs"]) <= written)}


def is_opening(root: Path, novel_id: str, steps: list[dict]) -> bool:
    """是不是在开书：世界观各站还没记满（只认记录，不看设定有没有内容），并且全书还没有卷纲、故事卡（章挂在卡下）。
    后一条是为了写过内容的老书不被当成"刚开始"。聊天和页面都只认这一个判断。"""
    if {s["id"] for s in steps} <= set(state.world_done(root, novel_id)):
        return False
    return not any(
        docs.has_content(plan.read_outline(root, novel_id, volume=v["id"]))
        or plan.read_cards(root, novel_id, volume=v["id"])
        for v in plan.list_volumes(root, novel_id)
    )


def _overview(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> dict:
    """总览：按创作的先后顺序找第一件还没做的事；都做了就接着最近动过的卡。"""
    done = world_steps_done(root, novel_id, steps, categories)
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
    # 这一卷只有点子卡（卷纲放出、还没采纳、没有章）时，没有"最近写的卡"可接，先带作者挑一张点子
    cards = plan.read_cards(root, novel_id, volume=volume)
    ideas = [c for c in cards if _is_idea(root, novel_id, volume, c)]
    if ideas and len(ideas) == len(cards):
        return {**_adopt_idea(novel_id, volume, ideas[0]), "note": "", "stage": "handoff"}
    card = plan.latest_card(root, novel_id, volume=volume)
    if card is None:
        return _overview_step("card", "新增一张故事卡", {"action": "goto", "target": new_card_route(novel_id, volume)})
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


def planned_left(root: Path, novel_id: str, card_ref: str) -> bool:
    """这张卡里还有没有下一章可写（待写的，或写到一半的）；和写章入口选"下一章"用同一个判断。"""
    card_id = refs.parse_ref(card_ref).parts[0]
    volume = plan.card_volume(root, novel_id, card_id)
    return plan.next_to_write(plan.chapter_index(root, novel_id, card_id, volume=volume)) is not None


def next_step(
    root: Path,
    novel_id: str,
    steps: list[dict],
    categories: dict[str, str],
    *,
    event: str | None = None,
    volume: str | None = None,
) -> dict:
    """steps 是指导文件里的 [{id, title, docs}]，categories 是 {设定名: 类别}；event 为 None 是总览，其余是刚发生的事：
    world_done、outline_done。
    volume 是事件发生的那一卷；不给就取最后一卷（世界观补完时还没有"当前卷"）。"""
    if event is None:
        return _overview(root, novel_id, steps, categories)
    volume = volume or plan.list_volumes(root, novel_id)[-1]["id"]
    if event == "world_done":
        primary = _goto("进入正文创作", _route(novel_id, "volume", volume))
        return _confirm("世界观补完了，进入正文创作吗？", primary, {"label": "再看看", "action": "dismiss"})
    if event == "outline_done":
        # 卷纲落笔后放出的第一张点子卡（列表顺序：按建议位置分组，开头在前）；一张都没有（作者没留这一节）就让作者自己新增
        idea = next(
            (c for c in plan.read_cards(root, novel_id, volume=volume) if c["pending"] == plan.PENDING_NEW), None
        )
        if idea is None:
            return _confirm(
                "卷纲有了，新增一张故事卡？也可以去节拍表挑几个建议节拍合成故事卡",
                _goto("新增故事卡", new_card_route(novel_id, volume)),
            )
        return _adopt_idea(novel_id, volume, idea)
    raise InvalidInput(f"不认识的 event：{event!r}")
