"""融合：作者选一份主模板、几份辅模板、说一句话，AI 先出方案，他采纳了才写进书；也能从别的模板一类一类挑。

方案存在书里（books.blend_plan），一本书一份，出方案、改方案都不动设定：
  {main, aux: [模板 id], say: 他说的那句话, notes: [重来时补的话], world: 融合以后是个什么世界, bone: 骨架照主的什么,
   gives: {辅模板 id: 它给了这个世界什么}, clashes: [会对不上的地方],
   rows: {种类的名字或 POWERS: {from: 模板 id 或 BOTH, auto: AI 原来的安排, by: ai / author, what: 合写成什么样,
          items: [{name, text}] 合写的具体几条, gives: {模板 id: 它这一类里有哪几条}}},
   ladder: {name, steps: [{name, text}]} 或 None，力量体系合写时新加的那一路,
   at: DRAFT 填好了、方案还没出来（正在想，或者停了、出错了、不要了）/ READY 方案出来了 / DONE 写进书了,
   done: 写进书以后是 {change_id, entries 写进了几条, kept 留下了几条}}
重来时上一份的 rows 留着：作者改过的来源、上次怎么安排的，都要带给模型。
出方案分两次调用：先定骨架和每一类的来源，再把合写的几类写到具体几条。
"""

import json
from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.jobs import Job, Jobs
from novel_platform.llm.models import Task
from novel_platform.storage import changes, kinds, novels
from novel_platform.storage import jobs as job_store
from novel_platform.world import blend_plan, build, check, library, sheet
from novel_platform.world.blend_plan import BOTH
from novel_platform.world.build import POWERS
from novel_platform.world.library import Template
from novel_platform.world.opening import Opening
from novel_platform.world.running import Turn, during, readable
from novel_platform.world.sheet import Sheet, flat

KIND = "blend"
_NO_PLAN = "现在没有融合方案"
DRAFT, READY, DONE = "draft", "ready", "done"
RUNNING, ADOPTING, FAILED = "running", "adopting", "failed"  # 不存，从后台的活看出来
_BLANK = {"world": "", "bone": "", "gives": {}, "clashes": [], "rows": {}, "ladder": None, "at": DRAFT, "done": None}
_AT_ONCE = 3  # 一次最多写这么多类，再多回复容易写不完


