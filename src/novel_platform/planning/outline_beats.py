"""卷纲落笔后把"主线"一节的几步放成待确认的节拍（这一卷还没有节拍时才放，所以已经定了主线节点的卷不会重复放）：聊天改卷纲、"采纳 AI 的卷纲建议"共用这一处。"""

import re
from pathlib import Path

from novel_platform.storage import beats, changes, plan, proposals, refs

STEPS_SECTION = "主线"  # 卷纲里按先后列主线几步的那一节（提示词 plan_outline_draft.md 里写的同名）
MAX_SCENES = 5  # 卷纲落笔后最多放这么多个节拍
_LIST_MARK = re.compile(r"^\s*(?:[-*+]|\d+[.、)])\s*")


def _scenes(outline: str) -> list[str]:
    """ "主线"一节里列表项的文字（去掉列表符号和 Markdown 标记），按出现顺序最多 MAX_SCENES 个；没有这一节是空列表。"""
    found = []
    for line in plan.section_text(outline, STEPS_SECTION).splitlines():
        if _LIST_MARK.match(line) and (text := re.sub(r"[*`]", "", _LIST_MARK.sub("", line, count=1)).strip()):
            found.append(text[: beats.TEXT_MAX])
    return found[:MAX_SCENES]


def place_idea_beats(root: Path, novel_id: str, volume: str, outline_body: str) -> list[str]:
    """把卷纲"主线"一节的每一步各放成一个待确认的节拍（场景目标取那一行的文字，其余字段空）：
    作者在节拍表里采纳、补全、再合成卡。这一卷已经有节拍就不放，免得重复；返回新节拍的 id。"""
    scenes = _scenes(outline_body)
    if not scenes or beats.list_beats(root, novel_id, volume):
        return []
    made = [beats.add_beat(root, novel_id, volume, {"goal": text}, state=proposals.PENDING)["id"] for text in scenes]
    changes.append_log(root, novel_id, refs.outline_ref(volume), "ai", f"AI 放了 {len(made)} 个建议节拍")
    return made


def place_beats_for_new_scenes(root: Path, novel_id: str, volume: str, before: str, after: str) -> list[str]:
    """改卷纲（原来可能已经有内容）时放节拍：只有这次改动第一次写出主线的几步才放，
    否则作者拒掉那批节拍之后，随便改一处卷纲又会放出来。"""
    return [] if _scenes(before) else place_idea_beats(root, novel_id, volume, after)
