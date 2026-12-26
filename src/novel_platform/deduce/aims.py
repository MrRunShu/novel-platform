"""「交给 AI」时替作者先想好起点、终点、节奏。只给他看、让他改，不写库。"""

from typing import TYPE_CHECKING

from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.planning.world_text import world
from novel_platform.storage import deduction, novels, timeline
from novel_platform.world import build, sheet

if TYPE_CHECKING:
    from novel_platform.service import Service

_ASKED = {
    "opening": "这个故事开头，主角正碰上什么麻烦？",
    "endpoint": "写到什么事，这个故事就讲完了？",
    "pace": "节奏是轻松还是紧张？答案只写「轻松」或「紧张」",
}


def draft_aims(service: "Service", novel_id: str, card_id: str) -> dict[str, str]:
    """{opening, endpoint, pace}，卡上已经定了的照旧。"""
    with novels.session(service.root, novel_id) as s:
        aims = deduction.starting_aims(s, card_id)
        now = {k: aims[k] for k in _ASKED}
        need = [{"key": k, "title": title, "halves": [], "refused": []} for k, title in _ASKED.items() if not now[k]]
        if not need:
            return now
        before = timeline.Timeline(s).approved_before(card_id)
        told = joined(
            world(s, timeline.before_card(card_id), before=before).text,
            section("这一个故事讲什么", aims["outline"]),
            section("已经定了的", "\n".join(f"- {_ASKED[k]}{now[k]}" for k in _ASKED if now[k])),
        )
        background = sheet.background(s, novel_id)
    model = service.model_for(novel_id, Task.PLOT, "想起点和终点")
    return now | {k: options[0].text for k, options in build.answers(model, background, told, need).items()}
