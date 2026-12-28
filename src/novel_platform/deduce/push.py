"""推演在后台怎么一件一件往下干：读现状 → 算下一件事 → 做完存下 → 再读。每一件事做完就落库，断在哪里都从那里接着。

模型写的东西当场往库里写，写不进去（叫错名字、花了没有的钱）整个退回，把原因说给它听，让它改（ask 的重问）。
"""

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cached_property, partial
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.deduce import answers, brought, checks, replies, repush, review, stages, volume_step
from novel_platform.deduce.account import account
from novel_platform.deduce.desk import Desk, desk, progress_of
from novel_platform.deduce.material import READER, Material, mentioned, step_text
from novel_platform.deduce.next_action import Do, Progress, next_action
from novel_platform.errors import AgentOutputError, InvalidInput, NotFound
from novel_platform.jobs import Ask, Job
from novel_platform.llm import trace
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.models import Task
from novel_platform.planning import volume_plan
from novel_platform.planning.world_text import tips
from novel_platform.storage import (
    cardstore,
    changelog,
    changes,
    characters,
    deduction,
    entries,
    ids,
    issues,
    lines,
    mdsections,
    novels,
    route,
    seeds,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Issue
from novel_platform.storage.route import AI, USER, Route
from novel_platform.userskills import roles
from novel_platform.userskills.offer import Offer

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "推演"
_NAME_IT = "这张故事卡还没有名字。JSON 里多写一格「卡名」：四到八个字，一看就知道是哪段故事。"
_THIS_LINE = "这条线"  # 「收了」里写它：这一步归的那条线到这里完了
_RETRIES = 2  # 回复不合格最多重问几次
_LOOKS = 2  # 想一步时，最多先看几回设定、要一回意外
# 不许没完没了地花钱：同一处同一件事做到这么多次、一口气做了这么多件还没停，就停下来说明
_SAME_MOST = 6
_ACTIONS_MOST = 400
_WORTH_READING = 4  # 只推一段的，推出这么多步就从头审一遍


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
        self.run_id, self.service = run_id, service
        self.volume_id = cardstore.card_volume(self.root, self.novel_id, self.card_id)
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
            Do.REGISTER: self._register,
            Do.STAGE: self._stage,
            Do.DESCRIBE: self._describe,
            Do.ISSUE: self._issue,
            Do.SCAN: self._scan,
            Do.INGEST: self._ingest,
            Do.CLASH: self._clash,
            Do.RECAP: self._recap,
            Do.CLOSE: self._volume_step,
            Do.DONE: self._done,
        }

    def go(self) -> Ask | None:
        """一直干到推完（None），或要等作者（Ask）。"""
        if self.volume_id:
            volume_plan.write_missing(self.service, self.novel_id, self.volume_id)
        done = Counter()
        while True:
            self.job.check()
            now = self._read()
            action = next_action(now.route, now.p, asks=now.asks)
            self._brake(done, action, now)
            question = self._do[action](now)
            if question or action is Do.DONE:
                return question

    def _brake(self, done: Counter, action: Do, now: _Now) -> None:
        p, steps = now.p, len(now.route.steps)
        where = (action, p.step_id, steps, p.stretch and p.stretch.rejoin_id, len(p.queue))
        done[where] += 1
        if done[where] >= _SAME_MOST:
            n = now.step["n"] if p.step_id else steps
            raise InvalidInput(f"推到第 {n} 步时一直在原地打转，先停下了。可以改一改这一步，再接着推")
        if done.total() > _ACTIONS_MOST:
            raise InvalidInput("这一次推得太久了，先停下了。看看现在的剧情，再决定要不要接着推")

    # ---- 读、写、调模型 ----

    def _read(self) -> _Now:
        with novels.session(self.root, self.novel_id) as s:
            row = deduction.row(s, self.run_id)
            p, asks = progress_of(s, row), row.mode == deduction.ASK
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

        offer = self._offer() if role in roles.CARRY else None
        return ask(self._plot, role, user, checked, format_retries=_RETRIES, block=_BLOCK, offer=offer)

    def _offer(self) -> Offer:
        """每问一次另取一份：推演要跑很久，作者可能中途停用、去掉。AI 能翻几个仍按整件活算，见 chosen.read_by_ai。"""
        return self.service.book_skills.offer(self.novel_id)

    # ---- 一步 ----

    def _think(self, now: _Now) -> None:
        m, p = now.material, now.p
        role, found, refs = "deduce_think", "", m.recent()
        event = now.step["event"] if p.step_id else ""
        given = f"\n变故已经定了，照用：{event}" if event else ""
        told = f"想第 {m.n} 步。{m.goal()}{given}"
        missing = []
        for spent in range(_LOOKS + 1):
            take = partial(self._take_thought, m, role == "deduce_think" and spent < _LOOKS, event)
            lost = missing and f"你要看的「{'、'.join(missing)}」名单上没有，照名单上的名字写，或者不看了。"
            task = section("这一次", joined(told, p.note and f"上一稿不用了：{p.note}", lost or ""))
            user = joined(m.story(), m.now(), m.guidance(), m.look(refs), section("可以参考的写作技巧", found), task)
            thought = self._ask(role, "event", now, user, take)
            if thought.ways:
                return
            refs += [m.names[x] for x in thought.look if x in m.names]
            missing = [x for x in thought.look if x not in m.names]
            if thought.twist:
                role = "deduce_twist"
                last = m.route.steps[m.n - 2] if m.n > 1 else None
                said = [("正在发生", step_text(last) if last else m.aims["opening"]), ("故事", m.aims["outline"])]
                found = tips(self.novel_id, self.root, "想一件主角预料不到、又说得通的变故", *said)

    def _take_thought(self, m: Material, may_defer: bool, event: str, reply: str) -> replies.Thought:
        thought = replies.parse_thought(reply, may_defer=may_defer, event=event)
        if thought.ways:
            self._keep_thought(m, thought)
        return thought

    def _keep_thought(self, m: Material, t: replies.Thought) -> None:
        with self._saving() as d:
            p = d.p
            options = [{"text": x.text, "effect": x.effect, "why": x.why, "by": AI} for x in t.ways]
            cells = {"event": t.event, "event_short": t.short, "options": options, "line_id": self._line(d, m, t)}
            if p.step_id:
                if d.route.step(p.step_id)["event"]:  # 已经定好的变故，模型没抄一遍也不能抹掉
                    del cells["event"]
                route.edit_step(d.s, p.step_id, cells, AI)
            else:
                stretch = p.stretch
                p.step_id = route.add_step(d.s, stretch.stage_id, cells, AI, before_id=stretch.before_id)
                p.was = stretch.dropped.pop(0) if stretch.dropped else {}
                p.steps.append(p.step_id)
            self._bring(d.s, m, p.step_id, t.new)
            p.fork, p.note, p.heard = t.fork and len(t.ways) > 1, "", max(p.heard, m.told)

    def _line(self, d: Desk, m: Material, t: replies.Thought) -> str | None:
        if not t.line or t.line in m.lines:
            return m.lines.get(t.line)
        _not_refused(m, t.line)
        if not t.line_role:  # 线名没抄对，这一步就不归线：不为一格填错把故事打回去重想
            return None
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
                continue
            _not_refused(m, x.name)
            if x.kind == replies.PERSON:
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
            if now.asks and d.p.fork and len(now.step["options"]) > 1:  # 只有一条路，没什么可选的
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
            joined(m.story(), m.now(), m.guidance(), m.look_near(now.step), goal, task),
            take,
        )

    def _keep_outcome(self, d: Desk, m: Material, o: replies.Outcome) -> None:
        """写下结果和变化。"""
        good = o.good if o.situation else None
        cells = {"done": o.done, "result": o.result, "situation": o.situation, "situation_good": good}
        route.edit_step(d.s, d.p.step_id, cells, AI)
        new = self._keep_traces(d, m, o)
        p = d.p
        p.stretch.arrived, p.note, p.brought, p.heard = o.arrived, "", new, max(p.heard, m.told)

    def _keep_traces(self, d: Desk, m: Material, o: replies.Traces) -> list[str]:
        """登记这一步留下的，返回它带出来的新东西。有几处不对就一次全说出来：重问的次数有限。"""
        s, step_id = d.s, d.p.step_id
        new = self._bring(s, m, step_id, o.new)
        names = m.names | new
        step = route.look(s, self.card_id).step(step_id)

        uses, unknown = m.recognise(o.uses, names)
        codes = [x for x in o.closes if x != _THIS_LINE]
        no_seed = [x for x in codes if x not in m.seeds]
        wrong = [f"用到的「{'、'.join(unknown)}」此刻手里没有。手里有：{m.in_hand()}"] if unknown else []
        if no_seed:
            wrong.append(f"没有「{'、'.join(no_seed)}」这笔伏笔。没收的在「还没收的伏笔」里，写前面的编号")
        changes = []
        for x in o.changes:
            try:
                changes.append(_change(x, names))
            except AgentOutputError as exc:
                wrong.append(str(exc))

        uses += [x["ref"] for x in step["new"]] + mentioned(step, names)
        try:
            cleared = route.register(s, step_id, changes, list(dict.fromkeys(uses)))
        except InvalidInput as exc:
            raise AgentOutputError("；".join([*wrong, str(exc)])) from exc
        d.p.cleared += [x["name"] for x in cleared]
        route.settle(s, [step_id])
        seeds.set_on_step(s, step_id, o.plants, [m.seeds[x]["id"] for x in codes if x in m.seeds])
        if _THIS_LINE in o.closes and step["line_id"]:
            lines.end(s, step["line_id"], step_id)
        wrong += checks.refuses(route.read(s, self.card_id), step_id, settled=bool(d.p.unregistered))
        if wrong:
            raise AgentOutputError("；".join(wrong))
        return list(new.values())

    def _register(self, now: _Now) -> None:
        """采纳来的一步：字是定好的，只登记它让什么变了。"""
        m = now.material

        def take(reply: str) -> None:
            traces = replies.parse(replies.Traces, reply)
            with self._saving() as d:
                self._keep_traces(d, m, traces)
                d.p.unregistered.pop(0)
                d.p.step_id = d.p.unregistered[0] if d.p.unregistered else ""

        user = joined(m.story(), m.now(), m.guidance(), m.look_near(now.step), section("这一步", step_text(now.step)))
        self._ask("step_register", "checking", now, user, take)

    def _review(self, now: _Now) -> None:
        """只有说到了的那一步单独看：真的到了吗。别的步等推完从头一起审，一步步拆开看，看不出故事通不通。"""
        faults = []
        if now.p.stretch.arrived:
            self.job.progress("review", n=now.material.n)
            faults = review.one_step(self._reviewer, now.material, self._offer(), arrived=True)
        with self._saving() as d:
            if not (faults and not d.p.redone and _redo(d, now, faults)):
                _close(d, now.step, faults)

    # ---- 一段推完 ----

    def _join(self, now: _Now) -> None:
        rejoin_id = now.p.stretch.rejoin_id
        affected, faults, short = {}, [], []
        if rejoin_id:
            first = now.route.step(rejoin_id)["n"]
            affected = {i: why for i, why in now.route.affected().items() if now.route.step(i)["n"] >= first}
            short = [x for x in checks.overspent(now.route) if now.route.step(x.step_id)["n"] >= first]
            self.job.progress("review", n=first)
            changed = sorted(now.route.step(i)["n"] for i in now.p.steps if i in {x["id"] for x in now.route.steps})
            faults = review.after_rejoin(self._reviewer, now.material, first, changed, affected, self._offer())
        with self._saving() as d:
            p, stretch = d.p, d.p.stretch
            for step_id, fault in faults:
                _add_issue(d, step_id, "接回以后说不通", fault, p.later)
            for x in short:  # 钱不够是算出来的，审核没挑也不能当它说得通
                issue_id = issues.add(d.s, x.rule, x.text, step_id=x.step_id, about=x.about)
                _found(d, issue_id)
                p.later += [issue_id] if issue_id else []
            wrong = {*(step_id for step_id, _ in faults), *(x.step_id for x in short)}
            route.settle(d.s, [x for x in affected if x not in wrong])
            if not stretch.arrived and not stretch.limited:
                far = "你说的地方" if stretch.until else "终点"
                p.short = f"还没接上第 {first} 步" if rejoin_id else f"推到第 {len(now.route.steps)} 步还没到{far}"
            elif stretch.fixing:
                _fixed(d, first - 1 if rejoin_id else len(now.route.steps), stretch.fixing)
            if not rejoin_id:
                p.ended = now.route.steps[-1]["id"] if stretch.arrived and not stretch.until else ""
                p.endpoint = deduction.aims(d.s, self.card_id)["endpoint"]
            p.stretch, p.changed = None, True

    # ---- 归阶段 ----

    def _stage(self, now: _Now) -> None:
        steps = stages.tail(now.route)
        cut = None
        if steps:
            self.job.progress("naming")
            cut = stages.split(self._plot, now.route, steps)
        with self._saving() as d:
            if cut:
                stages.regroup(d.s, steps, *cut)
            d.p.staged = True

    def _describe(self, now: _Now) -> None:
        self.job.progress("naming")
        told = stages.describe(self._plot, now.route)
        with self._saving() as d:
            stages.write(d.s, now.route, told, confirmed=not now.asks)
            d.p.named = True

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
            if step["choice_by"] != USER and not {*step["touched"]} - {"line_id"}:  # 作者写的不替他改，留在问题表里
                answers.start_fix(d.s, d.p, now.route, issue.id)
        return None

    def _scan(self, now: _Now) -> None:
        holes, better = [], []
        reviewed = now.p.whole and (bool(now.p.ended) or len(now.p.steps) >= _WORTH_READING)
        if reviewed:
            self.job.progress("checking")
            found = tips(
                self.novel_id, self.root, "推完一张故事卡，看哪里可以更精彩", ("故事", now.material.aims["outline"])
            )
            holes, better = review.whole(self._reviewer, now.material, found, self._offer())
        with self._saving() as d:
            if reviewed:
                d.p.fixed = [x | {"checked": True} for x in d.p.fixed]
            for step_id, fault in better:
                _add_issue(d, step_id, "可以更好", fault, None)
            for step_id, fault in holes:
                _add_issue(d, step_id, "漏洞", fault, d.p.later)
            d.p.queue, d.p.later = list(dict.fromkeys(d.p.later)), []
            d.p.round, d.p.changed = d.p.round + 1, False

    # ---- 收尾 ----

    def _ingest(self, now: _Now) -> Ask | None:
        with self._saving() as d:
            things = brought.waiting(d)
            if things and now.asks:
                return answers.ask_ingest(d, things)
            for x in things:
                brought.accept(d, x["ref"])
            d.p.ingested = True
        return None

    def _clash(self, now: _Now) -> None:
        """新收进来的设定，和前面的卡里用到相关设定的步对一遍；没有相关的步就不调模型。"""
        with novels.session(self.root, self.novel_id) as s:
            before = timeline.Timeline(s).approved_before(self.card_id)
            steps = [x for card_id in before for x in route.look(s, card_id).steps]
        new, related = now.material.related(now.p.fresh)
        near = [x for x in steps if related & {y["ref"] for y in x["uses"]}]
        faults = []
        if near:
            self.job.progress("checking")
            faults = review.clashes(self._reviewer, new, near, self._offer())
        with self._saving() as d:
            for step_id, fault in faults:
                _add_issue(d, step_id, "和新设定对不上", fault, None, about=d.p.fresh)
            d.p.fresh = []

    def _recap(self, now: _Now) -> None:
        unnamed = not now.material.aims["name"]

        def take(reply: str) -> None:
            told = replies.parse(replies.Recap, reply)
            with self._saving() as d:
                deduction.set_recap(d.s, self.card_id, f"{told.short}\n\n{told.whole}")
                d.p.told = True
                if unnamed and told.name:
                    self._name_card(told.name)

        also = section("还要起个名", _NAME_IT) if unnamed else ""
        self._ask("deduce_recap", "writing", now, joined(now.material.whole(), also), take)

    def _name_card(self, name: str) -> None:
        """作者没起过名才写。单独算一次改动：撤掉推演，名字还在，他后来改的卡纲也不会跟着退。"""
        body = cardstore.read_card(self.root, self.novel_id, self.card_id)["body"]
        if mdsections.card_title(body):
            return
        with changelog.scope(None):
            named, ref = mdsections.with_title(body, name), ids.make_ref("card", self.card_id)
            changes.apply_write(self.root, self.novel_id, ref, named, "ai", summary="给故事卡起了名字")

    def _volume_step(self, now: _Now) -> None:
        """在卷里的，记下它让这一卷往前走了哪一步。"""
        with novels.session(self.root, self.novel_id) as s:
            user, read = volume_step.ask_for(s, now.route)
        told = None
        if user:
            self.job.progress("writing")
            given = {"format_retries": _RETRIES, "block": _BLOCK, "offer": self._offer()}
            told = ask(self._plot, "volume_step", user, read, **given)
        with self._saving() as d:
            if told:
                d.p.volume = volume_step.keep(d.s, self.card_id, told)
            d.p.closed = True

    def _done(self, now: _Now) -> None:
        with self._saving() as d:
            lines.use_on_steps(d.s, self.card_id)
            deduction.row(d.s, self.run_id).account = account(d)


