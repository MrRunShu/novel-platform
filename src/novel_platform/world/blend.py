"""融合：作者选一份主模板、几份辅模板、说一句话，AI 先出方案，他采纳了才写进书；也能从别的模板一类一类挑。

方案存在书里（books.blend_plan），一本书一份，出方案、改方案都不动设定：
  {main, aux: [模板 id], words: [他说的，补的接在后面], world: 融合以后是个什么世界,
   rows: {种类的名字或 POWERS: {from: 模板 id 或 BOTH, what: 合写成什么样, by: ai / author}},
   gives: {辅模板 id: 它给了什么}, clashes: [会对不上的地方]}
rows 空着是方案还没出来（正在想，或者停了、出错了）。
"""

import json
from collections.abc import Callable
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.jobs import Job, Jobs
from novel_platform.llm.client import ask
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import extract_json, validate
from novel_platform.storage import changes, kinds, novels, setting_text
from novel_platform.world import build, check, library, sheet
from novel_platform.world.library import Template
from novel_platform.world.opening import Opening, Turn, during, readable
from novel_platform.world.sheet import Reply, Sheet

KIND = "blend"
BOTH = "both"
POWERS = "力量体系"  # 和九类并排的那一行
_AT_ONCE = 3  # 一次最多写这么多类，再多回复容易写不完
_BOTH_SAID = "合写"


class _Row(Reply):
    source: str = Field(alias="from")
    what: str = ""


class _Plan(Reply):
    world: str = Field(min_length=1)
    rows: dict[str, _Row]
    gives: dict[str, str] = Field({})
    clashes: list[str] = Field([])


