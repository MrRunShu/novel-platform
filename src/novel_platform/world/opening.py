"""一步步走完新开书：该问作者的开表单，该交给模型的在后台跑，走到要等作者的地方停下。

每一步做完就落库（opening_steps），下一步由 steps.next_step 从落库的结果算出来，所以停止、出错、软件重启以后，
resume 都从没做完的那一步接着走；一步做到一半的什么都不留。
每件活写进书里的算一次单独的改动，能逐件撤；走到哪一步的记录不在里面，撤了不会倒回去重做。退回作者的那句话则一起退。
"""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.errors import InvalidInput
from novel_platform.jobs import Job, Jobs
from novel_platform.llm.models import Task
from novel_platform.storage import author_notes, book_style, changes, forms, kinds, novels, opening_steps
from novel_platform.storage.models import Book as BookRow
from novel_platform.storage.models import Character, Entry
from novel_platform.userskills.book import BookSkills
from novel_platform.world import build, hero, library, sheet, steps
from novel_platform.world.running import readable
from novel_platform.world.sheet import flat
from novel_platform.world.steps import BASE, CONFIRMS, QUESTIONS, STEPS, WORKS, Book

KIND = "opening"
_LABEL = "开书"
_MANNER = "manner"  # opening_steps 里不是一步的那一行：{mode 问法, left 连着让 AI 填的几格, offered 提过一次都交给 AI}
_NOT_STARTED = "还没有开始开书"