def _redo(d: Desk, now: _Now, faults: list[replies.Fault]) -> bool:
    """照审核的意见把这一步重来一次，每一条都告诉它；不用重来，或重来也改不了的（作者写的）是 False。"""
    step, about = now.step, {x.about for x in faults}
    said = "；".join(f"「{x.quote}」{x.why}{'。' + x.fix if x.fix else ''}" for x in faults)
    by_author = step["choice_by"] == USER or "event" in step["touched"]
    if not by_author and ("选择" in about or ("变故" in about and not now.asks)):
        repush.rethink(d.s, d.p, step["id"], said)
    elif about & {"结果", "规则"}:
        repush.rewrite(d.s, d.p, step, said)
    else:
        return False
    d.p.redone = True
    return True


_WRONG = {"选择": "选择对不上", "结果": "结果对不上", "规则": "违反了规则"}  # {哪一问: 问题表里的种类}


def _close(d: Desk, step: dict, faults: list[replies.Fault]) -> None:
    """这一步定了。料得到的变故标出来给作者看；改过一次还说不通的，一处记一个问题。"""
    p, stretch = d.p, d.p.stretch
    why = {key: "；".join(x.why for x in faults if x.about == key) for key in ("变故", "终点")}
    if why["变故"]:
        route.edit_step(d.s, step["id"], {"natural": why["变故"]}, AI)
    for fault in faults:
        if fault.about in _WRONG:
            _add_issue(d, step["id"], _WRONG[fault.about], fault, p.later)
    if why["终点"]:
        stretch.arrived, p.note = False, f"还没到：{why['终点']}"
    if p.was.get("choice") and p.was["choice"] not in [step["choice"], *(x["text"] for x in step["options"])]:
        old = next(x for x in reversed(p.was["options"]) if x["text"] == p.was["choice"])
        why = f"原来的变故：{p.was['event']}" if p.was["event"] else old["why"]
        route.edit_step(d.s, step["id"], {"options": [*step["options"], old | {"why": why}]}, AI)
    stretch.room -= 1
    p.next_step()


