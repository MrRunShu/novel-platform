"""下一步该做什么：用规则算，不调模型。总览和聊天用，前端把结果画成确认卡或总览的建议位。

返回 {'text', 'primary': {'label', 'action', 'target'?}, 'secondary'?: {'label', 'action'}}；
总览另带 'stage'（handoff 或 loop）和一行说明 'note'，给总览的建议位用。
action 取 ACTIONS：goto（target 是前端路由）、write_chapter（target 是卡的 ref）、start_worldbuild、dismiss。
"""

from pathlib import Path

from novel_platform.storage import cardstore, chapterstore, docs, refs, shelf, state, volumestore

ACTIONS = (
    "goto",
    "write_chapter",
    "start_worldbuild",
    "dismiss",
)  # 确认卡主按钮能触发的动作；聊天的 ask_user 也按它校验


def _route(novel_id: str, *parts: str) -> str:
    return "#/" + "/".join(("n", novel_id, *parts))


def card_route(novel_id: str, card_id: str) -> str:
    """故事卡页的地址。卡不跟着卷走，地址里没有卷。"""
    return _route(novel_id, "card", card_id)


def new_card_route(novel_id: str, volume_id: str | None = None) -> str:
    """新故事卡页的地址。volume_id 是建在哪一卷里；不给就不属于任何卷。"""
    return _route(novel_id, "card", "new") + (f"?volume={volume_id}" if volume_id else "")


def _confirm(text: str, primary: dict, secondary: dict | None = None) -> dict:
    return {"text": text, "primary": primary, "secondary": secondary or {"label": "先看看", "action": "dismiss"}}


def _goto(label: str, target: str) -> dict:
    return {"label": label, "action": "goto", "target": target}


# 卡里没有待写章时各处（总览、聊天提示、卡页空状态）共用的这一句
NO_PLANNED_CHAPTERS = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。'