class Blending:
    """每个函数都返回 look 的结果。turn 同 opening：作者哪句话引出来的，在页面上点的就不给。"""

    def __init__(self, root: Path, jobs: Jobs, model_for: Callable[[Task], BaseChatModel], opening: Opening) -> None:
        self.root, self.jobs, self.model_for, self.opening = root, jobs, model_for, opening

    def look(self, novel_id: str) -> dict:
        """{plan: 上面那份或 None, job: 最近一次融合的活, clashes: 对不上、等作者定的（check.open_ones）}。
        采纳完的活 detail 里有 done: {change_id, entries 写进了几条}，撤这一次用它。"""
        rows = [row for row in self.jobs.snapshot(novel_id)["jobs"] if row["kind"] == KIND]
        with novels.session(self.root, novel_id) as s:
            plan = novels.get_book(s, novel_id).blend_plan
            return {"plan": plan, "job": rows[-1] if rows else None, "clashes": check.open_ones(s, novel_id)}

    # ---- 方案 ----

    def propose(self, novel_id: str, main: str, aux: list[str], words: str, *, turn: Turn | None = None) -> dict:
        """出一份方案。辅模板和那句话至少要有一样。"""
        aux, words = [x for x in dict.fromkeys(aux) if x != main], words.strip()
        for template_id in (main, *aux):
            library.get(self.root, template_id)
        if not aux and not words:
            raise InvalidInput("请再选一份辅模板，或写一句想要的样子")
        self.jobs.ensure_free(novel_id, novel_id)
        with during(turn), novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            book = novels.get_book(s, novel_id)
            if book.blend_plan and book.blend_plan["rows"]:
                raise InvalidInput("已经有一份融合方案，请先采纳或放弃")
            blank = {"world": "", "rows": {}, "gives": {}, "clashes": []}
            book.blend_plan = {"main": main, "aux": aux, "words": [words] if words else [], **blank}
        return self._start(novel_id, "出融合方案", self._plan, turn)

    def redo(self, novel_id: str, words: str = "", *, turn: Turn | None = None) -> dict:
        """补一句话重来，作者改过的来源留着。停了、出错了要重试，不给 words。"""
        self._change(novel_id, turn, lambda plan: {**plan, "words": [*plan["words"], *filter(None, [words.strip()])]})
        return self._start(novel_id, "出融合方案", self._plan, turn)

    def set_source(self, novel_id: str, kind: str, source: str, *, turn: Turn | None = None) -> dict:
        """作者改某一类从哪来：主或某份辅的模板 id，或 BOTH。"""

        def change(plan: dict) -> dict:
            with novels.session(self.root, novel_id) as s:
                offering = _offering(self._templates(plan, s), kind)
            if kind not in plan["rows"] or source not in {BOTH, *offering}:
                raise InvalidInput("这一类不能从那里来")
            row = {**plan["rows"][kind], "from": source, "by": "author"}
            return {**plan, "rows": {**plan["rows"], kind: row}}

        return self._change(novel_id, turn, change)

    def drop(self, novel_id: str, *, turn: Turn | None = None) -> dict:
        """不要这份方案了。"""
        return self._change(novel_id, turn, lambda plan: None)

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
        if not self._read(novel_id)["rows"]:
            raise InvalidInput("方案还没出来")
        return self._start(novel_id, "照方案融合", self._adopt, turn)

    def pick(self, novel_id: str, template_id: str, kind_ids: list[str], *, turn: Turn | None = None) -> dict:
        """这几类换成另一份模板的，马上就换；接着在后台查对不上的地方。"""
        self.jobs.ensure_free(novel_id, novel_id)
        summary = f"换了几类「{library.get(self.root, template_id).name}」的设定"
        with during(turn), changes.recording(self.root, novel_id, who="ai", summary=summary):
            refs = build.mix(self.root, novel_id, template_id, kind_ids)

        def look_over(job: Job) -> None:
            with novels.session(self.root, novel_id) as s:
                background, now = sheet.background(s, novel_id), Sheet(s)
            found = self._check(job, background, now, refs, [])
            with job.saving(), novels.session(self.root, novel_id) as s:
                check.put_open(s, novel_id, found)
                check.keep_lines(s, novel_id, found)

        return self._start(novel_id, "检查换上的设定", look_over, turn)

    def settle(self, novel_id: str, clash_id: str, fix: int | None, *, turn: Turn | None = None) -> dict:
        """作者定了一处对不上的，见 check.settle。"""
        with during(turn):
            check.settle(self.root, novel_id, clash_id, fix)
        return self.look(novel_id)

    # ---- 后台 ----

    def _start(self, novel_id: str, label: str, work: Callable[[Job], None], turn: Turn | None) -> dict:
        def run(job: Job) -> None:
            with during(turn):
                work(job)

        self.jobs.start(novel_id, novel_id, KIND, label, run)
        return self.look(novel_id)

    def _plan(self, job: Job) -> None:
        job.progress("读几份模板，想融合以后的世界")
        plan = self._read(job.novel_id)
        with novels.session(self.root, job.novel_id) as s:
            background = sheet.background(s, job.novel_id)
            templates = self._templates(plan, s)
        got = readable("出方案", lambda: think(self.model_for(Task.WORLD), background, templates, plan))
        with job.saving(), novels.session(self.root, job.novel_id) as s:
            novels.get_book(s, job.novel_id).blend_plan = {**plan, **got}

    def _adopt(self, job: Job) -> None:
        novel_id, plan = job.novel_id, self._read(job.novel_id)
        with novels.session(self.root, novel_id) as s:
            templates = self._templates(plan, s)
            background, now, kind_list = sheet.background(s, novel_id), Sheet(s), kinds.list_kinds(s)
        parts, systems = self._parts(job, plan, templates, background, now, kind_list)

        def lay() -> list[str]:
            return build.lay(self.root, novel_id, parts, systems=systems, pending=True)

        refs, now = self._rehearse(novel_id, lay)
        found = self._check(job, background, now, refs, plan["clashes"]) if refs else []
        name = "＋".join(t.name for t in templates.values())
        with job.saving() as detail:
            with changes.recording(self.root, novel_id, who="ai", summary=f"融合了世界观：{name}") as change:
                laid = lay()
                with novels.session(self.root, novel_id) as s:
                    if novels.get_book(s, novel_id).world_template != plan["main"]:
                        build.set_main(s, novel_id, templates[plan["main"]])
                    check.keep_lines(s, novel_id, found)
            with novels.session(self.root, novel_id) as s:
                novels.get_book(s, novel_id).blend_plan = None
                check.put_open(s, novel_id, _renamed(found, dict(zip(refs, laid))))
                self.opening.world_made(s, novel_id, name)
            detail["done"] = {"change_id": change.id, "entries": len(laid)}

    def _parts(
        self, job: Job, plan: dict, templates: dict[str, Template], background: str, now: Sheet, kind_list: list[dict]
    ) -> tuple[dict[str, Template], list[dict] | None]:
        """每一类用哪一份铺（只有合写的才让模型写），和换成哪几套力量体系。已经是那一份的类不动。"""
        rows = {kind: row for kind, row in plan["rows"].items() if kind != POWERS}
        laid = {k["name"]: k["template_id"] for k in kind_list}
        parts = {
            kind: templates[row["from"]]
            for kind, row in rows.items()
            if row["from"] != BOTH and laid.get(kind) != row["from"]
        }
        own_kinds = [k for t in templates.values() for k in t.kinds]
        purposes = {k.name: k.purpose for k in own_kinds} | {k["name"]: k["purpose"] for k in kind_list}
        fixed = {kind: templates[row["from"]] for kind, row in rows.items() if row["from"] != BOTH}

        def write(names: list[str], *, powers: bool) -> Template:
            label = "、".join(names or [POWERS])
            job.progress(f"合写{label}")
            here = {e.name: e.intro for kind, t in {**fixed, **parts}.items() for e in t.entries[kind]}
            here |= {x["name"]: x["intro"] for x in now.entries.values() if x["mine"]}
            wanted = _wanted(plan, templates, names or [POWERS], here, systems)
            asked = [{"name": n, "purpose": purposes[n]} for n in names]
            model = self.model_for(Task.WORLD)
            made = readable(
                f"合写{label}",
                lambda: build.write(model, background, wanted, asked, known=list(here), powers=powers),
            )
            return made.model_copy(update={"kinds": own_kinds})

        systems, source = [], plan["rows"].get(POWERS, {}).get("from")  # 选的几份都没有力量体系时没有这一行
        if source:
            systems = write([], powers=True).systems if source == BOTH else templates[source].systems
        both = [kind for kind, row in rows.items() if row["from"] == BOTH]
        for start in range(0, len(both), _AT_ONCE):
            batch = both[start : start + _AT_ONCE]
            parts |= dict.fromkeys(batch, write(batch, powers=False))
        already = source != BOTH and {x["name"] for x in systems} == {x["name"] for x in now.systems}
        return parts, None if already or not source else systems

    def _check(self, job: Job, background: str, now: Sheet, refs: list[str], hints: list[str]) -> list[dict]:
        job.progress("检查有没有对不上的地方")
        changed = [{"ref": ref} for ref in refs]
        model = self.model_for(Task.WORLD)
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
            raise InvalidInput("现在没有融合方案")
        return plan

    def _change(self, novel_id: str, turn: Turn | None, change: Callable[[dict], dict | None]) -> dict:
        self.jobs.ensure_free(novel_id, novel_id)
        plan = change(self._read(novel_id))
        with during(turn), novels.session(self.root, novel_id) as s:
            novels.get_book(s, novel_id).blend_plan = plan
        return self.look(novel_id)


