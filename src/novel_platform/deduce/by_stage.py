"""照阶段卡开的几次推演：采纳梗概展开的草稿、重推一个阶段、在两个阶段之间加一件事。引擎是同一个，这里只划出要推的那一段。"""

from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.deduce import repush
from novel_platform.deduce.next_action import Progress, Stretch
from novel_platform.deduce.run import launch
from novel_platform.errors import InvalidInput
from novel_platform.storage import novels, route, route_drafts
from novel_platform.storage.models import Stage
from novel_platform.storage.route import AI, USER, Route

if TYPE_CHECKING:
    from novel_platform.service import Service


def adopt(service: "Service", novel_id: str, stage_id: str, *, mode: str) -> dict:
    """采纳 stage_id 这份梗概展开的草稿：放进图里，再一步步记下它们让什么变了；后面还有步的，查一遍接不接得上。撤这一次就回到草稿。"""

    def prepare(s: Session) -> Progress:
        steps = route_drafts.adopt(s, stage_id)
        found = route.read(s, route.step_card(s, steps[0]))
        following = found.following(steps[-1])
        p = Progress(whole=False, taken=True, unregistered=steps, step_id=steps[0], steps=list(steps))
        if following:
            home = found.step(steps[-1])["stage_id"]
            p.stretch = Stretch(stage_id=home, rejoin_id=following["id"], room=0, arrived=True)
        return p

    return launch(service, novel_id, _card(service, novel_id, stage_id), mode, prepare, "采纳草稿")


def repush_stage(service: "Service", novel_id: str, stage_id: str, *, mode: str, keep_lead: bool = True) -> dict:
    """重推这一个阶段，接回下一个阶段的第一步；照着它的介绍推。keep_lead：从「中间的事」开始，不另想。"""

    def prepare(s: Session) -> Progress:
        found, stage, mine = _read(s, stage_id)
        following = found.following(mine[-1]["id"])
        guide = f"作者要这个阶段是这样：{stage['intro']}" if stage["intro"] else ""
        spot = repush.replace(s, found, mine[0]["id"], following["id"] if following else "", guide)
        p = Progress(stretch=spot, whole=not following)
        if keep_lead and stage["lead_in"]:
            _begin_with(s, p, stage)
        return p

    return launch(service, novel_id, _card(service, novel_id, stage_id), mode, prepare, "重推一个阶段")


def add_lead_in(service: "Service", novel_id: str, stage_id: str, *, mode: str) -> dict:
    """把作者写的「中间的事」加成这个阶段的第一步，推出他怎么办、结果怎样，再接上原来的第一步。"""

    def prepare(s: Session) -> Progress:
        _, stage, mine = _read(s, stage_id)
        spot = Stretch(stage_id=stage_id, before_id=mine[0]["id"], rejoin_id=mine[0]["id"], room=1, limited=True)
        p = Progress(stretch=spot, whole=False)
        _begin_with(s, p, stage)
        return p

    return launch(service, novel_id, _card(service, novel_id, stage_id), mode, prepare, "加一步")


def _begin_with(s: Session, p: Progress, stage: dict) -> None:
    """这一段的头一步从「中间的事」开始；那件事是作者写的，AI 就不改它。"""
    by = USER if "lead_in" in stage["touched"] else AI
    p.step_id = route.add_step(s, stage["id"], {"event": stage["lead_in"]}, by, before_id=p.stretch.before_id)
    p.steps = [p.step_id]
    route.link_lead_in(s, stage["id"], p.step_id)


def _read(s: Session, stage_id: str) -> tuple[Route, dict, list[dict]]:
    found = route.read(s, s.get_one(Stage, stage_id).card_id)
    mine = found.steps_in(stage_id)
    if not mine:
        raise InvalidInput("这个阶段还没有步，请用「AI 展开」")
    return found, next(x for x in found.stages if x["id"] == stage_id), mine


def _card(service: "Service", novel_id: str, stage_id: str) -> str:
    with novels.session(service.root, novel_id) as s:
        return route.stage_card(s, stage_id)
