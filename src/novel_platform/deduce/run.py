"""推演对外的入口：开推、改走向重推、停下以后接着推、回答、中途说一句、现状、处理一个问题。

怎么停、怎么知道进度用现成的后台活（jobs）：活的 owner 是故事卡，kind 是 KIND，step 是正在干什么
（event 想变故和选择、result 写结果、review 审核、checking 查、writing 写梗概），detail 有 n（第几步）、run_id，
等作者时有 question（形状见 answers）。一次推演从开推到推完，停几次、答几次，都算同一次改动，id 就是 run_id，撤它就回到开推前。
"""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.deduce import answers, checks, repush
from novel_platform.deduce.answers import Answer
from novel_platform.deduce.desk import Desk, desk, progress_of
from novel_platform.deduce.next_action import Progress
from novel_platform.deduce.push import Push
from novel_platform.errors import InvalidInput
from novel_platform.jobs import Job
from novel_platform.storage import (
    card_names,
    cardstore,
    changelog,
    changes,
    chapterstore,
    deduction,
    ids,
    issues,
    novels,
    route,
)
from novel_platform.storage.models import Deduction
from novel_platform.storage.route import USER

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "push"


# ---- 开推 ----


def start(
    service: "Service",
    novel_id: str,
    card_id: str,
    *,
    mode: str,
    steps: int | None = None,
    until: str = "",
    aims: dict | None = None,
    relay: str = "",
) -> dict:
    """从现有的最后一步往终点推，返回这件活。steps 是推几步就停，until 是推到哪件事就停。aims 是作者在开推卡上定的 opening、endpoint、pace，给了哪样改哪样；
    三样缺一样就不开始。relay 见 relay.py。"""

    def aim(s: Session) -> None:
        deduction.set_aims(s, card_id, aims or {})
        now = deduction.starting_aims(s, card_id)
        if lacks := checks.not_ready(now):
            raise InvalidInput(f"开始推演前还差：{'、'.join(lacks)}")
        cardstore.card_row(s, card_id).opening = now["opening"]  # 接着前一张卡的，从这里起就定下来

    def prepare(s: Session) -> Progress:
        aim(s)
        found = route.read(s, card_id)
        last = found.steps[-1] if found.steps else None
        if last and any(_ended_at(run, last["id"], s) for run in _alive(s, card_id)):
            raise InvalidInput("已经推到终点了。想接着往后推，先改终点")
        half = bool(last) and last["done"] is None
        stretch = repush.onward(s, card_id, steps, until=until, half=half)
        return Progress(
            stretch=stretch, step_id=last["id"] if half else "", fork=half and repush.waits_for_choice(last)
        )

    with novels.session(service.root, novel_id) as s:
        run = _unfinished(s, card_id)
    if run is None:
        return launch(service, novel_id, card_id, mode, prepare, "推演", relay)

    def again(d: Desk) -> None:  # 上一次没推完，就是接着那一次
        aim(d.s)
        if d.p.stretch and not d.p.stretch.rejoin_id and not d.p.stretch.fixing:
            repush.reach(d.p.stretch, d.route, steps, until=until, half=bool(d.p.step_id))

    return _carry_on(service, novel_id, card_id, run.id, mode, again, relay)


def _ended_at(run: Deduction, step_id: str, s: Session) -> bool:
    """那一次就是推到这一步到了终点，终点后来也没改过。"""
    p = Progress.model_validate(run.progress)
    return p.ended == step_id and p.endpoint == deduction.aims(s, run.card_id)["endpoint"]


def _alive(s: Session, card_id: str) -> list[Deduction]:
    """没撤掉、也还能接着记的几次推演，新的在前。改动记录太老、清掉了的，撤不了也接不上，不算。"""
    found = deduction.runs(s, card_id)
    undone = changes.undone_in(s, [x.id for x in found])
    return [x for x in found if undone.get(x.id) is False]


def _unfinished(s: Session, card_id: str) -> Deduction | None:
    """推到一半的那一次；最近一次已经推完就是没有。"""
    alive = _alive(s, card_id)
    return alive[0] if alive and not alive[0].account else None


