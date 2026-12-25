"""下一步该做什么：用规则算，不调模型。总览和聊天用，前端把结果画成确认卡或总览的建议位。

返回 {'text', 'primary': {'label', 'action', 'target'?}, 'secondary'?: {'label', 'action'}}；
总览另带 'stage'（handoff 或 loop）和一行说明 'note'，给总览的建议位用。
action 取 ACTIONS：goto（target 是前端路由）、write_chapter（target 是卡的 ref）、dismiss。
"""

from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import cardstore, chapterstore, mdsections, novels, refs, shelf, volumestore
from novel_platform.storage.models import Character, Entry

ACTIONS = ("goto", "write_chapter", "dismiss")  # 确认卡主按钮能触发的动作；聊天的 ask_user 也按它校验


def _route(novel_id: str, *parts: str) -> str:
    return "#/" + "/".join(("n", novel_id, *parts))


def card_route(novel_id: str, card_id: str) -> str:
    """故事卡页的地址。卡不跟着卷走，地址里没有卷。"""
    return _route(novel_id, "card", card_id)


def new_card_route(novel_id: str, volume_id: str | None = None) -> str:
    """新故事卡页的地址。volume_id 是建在哪一卷里；不给就不属于任何卷。"""
    return _route(novel_id, "card", "new") + (f"?volume={volume_id}" if volume_id else "")


# 卡里没有待写章时各处（总览、聊天提示、卡页空状态）共用的这一句
NO_PLANNED_CHAPTERS = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。'

# 总览"建议位"：按钮字是具体动作，note 是一行说明；handoff 是阶段交接（出现建议），loop 是写作循环（不出现）
_OVERVIEW_COPY = {
    "world": {"label": "前往世界观", "note": "先定下世界和主角，AI 写故事卡和章时才有依据"},
    "outline": {"label": "立卷纲", "note": "有了卷纲，AI 写故事卡和章时才知道这一卷要去哪"},
    "card": {"label": "新增故事卡", "note": "卷纲有了，把第一段情节拆成一张故事卡"},
    "first_card": {"label": "新故事卡", "note": "先写一张故事卡，章都写在卡里；以后可以把它升级为卷"},
    "chapter": {"label": "写第一章", "note": "故事卡已经建好，让 AI 照着它写出第一章"},
    "plan": {"label": "去加一章", "note": "写章之前要先有本章功能和章末情形"},
    "loop": {"label": "继续创作", "note": ""},
}


def _overview_step(stage: str, text: str, action: dict) -> dict:
    copy = _OVERVIEW_COPY[stage]
    return {
        "text": text,
        "note": copy["note"],
        "stage": "loop" if stage == "loop" else "handoff",
        "primary": {"label": copy["label"], **action},
    }


def _no_settings(root: Path, novel_id: str) -> bool:
    with novels.session(root, novel_id) as s:
        return not any(s.scalar(select(model.id).limit(1)) for model in (Entry, Character))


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


def next_step(root: Path, novel_id: str) -> dict:
    """总览的建议位。按创作的先后顺序找第一件还没做的事，都做了就接着最近动过的卡。什么都没有的书先去定世界观。
    书可以一卷都没有：故事排在最后的是一卷，就照这一卷走（卷纲、卷里的卡）；
    否则看不属于任何卷的故事卡，一张都没有就引导去建第一张。"""
    order = shelf.story_order(root, novel_id)
    if not order and _no_settings(root, novel_id):
        return _overview_step("world", "先定下世界观", {"action": "goto", "target": _route(novel_id, "node", "world")})
    if not order:
        return _overview_step("first_card", "新建第一张故事卡", {"action": "goto", "target": new_card_route(novel_id)})
    if order[-1]["kind"] == "card":
        return _card_step(root, novel_id, cardstore.latest_card(root, novel_id, None))
    volume = order[-1]["id"]
    if not mdsections.has_content(volumestore.read_outline(root, novel_id, volume)):
        return _overview_step(
            "outline", "该立这一卷的卷纲了", {"action": "goto", "target": _route(novel_id, "volume", volume)}
        )
    card = cardstore.latest_card(root, novel_id, volume)
    if card is None:
        return _overview_step("card", "新增一张故事卡", {"action": "goto", "target": new_card_route(novel_id, volume)})
    return _card_step(root, novel_id, card)


def planned_left(root: Path, novel_id: str, card_ref: str) -> bool:
    """这张卡里还有没有下一章可写（待写的，或写到一半的）；和写章入口选"下一章"用同一个判断。"""
    card_id = refs.parse_ref(card_ref).parts[0]
    return chapterstore.next_to_write(chapterstore.chapter_index(root, novel_id, card_id)) is not None
