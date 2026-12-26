"""划出要推的一段：往终点推、换掉中间几步接回去、只补一步。都在调用方的事务里做。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.deduce.material import step_text
from novel_platform.deduce.next_action import MAX_STEPS, Progress, Stretch
from novel_platform.errors import InvalidInput
from novel_platform.storage import route, seeds, setting_edit
from novel_platform.storage.models import Line, Step
from novel_platform.storage.route import AI, Route

_SPARE = 2  # 接回去的一段，最多比原来多推几步
BLANK_RESULT = {"done": None, "result": "", "situation": "", "situation_good": None}
_BLANK = {
    "event": "", "event_short": "", "choice": "", "choice_why": "", "choice_by": "", "options": [], "line_id": None,
    **BLANK_RESULT,
}  # fmt: skip


def onward(s: Session, card_id: str, steps: int | None = None, *, until: str = "", half: bool = False) -> Stretch:
    """接着最后一步往终点推。half 是最后一步还没有结果，从它接着。"""
    found = route.read(s, card_id)
    last = found.stages[-1] if found.stages else None
    used = last and found.steps_in(last["id"])
    guide = ""
    if last and not used:  # 作者先写了梗概、还没有步的那一张
        guide = f"作者想让这一段讲：{last['intro'] or last['premise']}" if last["intro"] or last["premise"] else ""
    if last is None or (used and last["name"] and not half):  # 归过阶段的不往里加，推完再一起归
        stage_id = route.add_stage(s, card_id, {}, AI)
    else:
        stage_id = last["id"]
    stretch = Stretch(stage_id=stage_id, room=0, guide=guide)
    reach(stretch, found, steps, until=until, half=half)
    return stretch


def reach(stretch: Stretch, found: Route, steps: int | None, *, until: str = "", half: bool) -> None:
    """定这一段推多远：steps 是推几步就停，until 是作者说的推到哪件事，都不给就一直推到终点。"""
    left = MAX_STEPS - len(found.steps) + half
    if left <= 0:
        raise InvalidInput(f"这张卡已经有 {len(found.steps)} 步了，不能再往后推")
    stretch.until = until
    stretch.limited = steps is not None and steps <= left
    stretch.room = steps if stretch.limited else left


def replace(s: Session, found: Route, first_id: str, rejoin_id: str, guide: str, fixing: str = "") -> Stretch:
    """拿掉从 first_id 起、到 rejoin_id 前一步为止的步，重新推；不给 rejoin_id 就一直拿到最后，往终点推。"""
    first = found.step(first_id)["n"]
    end = found.step(rejoin_id)["n"] - 1 if rejoin_id else len(found.steps)
    if first > end:
        raise InvalidInput("接回的那一步要排在后面")
    gone = found.steps[first - 1 : end]
    spot = route.cut(s, first_id, gone[-1]["id"])
    room = len(gone) + _SPARE if rejoin_id or fixing else MAX_STEPS - first + 1
    return Stretch(
        **spot,
        rejoin_id=rejoin_id,
        room=room,
        guide=guide,
        fixing=fixing,
        old=[f"{step_text(x)}{_brought(found, x)}" for x in gone],
    )


def after(found: Route, step_id: str, rejoin_id: str, guide: str) -> Stretch:
    """step_id 这一步留着、要重新推结果，再从它接到 rejoin_id 或终点。"""
    step, following = found.step(step_id), found.following(step_id)
    before_id = following["id"] if following and following["stage_id"] == step["stage_id"] else None
    room = 1 + _SPARE if rejoin_id else MAX_STEPS - step["n"] + 1
    return Stretch(stage_id=step["stage_id"], before_id=before_id, rejoin_id=rejoin_id, room=room, guide=guide)


def mend(s: Session, p: Progress, found: Route) -> None:
    """停着的时候作者可能动过图：正在推的那一步没了就重新想；要接回的那一步没了，改接它后面的，后面也没有了就往终点推。"""
    there = {x["id"]: x for x in found.steps}
    if p.unregistered:
        p.unregistered = [x for x in p.unregistered if x in there]
        p.step_id = p.unregistered[0] if p.unregistered else ""
    if p.step_id not in there:
        p.next_step()
    elif waits_for_choice(there[p.step_id]):
        p.fork = True
    stretch = p.stretch
    if stretch is None:
        return
    if stretch.stage_id not in {x["id"] for x in found.stages}:
        stretch.stage_id = found.stages[-1]["id"] if found.stages else route.add_stage(s, found.card_id, {}, AI)
    if stretch.rejoin_id and stretch.rejoin_id not in there:
        pushed = max((there[i]["n"] for i in p.steps if i in there), default=len(there))
        stretch.rejoin_id = found.steps[pushed]["id"] if pushed < len(there) else ""
        if not stretch.rejoin_id:
            stretch.room, p.whole = MAX_STEPS - len(there), True
    follows = stretch.before_id or stretch.rejoin_id
    if follows not in there:
        follows = stretch.rejoin_id
    same_stage = follows and there[follows]["stage_id"] == stretch.stage_id
    stretch.before_id = follows if same_stage else None


def waits_for_choice(step: dict) -> bool:
    """停在选路上的一步，或作者清空了选择的。接着推时要再问他，不能替他选了不说。"""
    return bool(step["options"]) and not step["choice"]


def _brought(found: Route, step: dict) -> str:
    """这一步当时登记的叫法。"""
    names = [f"{found.name(c['who'])}的{found.name(c['ref'])}" for c in step["changes"]]
    names += [x["name"] for x in step["new"]]
    return f"（带来：{'、'.join(dict.fromkeys(names))}）" if names else ""


def rethink(s: Session, p: Progress, step_id: str, note: str) -> None:
    """正在推的这一步整个重想，它带出来的都不要了。作者写的变故、选的路留着。"""
    route.register(s, step_id, [])
    seeds.let_go_steps(s, [step_id])
    route.edit_step(s, step_id, _BLANK, AI)
    setting_edit.drop_unused(s, [step_id])
    drop_lines(s, p)
    p.note, p.fork, p.redone = note, False, False


def rewrite(s: Session, p: Progress, step: dict, note: str) -> None:
    """正在推的这一步只重写结果；结果里带出来的不要了，变故带出来的留着。"""
    route.register(s, step["id"], [], [x["ref"] for x in step["new"] if x["ref"] not in p.brought])
    route.edit_step(s, step["id"], BLANK_RESULT, AI)
    p.note = note


def drop_lines(s: Session, p: Progress) -> None:
    """这次提出来的新线，没有步在用的删掉。"""
    used = set(s.scalars(select(Step.line_id).where(Step.line_id.in_(p.lines))))
    for line_id in [x for x in p.lines if x not in used]:
        p.lines.remove(line_id)
        if line := s.get(Line, line_id):
            s.delete(line)
    s.flush()