def _add_issue(d: Desk, step_id: str, kind: str, fault: replies.Fault, queue: list | None, about=()) -> None:
    """queue 是要处理的那一列；不给就只记着，当成可以更好的。"""
    given = {"suggestion": fault.fix, "quote": fault.quote, "about": list(about)}
    weak = queue is None and not about
    issue_id = issues.add(d.s, kind, fault.why, step_id=step_id, weak=weak, **given)
    _found(d, issue_id)
    if issue_id and queue is not None:
        queue.append(issue_id)


def _found(d: Desk, issue_id: str | None) -> None:
    if issue_id and issue_id not in d.p.found:
        d.p.found.append(issue_id)


def _fixed(d: Desk, n: int, text: str) -> None:
    """记下第 n 步因为这个问题重推过。同一处同一句话修了两回，只算一处。"""
    d.p.fixed = [x for x in d.p.fixed if (x["n"], x["text"]) != (n, text)]
    d.p.fixed.append({"n": n, "text": text, "checked": False})


def _not_refused(m: Material, name: str) -> None:
    if name in m.refused:
        raise AgentOutputError(f"作者说过不要「{name}」，换一个")


def _change(x: replies.Change, names: dict[str, str]) -> dict:
    """模型写的一条变化，换成 route.register 要的样子。"""

    def ref_of(name: str) -> str:
        if name in names and not names[name].startswith(f"{fields.PERSON}:"):
            raise AgentOutputError(f"「{name}」不是人物；地点、势力的变化写进「新情况」")
        if name not in names:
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