class Blending:
    """每个函数都返回 look 的结果。turn 同 opening：作者哪句话引出来的，在页面上点的就不给。"""

    def __init__(
        self, root: Path, jobs: Jobs, model_for: Callable[[str, Task], BaseChatModel], opening: Opening
    ) -> None:
        self.root, self.jobs, self.model_for, self.opening = root, jobs, model_for, opening

    def look(self, novel_id: str) -> dict:
        """{state, plan: 上面那份或 None, job: 最近一次融合的活, clashes: 对不上、等作者定的（check.listed）, kept}。
        state 是 plan 的 at，正在跑时是 RUNNING（出方案）、ADOPTING（写进书），没做成是 FAILED；没有方案是空串。
        kept 是作者写的、改过的、确认过的有几条，采纳时会留下。出方案的活 detail.stage 是 0 读模板、1 定骨架、2 合写。"""
        rows = [row for row in self.jobs.snapshot(novel_id)["jobs"] if row["kind"] == KIND]
        job = rows[-1] if rows else None
        with novels.session(self.root, novel_id) as s:
            plan = novels.get_book(s, novel_id).blend_plan
            now = {"job": job, "clashes": check.listed(s, novel_id), "kept": build.count_kept(s)}
        if plan and plan["done"]:  # 那一次撤掉了，就当没有过这份方案
            change_id = plan["done"]["change_id"]
            if changes.undone_among(self.root, novel_id, [change_id]).get(change_id):
                plan = None
        return {"state": _state(plan, job), "plan": plan, **now}

    # ---- 方案 ----

    def propose(self, novel_id: str, main: str, aux: list[str], words: str, *, turn: Turn | None = None) -> dict:
        """出一份方案。辅模板和那句话至少要有一样。"""
        aux, say = [x for x in dict.fromkeys(aux) if x != main], flat(words)
        for template_id in (main, *aux):
            library.get(self.root, template_id)
        if not aux and not say:
            raise InvalidInput("请再选一份辅模板，或写一句想要的样子")
        self.jobs.ensure_free(novel_id, novel_id)
        with during(turn), novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            book = novels.get_book(s, novel_id)
            if book.blend_plan and book.blend_plan["at"] == READY:
                raise InvalidInput("已经有一份融合方案，请先采纳或放弃")
            book.blend_plan = {"main": main, "aux": aux, "say": say, "notes": [], **_BLANK}
        return self._start(novel_id, RUNNING, "出融合方案", self._plan, turn)

    def redo(self, novel_id: str, words: str = "", *, turn: Turn | None = None) -> dict:
        """补一句话重来，作者改过的来源留着。停了、出错了要重试，不给 words。"""

        def change(plan: dict) -> dict:
            if plan["at"] == DONE:
                raise InvalidInput(_NO_PLAN)
            return {**plan, "at": DRAFT, "notes": [*plan["notes"], *filter(None, [flat(words)])]}

        self._change(novel_id, turn, change)
        return self._start(novel_id, RUNNING, "出融合方案", self._plan, turn)

    def set_source(self, novel_id: str, kind: str, source: str, *, turn: Turn | None = None) -> dict:
        """作者改某一类从哪来：主或某份辅的模板 id，或 BOTH。"""

        def change(plan: dict) -> dict:
            with novels.session(self.root, novel_id) as s:
                offering = blend_plan.offering(self._templates(plan, s), kind)
            if plan["at"] != READY or kind not in plan["rows"] or source not in {BOTH, *offering}:
                raise InvalidInput("这一类不能从那里来")
            row = {**plan["rows"][kind], "from": source, "by": "author"}
            return {**plan, "rows": {**plan["rows"], kind: row}}

        return self._change(novel_id, turn, change)

    def drop(self, novel_id: str, *, turn: Turn | None = None) -> dict:
        """不要这份方案了，他填的主、辅和那句话留着；已经写进书的是收起那一行。"""
        filled = ("main", "aux", "say")
        return self._change(
            novel_id,
            turn,
            lambda plan: None if plan["at"] == DONE else {**{k: plan[k] for k in filled}, "notes": [], **_BLANK},
        )

    def stop(self, novel_id: str) -> dict:
        holder = self.jobs.holder(novel_id, novel_id)
        if holder and holder["kind"] == KIND:
            self.jobs.stop(novel_id, holder["id"])
        return self.look(novel_id)

    # ---- 写进书 ----

    def adopt(self, novel_id: str, *, turn: Turn | None = None) -> dict:
        """照方案写进书，都是待确认的，算一次改动。写到一半停下、出错，书和方案都不变，能再采纳。"""
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
        if self._read(novel_id)["at"] != READY:
            raise InvalidInput(_NO_PLAN)
        return self._start(novel_id, ADOPTING, "照方案融合", self._adopt, turn)

    def undo(self, novel_id: str, *, confirm: bool = False) -> dict:
        """撤销写进书的那一次，返回 changes.undo 的 {done, lost, kept}。"""
        done = self._read(novel_id)["done"]
        if not done:
            raise InvalidInput("没有写进书的融合可以撤销")
        self.jobs.ensure_free(novel_id, novel_id)
        return changes.undo(self.root, novel_id, done["change_id"], confirm=confirm)

    def pick(self, novel_id: str, template_id: str, kind_ids: list[str], *, turn: Turn | None = None) -> dict:
        """这几类（种类的 id 或 POWERS）换成另一份模板的，马上就换；接着在后台查对不上的地方。返回里多一个 change_id。"""
        self.jobs.ensure_free(novel_id, novel_id)
        summary = f"换了几类「{library.get(self.root, template_id).name}」的设定"
        with during(turn), changes.recording(self.root, novel_id, who="ai", summary=summary) as change:
            refs = build.mix(self.root, novel_id, template_id, kind_ids)
        with during(turn), novels.session(self.root, novel_id) as s:
            self.opening.world_made(s, "自己挑的几类", unless="build")
        now = self._look_over(novel_id, refs, change.id, turn) if refs else self.look(novel_id)
        return {**now, "change_id": change.id}

    def look_again(self, novel_id: str, *, turn: Turn | None = None) -> dict:
        """换过一类以后查对不上的地方，没查成时再查一次。"""
        job = self.look(novel_id)["job"]
        if not job or not job["detail"].get("refs"):
            raise InvalidInput("没有要再查的")
        return self._look_over(novel_id, job["detail"]["refs"], job["detail"]["cause"], turn)

    def _look_over(self, novel_id: str, refs: list[str], cause: str, turn: Turn | None) -> dict:
        def work(job: Job) -> None:
            job.progress(refs=refs, cause=cause)
            with novels.session(self.root, novel_id) as s:
                background, now = sheet.background(s, novel_id), Sheet(s)
            found = self._check(job, background, now, refs, [])
            with job.saving(), novels.session(self.root, novel_id) as s:
                check.put_open(s, novel_id, found, cause)
                check.keep_lines(s, novel_id, found)

        return self._start(novel_id, "", "检查换上的设定", work, turn)

    def settle(self, novel_id: str, clash_id: str, answer: str, *, turn: Turn | None = None) -> dict:
        """作者定一处对不上的，或重选，见 check.settle。返回里多一个 change_id。"""
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
        self.jobs.ensure_free(novel_id, novel_id)
        with during(turn):
            change_id = check.settle(self.root, novel_id, clash_id, answer)
        return {**self.look(novel_id), "change_id": change_id}

    # ---- 后台 ----

    def _start(self, novel_id: str, doing: str, label: str, work: Callable[[Job], None], turn: Turn | None) -> dict:
        """doing 是干活时方案算哪种状态，和方案无关的是空串。"""

        def run(job: Job) -> None:
            with during(turn):
                work(job)

        self.jobs.start(novel_id, novel_id, KIND, label, run, {"doing": doing})
        return self.look(novel_id)

    def _plan(self, job: Job) -> None:
        job.progress("读模板", stage=0)
        plan = self._read(job.novel_id)
        with novels.session(self.root, job.novel_id) as s:
            background = sheet.background(s, job.novel_id)
            templates = self._templates(plan, s)
            mine = [x["name"] for x in Sheet(s).entries.values() if x["mine"]]
        model = self.model_for(job.novel_id, Task.WORLD)
        job.progress("定骨架", stage=1)
        plan = {**plan, **readable("出方案", lambda: blend_plan.think(model, background, templates, plan))}
        job.progress("合写要换的几类", stage=2)
        plan = {**plan, **readable("合写", lambda: blend_plan.spell_out(model, background, templates, plan, mine))}
        with job.saving(), novels.session(self.root, job.novel_id) as s:
            novels.get_book(s, job.novel_id).blend_plan = {**plan, "at": READY}

    def _adopt(self, job: Job) -> None:
        novel_id, plan = job.novel_id, self._read(job.novel_id)
        with novels.session(self.root, novel_id) as s:
            templates = self._templates(plan, s)
            background, now, kind_list = sheet.background(s, novel_id), Sheet(s), kinds.list_kinds(s)
            kept = build.count_kept(s)
        parts, systems = self._parts(job, plan, templates, background, now, kind_list)

        def lay() -> list[str]:
            return build.lay(self.root, novel_id, parts, systems=systems, pending=True)

        refs, then = self._rehearse(novel_id, lay)
        found = self._check(job, background, then, refs, plan["clashes"]) if refs else []
        name = "＋".join(t.name for t in templates.values())
        with job.saving():
            with changes.recording(self.root, novel_id, who="ai", summary=f"融合了世界观：{name}") as change:
                laid = lay()
                with novels.session(self.root, novel_id) as s:
                    if novels.get_book(s, novel_id).world_template != plan["main"]:
                        build.set_main(s, novel_id, templates[plan["main"]])
                    check.keep_lines(s, novel_id, found)
            with novels.session(self.root, novel_id) as s:
                done = {"change_id": change.id, "entries": len(laid), "kept": kept}
                novels.get_book(s, novel_id).blend_plan = {**plan, "at": DONE, "done": done}
                check.put_open(s, novel_id, _renamed(found, then, sheet.refs_by_name(s)), change.id)
                self.opening.world_made(s, name)

    def _parts(
        self, job: Job, plan: dict, templates: dict[str, Template], background: str, now: Sheet, kind_list: list[dict]
    ) -> tuple[dict[str, Template], Template | None]:
        """每一类用哪一份铺（只有合写的才让模型写），和力量体系换成哪一份的。已经是那一份的类不动。"""
        rows = {kind: row for kind, row in plan["rows"].items() if kind != POWERS}
        laid = {k["name"]: k["template_id"] for k in kind_list}
        parts = {
            kind: templates[row["from"]]
            for kind, row in rows.items()
            if row["from"] != BOTH and laid.get(kind) != row["from"]
        }
        own_kinds = [k for t in templates.values() for k in t.kinds]
        purposes = {k.name: k.purpose for k in own_kinds} | {k["name"]: k["purpose"] for k in kind_list}
        here = {
            e.name: e.intro
            for kind, row in rows.items()
            if row["from"] != BOTH
            for e in templates[row["from"]].entries[kind]
        }
        here |= {x["name"]: x["intro"] for x in now.entries.values() if x["mine"]}

        powers, source = None, plan["rows"].get(POWERS, {}).get("from")  # 选的几份都没有力量体系时没有这一行
        if source and source != BOTH:
            powers = templates[source]
        elif source:
            powers = self._write(job, plan, templates, background, {}, here, None)
        systems = powers.systems if powers else []
        both = [kind for kind, row in rows.items() if row["from"] == BOTH]
        for start in range(0, len(both), _AT_ONCE):
            batch = {name: purposes[name] for name in both[start : start + _AT_ONCE]}
            made = self._write(job, plan, templates, background, batch, here, systems)
            parts |= dict.fromkeys(batch, made.model_copy(update={"kinds": own_kinds}))
            here |= {e.name: e.intro for rows_ in made.entries.values() for e in rows_}
        already = source != BOTH and {x["name"] for x in systems} == {x["name"] for x in now.systems}
        return parts, None if already else powers

    def _write(
        self,
        job: Job,
        plan: dict,
        templates: dict[str, Template],
        background: str,
        batch: dict[str, str],
        here: dict[str, str],
        systems: list[dict] | None,
    ) -> Template:
        """合写 batch 这几类 {名字: 装什么}；空的就是合写力量体系。here 是书里会有的别的条目，systems 是已经定了的力量体系。"""
        names = list(batch) or [POWERS]
        label = f"合写{'、'.join(names)}"
        job.progress(label)
        agreed = {n: [x["name"] for x in items] for n in batch if (items := plan["rows"][n]["items"])}
        known = {n: intro for n, intro in here.items() if all(n not in listed for listed in agreed.values())}
        ladder = [x["name"] for x in plan["ladder"]["steps"]] if not batch and plan["ladder"] else []
        wanted = blend_plan.wanted(plan, templates, names, known, systems)
        asked = [{"name": n, "purpose": purpose} for n, purpose in batch.items()]
        model, powers = self.model_for(job.novel_id, Task.WORLD), not batch
        return readable(
            label,
            lambda: build.write(
                model, background, wanted, asked, known=list(known), powers=powers, agreed=agreed, ladder=ladder
            ),
        )

    def _check(self, job: Job, background: str, now: Sheet, refs: list[str], hints: list[str]) -> list[dict]:
        job.progress("检查有没有对不上的地方")
        changed = [{"ref": ref} for ref in refs]
        model = self.model_for(job.novel_id, Task.WORLD)
        return readable("检查", lambda: check.find(model, background, now, changed, hints=hints))

    def _rehearse(self, novel_id: str, lay: Callable[[], list[str]]) -> tuple[list[str], Sheet]:
        """先铺一遍看铺完是什么样，再整个退掉：查打架要看铺完的，而查完之前书不能变。"""
        try:
            with novels.session_with_files(self.root, novel_id):
                refs = lay()
                with novels.session(self.root, novel_id) as s:
                    now = Sheet(s)
                raise _OnlyRehearsal
        except _OnlyRehearsal:
            return refs, now

    # ---- 小件 ----

    def _templates(self, plan: dict, s: Session) -> dict[str, Template]:
        return {i: build.as_chosen(s, library.get(self.root, i)) for i in (plan["main"], *plan["aux"])}

    def _read(self, novel_id: str) -> dict:
        with novels.session(self.root, novel_id) as s:
            plan = novels.get_book(s, novel_id).blend_plan
        if plan is None:
            raise InvalidInput(_NO_PLAN)
        return plan

    def _change(self, novel_id: str, turn: Turn | None, change: Callable[[dict], dict | None]) -> dict:
        self.jobs.ensure_free(novel_id, novel_id)
        plan = change(self._read(novel_id))
        with during(turn), novels.session(self.root, novel_id) as s:
            novels.get_book(s, novel_id).blend_plan = plan
        return self.look(novel_id)


class _OnlyRehearsal(Exception):
    pass


def _state(plan: dict | None, job: dict | None) -> str:
    doing, ended = (job["detail"].get("doing"), job["state"]) if job else ("", "")
    if plan is None:
        return ""
    if doing and ended == job_store.RUNNING:
        return doing
    return FAILED if doing == RUNNING and ended == job_store.FAILED and plan["at"] == DRAFT else plan["at"]


def _renamed(found: list[dict], rehearsed: Sheet, real: dict[str, str]) -> list[dict]:
    """打架是照试铺的那一遍查的，换成真铺进去的引用：两遍发的 id 不同，名字一样。"""
    text = json.dumps(found, ensure_ascii=False)
    for x in rehearsed.entries.values():
        text = text.replace(x["ref"], real.get(x["name"], x["ref"]))
    return json.loads(text)