class Opening:
    """model_for(书, 任务) 取模型：读作者的话用 CHAT，想和写用 WORLD，筛点子用 REVIEW。skills 是每本书带着的 Skill，动笔的几步带上。

    每个函数都返回 look 的结果。
    """

    def __init__(
        self, root: Path, jobs: Jobs, model_for: Callable[[str, Task], BaseChatModel], skills: BookSkills
    ) -> None:
        self.root, self.jobs, self.model_for, self.skills = root, jobs, model_for, skills

    def look(self, novel_id: str) -> dict:
        """现在到哪了 {fresh, step, question, about, job, report, hand_over}。
        fresh：没开始，书里也还没有设定。step：没开始是 None；全走完是空串，这时出「写第一张故事卡？」和 report 里的交代。
        question：正等着作者的表单，形状同 asking.look（刚说完话、刚答完时带着 heard）；没有是 None。
        about：答这一问该去看哪里（引用，见 steps.about），没有可看的是空串。
        job：最近一次后台的活（jobs 的一行）；没在问、它又不在跑，就是停了或出错了，用 resume 接着。
        hand_over：他连着两格都说随便，该问一句「后面都交给 AI 吗？」；只在那一次的返回里是真的。"""
        with novels.session(self.root, novel_id) as s:
            done, waiting = self._progress(s)
            started = bool(opening_steps.read(s))
            fresh = not started and not any(s.scalar(select(m.id).limit(1)) for m in (Entry, Character))
            style = [{"title": book_style.TITLES[k], "value": v} for k, v in book_style.read(s, novel_id).items()]
        rows = [row for row in self.jobs.snapshot(novel_id)["jobs"] if row["kind"] == KIND]
        return {
            "fresh": fresh,
            "step": steps.next_step(done) if started else None,
            "question": waiting and waiting["form"],
            "about": steps.about(done, waiting["key"], waiting["form"]["question"]) if waiting else "",
            "job": rows[-1] if rows else None,
            "report": {**steps.report(done), "style": style},
            "hand_over": False,
        }

    def template(self, novel_id: str) -> dict | None:
        """这本书照哪份模板建 {id, name, why 软件替他选的理由, laid 设定写进书里没有}；没用模板是 None。"""
        with novels.session(self.root, novel_id) as s:
            main, base = novels.get_book(s, novel_id).world_template, opening_steps.read(s).get(BASE, {})
        kind, _, picked = base.get("choice", "").partition(":")
        template_id = picked if kind == "t" else main
        name = next((t.name for t in library.templates(self.root) if t.id == template_id), "") if template_id else ""
        return (
            {"id": template_id, "name": name, "why": base.get("why", ""), "laid": template_id == main} if name else None
        )

    def early_mix(self, novel_id: str) -> dict[str, str]:
        """选了模板、还没写进书时，他先挑好的几类，见 steps.early_mix。"""
        return steps.early_mix(self._read(novel_id)[0])

    # ---- 作者做的 ----

    def start(self, novel_id: str, words: str = "", *, mode: str = "ask") -> dict:
        """开始。words 是作者的第一句话，说了流派就不再问；mode 同 asking：ask 照常问、key 只问关键处、auto 完全不问。"""
        words = "" if asking.says_nothing(words) else flat(words)
        with novels.session(self.root, novel_id) as s:
            if opening_steps.read(s):
                raise InvalidInput("这本书已经开始了")
            # 完全不问也先把他这句话读完再切，不然流派还没听到就被定了
            opening_steps.put(s, _MANNER, {"mode": "ask" if mode == "auto" else mode, "left": [], "offered": False})
            self._ask_base(s, "")
            if words:
                author_notes.add(s, author_notes.FIRST, words)
        heard = self._hear(novel_id, words, "") if words else None
        now = self.set_mode(novel_id, mode)
        return {**now, "question": heard} if heard else now

    def said(self, novel_id: str, text: str, *, last_reply: str = "") -> dict:
        """作者打了一句话。只在 look 里有 question 时用；没有的时候是普通聊天。
        他改了以前答过的，就照新的重做后面的；在确认卡上说要改什么，就改完再请他确认。"""
        if self._emptied(novel_id):
            return self.resume(novel_id)
        text, key = flat(text), self._waiting(novel_id)["key"]
        heard = self._hear(novel_id, text, last_reply)
        if heard["heard"]["revised"]:
            self._revise_all(novel_id, heard["heard"]["revised"])
        if heard["heard"]["unsaid"]:
            self._unsay(novel_id)
        with novels.session(self.root, novel_id) as s:
            told = any(heard["heard"][x] for x in ("works", "notes", "halves"))
            if key in CONFIRMS and heard["move"] != "done" and told and not heard["heard"]["revised"]:
                form = asking.offer(s, heard["form_id"], {})  # 只说了半句的，把卡重新摆好才能替他答上
                done = asking.answer(s, form["form_id"], form["question"]["ask_id"], text=text)
                heard = {**done, "heard": {**heard["heard"], "works": []}}  # 这件活开书自己做，聊天不用再做
            slots = {x["key"]: x for x in heard["slots"]}
            confirmed = key in CONFIRMS and any(slots[k]["choice"] == steps.YES.id for k in heard["heard"]["filled"])
        hand_over = self._count_left(novel_id, key, heard)
        self._go(novel_id)
        return {**self.look(novel_id), "question": {**heard, "confirmed": confirmed}, "hand_over": hand_over}

    def changed_mind(self, novel_id: str, text: str, *, last_reply: str = "") -> dict | None:
        """没有问题在等他的时候（活正在干、停着、出错了）他说了一句。听出他要改以前答过的，就停下手里那件、照新的重做；
        他顺带说的不要什么、想要什么也记下。返回形状同 said 的 heard。开书都走完了是 None，什么都不看。"""
        done, waiting = self._read(novel_id)
        if not steps.next_step(done):
            return None
        with novels.session(self.root, novel_id) as s:
            answered = _answered(s, but=waiting["key"] if waiting else "")
        model = self.model_for(novel_id, Task.CHAT)
        heard = asking.changed_mind(self.root, novel_id, answered, flat(text), model, last_reply=last_reply)
        if heard["revised"]:
            self._revise_all(novel_id, heard["revised"])
        if heard["unsaid"]:
            self._unsay(novel_id)
        if heard["revised"] or heard["unsaid"]:
            self.resume(novel_id)
        return heard

    def answer(self, novel_id: str, ask_id: str, **reply) -> dict:
        """作者在问题卡上答。reply 是 option、text、leave 里的一样，见 asking.answer。"""
        if self._emptied(novel_id):
            return self.resume(novel_id)
        waiting = self._waiting(novel_id)
        if "text" in reply:
            reply["text"] = flat(reply["text"])
        with novels.session(self.root, novel_id) as s:
            heard = asking.answer(s, waiting["form_id"], ask_id, **reply)
        hand_over = self._count_left(novel_id, waiting["key"], heard)
        return {**self.resume(novel_id), "hand_over": hand_over}

    def revise(self, novel_id: str, slot: str, *, option: str = "", text: str = "") -> dict:
        """作者回头改以前答过的一格（slot 是那一格的 key），写正文以前都行；后面跟着它的都重做，别的答案不重问。"""
        text = flat(text)
        self._revise_all(novel_id, [{"kind": "change", "slot": slot, "value": text, "words": text, "choice": option}])
        return self.resume(novel_id)

    def use(self, novel_id: str, template_id: str) -> dict:
        """作者在蓝本里直接点了「使用」：世界的底子就是它，接着问它自带的问题。已经铺过一份的用 replace。"""
        template = library.get(self.root, template_id)
        self.jobs.ensure_free(novel_id, novel_id)
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            if "build" in self._progress(s)[0] and sheet.refs_by_name(s):
                raise InvalidInput("这本书的世界已经定了。要换成这一份，请先看会换掉什么，再确认")
            opening_steps.clear(s, STEPS)
            self._settle_base(s, f"t:{template.id}", template.name)
        return self.resume(novel_id)

    def unuse(self, novel_id: str) -> dict:
        """选了模板、还没写进书，他说不要了：回到没选的样子。开头打字说过想写什么的，重新问写哪一种。"""
        self.jobs.ensure_free(novel_id, novel_id)
        used = self.template(novel_id)
        if not used or used["laid"]:
            raise InvalidInput("现在没有可以取消的模板")
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            opening_steps.clear(s, (*STEPS, steps.EARLY_MIX))
            if author_notes.alive(s, author_notes.FIRST):
                self._ask_base(s, "")
            else:
                opening_steps.clear(s, (_MANNER,))
        return self.look(novel_id)

    def mix_early(self, novel_id: str, template_id: str, kind_ids: list[str]) -> bool:
        """模板选好了、还没写进书，他先挑了几类用别的模板的：记下来，铺的时候照着用。已经写进书的什么都不做，返回 False。"""
        used = self.template(novel_id)
        if not used or used["laid"]:
            return False
        other = library.get(self.root, template_id)
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
            names = {k["id"]: k["name"] for k in kinds.list_kinds(s)} | {build.POWERS: ""}
            if any(
                x not in names or not (other.entries.get(names[x]) if names[x] else other.systems) for x in kind_ids
            ):
                raise InvalidInput(f"「{other.name}」里没有这几类")
            parts = steps.early_mix(self._progress(s)[0]) | dict.fromkeys(kind_ids, template_id)
            parts = {part: i for part, i in parts.items() if i != used["id"]}
            opening_steps.put(s, steps.EARLY_MIX, {"main": used["id"], "parts": parts})
        return True

    def replace(self, novel_id: str, template_id: str) -> dict:
        """整份换成另一份模板，算一次改动。先给作者看 build.would_replace：会拿走什么、留下什么，他点了再调。
        换完停着，不抢着往下走；作者说接着，调 resume，他定过的特化会改进新的世界，再查一遍、确认一遍。
        返回里多一个 change_id。"""
        template = library.get(self.root, template_id)
        self.jobs.ensure_free(novel_id, novel_id)
        with (
            novels.session_with_files(self.root, novel_id),
            changes.recording(self.root, novel_id, who="ai", summary=f"世界换成了「{template.name}」") as change,
        ):
            build.replace_all(self.root, novel_id, template_id)
            with novels.session(self.root, novel_id) as s:
                novels.get_book(s, novel_id).world_clashes = []
                self.world_made(s, template.name, choice=f"t:{template.id}")
        return {**self.look(novel_id), "change_id": change.id}

    def world_made(self, s: Session, name: str, *, choice: str = "", unless: str = "") -> None:
        """世界已经由别处（融合、一类一类挑、整份换）铺好了：底子就这么定，到铺好为止都算走过，没问完的表单作废。
        他定过的特化留着，等着改进新的世界。unless 是哪一步已经走过就不用管了。"""
        done, _ = self._progress(s)
        if unless in done:
            return
        self._redo(s, done, set(steps.UP_TO_BUILD) | steps.redo_after_base(done))
        self._settle_base(s, choice, name)
        for key in ("branch", "five"):
            opening_steps.put(s, key, {})
        opening_steps.put(s, "build", {"template": name})

    def reask(self, novel_id: str, slot: str) -> dict:
        """作者要重选以前答过的一格：回到那一问，后面跟着它的都撤掉重来。"""
        self._revise_all(novel_id, [{"kind": "his", "slot": slot, "words": ""}])
        return self.resume(novel_id)

    def set_mode(self, novel_id: str, mode: str) -> dict:
        """中途换问法。作者已经答过的不动。"""
        with novels.session(self.root, novel_id) as s:
            manner = _manner(s)
            _, waiting = self._progress(s)
            if waiting:
                asking.adjust(s, waiting["form_id"], mode=mode)
            opening_steps.put(s, _MANNER, {**manner, "mode": mode})
        return self.resume(novel_id)

    def stop(self, novel_id: str) -> dict:
        """停下：在跑的活叫停，正问着的问题先收起来。"""
        holder = self.jobs.holder(novel_id, novel_id)
        if holder:
            self.jobs.stop(novel_id, holder["id"])
        else:
            self._pause(novel_id, True)
        return self.look(novel_id)

    def resume(self, novel_id: str) -> dict:
        """从停下、出错、中断的地方接着走。铺好的底子被他整个撤掉了，就回到第一问；主角被撤掉了，就重写。"""
        with novels.session(self.root, novel_id) as s:
            _manner(s)
        if self._emptied(novel_id) and not self.jobs.holder(novel_id, novel_id):
            with novels.session(self.root, novel_id) as s:
                opening_steps.clear(s, STEPS)
                self._ask_base(s, "")
        self._pause(novel_id, False)
        self._go(novel_id)
        return self.look(novel_id)

    # ---- 往下走 ----

    def _go(self, novel_id: str) -> None:
        with novels.session(self.root, novel_id) as s:
            done, _ = self._progress(s)
            if "hero" in done and hero.find(s, done["hero"]) is None:
                self._redo(s, done, set(steps.HERO))
        done, waiting = self._read(novel_id)
        if not steps.next_step(done) or _needs_author(waiting) or self.jobs.holder(novel_id, novel_id):
            return
        self.jobs.start(novel_id, novel_id, KIND, _LABEL, self._run)

    def _run(self, job: Job) -> None:
        while True:
            job.check()
            done, waiting = self._read(job.novel_id)
            key = steps.next_step(done)
            if not key or _needs_author(waiting):
                return
            with novels.session(self.root, job.novel_id) as s:
                mode = _manner(s)["mode"]
            book = Book(self.root, job.novel_id, partial(self.model_for, job.novel_id), done, self.skills, mode)
            if waiting:
                self._suggest(job, book, waiting["key"], waiting["form"])
            elif key == BASE:
                self._decide_base(job, book)
            elif key in QUESTIONS:
                self._ask(job, book, key)
            else:
                self._work(job, book, key)

    def _ask_base(self, s: Session, group: str) -> None:
        """问写什么样的世界；group 是已经说定的大类，这回问是里面的哪一种。"""
        slot = steps.base_slot(self.root, group)
        form = self._open(s, BASE, steps.BASE_ABOUT, [slot], _manner(s)["mode"])
        opening_steps.put(s, BASE, {"form_id": form["form_id"], "group": group})

    def _open(self, s: Session, key: str, about: str, slots: list, mode: str) -> dict:
        """开一张表单。撤销会把步骤退回去，那之后开的表单没人认领了，先清掉，不然同名的开不了、「待处理」里也多一张。"""
        known = {row.get("form_id") for row in opening_steps.read(s).values()}
        for old in forms.unfinished(s):
            if old.name.startswith(f"{_LABEL}·") and old.id not in known:
                s.delete(old)
        s.flush()
        return asking.open_form(s, f"{_LABEL}·{key}", about, slots, mode=mode)

    def _decide_base(self, job: Job, book: Book) -> None:
        """作者答完了：弄清他要的是哪一份；只说了大类、里面又不止一份的，再问一次是哪一种。"""
        with book.session() as s:
            row = opening_steps.read(s)[BASE]
            slot = asking.look(s, row["form_id"])["slots"][0]
        job.progress("找合适的世界模板")
        found = readable("找模板", lambda: steps.decide_base(book, slot, row["group"]))
        with job.saving(), book.session() as s:
            if "group" in found:
                self._ask_base(s, found["group"])
            else:
                opening_steps.put(s, BASE, {**found, "form_id": row["form_id"]})

    def _ask(self, job: Job, book: Book, key: str) -> None:
        question = QUESTIONS[key]
        slots = question.slots(book)
        if not slots:
            with job.saving(), book.session() as s:
                opening_steps.put(s, key, {})
            return
        words = book.said() if question.may_have_said else ""
        with job.saving(), book.session() as s:
            # 他以前说过话，就先照常问的样子开，把说过的填上再换成他要的问法：不然完全不问时，AI 会抢在前面填
            mode = "ask" if words else book.mode
            form = self._open(s, key, question.about, slots, mode)
            opening_steps.put(s, key, {"form_id": form["form_id"]})
        if words:
            job.progress("看他说过没有")
            asking.recall(self.root, book.novel_id, form["form_id"], words, book.model_for(Task.CHAT))
            with job.saving(), book.session() as s:
                if asking.look(s, form["form_id"])["move"] != "done":
                    asking.adjust(s, form["form_id"], mode=book.mode)

    def _suggest(self, job: Job, book: Book, key: str, form: dict) -> None:
        if key == BASE:  # 大类就这么多，没有「另想几个」可给：重新摆出来，请他直接说想写什么
            with job.saving(), book.session() as s:
                asking.offer(s, form["form_id"], {})
            return
        if key in CONFIRMS:  # 整套都不要，没有「另想几个」可给：先留着，往下走
            with job.saving(), book.session() as s:
                now = asking.offer(s, form["form_id"], {})
                asking.answer(s, form["form_id"], now["question"]["ask_id"], option=steps.LATER.id)
            return
        job.progress("想几个选项")
        options = readable("想几个选项", lambda: steps.suggest(book, key, form["need"]))
        with job.saving(), book.session() as s:
            asking.offer(s, form["form_id"], options)
            if key in ("twist", "title"):  # 这两件摆着的是前一步想的，另想的也记在那一步上
                steps.note_skills(s, {"twist": "ideas", "title": "titles"}[key], book.used)

    def _work(self, job: Job, book: Book, key: str) -> None:
        work = WORKS[key]
        job.progress(work.label)
        save = readable(work.label, lambda: work.run(book))
        with job.saving():
            recording = changes.recording(self.root, job.novel_id, who="ai", summary=work.summary)
            with recording as change, book.session() as s:
                result = save(s)
            result |= {"change_id": change.id} if result else {}
            with book.session() as s:
                again = result.pop("again", ())  # 这几步要重走，这一步也就不算走过
                opening_steps.clear(s, again)
                for each, value in {key: result, **result.pop("also", {})}.items():
                    if each not in again and not (again and each == key):
                        opening_steps.put(s, each, value)
                steps.note_skills(s, work.noted_in or key, book.used)

    # ---- 改主意 ----

    def _revise_all(self, novel_id: str, parts: list[dict]) -> None:
        """正在做的先停下，再一样样改。parts 的形状同 asking 的 heard.revised。"""
        self._halt(novel_id)
        with novels.session_with_files(self.root, novel_id) as (s, _):
            for part in parts:
                self._revise(s, novel_id, part)

    def _halt(self, novel_id: str) -> None:
        """要重做：写过正文的不让，正在做的先停下。"""
        with novels.session(self.root, novel_id) as s:
            sheet.refuse_if_written(s)
        holder = self.jobs.holder(novel_id, novel_id)
        if holder and holder["kind"] == KIND:
            self.jobs.stop_and_wait(novel_id, novel_id)
        self.jobs.ensure_free(novel_id, novel_id)

    def _unsay(self, novel_id: str) -> None:
        """他收回了前面的一句话（那句已经不在他的话里了）：照它改进世界的拿出来，照剩下的重改一遍，正问着的也跟着没了。"""
        self._halt(novel_id)
        with novels.session_with_files(self.root, novel_id) as (s, _):
            done, waiting = self._progress(s)
            if "rewrite" not in done:
                return
            redo = steps.redo_after("twist", done)
            self._take_rework_back(s, novel_id, done, redo)
            stale = {waiting["key"]} if waiting and STEPS.index(waiting["key"]) > STEPS.index("rewrite") else set()
            self._redo(s, done, redo | stale)

    def _take_rework_back(self, s: Session, novel_id: str, done: dict[str, dict], redo: set[str]) -> None:
        """把特化和他「想要」的改进世界时写的拿出来，等着重改。"""
        changes.take_back(self.root, novel_id, steps.brought_by_twist(done), summary="拿掉了原来那个点子带来的设定")
        # 他点过头的还在，要问一声留不留
        added = [x["ref"] for x in done.get("rewrite", {}).get("changed", []) if not x["was"]]
        opening_steps.put(s, steps.OLD_TWIST, {"refs": [*done.get(steps.OLD_TWIST, {}).get("refs", []), *added]})
        if done[BASE]["choice"].startswith("t:"):  # 用模板的，「想要」都是这一步改进去的，拿出来了就要再改一次
            opening_steps.clear(s, {steps.WISHES})
        if "hero" in done and "hero" not in redo:
            opening_steps.put(s, "hero", {**done["hero"], "kept": True})

    def _revise(self, s: Session, novel_id: str, part: dict) -> None:
        """以前答过的一格改掉，跟着它的都重做。kind 是 change 就换成新的；reject 他嫌定的不好、his 他不要 AI 替他定，都是清空重新问。"""
        slot, words = part["slot"], part["words"]
        rows = opening_steps.read(s)
        forms = ((key, rows[key]["form_id"]) for key in steps.CAN_CHANGE if rows.get(key, {}).get("form_id"))
        looked = ((key, asking.look(s, form_id)) for key, form_id in forms)
        key, form = next(((k, f) for k, f in looked if any(x["key"] == slot for x in f["slots"])), (None, None))
        if form is None:
            raise InvalidInput("找不到以前答过的这一格")
        old = next(x for x in form["slots"] if x["key"] == slot)
        if part["kind"] == "change":
            asking.change(s, form["form_id"], slot, value=part["value"], words=words, choice=part["choice"])
        else:
            asking.reopen(s, form["form_id"], slot, refused=part["kind"] == "reject")
        done, waiting = self._progress(s)
        if key == "title" and novels.get_book(s, novel_id).title == steps.as_title(old["value"]):
            novels.get_book(s, novel_id).title = ""
        redo = steps.redo_after(key, done)
        if key == "twist":
            self._take_rework_back(s, novel_id, done, redo)
        # 后面正问着的，是照旧答案问的
        stale = {waiting["key"]} if waiting and STEPS.index(waiting["key"]) > STEPS.index(key) else set()
        self._redo(s, done, redo | stale)
        if key == BASE:
            opening_steps.put(s, BASE, {"form_id": form["form_id"], "group": ""})

    def _redo(self, s: Session, done: dict[str, dict], keys: set[str]) -> None:
        """这几步当没走过。要重写的主角记下上一次写成什么样；书名是从给的几个里挑的就重想，他自己起的不动。"""
        if "hero" in keys and "hero" in done:
            opening_steps.put(s, steps.HERO_BEFORE, done["hero"])
        book = s.scalar(select(BookRow))
        if "titles" in keys and book.title in [x["text"] for x in done.get("titles", {}).get("options", [])]:
            book.title = ""
        opening_steps.clear(s, keys)

    # ---- 小件 ----

    def _settle_base(self, s: Session, choice: str, name: str) -> None:
        if _MANNER not in opening_steps.read(s):
            opening_steps.put(s, _MANNER, {"mode": "ask", "left": [], "offered": False})
        opening_steps.put(s, BASE, {"choice": choice, "value": name, "by": "author"})

    def _read(self, novel_id: str) -> tuple[dict[str, dict], dict | None]:
        """(走过的每一步的结果, 还没问完的那一步 {key, form_id, form})。"""
        with novels.session(self.root, novel_id) as s:
            return self._progress(s)

    def _progress(self, s: Session) -> tuple[dict[str, dict], dict | None]:
        done, waiting = {}, None
        for key, result in opening_steps.read(s).items():
            if key not in STEPS or "form_id" not in result or "choice" in result:
                done[key] = result
                continue
            form = asking.look(s, result["form_id"])
            if form["move"] != "done":
                waiting = {"key": key, "form_id": form["form_id"], "form": form}
            elif key != BASE:  # 底子还要弄清他要的是哪一份，才算走过
                done[key] = {x["key"]: x for x in form["slots"]}
        return done, waiting

    def _waiting(self, novel_id: str) -> dict:
        _, waiting = self._read(novel_id)
        if waiting is None:
            raise InvalidInput("现在没有要回答的问题")
        return waiting

    def _emptied(self, novel_id: str) -> bool:
        """底子铺过，可是书里一条设定都没有了：是他撤掉的。"""
        with novels.session(self.root, novel_id) as s:
            return "build" in opening_steps.read(s) and not sheet.refs_by_name(s)

    def _hear(self, novel_id: str, text: str, last_reply: str) -> dict:
        waiting = self._waiting(novel_id)
        with novels.session(self.root, novel_id) as s:
            earlier = _answered(s, but=waiting["key"])
        return asking.said(
            self.root,
            novel_id,
            waiting["form_id"],
            text,
            self.model_for(novel_id, Task.CHAT),
            last_reply=last_reply,
            earlier=earlier,
        )

    def _count_left(self, novel_id: str, step: str, heard: dict) -> bool:
        """记下他连着几格说了随便，和他说的「后面都你来」。返回这一次该不该问要不要都交给 AI。"""
        with novels.session(self.root, novel_id) as s:
            manner = _manner(s)
            left = [f"{step}.{key}" for key in heard["heard"]["left"]]
            left = list(dict.fromkeys([*manner["left"], *left])) if left else []
            offer = len(left) >= 2 and not manner["offered"] and heard["mode"] != "auto"
            manner = {"mode": heard["mode"], "left": left, "offered": manner["offered"] or offer}
            opening_steps.put(s, _MANNER, manner)
        return offer

    def _pause(self, novel_id: str, paused: bool) -> None:
        _, waiting = self._read(novel_id)
        if waiting and waiting["form"]["paused"] != paused:
            with novels.session(self.root, novel_id) as s:
                asking.adjust(s, waiting["form_id"], paused=paused)


def _manner(s: Session) -> dict:
    found = opening_steps.read(s).get(_MANNER)
    if found is None:
        raise InvalidInput(_NOT_STARTED)
    return found


def _answered(s: Session, *, but: str) -> list[str]:
    """他答过、还能改主意的那几张表单，按问的先后；but 是正问着的那一步，不算。"""
    rows = opening_steps.read(s)
    return [i for key in steps.CAN_CHANGE if key != but and (i := rows.get(key, {}).get("form_id"))]


def _needs_author(waiting: dict | None) -> bool:
    return bool(waiting) and (waiting["form"]["paused"] or waiting["form"]["move"] != "suggest")