# 总览"建议位"：按钮字是具体动作，note 是一行说明；handoff 是阶段交接（出现建议），loop 是写作循环（不出现）
_OVERVIEW_COPY = {
    "world": {"label": "补完这一站", "note": "还差 {left} 站，世界观就写完了"},
    "outline": {"label": "立卷纲", "note": "有了卷纲，AI 写故事卡和章时才知道这一卷要去哪"},
    "card": {"label": "新增故事卡", "note": "卷纲有了，把第一段情节拆成一张故事卡"},
    "first_card": {"label": "新故事卡", "note": "先写一张故事卡，章都写在卡里；以后可以把它升级为卷"},
    "chapter": {"label": "写第一章", "note": "故事卡已经建好，让 AI 照着它写出第一章"},
    "plan": {"label": "去加一章", "note": "写章之前要先有本章功能和章末情形"},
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


def world_steps_done(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> set[str]:
    """世界观补完里算"完成"的站 id。总览、书架共用这一个判断。
    一站完成，满足任一条：开书流程记过这一站完成；或它对应的设定（step["docs"]）都有内容。
    对应"未分配"的站（角色骨架、金手指）：人物常建在别的派系里，所以取"任何派系里有人物"。
    没有对应设定的站只认记录。"""
    recorded = set(state.world_done(root, novel_id))
    found = docs.list_docs(root, novel_id, categories)
    written = {d["name"] for d in found if docs.has_content(d["text"])}
    if any(d["kind"] == docs.FACTION and d["people"] for d in found):
        written.add(docs.UNASSIGNED)
    return {s["id"] for s in steps if s["id"] in recorded or (s["docs"] and set(s["docs"]) <= written)}


def undone_steps(steps: list[dict], done: set[str]) -> list[dict]:
    """还要走的开书步骤，按指导文件顺序。聊天启动流程的队列和总览里的第一问用同一份，两边的步号才对得上。"""
    return [s for s in steps if s["id"] not in done]


def is_opening(root: Path, novel_id: str, steps: list[dict]) -> bool:
    """是不是在开书：世界观各站还没记满（只认记录，不看设定有没有内容），并且全书还没有卷纲、故事卡（章挂在卡下）。
    后一条是为了写过内容的老书不被当成"刚开始"。聊天和页面都只认这一个判断。"""
    if {s["id"] for s in steps} <= set(state.world_done(root, novel_id)):
        return False
    return not any(
        entry["kind"] == "card"
        or entry["cards"]
        or docs.has_content(volumestore.read_outline(root, novel_id, entry["id"]))
        for entry in shelf.story_order(root, novel_id)
    )


def _card_step(root: Path, novel_id: str, card: dict) -> dict:
    """已经有故事卡之后的那一步：写它的第一章、给它加章，或者接着写。"""
    statuses = {c["status"] for c in chapterstore.chapter_index(root, novel_id, card["id"])}
    if not statuses & set(chapterstore.WRITTEN):
        if chapterstore.PLANNED in statuses:
            return _overview_step(
                "chapter",
                f"写第一章：{card['title']}",
                {"action": "write_chapter", "target": refs.card_ref(card["id"])},
            )
        return _overview_step(
            "plan", NO_PLANNED_CHAPTERS, {"action": "goto", "target": card_route(novel_id, card["id"])}
        )
    return _overview_step(
        "loop", f"继续写故事卡：{card['title']}", {"action": "goto", "target": card_route(novel_id, card["id"])}
    )


def next_step(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> dict:
    """总览的建议位。steps 是指导文件里的 [{id, title, docs}]，categories 是 {设定名: 类别}。按创作的先后顺序找第一件还没做的事；
    都做了就接着最近动过的卡。书可以一卷都没有：故事排在最后的是一卷，就照这一卷走（卷纲、卷里的卡）；
    否则看不属于任何卷的故事卡，一张都没有就引导去建第一张。"""
    done = world_steps_done(root, novel_id, steps, categories)
    left = [s for s in steps if s["id"] not in done]
    if left:
        return _overview_step(
            "world",
            f"补完世界观的下一步：{left[0]['title']}",
            {"action": "goto", "target": _route(novel_id, "node", "world")},
            left=len(left),
        )
    order = shelf.story_order(root, novel_id)
    if not order:
        return _overview_step("first_card", "新建第一张故事卡", {"action": "goto", "target": new_card_route(novel_id)})
    if order[-1]["kind"] == "card":
        return _card_step(root, novel_id, cardstore.latest_card(root, novel_id, None))
    volume = order[-1]["id"]
    if not docs.has_content(volumestore.read_outline(root, novel_id, volume)):
        return _overview_step(
            "outline", "该立这一卷的卷纲了", {"action": "goto", "target": _route(novel_id, "volume", volume)}
        )
    card = cardstore.latest_card(root, novel_id, volume)
    if card is None:
        return _overview_step("card", "新增一张故事卡", {"action": "goto", "target": new_card_route(novel_id, volume)})
    return _card_step(root, novel_id, card)


def world_done_card(root: Path, novel_id: str) -> dict:
    """各站都记完时问作者要不要进正文；主按钮去故事排在最后的那一卷或那张卡，还没有故事卡就去建第一张。"""
    order = shelf.story_order(root, novel_id)
    if not order:
        text, action = "世界观补完了，现在新建第一张故事卡吗？", _goto("新故事卡", new_card_route(novel_id))
    else:
        last = order[-1]
        target = card_route(novel_id, last["id"]) if last["kind"] == "card" else _route(novel_id, "volume", last["id"])
        text, action = "世界观补完了，进入正文创作吗？", _goto("进入正文创作", target)
    return _confirm(text, action, {"label": "再看看", "action": "dismiss"})


def planned_left(root: Path, novel_id: str, card_ref: str) -> bool:
    """这张卡里还有没有下一章可写（待写的，或写到一半的）；和写章入口选"下一章"用同一个判断。"""
    card_id = refs.parse_ref(card_ref).parts[0]
    return chapterstore.next_to_write(chapterstore.chapter_index(root, novel_id, card_id)) is not None
