"""一张卡的路线图读出来是什么样，和从它现算的东西：手里有什么、谁知道什么、哪几步受影响、一章要用哪些设定。

别的模块从 route 用这里的函数。Route 读出来就不再碰库，算什么都不写回去。
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha1
from types import SimpleNamespace

from sqlalchemy import literal, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    cardstore,
    chapterstore,
    ids,
    mdsections,
    route_cells,
    route_order,
    seeds,
    setting_changes,
    setting_view,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import (
    Card,
    Chapter,
    Character,
    Entry,
    PersonItem,
    SettingChange,
    Stage,
    Step,
    StepChange,
    StepChapter,
    StepLine,
    StepUse,
)
from novel_platform.storage.timeline import Timeline, before_card

HOLD = "hold:"
_CONTENT = tuple(setting_changes.ItemContent.model_fields)
_MIN_NAME = 2  # 一个字的名字在章纲里太容易误中


def hold_ref(who: str, column: str, name: str) -> str:
    """手里的一样东西：谁（"person:<id>" 或名字）、哪一栏、叫什么（关系是对谁的引用）。按名字认，不按是哪一步得来的认：
    那一步重推以后又得到同样的东西，后面用着它的步不用改。"""
    return f"{HOLD}{who}/{column}/{name}"


# ---- 读出来的图 ----


@dataclass(frozen=True)
class Route:
    """一张卡的路线图。stages、steps、chapters 按先后，每项是字典；n 从 1 起。

    stages   route_cells.StageCells 的几格，加 id、n、describe_dirty、unconfirmed、touched。没有步的是只写了梗概的
    steps    route_cells.StepCells 的几格，加 id、n、stage_id、registered、touched、chapter_ids；
             uses 用到的 [{ref, name, pending}]；leans 比 uses 多出这一步才得到的，只给 affected 用；new 这一步带出来的新设定、新人物 [{ref, name, pending, hinders}]；
             changes [{ref, who, column, name, to, unit, chapter_id, 加 setting_changes.ItemContent 的几格}]；
             plants、closes、recalls 这一步埋下的、收了的、提到的伏笔 [{id, what}]；relations 还碰上了哪几条线 [{kind, line_id}]
    chapters [{id, no, title, story, status, source, out_of_date, touched, ends_stage 写完它这个阶段就完了,
             people 正文里出场的 [{ref, name}], stage_id, step_ids}]。没有步的章跟着前一章；
             no 是全书第几章，0＝还不能给号：没写的章，前面有阶段还没有章；或这张卡还没算进书里
    """

    card_id: str
    stages: list[dict]
    steps: list[dict]
    chapters: list[dict]
    # 算东西用的，页面不要
    # 这张卡开头以前的变化 {hold 引用: [按先后的几次]}：各人手里的，和谁知道什么。只有 read 算它
    start: dict[str, list[dict]] | None
    settings: dict[str, dict]  # {引用: {name, state, hinders, from_step, elsewhere, kind_id 设定才有}}
    later: frozenset[str] = frozenset()  # 排在这张卡后面的卡的步带出来的设定（引用）
    added: tuple[str, ...] = ()  # 作者手加的相关设定（引用）

    def step(self, step_id: str) -> dict:
        found = next((x for x in self.steps if x["id"] == step_id), None)
        if found is None:
            raise NotFound("找不到这一步")
        return found

    def following(self, step_id: str) -> dict | None:
        """紧跟在它后面的那一步；它是最后一步就是 None。"""
        return next(iter(self.steps[self.step(step_id)["n"] :]), None)

    def steps_in(self, stage_id: str) -> list[dict]:
        return [x for x in self.steps if x["stage_id"] == stage_id]

    def undescribed(self) -> list[dict]:
        """步变过、名称和介绍还没重写的阶段。"""
        return [x for x in self.stages if x["describe_dirty"] and self.steps_in(x["id"])]

    def holdings(self, n: int) -> list[dict]:
        """第 n 步以后（0 是这张卡开头），各人有的东西、状态、关系，和谁知道了什么：
        [{ref, who, who_name, column, name, to, unit, since, value, power, status, amount, good}]。since 是第几步变成这样的。"""
        held = self._held(n)
        out = []
        for ref, changes in held.items():
            if (now := _standing(changes)) is not None:
                last = changes[-1]
                what = {k: last[k] for k in ("who", "column", "name", "to")}
                unit = next((c["unit"] for c in reversed(changes) if c["unit"]), "")
                out.append(
                    {"ref": ref, **what, "who_name": self.name(last["who"]), "unit": unit, "since": last["n"], **now}
                )
        return out

    def affected(self) -> dict[str, list[str]]:
        """哪几步受影响、为什么 {步 id: [原因]}：
        - 它接着的前一步变了（只差标点、空白不算）；
        - 明写着要用的东西没有了、数目或样子变了；
        - 它花掉、用没了的东西没有了，或不够了（还够就不算）；
        - 它这时才得到、才知道的，前面早就有了。
        设定和人物只看有没有出现过。它们的内容改了（例：一条能力规则改了）不在这里标，由整图审核去看；
        重推以后同一件事换了叫法，这里会当成没有了。"""
        out = {}
        held = self._held(0)
        for step in self.steps:
            follows, now = self._footing(step, held)
            why = [self._why(x, now[x["ref"]]) for x in step["leans"] if not fits(x, now[x["ref"]])]
            if follows not in step["follows"]:
                previous = self._leading(step)
                changed = previous and f"前一步（第 {previous['n']} 步）和写它时不一样了"
                why.insert(0, changed or "它前面的步没有了")
            if why:
                out[step["id"]] = why
            _take(held, step)
        return out

    def footing(self, step_id: str, leans=None) -> tuple[str, dict]:
        """这一步现在踩在什么上面：(前一步的指纹, {引用: 轮到这一步时是什么样})。leans 不给就是它登记过的那几样。"""
        step = self.step(step_id)
        return self._footing(step if leans is None else {**step, "leans": leans}, self._held(step["n"] - 1))

    def _footing(self, step: dict, held: dict[str, list[dict]]) -> tuple[str, dict]:
        return outcome(self._leading(step)), {x["ref"]: self._state(x, step, held) for x in step["leans"]}

    def _leading(self, step: dict) -> dict | None:
        """这一步接着的那一步。插曲只是挂在章上，后面的步不接着它：多一个、少一个都不算前一步变了。"""
        return next((x for x in reversed(self.steps[: step["n"] - 1]) if not x["aside"]), None)

    def without(self, first_id: str, last_id: str, *, still: list[dict] = ()) -> "Route":
        """拿掉这一段以后的图，不碰库；still 是那里还留着的步。动手之前先看会连累谁：route.without(4, 8).affected()。"""
        first, last = span([x["id"] for x in self.steps], first_id, last_id)
        kept = [{**x, "n": n} for n, x in enumerate([*self.steps[:first], *still, *self.steps[last + 1 :]], 1)]
        return replace(self, steps=kept)

    def needs(self, chapter_id: str) -> list[str]:
        """这一章要用的设定：它的步用到的、带出来的，加章纲里写到名字的、作者手加在卡上的。作者拒绝过的、到这一章还不该露面的不在里面。"""
        chapter = self._chapter(chapter_id)
        refs = self.settings_of(chapter["step_ids"])
        refs += [ref for ref, x in self.settings.items() if _named(x["name"], chapter["story"])]
        refs += self.added
        hidden = {ref for ref, x in self.settings.items() if x["state"] == fields.REJECTED} | set(
            self.withheld(chapter_id)
        )
        return [ref for ref in dict.fromkeys(refs) if ref in self.settings and ref not in hidden]

    def settings_of(self, step_ids: list[str]) -> list[str]:
        """这几步用到的、带出来的设定和人物。"""
        return list(dict.fromkeys(ref for x in step_ids for ref in _settings_in(self.step(x))))

    def withheld(self, chapter_id: str) -> list[str]:
        """到这一章还没露面的设定：这张卡后面的步、后面的卡带出来的。不发给写章。这一章的步后面还有章接着写时，
        它带出来的算没露面；章纲里写到了名字、前面的步用到了，就是该露面了。"""
        at = self.chapters.index(self._chapter(chapter_id))
        so_far = self.chapters[: at + 1]
        until = max((x["n"] for chapter in so_far for x in self._steps_of(chapter)), default=0)
        unfinished = {step_id for chapter in self.chapters[at + 1 :] for step_id in chapter["step_ids"]}
        told = "\n".join(x["story"] for x in so_far)
        seen = set()
        for step in self.steps[:until]:
            fresh = {x["ref"] for x in step["new"]} if step["id"] in unfinished else set()
            seen |= {*_settings_in(step)} - fresh
        fresh = [x["ref"] for step in self.steps for x in step["new"]] + sorted(self.later)
        return [ref for ref in fresh if ref not in seen and not _named(self.name(ref), told)]

    def needed_later(self, step_ids: list[str]) -> list[tuple[str, int, int | None]]:
        """这几步起，后面的步靠着什么才说得通 [(叫什么, 第几步要用, 前面第几步里有)]：那一步以前就得让读者见过。
        这几步以前就有的、人物、那一步自己带出来的不算；前面哪一步都没提到的，最后一个是 None。"""
        first = self.step(step_ids[0])["n"]
        gone = {ref for ref, x in self.settings.items() if x["state"] == fields.REJECTED}
        found, met = {}, {}
        for step in self.steps:
            fresh = {x["ref"] for x in step["new"]}
            for ref in (x["ref"] for x in step["uses"] if x["ref"] not in fresh | gone):
                known = ref.startswith(HOLD) or ref in self.settings
                if (
                    step["n"] > first
                    and known
                    and not ref.startswith(f"{fields.PERSON}:")
                    and met.get(ref, first) >= first
                ):
                    found.setdefault(ref, (self._label(ref), step["n"], met.get(ref)))
            for ref in [*(x["ref"] for x in step["uses"]), *fresh, *(x["ref"] for x in step["changes"])]:
                met.setdefault(ref, step["n"])
        return list(found.values())

    def _chapter(self, chapter_id: str) -> dict:
        found = next((x for x in self.chapters if x["id"] == chapter_id), None)
        if found is None:
            raise NotFound("找不到这一章")
        return found

    def _steps_of(self, chapter: dict) -> list[dict]:
        return [x for x in self.steps if x["id"] in chapter["step_ids"]]

    def _held(self, n: int) -> dict[str, list[dict]]:
        held = {ref: list(things) for ref, things in self.start.items()}
        for step in self.steps[:n]:
            _take(held, step)
        return held

    def _state(self, lean: dict, step: dict, held: dict[str, list[dict]]) -> dict | bool | None:
        """轮到这一步时，它靠着的一样东西是什么样。没有是 None 或 False；不够花的带 short: [要多少, 只有多少]；
        明写要用的是 setting_changes.standing 的几格，看出来的（auto）和设定、人物只说有没有。"""
        if not lean["ref"].startswith(HOLD):
            return self._appeared(lean["ref"], step["n"])
        now = _standing(held.get(lean["ref"], []))
        if now is None:
            return None
        need = -sum(min(c["delta"] or 0, 0) for c in step["changes"] if c["ref"] == lean["ref"])
        short = {"short": [need, max(now["amount"], 0)]} if now["amount"] is not None and now["amount"] < need else {}
        return (short or True) if lean["auto"] else now | short

    def _appeared(self, ref: str, n: int) -> bool:
        """到第 n 步，这条设定、这个人出现过没有。带它出来的那一步换了走向、不再提到它，它就又没出现过了。"""
        found = self.settings.get(ref)
        if found is None or found["state"] == fields.REJECTED:
            return False
        if not found["from_step"] or found["elsewhere"]:
            return True
        origin = next((x for x in self.steps[:n] if x["id"] == found["from_step"]), None)
        return origin is not None and (origin["n"] == n or any(x["ref"] == ref for x in origin["leans"]))

    def _why(self, lean: dict, now: dict | bool | None) -> str:
        what, seen = self._label(lean["ref"]), lean["seen"][-1]
        if not now:
            return f"{what}没有了"
        if isinstance(now, dict) and "short" in now:
            return "{}不够：要 {:g}，只有 {:g}".format(what, *now["short"])
        if not seen:
            return f"{what}前面已经有了"
        return what + _difference(seen, now)

    def name(self, ref: str) -> str:
        """人、设定、手里的东西叫什么。没有人物卡的人，引用就是名字。"""
        if ref.startswith(HOLD):
            _, column, name = _parts(ref)
            return self.name(name) if column == fields.RELATION else name
        if not ref.startswith((f"{fields.PERSON}:", f"{fields.ENTRY}:")):
            return ref
        return self.settings.get(ref, {}).get("name", "已删除的一项")

    def _label(self, ref: str) -> str:
        if not ref.startswith(HOLD):
            return f"「{self.name(ref)}」"
        who, column, _ = _parts(ref)
        if column == fields.RELATION:
            return f"{self.name(who)}和{self.name(ref)}的关系"
        return f"{self.name(who)}{'知道的' if column == route_cells.KNOWS else '的'}「{self.name(ref)}」"


def _named(name: str, text: str) -> bool:
    return len(name) >= _MIN_NAME and name in text


def _parts(ref: str) -> list[str]:
    """hold_ref 拆回 [谁, 哪一栏, 叫什么]。"""
    return ref.removeprefix(HOLD).split("/", 2)


def _take(held: dict[str, list[dict]], step: dict) -> None:
    for change in step["changes"]:
        held.setdefault(change["ref"], []).append({**change, "n": step["n"]})


def _standing(changes: list[dict]) -> dict | None:
    """一样东西一路变下来的样子；没有、已经没了是 None。"""
    now = setting_changes.standing([SimpleNamespace(**c) for c in changes])
    return None if not changes or now.pop("ended") else now


def _settings_in(step: dict) -> list[str]:
    used = [x["ref"] for x in step["uses"] if not x["ref"].startswith(HOLD)]
    return used + [x["ref"] for x in step["new"]]


def fits(lean: dict, now: dict | bool | None) -> bool:
    """靠着的东西现在这样，这一步还说得通：和记下的哪一种一样，或原来就有、现在也有而且够用。"""
    return now in lean["seen"] or (now is True and any(lean["seen"]))


def outcome(step: dict | None) -> str:
    """一步最后怎么样的指纹：下一步是接着它写的。没有前一步是空串。"""
    if step is None:
        return ""
    said = [mdsections.bare(step[k]) for k in ("id", "choice", "done", "result", "situation", "situation_good")]
    return sha1(repr(said).encode()).hexdigest()[:16]


_SHOWN = {"amount": "从 {} 变成 {}", "value": "从「{}」变成「{}」", "status": "从{}变成{}"}


def _difference(seen: dict, now: dict) -> str:
    for cell, say in _SHOWN.items():
        if seen.get(cell) != now.get(cell):
            return say.format(*("没有" if x in (None, "") else x for x in (seen.get(cell), now.get(cell))))
    return "变了"


def span(order: list[str], first_id: str, last_id: str) -> tuple[int, int]:
    """步 id 按先后排的 order 里，这一段头尾的下标。"""
    if first_id not in order or last_id not in order:
        raise NotFound("找不到这一步")
    first, last = order.index(first_id), order.index(last_id)
    if first > last:
        raise InvalidInput("开头的步要排在结尾的步前面")
    return first, last


# ---- 从库里读 ----


def read(s: Session, card_id: str) -> Route:
    """一张卡的完整路线图。要问手里有什么、哪几步受影响才用它：那一样占读图时间的七成。"""
    order = Timeline(s)
    return replace(_look(s, order, card_id), start=_start(s, order, card_id))


def look(s: Session, card_id: str) -> Route:
    """只看阶段、步、章和用到的设定。start 是 None：拿它去问手里有什么会当场报错，不会当成什么都没有。"""
    return _look(s, Timeline(s), card_id)


def _look(s: Session, order: Timeline, card_id: str) -> Route:
    added = tuple(cardstore.card_row(s, card_id).settings)
    found = _load(s, order, [card_id])[card_id]
    return replace(found, later=_from_later_cards(s, order, found), added=added)


def step_numbers(s: Session, card_ids: list[str]) -> dict[str, int]:
    """这几张卡的每一步是第几步 {步 id: n}。"""
    cards = route_order.columns(s, card_ids).values()
    return {step.id: n for [column] in cards for n, step in enumerate(column.steps, 1)}


def _from_later_cards(s: Session, order: Timeline, found: Route) -> frozenset[str]:
    after = order.card_ids[order.card_ids.index(found.card_id) + 1 :]
    steps = set(s.scalars(select(Step.id).where(Step.card_id.in_(after)))) if after else set()
    shown = ((ref, x) for ref, x in found.settings.items() if x["state"] != fields.REJECTED)
    return frozenset(ref for ref, x in shown if x["from_step"] in steps)


def volume_routes(s: Session, volume_id: str) -> list[dict]:
    """一卷里每张卡的图 [{card_id, stages, steps, chapters}]，按卡的先后，只给看。"""
    shown = Card.pending != cardstore.PENDING_REJECTED
    cards = list(s.scalars(select(Card.id).where(Card.volume_id == volume_id, shown).order_by(Card.position)))
    routes = _load(s, Timeline(s), cards)
    return [{k: getattr(routes[c], k) for k in ("card_id", "stages", "steps", "chapters")} for c in cards]


def read_drafts(s: Session, card_id: str) -> dict:
    """AI 展开梗概得来、作者还没采纳的 {stages, steps}；每个阶段的 draft_of 是写梗概的那一张。"""
    if s.scalar(select(Stage.id).where(Stage.card_id == card_id, Stage.draft_of.is_not(None)).limit(1)) is None:
        return {"stages": [], "steps": []}  # 多半没有草稿，不必整张读一遍
    found = _load(s, Timeline(s), [card_id], drafts=True)[card_id]
    return {"stages": found.stages, "steps": found.steps}


def _start(s: Session, order: Timeline, card_id: str) -> dict[str, list[dict]]:
    """这张卡开头以前的变化：写进正文的合成一次，再接上前面各卡推好、还没写成正文的步带来的。"""
    out = {}
    for who, items in setting_view.in_hand(s, order, before_card(card_id)).items():
        for item in items:
            now = {"value": item["value"], "power": item["power"], "delta": item["amount"], "status": item["status"]}
            if not any(now.values()) and item["good"] is None:  # 还没点头的，不算有
                continue
            to = item["to"]["ref"] if "to" in item else None
            column, name = item["column"], item.get("name", "")
            thing = {"who": who, "column": column, "name": name, "to": to, "unit": item.get("unit", ""), "n": 0}
            out[hold_ref(who, column, to or name)] = [{**thing, **now, "good": item["good"], "ended": False}]
    for change in _unwritten(s, order.approved_before(card_id)):
        out.setdefault(change["ref"], []).append({**change, "n": 0})
    return {ref: _countable(changes) for ref, changes in out.items()}


def _countable(changes: list[dict]) -> list[dict]:
    """减到了负数，说明前面有几笔正文没写到、没算进来：还剩多少就是不知道，不写成负数。"""
    left = (_standing(changes) or {}).get("amount") or 0
    return changes if left >= 0 else [{**x, "delta": None} for x in changes]


def _unwritten(s: Session, card_ids: list[str]) -> list[dict]:
    """这几张卡的步带来的、还没算进「写进正文的」的变化，按先后。
    步写成了章，只有还等作者点头的算在这里；点过头的已经在正文那边，正文里没写出来的不算。
    谁知道什么，正文那边还没有按人物记，一律从步里取。"""
    in_cards = Step.card_id.in_(card_ids) & Step.draft_of.is_(None)
    # 只取列，不建对象：一本书写到后面有上千行，每读一次图都要过一遍
    rows = select(*StepChange.__table__.columns, Step.card_id).join(Step, Step.id == StepChange.step_id).where(in_cards)
    rows = s.execute(rows.order_by(Step.position, StepChange.position)).all()
    if not rows:
        return []
    links = select(StepChapter.step_id, Chapter.id, Chapter.status).join(Chapter).join(Step).where(in_cards)
    chapters = defaultdict(dict)
    for step_id, chapter_id, status in s.execute(links):
        chapters[step_id][chapter_id] = status == chapterstore.DONE
    told = defaultdict(set)  # {章: {(手里的哪一样, 点过头没有)}}
    items = select(SettingChange.chapter_id, SettingChange.state, PersonItem).join(
        PersonItem, PersonItem.id == SettingChange.item_id
    )
    for chapter_id, state, item in s.execute(items.where(SettingChange.chapter_id.is_not(None))):
        to = item.to_person_id and ids.make_ref(fields.PERSON, item.to_person_id)
        ref = hold_ref(ids.make_ref(fields.PERSON, item.person_id), item.column, to or item.name)
        told[chapter_id].add((ref, not state))

    def counts(change: StepChange) -> bool:
        if change.column == route_cells.KNOWS:
            return True
        mine = chapters[change.step_id]
        ref = hold_ref(change.who, change.column, change.to or change.name)
        said = {agreed for c in mine for r, agreed in told[c] if r == ref}
        return True not in said and (False in said or not mine or not all(mine.values()))

    nth = {card_id: n for n, card_id in enumerate(card_ids)}
    rows.sort(key=lambda x: nth[x.card_id])
    return [_change_dict(x) for x in rows if counts(x)]


def _settings(s: Session, own_steps: set[str]) -> dict[str, dict]:
    out = {}
    for kind, model in ((fields.ENTRY, Entry), (fields.PERSON, Character)):
        in_the_way = Entry.hinders if model is Entry else literal(False)
        kind_id = Entry.kind_id if model is Entry else literal("")
        rows = select(model.id, model.name, model.state, model.from_step, in_the_way, kind_id, Step.id)
        rows = rows.outerjoin(Step, Step.id == model.from_step).order_by(model.created)
        for obj_id, name, state, origin, hinders, entry_kind, alive in s.execute(rows):
            out[ids.make_ref(kind, obj_id)] = {
                "name": name,
                "state": state,
                "hinders": bool(hinders),
                "kind_id": entry_kind,
                "from_step": origin,
                "elsewhere": alive is not None and alive not in own_steps,  # 别的卡的步带出来的
            }
    return out


def _grouped(rows, key: str) -> dict[str, list]:
    out = defaultdict(list)
    for row in rows:
        out[getattr(row, key)].append(row)
    return out


def _load(s: Session, order: Timeline, card_ids: list[str], *, drafts: bool = False) -> dict[str, Route]:
    """几张卡的图；各人开头手里的不在里面（start 是 None）。"""
    columns = route_order.columns(s, card_ids, drafts=drafts)
    own = {step.id for each in columns.values() for column in each for step in column.steps}
    in_cards = select(Step.id).where(Step.card_id.in_(card_ids))
    parts = {
        model: _grouped(s.scalars(select(model).where(model.step_id.in_(in_cards)).order_by(sort)), "step_id")
        for model, sort in ((StepChange, StepChange.position), (StepUse, StepUse.target))
    }
    relations = defaultdict(list)
    for x in s.scalars(select(StepLine).where(StepLine.step_id.in_(in_cards))):
        relations[x.step_id].append({"kind": x.kind, "line_id": x.line_id})
    links = select(StepChapter.step_id, StepChapter.chapter_id).join(Chapter).order_by(Chapter.position)
    chapters_of, steps_of = defaultdict(list), defaultdict(set)
    for step_id, chapter_id in s.execute(links.where(StepChapter.step_id.in_(in_cards))):
        chapters_of[step_id].append(chapter_id)
        steps_of[chapter_id].add(step_id)
    chapters = select(Chapter).where(Chapter.card_id.in_(card_ids)).order_by(Chapter.position)
    chapters = _grouped(s.scalars(chapters), "card_id")
    settings = _settings(s, own)
    planted = seeds.on_steps(s, list(own))
    born = defaultdict(list)
    for ref, x in settings.items():
        if x["from_step"] and x["state"] != fields.REJECTED:
            shown = {"name": x["name"], "pending": x["state"] == fields.PENDING, "hinders": x["hinders"]}
            born[x["from_step"]].append({"ref": ref, **shown})

    out = {}
    for card_id in card_ids:
        route = Route(card_id, [], [], [], None, settings)
        written = {x.id for x in chapters[card_id]}
        for stage, steps in (pair for column in columns[card_id] for pair in column.by_stage()):
            route.stages.append(_stage_dict(stage, len(route.stages) + 1, own, written))
            for row in steps:
                leans = [{"ref": x.target, "auto": x.auto, "seen": x.seen} for x in parts[StepUse][row.id]]
                refs = {x["ref"] for x in leans}
                route.steps.append(
                    {
                        **{cell: getattr(row, cell) for cell in route_cells.StepCells.model_fields},
                        **{k: getattr(row, k) for k in ("id", "registered", "touched", "follows")},
                        "stage_id": stage.id,
                        "n": len(route.steps) + 1,
                        "chapter_ids": chapters_of[row.id],
                        "uses": [_use(route, x["ref"]) for x in leans if any(x["seen"]) or not x["auto"]],
                        "leans": leans,
                        "new": [x for x in born[row.id] if x["ref"] in refs or not row.registered],
                        "changes": [_change_dict(x) for x in parts[StepChange][row.id]],
                        "relations": relations[row.id],
                        **planted[row.id],
                    }
                )
        route.chapters.extend(_chapters(route, chapters[card_id], steps_of, order))
        out[card_id] = route
    return out


def _use(route: Route, ref: str) -> dict:
    pending = route.settings.get(ref, {}).get("state") == fields.PENDING
    return {"ref": ref, "name": route.name(ref), "pending": pending}


def _stage_dict(row: Stage, n: int, steps: set[str], chapters: set[str]) -> dict:
    cells = {cell: getattr(row, cell) for cell in route_cells.StageCells.model_fields}
    if cells["lead_in_step_id"] not in steps:
        cells["lead_in_step_id"] = ""
    # 写它的那一章删了，这个转折点就又没写
    cells["turns"] = [x if x["chapter_id"] in chapters else {**x, "chapter_id": None} for x in cells["turns"]]
    extra = ("describe_dirty", "unconfirmed", "touched", *(("draft_of",) if row.draft_of else ()))
    return {"id": row.id, "n": n, **cells, **{k: getattr(row, k) for k in extra}}


def _change_dict(row: StepChange) -> dict:
    cells = ("who", "column", "name", "to", "unit", "chapter_id", *_CONTENT)
    return {"ref": hold_ref(row.who, row.column, row.to or row.name), **{k: getattr(row, k) for k in cells}}


def _chapters(route: Route, rows: list[Chapter], steps_of: dict[str, set], order: Timeline) -> list[dict]:
    where = {x["id"]: x["stage_id"] for x in route.steps}
    out, stage_id = [], route.stages[0]["id"] if route.stages else None
    for row in rows:
        mine = [x["id"] for x in route.steps if x["id"] in steps_of[row.id]]
        stage_id = where[mine[0]] if mine else stage_id
        kept = ("id", "title", "story", "status", "source", "out_of_date", "touched", "ends_stage")
        cells = {k: getattr(row, k) for k in kept}
        cells["people"] = [{"ref": x, "name": route.name(x)} for x in row.people if x in route.settings]
        out.append({**cells, "no": order.number(row.id), "stage_id": stage_id, "step_ids": mine})
    have = {x["stage_id"] for x in out}
    gap = next((x["n"] for x in route.stages if x["id"] not in have), len(route.stages))
    waiting = {x["id"] for x in route.stages[gap:]}
    for chapter in out:
        if chapter["stage_id"] in waiting and chapter["status"] == chapterstore.PLANNED:
            chapter["no"] = 0
    return out