def reroute(
    service: "Service",
    novel_id: str,
    card_id: str,
    step_id: str,
    *,
    mode: str,
    choice: str = "",
    event: str = "",
    why: str = "",
    rejoin_id: str = "",
) -> dict:
    """改走向，返回这件活。why 是作者说的原因；rejoin_id 是接回后面哪一步，不给就从这里一直重推到终点。三种用法：
    choice    这一步改选它（没选的那几条里的一条，或自己写的），重推结果和后面的；
    event     在这一步后面加一件事（可以连 choice 一起给），接回下一步；
    都不给    这一步起整个重想。"""

    def prepare(s: Session) -> Progress:
        found = route.read(s, card_id)
        n, following = found.step(step_id)["n"], found.following(step_id)
        if rejoin_id and found.step(rejoin_id)["n"] <= n:
            raise InvalidInput("接回的那一步要排在后面")
        if event:
            back = rejoin_id or (following["id"] if following else "")
            spot = repush.after(found, step_id, back, why)
            cells = {"event": event} | ({"choice": choice} if choice else {})
            new_id = route.add_step(s, spot.stage_id, cells, USER, before_id=spot.before_id)
            p = Progress(stretch=spot, step_id=new_id, steps=[new_id])
        elif choice:
            route.choose(s, step_id, choice, USER, why=why)
            p = Progress(stretch=repush.after(found, step_id, rejoin_id, why), step_id=step_id, steps=[step_id])
        else:
            return Progress(stretch=repush.replace(s, found, step_id, rejoin_id, why), whole=not rejoin_id)
        p.whole = not p.stretch.rejoin_id
        if following and following["id"] != p.stretch.rejoin_id:  # 中间还隔着几步：一起换掉
            p.stretch = repush.replace(s, route.read(s, card_id), following["id"], p.stretch.rejoin_id, why)
            p.stretch.room += 1
        return p

    return launch(service, novel_id, card_id, mode, prepare, "改走向重推")


def solve(service: "Service", novel_id: str, issue_id: str, *, mode: str, wish: str = "") -> dict:
    """解决一个问题：重推它说的那一步，接回下一步。"""
    with novels.session(service.root, novel_id) as s:
        issue = issues.open_one(s, issue_id)
        if not issue.step_id:
            raise InvalidInput("这个问题没有说是哪一步，不能重新推演")
        card_id = issue.card_id

    def prepare(s: Session) -> Progress:
        p = Progress(whole=False)
        answers.start_fix(s, p, route.read(s, card_id), issue_id, wish)
        return p

    return launch(service, novel_id, card_id, mode, prepare, "解决问题重推")


def settle_issue(root: Path, novel_id: str, issue_id: str, key: str, note: str = "") -> str:
    """忽略一个问题、留作故事线，或照建议给人升档；返回改动的 id。"""
    with (
        changes.recording(root, novel_id, who="user", summary="处理了一个问题") as change,
        novels.session(root, novel_id) as s,
    ):
        answers.settle_issue(s, novel_id, issue_id, key, note)
    return change.id


def launch(service: "Service", novel_id: str, card_id: str, mode: str, prepare, what: str, relay: str = "") -> dict:
    """占住这张卡，同一个事务里把要推的那一段准备好，然后在后台推。"""
    root, name = service.root, card_names.mark(card_id)
    deduction.check_mode(mode)
    recording = changes.recording(
        root,
        novel_id,
        who="ai",
        kind=changes.DEDUCE,
        summary=f"{what}{name}",
        target=ids.make_ref("card", card_id),
        detached=True,
    )
    with recording as change:

        def accept() -> None:
            with novels.session(root, novel_id) as s:
                changelog.ensure_row(novels.raw_connection(s))  # 一步都没推出来就停了，也要能接着记进这一次
                before = _alive(s, card_id)[:1]
                p = prepare(s)
                for run in before:
                    _take_over(s, p, run)
                said = [{"n": 0, "text": x} for x in deduction.wishes(s, card_id)]
                p.heard = len(said)
                deduction.create(s, change.id, card_id, mode, p.model_dump(), said)

        detail = {"run_id": change.id, "relay": relay}
        return service.jobs.start(
            novel_id, card_id, KIND, f"推演{name}", _work(service, change.id), detail, accept=accept
        )


def _take_over(s: Session, p: Progress, last: Deduction) -> None:
    """新开一次之前，收掉上一次留下的：摆着的问题不问了，还没点头的新线由这一次接着问。"""
    left = progress_of(s, last)
    answers.drop_form(s, left)
    p.lines, p.refused = left.lines, left.refused
    onward = p.stretch and not (p.stretch.rejoin_id or p.stretch.fixing)
    if onward and left.stretch and not p.stretch.until:  # 推到一半改走向：还是推到他说的那里为止
        p.stretch.until = left.stretch.until
    repush.drop_lines(s, p)


def _work(service: "Service", run_id: str):
    def work(job: Job):
        with changes.continuing(service.root, job.novel_id, run_id) as change:
            what = change.summary.partition("，")[0]
            try:
                return Push(job, service, run_id).go()
            finally:
                change.summary = what + _span(service.root, job.novel_id, run_id)

    return work


def _span(root: Path, novel_id: str, run_id: str) -> str:
    """这次动到第几步到第几步：撤销的先后对不上时，靠这句话说清是哪一次。"""
    with desk(root, novel_id, run_id) as d:
        n = [x["n"] for x in d.route.steps if x["id"] in d.p.steps]
    return f"，第 {min(n)}～{max(n)} 步" if n else ""


# ---- 推到一半 ----