class _OnlyRehearsal(Exception):
    pass


def _renamed(found: list[dict], refs: dict[str, str]) -> list[dict]:
    """打架是照试铺的那一遍查的，换成真铺进去的引用。"""
    text = json.dumps(found, ensure_ascii=False)
    for old, new in refs.items():
        text = text.replace(old, new)
    return json.loads(text)


def _offering(templates: dict[str, Template], kind: str) -> list[str]:
    """哪几份模板有这一类。"""
    return [i for i, t in templates.items() if (t.systems if kind == POWERS else t.entries.get(kind))]


# ---- 想方案 ----


def think(model: BaseChatModel, background: str, templates: dict[str, Template], plan: dict) -> dict:
    """方案里由 AI 写的那几格 {world, rows, gives, clashes}。作者改过的来源照他的。"""
    numbers = {f"t{n}": template_id for n, template_id in enumerate(templates, 1)}
    listed = {
        kind: _offering(templates, kind)
        for kind in [*dict.fromkeys(k for t in templates.values() for k in t.entries), POWERS]
    }
    listed = {kind: ids for kind, ids in listed.items() if ids}
    his = {kind: row["from"] for kind, row in plan["rows"].items() if row["by"] == "author"}

    def parse(reply: str) -> dict:
        got = validate(_Plan, extract_json(reply), "融合方案")
        if missing := [kind for kind in listed if kind not in got.rows]:
            raise AgentOutputError(f"rows 里缺这几类：{'、'.join(missing)}")
        rows = {}
        for kind, offering in listed.items():
            row = got.rows[kind]
            source = his.get(kind) or (BOTH if row.source == _BOTH_SAID else numbers.get(row.source, ""))
            if source not in {BOTH, *offering}:
                raise AgentOutputError(f"{kind} 的 from 只能写：{'、'.join([*_named(numbers, offering), _BOTH_SAID])}")
            if source == BOTH and not row.what:
                raise AgentOutputError(f"{kind} 是合写的，what 要写出大概的样子")
            rows[kind] = {"from": source, "what": row.what, "by": "author" if kind in his else "ai"}
        gives = {numbers[no]: text for no, text in got.gives.items() if no in numbers and text}
        if silent := [no for no, i in numbers.items() if i in plan["aux"] and i not in gives]:
            raise AgentOutputError(f"gives 里缺：{'、'.join(silent)}")
        return {"world": got.world, "rows": rows, "gives": gives, "clashes": [x for x in got.clashes if x]}

    rows = []
    for kind, offering in listed.items():
        fixed = "" if kind not in his else f"。作者定了：{(_named(numbers, [his[kind]]) or [_BOTH_SAID])[0]}"
        rows.append(f"- {kind}：{'、'.join(_named(numbers, offering))} 里有{fixed}")
    parts = [
        background,
        "## 他要的样子\n" + ("\n".join(f"- {x}" for x in plan["words"]) or "没有另外说"),
        *(["## 上一份方案\n" + plan["world"] + "\n他看完又补了话，照最后一句调整。"] if plan["world"] else []),
        "## 各类\n" + "\n".join(rows),
        *(
            f"## {no} · {'主' if i == plan['main'] else '辅'}模板「{templates[i].name}」\n{_whole(templates[i])}"
            for no, i in numbers.items()
        ),
    ]
    return ask(model, "blend_plan", "\n\n".join(parts), parse, format_retries=1, block=build.BLOCK)


