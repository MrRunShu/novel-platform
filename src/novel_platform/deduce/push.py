"""推演在后台怎么一件一件往下干：读现状 → 算下一件事 → 做完存下 → 再读。每一件事做完就落库，断在哪里都从那里接着。

模型写的东西当场往库里写，写不进去（叫错名字、花了没有的钱）整个退回，把原因说给它听，让它改（ask 的重问）。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cached_property, partial
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.deduce import answers, checks, replies, repush, review
from novel_platform.deduce.account import account
from novel_platform.deduce.desk import Desk, desk
from novel_platform.deduce.material import READER, Material, joined, section, step_text, tips
from novel_platform.deduce.next_action import Do, Progress, next_action
from novel_platform.errors import AgentOutputError, InvalidInput, NotFound
from novel_platform.jobs import Ask, Job
from novel_platform.llm import trace
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.storage import (
    characters,
    deduction,
    entries,
    ids,
    issues,
    lines,
    novels,
    route,
    seeds,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Issue
from novel_platform.storage.route import AI, USER, Route

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "推演"
_RETRIES = 2  # 回复不合格最多重问几次
_LOOKS = 2  # 想一步时，最多先看几回设定、要一回意外


@dataclass(frozen=True)
class _Now:
    """这一刻的现状。"""

    route: Route
    p: Progress
    asks: bool
    load: Callable[[], Material]

    @cached_property
    def material(self) -> Material:
        """给模型看的材料，要调模型时才拼。"""
        return self.load()

    @property
    def step(self) -> dict:
        return self.route.step(self.p.step_id)


class Push:
    def __init__(self, job: Job, service: "Service", run_id: str) -> None:
        self.job, self.root, self.novel_id, self.card_id = job, service.root, job.novel_id, job.owner_id
        self.run_id = run_id
        call = trace.Job(job.label)
        self._plot = service.model_for(self.novel_id, Task.PLOT, call)  # 现在就取：不能推到一半才发现审核用的那家没连上
        self._reviewer = service.model_for(self.novel_id, Task.REVIEW, call)
        self._do = {
            Do.THINK: self._think,
            Do.APPROVE: self._approve,
            Do.CHOOSE: self._choose,
            Do.RESULT: self._result,
            Do.REVIEW: self._review,
            Do.JOIN: self._join,
            Do.ISSUE: self._issue,
            Do.SCAN: self._scan,
            Do.INGEST: self._ingest,
            Do.CLASH: self._clash,
            Do.RECAP: self._recap,
            Do.DONE: self._done,
        }

    def go(self) -> Ask | None:
        """一直干到推完（None），或要等作者（Ask）。"""
        while True:
            self.job.check()
            now = self._read()
            action = next_action(now.route, now.p, asks=now.asks)
            question = self._do[action](now)
            if question or action is Do.DONE:
                return question

    # ---- 读、写、调模型 ----

    def _read(self) -> _Now:
        with novels.session(self.root, self.novel_id) as s:
            row = deduction.row(s, self.run_id)
            p, asks = Progress.model_validate(row.progress), row.mode == deduction.ASK
            return _Now(route.read(s, self.card_id), p, asks, lambda: self._material(p))

    def _material(self, p: Progress) -> Material:
        listed = lines.list_lines(self.root, self.novel_id)
        with novels.session(self.root, self.novel_id) as s:
            said = deduction.row(s, self.run_id).said  # 现读：他可能刚说了一句
            return Material(s, self.card_id, p, said, listed)

    @contextmanager
    def _saving(self) -> Iterator[Desk]:
        """写图和进度，同一个事务。给出的 p 改了就存。"""
        with self.job.saving(), desk(self.root, self.novel_id, self.run_id) as opened:
            yield opened

    def _ask(self, role: str, phase: str, now: _Now, user: str, take: Callable):
        """让推演的模型做一件事，take 收下回复并写进库。"""
        self.job.progress(phase, n=min(now.material.n, len(now.route.steps) + bool(now.p.stretch)))

        def checked(reply: str):
            try:
                return take(reply)
            except (InvalidInput, NotFound) as exc:
                raise AgentOutputError(str(exc)) from exc

        return ask(self._plot, role, user, checked, format_retries=_RETRIES, block=_BLOCK)

    # ---- 一步 ----

    def _think(self, now: _Now) -> None:
        m, p = now.material, now.p
        role, found, refs = "deduce_think", "", m.recent()
        given = f"\n变故作者定了，照用：{now.step['event']}" if p.step_id else ""
        task = section("这一次", joined(f"想第 {m.n} 步。{m.goal()}{given}", p.note and f"上一稿不用了：{p.note}"))
        for spent in range(_LOOKS + 1):
            take = partial(self._take_thought, m, role == "deduce_think" and spent < _LOOKS)
            user = joined(m.story(), m.now(), m.guidance(), m.look(refs), section("可以参考的写作技巧", found), task)
            thought = self._ask(role, "event", now, user, take)
            if thought.ways:
                return
            refs += [m.names[x] for x in thought.look if x in m.names]
            if thought.twist:
                role = "deduce_twist"
                last = m.route.steps[m.n - 2] if m.n > 1 else None
                said = [("正在发生", step_text(last) if last else m.aims["opening"]), ("故事", m.aims["outline"])]
                found = tips(self.novel_id, self.root, "想一件主角预料不到、又说得通的变故", *said)

    def _take_thought(self, m: Material, may_defer: bool, reply: str) -> replies.Thought:
        thought = replies.parse_thought(reply, may_defer=may_defer)
        if thought.ways:
            self._keep_thought(m, thought)
        return thought

    def _keep_thought(self, m: Material, t: replies.Thought) -> None:
        with self._saving() as d:
            p = d.p
            options = [{"text": x.text, "effect": x.effect, "why": x.why, "by": AI} for x in t.ways]
            cells = {"event": t.event, "event_short": t.short, "options": options, "line_id": self._line(d, m, t)}
            if p.step_id:
                route.edit_step(d.s, p.step_id, cells, AI)
            else:
                stretch = p.stretch
                p.step_id = route.add_step(d.s, stretch.stage_id, cells, AI, before_id=stretch.before_id)
                p.was = stretch.dropped.pop(0) if stretch.dropped else {}
                p.steps.append(p.step_id)
            self._bring(d.s, m, p.step_id, t.new)
            p.fork, p.note = t.fork, ""

    def _line(self, d: Desk, m: Material, t: replies.Thought) -> str | None:
        if not t.line or t.line in m.lines:
            return m.lines.get(t.line)
        if not t.line_role:
            raise AgentOutputError(f"没有「{t.line}」这条故事线；要开新线，在「新线」里写它最终要到哪里")
        line = lines.new_line(d.s, self.novel_id, t.line, t.line_role, state=lines.PENDING)
        d.p.lines.append(line.id)
        return line.id

    def _bring(self, s: Session, m: Material, step_id: str, things: list[replies.NewThing]) -> dict[str, str]:
        """新东西先建成待确认的，返回 {名字: 引用}；名单上已经有的就是它。"""
        out = {}
        made = {"from_step": step_id, "pending": True, "source": "ai"}
        for x in things:
            if x.name in m.names:
                out[x.name] = m.names[x.name]
            elif x.kind == replies.PERSON:
                out[x.name] = ids.make_ref(fields.PERSON, characters.create(s, x.name, intro=x.intro, **made))
            else:
                kind_id = replies.KINDS[x.kind]
                made_id = entries.create(s, kind_id, x.name, intro=x.intro, hinders=x.hinders, **made)
                out[x.name] = ids.make_ref(fields.ENTRY, made_id)
        return out

    def _approve(self, now: _Now) -> Ask:
        with self._saving() as d:
            return answers.ask_new(d)

    def _choose(self, now: _Now) -> Ask | None:
        with self._saving() as d:
            if now.asks and d.p.fork:
                return answers.ask_way(d)
            answers.pick(d.s, now.step, now.step["options"][0]["text"], AI)
            if d.p.fork:
                d.p.picked.append(d.p.step_id)
        return None

    def _result(self, now: _Now) -> None:
        m = now.material

        def take(reply: str) -> None:
            outcome = replies.parse(replies.Outcome, reply)
            with self._saving() as d:
                self._keep_outcome(d, m, outcome)

        task = section("这一步", joined(step_text(now.step), now.p.note and f"上一稿不用了：{now.p.note}"))
        goal = section("推到哪算到", m.goal())
        self._ask(
            "deduce_result",
            "result",
            now,
            joined(m.story(), m.now(), m.guidance(), m.look(m.recent()), goal, task),
            take,
        )

    def _keep_outcome(self, d: Desk, m: Material, o: replies.Outcome) -> None:
        s, step_id = d.s, d.p.step_id
        good = o.good if o.situation else None
        cells = {"done": o.done, "result": o.result, "situation": o.situation, "situation_good": good}
        route.edit_step(s, step_id, cells, AI)
        brought = self._bring(s, m, step_id, o.new)
        names, held = m.names | brought, m.held()
        if lost := [x for x in o.uses if x not in held and x not in names]:
            raise AgentOutputError(
                f"用到的「{'、'.join(lost)}」此刻手里没有。手里有：{'、'.join(held) or '什么都没有'}"
            )
        if lost := [x for x in o.closes if x not in m.seeds]:
            raise AgentOutputError(f"没有这几笔伏笔：{'、'.join(lost)}。没收的在「还没收的伏笔」里，写编号")
        now = route.read(s, self.card_id).step(step_id)
        uses = [held.get(x) or names[x] for x in o.uses] + [x["ref"] for x in now["new"]] + _mentioned(now, names)
        changes = [_change(x, names) for x in o.changes]
        d.p.cleared += [x["name"] for x in route.register(s, step_id, changes, list(dict.fromkeys(uses)))]
        route.settle(s, [step_id])
        seeds.set_on_step(s, step_id, o.plants, [m.seeds[x]["id"] for x in o.closes])
        if wrong := checks.refuses(route.read(s, self.card_id), step_id):
            raise AgentOutputError(wrong)
        d.p.stretch.arrived, d.p.note, d.p.brought = o.arrived, "", list(brought.values())

    def _review(self, now: _Now) -> None:
        self.job.progress("review", n=now.material.n)
        faults = review.one_step(self._reviewer, now.material, arrived=now.p.stretch.arrived)
        with self._saving() as d:
            if not (faults and not d.p.redone and _redo(d, now, faults)):
                _close(d, now.step, faults)

    # ---- 一段推完 ----

    def _join(self, now: _Now) -> None:
        rejoin_id = now.p.stretch.rejoin_id
        affected, faults = {}, {}
        if rejoin_id:
            first = now.route.step(rejoin_id)["n"]
            affected = {i: why for i, why in now.route.affected().items() if now.route.step(i)["n"] >= first}
            self.job.progress("review", n=first)
            faults = review.after_rejoin(self._reviewer, now.material, first, affected)
        with self._saving() as d:
            p, stretch = d.p, d.p.stretch
            for step_id, fault in faults.items():
                _add_issue(d, step_id, "接回以后说不通", fault, p.later)
            route.settle(d.s, [x for x in affected if x not in faults])
            if not stretch.arrived and not stretch.limited:
                p.short = f"还没接上第 {first} 步" if rejoin_id else f"推到第 {len(now.route.steps)} 步还没到终点"
            elif stretch.fixing:
                p.solved.append(stretch.fixing)
            p.ended = p.ended if rejoin_id else stretch.arrived
            p.stretch, p.changed = None, True

    def _issue(self, now: _Now) -> Ask | None:
        with self._saving() as d:
            issue = d.s.get(Issue, d.p.queue[0])
            if issue is None or issue.state != issues.OPEN or not issue.step_id:  # 那一步后来重推过了
                d.p.queue.pop(0)
                return None
            if now.asks:
                return answers.ask_issue(d)
            d.p.queue.pop(0)
            step = now.route.step(issue.step_id)
            if step["choice_by"] != USER and not step["touched"]:  # 作者写的不替他改，留在问题表里
                answers.start_fix(d.s, d.p, now.route, issue.id)
        return None

    def _scan(self, now: _Now) -> None:
        holes, better, reminders = [], [], []
        if now.p.whole and now.p.ended:
            self.job.progress("checking")
            reminders = checks.reminders(now.route)
            found = tips(
                self.novel_id, self.root, "推完一张故事卡，看哪里可以更精彩", ("故事", now.material.aims["outline"])
            )
            holes, better = review.whole(self._reviewer, now.material, found)
        with self._saving() as d:
            for x in reminders:
                issues.add(d.s, x.rule, x.text, step_id=x.step_id, about=x.about, weak=True)
            for step_id, fault in better:
                _add_issue(d, step_id, "可以更好", fault, None)
            for step_id, fault in holes:
                _add_issue(d, step_id, "漏洞", fault, d.p.later)
            d.p.queue, d.p.later = list(dict.fromkeys(d.p.later)), []
            d.p.round, d.p.changed = d.p.round + 1, False

    # ---- 收尾 ----

    def _ingest(self, now: _Now) -> Ask | None:
        with self._saving() as d:
            things = answers.waiting(d)
            if things and now.asks:
                return answers.ask_ingest(d, things)
            answers.ingest(d, things)
            d.p.ingested = True
        return None

    def _clash(self, now: _Now) -> None:
        """新收进来的设定，和前面的卡里用到相关设定的步对一遍；没有相关的步就不调模型。"""
        with novels.session(self.root, self.novel_id) as s:
            before = timeline.Timeline(s).approved_before(self.card_id)
            steps = [x for card_id in before for x in route.read(s, card_id).steps]
        new, related = now.material.related(now.p.fresh)
        near = [x for x in steps if related & {y["ref"] for y in x["uses"]}]
        faults = []
        if near:
            self.job.progress("checking")
            faults = review.clashes(self._reviewer, new, near)
        with self._saving() as d:
            for step_id, fault in faults:
                _add_issue(d, step_id, "和新设定对不上", fault, None, about=d.p.fresh)
            d.p.fresh = []

    def _recap(self, now: _Now) -> None:
        def take(reply: str) -> None:
            told = replies.parse(replies.Recap, reply)
            with self._saving() as d:
                deduction.set_recap(d.s, self.card_id, f"{told.short}\n\n{told.whole}")
                d.p.told = True

        self._ask("deduce_recap", "writing", now, now.material.story(), take)

    def _done(self, now: _Now) -> None:
        with self._saving() as d:
            deduction.row(d.s, self.run_id).account = account(d)


def _redo(d: Desk, now: _Now, faults: dict[str, replies.Fault]) -> bool:
    """照审核的意见把这一步重来一次；不用重来，或重来也改不了的（作者写的）是 False。"""
    step = now.step
    said = {k: f"「{x.quote}」{x.why}{'。' + x.fix if x.fix else ''}" for k, x in faults.items()}
    by_author = step["choice_by"] == USER or "event" in step["touched"]
    if not by_author and ("选择" in said or ("变故" in said and not now.asks)):
        repush.rethink(d.s, d.p, step["id"], "；".join(said.values()))
        return True
    if "结果" in said:
        repush.rewrite(d.s, d.p, step, said["结果"])
        return True
    return False


def _close(d: Desk, step: dict, faults: dict[str, replies.Fault]) -> None:
    """这一步定了。料得到的变故标出来给作者看；改过一次还说不通的记成问题。"""
    p, stretch = d.p, d.p.stretch
    if natural := faults.get("变故"):
        route.edit_step(d.s, step["id"], {"natural": natural.why}, AI)
    for key in ("选择", "结果"):
        if key in faults:
            _add_issue(d, step["id"], f"{key}对不上", faults[key], p.later)
    if goal := faults.get("终点"):
        stretch.arrived, p.note = False, f"还没到：{goal.why}"
    if p.was.get("choice") and p.was["choice"] not in [step["choice"], *(x["text"] for x in step["options"])]:
        old = next(x for x in reversed(p.was["options"]) if x["text"] == p.was["choice"])
        why = f"原来的变故：{p.was['event']}" if p.was["event"] else old["why"]
        route.edit_step(d.s, step["id"], {"options": [*step["options"], old | {"why": why}]}, AI)
    stretch.room -= 1
    p.step_id, p.was, p.fork, p.redone = "", {}, False, False


def _add_issue(d: Desk, step_id: str, kind: str, fault: replies.Fault, queue: list | None, about=()) -> None:
    """queue 是要处理的那一列；不给就只记着，当成可以更好的。"""
    given = {"suggestion": fault.fix, "quote": fault.quote, "about": list(about)}
    weak = queue is None and not about
    issue_id = issues.add(d.s, kind, fault.why, step_id=step_id, weak=weak, **given)
    if issue_id and queue is not None:
        queue.append(issue_id)


def _mentioned(step: dict, names: dict[str, str]) -> list[str]:
    """这一步的文字里提到的人和设定：模型不用另外报，漏不掉。一个字的名字太容易误中，不认。"""
    text = "".join(step[k] for k in ("event", "choice", "result", "situation"))
    return [ref for name, ref in names.items() if len(name) > 1 and name in text]


def _change(x: replies.Change, names: dict[str, str]) -> dict:
    """模型写的一条变化，换成 route.register 要的样子。"""

    def ref_of(name: str) -> str:
        if not names.get(name, "").startswith(f"{fields.PERSON}:"):
            raise AgentOutputError(f"没有「{name}」这个人物；新出场的先写进「新东西」")
        return names[name]

    who = READER if x.who == READER else ref_of(x.who)
    if x.column == route.KNOWS:
        return {"who": who, "column": x.column, "name": x.name or x.value}
    out = {"who": who, "column": x.column, "unit": x.unit}
    out |= {"to": ref_of(x.to)} if x.column == fields.RELATION else {"name": x.name}
    told = {"value": x.value or None, "delta": x.delta or None, "good": x.good, "ended": x.ended or None}
    if x.column != fields.STATE:
        told.pop("good")
    return out | {k: v for k, v in told.items() if v is not None}