def resume(service: "Service", novel_id: str, card_id: str, *, mode: str | None = None, relay: str = "") -> dict:
    """停了、出错了、软件重启以后，从断的地方接着推。mode 给了就换成那一种。"""
    with novels.session(service.root, novel_id) as s:
        run = _unfinished(s, card_id)
    if run is None:
        raise InvalidInput("没有推到一半的推演")
    return _carry_on(service, novel_id, card_id, run.id, mode or run.mode, relay=relay)


def _carry_on(
    service: "Service",
    novel_id: str,
    card_id: str,
    run_id: str,
    mode: str,
    change: Callable[[Desk], None] | None = None,
    relay: str = "",
) -> dict:
    """接着 run_id 这一次推。change 是接着之前要先改的。"""
    deduction.check_mode(mode)

    def accept() -> None:
        with desk(service.root, novel_id, run_id) as d:
            deduction.row(d.s, run_id).mode = mode
            repush.mend(d.s, d.p, d.route)
            if change:
                change(d)

    with changes.continuing(service.root, novel_id, run_id):
        work, detail = _work(service, run_id), {"run_id": run_id, "relay": relay}
        label = f"推演{card_names.mark(card_id)}"
        return service.jobs.start(novel_id, card_id, KIND, label, work, detail, accept=accept)


def answer(service: "Service", novel_id: str, card_id: str, question_id: str, given: Answer) -> dict:
    """作者答了停下来的那个问题，接着推；同一个问题答第二次是「已经答过了」。"""
    job = service.jobs.holder(novel_id, card_id)
    if job is None or job["kind"] != KIND:
        raise InvalidInput("推演没有在等回答")
    run_id = job["detail"]["run_id"]

    def accept() -> None:
        with desk(service.root, novel_id, run_id) as d:
            answers.take(d, given)

    with changes.continuing(service.root, novel_id, run_id):
        return service.jobs.answer(novel_id, job["id"], question_id, _work(service, run_id), accept)


def say(service: "Service", novel_id: str, card_id: str, text: str) -> None:
    """作者对这张卡的剧情提了一句要求，记在卡上：正推着的不打断，想下一步时读到；停着等他选、停了、推完了的，接着推、重推、
    接回、写这张卡的正文时都带着。说不要了用 deduction.drop_wish。"""
    if not (text := text.strip()):
        raise InvalidInput("还没有写内容")
    with novels.session(service.root, novel_id) as s:
        last = next(iter(deduction.runs(s, card_id)), None)
    if last is None:
        raise InvalidInput("这张卡还没有推演过")
    with desk(service.root, novel_id, last.id) as d:
        d.said(text)


# ---- 看 ----


def look(service: "Service", novel_id: str, card_id: str) -> dict:
    """{aims, missing, job, run}。aims 是起点、终点、节奏、梗概，missing 是开推前还差哪几样；job 是这张卡现在占着的或上一次的活；
    run 是最近一次推演 {id, mode, said, account, undone, unfinished}：unfinished 为真能接着推，再点开推也是接着它。"""
    root = service.root
    held = service.jobs.latest(novel_id, card_id)
    with novels.session(root, novel_id) as s:
        aims, runs = deduction.starting_aims(s, card_id), deduction.runs(s, card_id)
        half = _unfinished(s, card_id)
        run = half or next(iter(runs), None)
        seen = run and {k: getattr(run, k) for k in ("id", "mode", "said", "account")}
        if seen:
            undone = changes.undone_in(s, [seen["id"]]).get(seen["id"], False)
            seen |= {"undone": undone, "unfinished": half is not None}
    return {"aims": aims, "missing": checks.not_ready(aims), "job": held, "run": seen}


def preview(root: Path, novel_id: str, card_id: str, step_id: str, rejoin_id: str = "") -> dict:
    """重推以前先看会连累谁，什么都不改：steps 会重推第几步，dropped 其中除了 step_id 自己、会拿掉的是哪几步 [{id, n, name}]，
    affected 后面哪几步受影响、为什么，chapters 动到的步里已经写成正文的是全书第几章。"""
    with novels.session(root, novel_id) as s:
        found = route.read(s, card_id)
    first = found.step(step_id)["n"]
    last = found.step(rejoin_id)["n"] - 1 if rejoin_id else len(found.steps)
    if last < first:
        raise InvalidInput("接回的那一步要排在后面")
    hit = checks.orphaned(found, step_id, found.steps[last - 1]["id"]) if rejoin_id else []
    touched = {x["id"] for x in found.steps[first - 1 : last]} | {x.step_id for x in hit}
    done = [x for x in found.chapters if x["status"] == chapterstore.DONE and touched & set(x["step_ids"])]
    return {
        "steps": list(range(first, last + 1)),
        "dropped": [
            {"id": x["id"], "n": x["n"], "name": x["event_short"] or x["event"] or x["choice"]}
            for x in found.steps[first:last]
        ],
        "affected": [{"id": x.step_id, "text": x.text} for x in hit],
        "chapters": [x["no"] for x in done],
    }