def _named(numbers: dict[str, str], template_ids: list[str]) -> list[str]:
    return [no for no, i in numbers.items() if i in template_ids]


# ---- 模板写成给模型看的文字 ----


def _whole(template: Template) -> str:
    return "\n\n".join([template.one, *(_section(template, kind) for kind in [*template.entries, POWERS])])


def _section(template: Template, kind: str) -> str:
    """模板里的一类。"""
    if kind == POWERS:
        rows = [setting_text.whole({"ref": "system:", **x}) for x in library.bare_systems(template.systems)]
    else:
        rows = [f"{e.name}：{e.intro}{'；'.join(e.rules)}" for e in template.entries.get(kind, [])]
    return f"【{kind}】\n" + "\n".join(rows)


def _wanted(
    plan: dict, templates: dict[str, Template], names: list[str], here: dict[str, str], systems: list[dict] | None
) -> str:
    """这几类要合写成什么样。"""
    parts = [plan["world"], *(f"作者说：{x}" for x in plan["words"])]
    parts += [f"「{n}」写成：{plan['rows'][n]['what'] or '两边合在一起'}" for n in names]
    parts += [f"「{t.name}」原来的写法：\n" + "\n".join(_section(t, n) for n in names) for t in templates.values()]
    parts.append("书里别的条目，照着它们写，links 可以连到它们：\n" + "\n".join(f"- {n}：{x}" for n, x in here.items()))
    if systems:
        shown = [setting_text.whole({"ref": "system:", **x}) for x in library.bare_systems(systems)]
        parts.append("这个世界的力量体系：\n" + "\n".join(shown))
    return "\n\n".join(parts)
