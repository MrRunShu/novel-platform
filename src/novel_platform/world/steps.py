"""开书的每一步做什么：先后在 STEPS，问作者的在 QUESTIONS，交给模型的在 WORKS。怎么一步步走、怎么停和接着在 opening。

一步要不要做由它自己看前面的结果定：用不着的，问题返回空的，活返回空的结果，都算走过了。
每一步的结果（done[步]）：问作者的是 {格子: asking 返回的那一格}，干活的是它自己写的那个字典，写过书的另有 change_id；页面要看的由 report 整理。
BASE（定底子）自成一样：可能问一次、两次，中间要认他说的是哪一份，最后只留下选了什么。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.asking import Option, Slot
from novel_platform.errors import AgentOutputError
from novel_platform.llm.context import joined
from novel_platform.llm.models import Task
from novel_platform.storage import author_notes, book_style, kinds, novels, opening_steps, setting_edit
from novel_platform.storage.book_style import Style
from novel_platform.storage.models import FormSlot
from novel_platform.userskills.book import BookSkills
from novel_platform.userskills.offer import Offer
from novel_platform.world import build, check, growth, hero, library, sheet, twist
from novel_platform.world.sheet import Sheet

STEPS = (
    "base", "branch", "five", "build",
    "ideas", "twist", "gauge", "growth", "rewrite", "check", "clash", "fix", "recheck", "leftover", "drop_leftover", "world_ok", "accept_world",
    "who", "hero", "last_resort", "hero_ok", "accept_hero", "titles", "title", "name_book",
)  # fmt: skip


BASE = "base"
UP_TO_BUILD = STEPS[: STEPS.index("build") + 1]
CONFIRMS = ("world_ok", "hero_ok")
CAN_CHANGE = (BASE, "branch", "five", "twist", "who", "last_resort", "title")  # 答过以后还能改主意的
# 把特化改进世界，和后面照着世界写的主角、书名。想要什么样的主角他答过就算数，不重问
_FROM_TWIST = tuple(x for x in STEPS[STEPS.index("rewrite") :] if x != "who")
_GROWTH = ("gauge", "growth")  # 主角的本事靠什么变强：看他说清没有，没说清就问一句
HERO = STEPS[STEPS.index("hero") : STEPS.index("accept_hero") + 1]
NAMING = STEPS[STEPS.index("titles") :]
_WORKED_IN = ("rewrite", "check", "fix", "recheck")  # 把点子改进世界、再把世界改顺的几步
# opening_steps 里不是一步的几行：
ASKED = "asked"  # 确认世界观时他说要改、改了哪几处
HERO_BEFORE = "hero_before"  # 要重写的主角，上一次写成什么样
WISHES = "wishes"  # 他写在「想要」里的，哪几条已经改进世界了
EARLY_MIX = "early_mix"  # 选了模板、还没铺进书时他先挑好的 {main 那时选的模板, parts {种类 id 或 POWERS: 模板 id}}
OLD_TWIST = "old_twist"  # 他换掉的那个特化加过哪几条
SKILLS = "skills"  # 一步的结果里另记的一格：做这一步用了哪几个 Skill
# 问这几件时，摆着的东西是哪几步做出来的
_MADE_BY = {
    "twist": ("ideas",),
    "title": ("titles",),
    "world_ok": ("build", "ideas", "rewrite"),
    **dict.fromkeys(("last_resort", "hero_ok"), ("hero",)),
}


def redo_after_base(done: dict[str, dict]) -> set[str]:
    """底子换了，后面要重走的。他答过的特化不重问，照原话改进新的世界；没答的按新的世界另想。"""
    return {*_FROM_TWIST, *(() if done.get("twist") else ("ideas", "twist"))}


def redo_after(key: str, done: dict[str, dict]) -> set[str]:
    """作者改了 key 那一步的答案，后面要重走的。只换点子时世界的底子不动，他点过头的主角、选过的书名也留着。"""
    if key == BASE:
        return {"branch", "five", "build", *redo_after_base(done)}
    if key in ("branch", "five"):
        return {"build", *redo_after_base(done)}
    if key == "twist":
        agreed = any(x["choice"] == YES.id for x in done.get("hero_ok", {}).values()) and _he_answered(done, "hero_ok")
        named = _he_answered(done, "title")
        return set(_FROM_TWIST) - {*(HERO if agreed else ()), *(NAMING if named else ())}
    return {"who": {*HERO, *NAMING}, "last_resort": {"hero_ok", "accept_hero"}, "title": {"name_book"}}[
        key
    ]  # 只重写自己那一处


def _he_answered(done: dict[str, dict], key: str) -> bool:
    """这一问是他自己答的，不是由 AI 定的。"""
    return any(slot["by"] != "ai" for slot in done.get(key, {}).values())


def brought_by_twist(done: dict[str, dict]) -> list[str]:
    """定下的点子改进世界时，写了哪几次改动。由 AI 点的头也算在内；他自己点过头的不能动。"""
    works = [*_WORKED_IN, *(["accept_world"] if not _he_answered(done, "world_ok") else [])]
    return [done[key]["change_id"] for key in works if done.get(key, {}).get("change_id")]


def next_step(done: dict[str, dict]) -> str:
    """第一个还没走过的；都走过了是空。"""
    written = "hero" in done  # 主角已经写好的，不倒回去问想要什么样的
    skip = {"who"} if written else set()
    if "rewrite" in done:  # 加上这一问以前就走过去了的书，不倒回去问
        skip |= {*_GROWTH}
    return next((key for key in STEPS if key not in done and key not in skip), "")


@dataclass
class Book:
    """走到某一步时手里有的。"""

    root: Path
    novel_id: str
    model_for: Callable[[Task], BaseChatModel]
    done: dict[str, dict]
    skills: BookSkills
    mode: str = "ask"  # 见 asking：ask / key / auto
    _offer: Offer | None = field(default=None, init=False)

    def offer(self) -> Offer:
        """这一步动笔时带上的 Skill。对得上这本书题材的，头一次动笔时就自动加载。"""
        if self._offer is None:
            self.skills.load_fitting(self.novel_id, self._kinds_of_book())
            self._offer = self.skills.offer(self.novel_id)
        return self._offer

    def _kinds_of_book(self) -> list[str]:
        """这本书照的模板属于哪几个大类，Skill 的分类用的是同一套名字；没用模板是空的。"""
        template = _template(self)
        return library.group_names(template.groups) if template else []

    @property
    def used(self) -> list[str]:
        """这一步用上了哪几个；没动笔的，作者指定了也不算。"""
        return self._offer.used if self._offer else []

    def session(self):
        return novels.session(self.root, self.novel_id)

    def background(self) -> str:
        with self.session() as s:
            return sheet.background(s, self.novel_id)

    def wishes(self) -> list[str]:
        """他写在「想要」里、还没改进世界的。按话记，不按编号：他改了哪句，就再照新的改一次。"""
        landed = self.done.get(WISHES, {}).get("told", [])
        with self.session() as s:
            return [x for _, x in author_notes.told(s, author_notes.WANT) if x not in landed]

    def has_own_ideas(self) -> bool:
        """他写过「想要」：这本书哪里不一样已经说了，不用再替他想、再问他。"""
        with self.session() as s:
            return bool(author_notes.told(s, author_notes.WANT))

    def leaves_twist(self, slot: dict) -> bool:
        """问哪里不一样时他跳过了，又写过自己想要的：照他写的来，替他挑的那个点子不用。"""
        return slot["by"] == "ai" and self.has_own_ideas()

    def landed(self, wishes: list[str]) -> dict:
        """这几条「想要」也改进世界了：放进这一步结果的 also。"""
        return {WISHES: {"told": [*self.done.get(WISHES, {}).get("told", []), *wishes]}}

    def said(self) -> str:
        """作者到现在说过的话，拼成一段。"""
        with self.session() as s:
            return "。".join(sheet.author_words(s, labelled=False))

    def sheet(self) -> Sheet:
        with self.session() as s:
            return Sheet(s)


# 和「这一步走过了」同一个事务里写库，返回这一步的结果。结果里 again 是要重走的几步，这一步也就不算走过；
# also 是顺带要改的别的步的结果 {步: 结果}
Save = Callable[[Session], dict]


@dataclass(frozen=True)
class Question:
    about: str  # 这件事是什么，给读作者话的模型看
    slots: Callable[[Book], list[Slot]]
    suggest: Callable[[Book, list[dict]], dict[str, list[Option]]] | None = None  # 他都不要时另想；不给就用通用的
    may_have_said: bool = False  # 问之前先看他以前说过没有


@dataclass(frozen=True)
class Work:
    label: str  # 正在做什么，给作者看
    summary: str  # 做完以后改动列表里那一行
    run: Callable[[Book], Save]
    noted_in: str = ""  # 用了的 Skill 记在哪一步上：改完再问一遍的，自己不算走过，记在它改的那一步。不给就是自己


def note_skills(s: Session, key: str, names: list[str]) -> None:
    """key 这一步又用了这几个，以前记下的留着。那一步重走时跟着结果一起清掉。"""
    if names:
        row = opening_steps.read(s).get(key, {})
        opening_steps.put(s, key, {**row, SKILLS: list(dict.fromkeys([*row.get(SKILLS, []), *names]))})


def skills_used(done: dict[str, dict], asked: str = "") -> list[str]:
    """问 asked 这一件时摆着的东西用了哪几个 Skill；不给就是整个开书用了的。"""
    keys = _MADE_BY.get(asked, ()) if asked else STEPS
    return list(dict.fromkeys(name for key in keys for name in done.get(key, {}).get(SKILLS, [])))


def _nothing(s: Session) -> dict:
    return {}


# ---- 想写什么样的世界 ----

SCRATCH = "scratch"
_FROM_SCRATCH = Option("从零开始，一条一条搭", "先回答几个问题，世界照你的回答来写", SCRATCH)
_MOST = 6  # 一次最多列这么多个，更多的请他直接说
BASE_ABOUT = "开一本新书，定下写什么样的世界"
_BASE_TITLE = "想写什么样的世界？"


def base_slot(root: Path, group: str) -> Slot:
    """先问大类；group 是已经说定的大类，这回问是里面的哪一份。"""
    shelf = library.shelf(root)
    if not group:
        options = [Option(g["name"], g["lead"], f"g:{g['id']}") for g in shelf[:_MOST]]
        again = "先挑一类打底，后面都能改。没有合适的，直接说你想写的。"
        return Slot(BASE, _BASE_TITLE, again, (*options, _FROM_SCRATCH), how="key")
    found = next(g for g in shelf if g["id"] == group)
    options = [Option(t.name, t.one, f"t:{t.id}") for t in found["templates"][:_MOST]]
    title, again = f"「{found['name']}」里，写哪一种？", "哪一种最接近你想的？都不像就直接说。"
    return Slot(BASE, title, again, (*options, _FROM_SCRATCH), how="key")


def decide_base(book: Book, slot: dict, group: str) -> dict:
    """作者答了以后。要接着问是哪一种就返回 {group}；定下来了返回 {choice, value, by, genre, power, tone, why}，
    choice 是 "t:<模板>"、_SCRATCH，或空（没有这种模板，照他的话现写）。打字说的都让模型认一遍：读话的那次会把
    「某某类里的某一种」也认成那一类。"""
    said = {"value": slot["value"], "by": slot["by"]}
    clicked = slot["by"] == "picked" and slot["words"] == slot["value"]
    choice, words, he_left_it = slot["choice"], slot["words"], slot["by"] == "ai"
    found = {}
    if he_left_it and choice.startswith("g:"):
        words = book.said()
        if not words:  # 一句话都没说过，就用第一类里的第一份
            return {**said, "choice": f"t:{library.shelf(book.root)[0]['templates'][0].id}"}
    if choice != SCRATCH and not clicked and words and not choice.startswith("t:"):
        found = build.match(book.model_for(Task.WORLD), library.shelf(book.root), words, he_left_it=he_left_it)
        choice = found["choice"]
    if choice.startswith("g:"):
        inside = next(g["templates"] for g in library.shelf(book.root) if f"g:{g['id']}" == choice)
        if len(inside) > 1 and not group:
            return {"group": choice[2:]}
        choice = f"t:{inside[0].id}" if len(inside) == 1 else ""
    return {**found, **said, "choice": choice if choice.startswith("t:") or choice == SCRATCH else ""}


# ---- 铺底子之前还要问的 ----


def _template(book: Book) -> library.Template | None:
    kind, _, template_id = book.done[BASE]["choice"].partition(":")
    return library.get(book.root, template_id) if kind == "t" else None


def _branch_question(book: Book) -> list[Slot]:
    template = _template(book)
    return [
        Slot(q.key, q.title, q.again, tuple(Option(o.text, o.effect, o.id) for o in q.options))
        for q in (template.questions if template else ())
    ]


_FIVE = (
    ("differs", "这个世界和现实差在哪一点？", "有什么事在那里天天发生，在我们这里不可能？"),
    ("scarce", "什么东西不够分，攥在谁手里？", "那里的人为了什么会翻脸？"),
    ("price", "用特别的本事，要付出什么？", "为什么不是人人都用、时时都用？"),
    ("rub", "主角和这个世界的哪条规矩合不来？", "哪条规矩偏偏让他过不下去？"),
    ("powers", "有哪几股势力，各自想要什么？", "眼下有谁正在动手做一件大事？"),
)


def _branches(book: Book) -> list[tuple[str, str]]:
    """模板的每个问题：(用哪个选项的条目, 他另外说的)。他没选现成的，就先铺推荐的那一种，再照他说的改。"""
    out = []
    for question in template.questions if (template := _template(book)) else ():
        slot = book.done["branch"].get(question.key)
        if slot is None:  # 换过模板，新的这份没问过他
            out.append((question.options[0].id, ""))
        elif slot["choice"] in {o.id for o in question.options}:
            out.append((slot["choice"], ""))
        else:
            out.append((question.options[0].id, f"{question.title}{slot['value']}"))
    return out


def _five_questions(book: Book) -> list[Slot]:
    return [Slot(*x) for x in _FIVE] if book.done[BASE]["choice"] == SCRATCH else []


def early_mix(done: dict[str, dict]) -> dict[str, str]:
    """铺进书以前他先挑好的 {种类 id 或 POWERS: 模板 id}。换了主模板就不算了。"""
    early = done.get(EARLY_MIX, {})
    return early["parts"] if early and f"t:{early['main']}" == done.get(BASE, {}).get("choice") else {}


def _build(book: Book) -> Save:
    template = _template(book)
    base = book.done[BASE]
    written_in = [] if template else book.wishes()  # 从零写的，写的时候就照着他想要的
    if template:
        template = template.choose([option for option, _ in _branches(book)])
    else:
        with book.session() as s:
            kind_list = kinds.list_kinds(s)
        told = f"- {_BASE_TITLE}{base['value']}"
        told += "".join(f"\n- {x['title']}{x['value']}" for x in book.done["five"].values())
        template = build.write(
            book.model_for(Task.WORLD),
            joined(book.background(), book.sheet().about_hero()),
            told,
            kind_list,
            with_style=book.done[BASE]["choice"] == SCRATCH,
            offer=book.offer(),
        )
    tags = {key: base.get(key, "") for key in ("genre", "power", "tone")}
    picks = {part: library.get(book.root, i) for part, i in early_mix(book.done).items()}

    def save(s: Session) -> dict:
        build.set_main(s, book.novel_id, template, tags)
        if template.style:
            book_style.guess(s, book.novel_id, template.style)
        s.flush()
        parts, systems = build.with_picks(s, template, picks)
        build.lay(book.root, book.novel_id, parts, systems=systems)
        other = {name for name, t in parts.items() if t is not template}
        return {
            "template": template.name,
            "mixed": [x["ref"] for x in Sheet(s).entries.values() if x["kind"] in other],
            "also": {WISHES: {"told": written_in}},
        }

    return save


# ---- 和别人不一样的那一处 ----

_CLASSIC = Option("就用经典的，不改", "先照这类书的老样子写", "classic")


def _ideas(book: Book) -> Save:
    if book.done[BASE]["choice"] == SCRATCH or book.has_own_ideas():  # 世界本来就是照他的回答写的，或他自己说过了
        return _nothing
    ideas, why, style = _think(book, with_style=True)

    def save(s: Session) -> dict:
        book_style.guess(s, book.novel_id, style)
        return {"ideas": [vars(x) for x in ideas], "why": why}

    return save


def _think(book: Book, **how) -> tuple[list[Option], str, Style | None]:
    """how 见 twist.think。选项的 id 是「大小:名字」，改设定时靠它知道要不要逐条过一遍。"""
    writer, reviewer = book.model_for(Task.WORLD), book.model_for(Task.REVIEW)
    now = book.sheet().text()
    ideas, why, style = twist.think(writer, reviewer, book.background(), now, offer=book.offer(), **how)
    return [Option(x.told(), x.play, f"{x.size}:{x.name}") for x in ideas], why, style


def _twist_question(book: Book) -> list[Slot]:
    if not book.done["ideas"] or book.has_own_ideas():  # 后一样：替他想的那会儿，他自己写了
        return []
    options = [Option(**x) for x in book.done["ideas"]["ideas"]]
    again = "挑一处动手就够了，别的照经典来。也可以说说你自己的点子。"
    return [Slot("twist", "想在哪一处和别人不一样？", again, (*options, _CLASSIC), how="key")]


def _other_ideas(book: Book, need: list[dict]) -> dict[str, list[Option]]:
    ideas, _, _ = _think(book, refused=need[0]["refused"])
    return {"twist": ideas}


_HAS_POWER = re.compile(r"系统|金手指|外挂|面板|签到|抽奖|异能|超能力|天赋|能力|本事|技能|功法|修为|变强|升级")
GROWTH_ABOUT = "靠什么变强"


def _gauge(book: Book) -> Save:
    """他提到了系统、独有的能力一类，看他说清靠什么变强没有。没提到的不问模型；问不成也不挡着往下走。"""
    if not _HAS_POWER.search(said := book.said()):
        return _nothing
    try:
        found = growth.ask_about(book.model_for(Task.WORLD), said, book.background())
    except AgentOutputError:
        return _nothing
    return lambda s: found


def _growth_question(book: Book) -> list[Slot]:
    gauge = book.done["gauge"]
    if not gauge.get("title"):
        return []
    again = "怎么得到、怎么花、上限在哪，想到什么说什么。没想好就跳过，由 AI 来定，定完给你看。"
    return [Slot("growth", gauge["title"], again, tuple(Option(**x) for x in gauge["options"]), how="key")]


def _growth_change(slot: dict | None) -> list[str]:
    """定下的靠什么变强，写成要改进设定的一条。"""
    if not slot:
        return []
    who = "作者没说，由你照这个路子定" if slot["by"] == "ai" else "照作者说的写"
    how = f"主角的本事{GROWTH_ABOUT}：{slot['value']}。{who}；怎么得到、怎么花、上限在哪都要写进设定，"
    return [f"{how}写着这件事的每一条，note 里都带上「{GROWTH_ABOUT}」几个字"]


def _by_ai(changed: list[dict], slot: dict | None) -> list[dict]:
    """靠什么变强他跳过了，由 AI 定的是哪几条 [{ref, name, text}]；认不出写在哪一条的，就写定了什么。"""
    if not slot or slot["by"] != "ai":
        return []
    mine = [{"ref": x["ref"], "name": x["name"], "text": ""} for x in changed if GROWTH_ABOUT in x["note"]]
    return mine or [{"ref": "", "name": GROWTH_ABOUT, "text": slot["value"]}]


def _rewrite(book: Book) -> Save:
    changes, size = [said for _, said in _branches(book) if said], ""
    slot = book.done["twist"].get("twist")
    unused = {"twist": {}} if slot and book.leaves_twist(slot) else {}  # 替他挑的不用，交代里也就不提
    if slot and slot["choice"] != _CLASSIC.id and not unused:
        size = "" if changes else slot["choice"].partition(":")[0]
        changes.append(slot["value"])
    grows = book.done.get("growth", {}).get("growth")
    if grows:
        size, changes = "", [*changes, *_growth_change(grows)]
    wishes = book.wishes()
    if not changes and not wishes:
        return _nothing
    with_style = not book.done["ideas"] and _template(book) is not None  # 没替他想点子，写法就在这里猜
    if wishes:
        size = ""
    world = (book.model_for(Task.WORLD), book.background(), book.sheet())
    got = twist.rewrite(*world, changes, size, wishes, with_style=with_style, offer=book.offer())

    def save(s: Session) -> dict:
        if got["style"]:
            book_style.guess(s, book.novel_id, got["style"])
        changed = _apply_rewrite(s, book, got)
        by_ai = {"by_ai": x} if (x := _by_ai(changed, grows)) else {}
        return {"changed": changed, **by_ai, "also": {**book.landed(wishes), **unused}}

    return save


def _apply_rewrite(s: Session, book: Book, got: dict) -> list[dict]:
    sheet.put_systems(book.root, book.novel_id, got["systems"])  # 先放：设定的关联可能连到它们
    return sheet.apply(s, got["ops"])


# ---- 查打架 ----

_ASK_AT_MOST = 2  # 一次最多拿这么多处去问作者，别的用推荐的改法
_KEEP = Option(check.KEPT, "两条都不动", check.KEEP)


def _check(book: Book) -> Save:
    now, changed = book.sheet(), book.done["rewrite"].get("changed") or []
    seen = {x["ref"] for x in changed}
    mixed = [ref for ref in book.done["build"].get("mixed", []) if ref not in seen and now.number_of(ref)]
    changed = [*changed, *({"ref": ref} for ref in mixed)]
    if not changed:
        return _nothing
    clashes = check.find(book.model_for(Task.WORLD), book.background(), now, changed, offer=book.offer())
    to_ask = [x for x in clashes if len(x["fixes"]) > 1][:_ASK_AT_MOST]
    settled = [(x, x["fixes"][0]) for x in clashes if x not in to_ask]
    return lambda s: {**_settle(s, book.novel_id, settled, clashes), "ask": to_ask}


def _clash_question(book: Book) -> list[Slot]:
    return [
        Slot(
            f"c{n}",
            clash["what"],
            f"这一处怎么办？{clash['what']}",
            (*(Option(f["text"], f["effect"], f"f{i}") for i, f in enumerate(clash["fixes"])), _KEEP),
            how="key",
        )
        for n, clash in enumerate(book.done["check"].get("ask", []))
    ]


def _fix(book: Book) -> Save:
    settled, said, touched = [], [], []
    for clash, slot in zip(book.done["check"].get("ask", []), book.done["clash"].values()):
        if slot["choice"].startswith("f"):
            settled.append((clash, clash["fixes"][int(slot["choice"][1:])]))
        elif slot["choice"] != _KEEP.id:  # 他自己说了怎么办，交给下一次查的时候照着改
            said.append(f"{clash['what']}：{slot['value']}")
            touched += [{"ref": ref, "note": "作者说了怎么改"} for ref in clash["refs"]]
    return lambda s: {**_settle(s, book.novel_id, settled, []), "said": said, "touched": touched}


def _recheck(book: Book) -> Save:
    """再查一次，只看刚动过的。不再问作者：都用推荐的改法，列在后面那张确认卡上。"""
    before, fixed = book.done["check"], book.done["fix"]
    focus = [*before.get("changed", []), *fixed["changed"], *fixed["touched"]]
    if not focus:
        return _nothing
    clashes = check.find(
        book.model_for(Task.WORLD), book.background(), book.sheet(), focus, fixed["said"], offer=book.offer()
    )
    return lambda s: _settle(s, book.novel_id, [(x, x["fixes"][0]) for x in clashes], clashes)


def _settle(s: Session, novel_id: str, settled: list[tuple[dict, dict]], found: list[dict]) -> dict:
    """照选定的改法改设定；found 里能长成故事线的存成候选。"""
    return {
        "changed": [x for _, fix in settled for x in sheet.apply(s, fix["ops"])],
        "clashes": [{"what": x["what"], "did": fix["text"]} for x, fix in settled],
        "lines": check.keep_lines(s, novel_id, found),
    }


# ---- 一键确认 ----

YES = Option("采纳", "AI 写的和改的全部确认", "yes")
LATER = Option("逐条确认", "先往下走，稍后在世界观页一条一条看", "later")
ONE_BY_ONE = "one_by_one"  # 他说要逐条确认时，还等着他的是哪几样（id），记在那一步的结果里


def _confirm(key: str, title: str) -> list[Slot]:
    return [Slot(key, title, "有要改的直接说，没有就采纳。", (YES, LATER), how="key")]


def _world_confirm(book: Book) -> list[Slot]:
    with book.session() as s:
        waiting = sheet.waiting(s, sheet.WORLD)
    return _confirm("world_ok", "整套世界观这样定，可以吗？") if waiting else []


def _leftover_question(book: Book) -> list[Slot]:
    """换过特化、旧的又已经点头收下过：问他旧特化加的那几条还要不要。推荐留着：他点过头、可能还改过，
    他说随便时不能替他删。"""
    names = [name for _, name in _leftover(book)]
    if not names:
        return []
    title = f"以前那个特化加过这几条，现在还要吗？{'、'.join(names)}"
    options = (Option("留着", "和新的特化一起用", "keep"), Option("拿掉", "它们是跟着旧特化来的", "drop"))
    return [Slot("leftover", title, f"拿掉还是留着：{'、'.join(names)}", options, how="key")]


def _leftover(book: Book) -> list[tuple[str, str]]:
    refs = book.done.get(OLD_TWIST, {}).get("refs", [])
    return [(x["ref"], x["name"]) for x in book.sheet().entries.values() if x["ref"] in refs]


def _drop_leftover(book: Book) -> Save:
    slot = book.done["leftover"].get("leftover")
    going = [ref for ref, _ in _leftover(book)] if slot and slot["choice"] == "drop" else []

    def save(s: Session) -> dict:
        for ref in going:
            setting_edit.delete(s, ref)
        return {"also": {OLD_TWIST: {}}}

    return save


def _his_changes(slot: dict | None) -> str:
    """他在确认卡上没点，写的是要改什么。"""
    return slot["value"] if slot and not slot["choice"] else ""


def _accept_world(book: Book) -> Save:
    """他在卡上写了要改的，或问的时候又在「想要」里添了几条：改好再问一遍。"""
    slot = book.done["world_ok"].get("world_ok")
    wish, wishes = _his_changes(slot), book.wishes()
    if not wish and not wishes:
        return _accept(slot, sheet.WORLD)
    world = (book.model_for(Task.WORLD), book.background(), book.sheet())
    got = twist.rewrite(*world, [wish] if wish else [], "", wishes, offer=book.offer())

    def change(s: Session) -> dict:
        if wish:
            author_notes.add(s, author_notes.WANT, wish)
        told = book.landed([*wishes, *filter(None, [wish])])
        if not (wish or got["ops"] or got["systems"]):  # 添的那几条不用动设定
            return {**_accept(slot, sheet.WORLD)(s), "also": told}
        changed = [*book.done.get(ASKED, {}).get("changed", []), *_apply_rewrite(s, book, got)]
        return {"again": ("world_ok",), "also": {ASKED: {"changed": changed}, **told}}

    return change


def _accept(slot: dict | None, what: tuple[type, ...]) -> Save:
    if slot and slot["choice"] == LATER.id:
        return lambda s: {ONE_BY_ONE: sheet.waiting_ids(s, what)}
    if not slot or slot["choice"] != YES.id:
        return _nothing

    def save(s: Session) -> dict:
        sheet.accept_all(s, what, but_authors=slot["by"] == "ai")
        return {}

    return save


# ---- 主角 ----


def _usual_hero(book: Book) -> str:
    """这类书的主角通常是谁；没用模板是空串。"""
    template = _template(book)
    return template.about.hero if template else ""


_ANY_HERO = Option("没想好，AI 先写一版", "写好了给你看，再说要改什么", "any")


def _who_question(book: Book) -> list[Slot]:
    again = "名字、性格、来历，想到什么说什么，没说到的 AI 来补。"
    return [Slot("who", "想写什么样的主角？", again, (_ANY_HERO,), how="key")]


def _said_of_hero(book: Book) -> str:
    slot = book.done.get("who", {}).get("who")
    return slot["value"] if slot and slot["choice"] != _ANY_HERO.id else ""


def _hero(book: Book) -> Save:
    """头一次写；底子、特化改过以后再走到这里，就重写。他亲手动过的主角不重写，留着并在交代里说一声。"""
    before = book.done.get(HERO_BEFORE)
    with book.session() as s:
        before = before if hero.find(s, before) else None
        if before and hero.touched(s, before):
            return lambda s: {**before, "kept": True}
    cast = hero.write(
        book.model_for(Task.WORLD),
        book.background(),
        book.sheet(),
        said=book.said(),
        asked=_said_of_hero(book),
        usual=_usual_hero(book),
        offer=book.offer(),
    )
    resorts = [twist.with_cost(x.does, x.cost) for x in cast.last_resorts]
    return lambda s: {**hero.save(s, cast, before=before), "last_resorts": resorts}


def _last_resort_question(book: Book) -> list[Slot]:
    with book.session() as s:
        if hero.find(s, book.done["hero"]).last_resort:  # 主角是留下来的，底牌早就选过了
            return []
    options = tuple(Option(x) for x in book.done["hero"]["last_resorts"])
    title, again = "主角的底牌，选哪一个？", "走到绝路时，他能拿出什么？"
    return [Slot("last_resort", title, again, options)] if options else []


def _hero_confirm(book: Book) -> list[Slot]:
    with book.session() as s:
        waiting = sheet.waiting(s, sheet.PEOPLE)
    return _confirm("hero_ok", "主角这样写，可以吗？") if waiting else []


def _accept_hero(book: Book) -> Save:
    slot = book.done["last_resort"].get("last_resort")
    if wish := _his_changes(book.done["hero_ok"].get("hero_ok")):
        cast = hero.write(
            book.model_for(Task.WORLD),
            book.background(),
            book.sheet(),
            said=book.said(),
            asked=_said_of_hero(book),
            usual=_usual_hero(book),
            wish=wish,
            offer=book.offer(),
        )

        def rewrite(s: Session) -> dict:
            author_notes.add(s, author_notes.WANT, wish)
            before = book.done["hero"]
            written = hero.save(s, cast, before=before, wish=wish)
            return {"again": ("hero_ok",), "also": {"hero": {**before, **written}}}

        return rewrite
    accept = _accept(book.done["hero_ok"].get("hero_ok"), sheet.PEOPLE)

    def save(s: Session) -> dict:
        if slot and not book.done["hero_ok"]:  # 主角早就确认过了，这一回只是他改选了底牌
            setting_edit.edit(s, book.done["hero"]["hero"], {"last_resort": slot["value"]})
        elif slot:
            hero.set_last_resort(s, book.done["hero"]["hero"], slot["value"], book.done["hero"]["last_resorts"])
        return accept(s)

    return save


# ---- 书名 ----

_NO_TITLE = Option("先不起名", "以后随时能改", "none")


def _titles(book: Book) -> Save:
    with book.session() as s:
        named = novels.get_book(s, book.novel_id).title
    if named:
        return _nothing
    options = [vars(x) for x in _think_titles(book)]
    return lambda s: {"options": options}


def _think_titles(book: Book, refused: list[str] = ()) -> list[Option]:
    return hero.titles(book.model_for(Task.WORLD), book.background(), book.sheet(), book.offer(), refused)


def _title_question(book: Book) -> list[Slot]:
    options = [Option(**x) for x in book.done["titles"].get("options", [])]
    if not options:
        return []
    return [Slot("title", "书名用哪一个？", "想好了直接写，没想好可以先不起。", (*options, _NO_TITLE), how="key")]


def _name_book(book: Book) -> Save:
    slot = book.done["title"].get("title")
    if not slot or slot["choice"] == _NO_TITLE.id:
        return _nothing

    def save(s: Session) -> dict:
        row = novels.get_book(s, book.novel_id)
        row.title = row.title or as_title(slot["value"])
        return {}

    return save


def as_title(value: str) -> str:
    return value.strip("《》 ")


# ---- 两张表 ----


def suggest(book: Book, key: str, need: list[dict]) -> dict[str, list[Option]]:
    """作者没答上来、或都不要的那几格，另想几个候选。"""
    if own := QUESTIONS[key].suggest:
        return own(book, need)
    answered = [f"{x['title']}{x['value']}" for step in book.done.values() for x in _slots(step)]
    material = "\n".join([*answered, book.sheet().roster()])
    return build.answers(book.model_for(Task.WORLD), book.background(), material, need, book.offer())


def _slots(step: dict) -> list[dict]:
    return [x for x in step.values() if isinstance(x, dict) and "by" in x]


QUESTIONS = {
    "branch": Question("这类世界里还没定的事", _branch_question, may_have_said=True),
    "five": Question("从零搭一个世界，问清它的底子", _five_questions, may_have_said=True),
    "twist": Question("这本书在哪一处和同类书不一样", _twist_question, _other_ideas, may_have_said=True),
    "growth": Question("主角的本事靠什么变强", _growth_question),
    "clash": Question("设定里互相打架的地方怎么改", _clash_question),
    "leftover": Question("旧特化加的几条设定还要不要", _leftover_question, lambda book, need: {}),
    "world_ok": Question("整套世界观要不要确认", _world_confirm),
    "who": Question("想要什么样的主角", _who_question, lambda book, need: {"who": [_ANY_HERO]}),
    "last_resort": Question("主角走投无路时的底牌", _last_resort_question),
    "hero_ok": Question("主角要不要确认", _hero_confirm),
    "title": Question(
        "给这本书起名",
        _title_question,
        lambda book, need: {"title": _think_titles(book, need[0]["refused"])},
        may_have_said=True,
    ),
}
WORKS = {
    "build": Work("搭世界的底子", "搭好了世界的底子", _build),
    "ideas": Work("想不一样的地方", "先定了一份写法", _ideas),
    "gauge": Work("看你说清靠什么变强没有", "", _gauge),
    "rewrite": Work("改设定", "把不一样的地方改进了设定", _rewrite),
    "check": Work("检查设定有没有冲突", "改了互相冲突的设定", _check),
    "fix": Work("改有冲突的设定", "按选定的办法改了冲突的设定", _fix),
    "recheck": Work("再检查一遍", "改了互相冲突的设定", _recheck),
    "drop_leftover": Work("处理旧特化加的设定", "拿掉了旧特化加的设定", _drop_leftover),
    "accept_world": Work("处理世界观的确认", "确认了整套世界观", _accept_world, noted_in="rewrite"),
    "hero": Work("写主角", "写了主角和点名的人物", _hero),
    "accept_hero": Work("处理主角的确认", "确认了主角", _accept_hero, noted_in="hero"),
    "titles": Work("想书名", "", _titles),
    "name_book": Work("定书名", "定了书名", _name_book),
}


def to_go_through(s: Session) -> set[str]:
    """他说过要逐条确认的那几样（id），处理过的也在内。以前选的没记是哪几样，就是那一类里现在还等着的全部。"""
    done, out = opening_steps.read(s), set()
    for ask, work, what in (("world_ok", "accept_world", sheet.WORLD), ("hero_ok", "accept_hero", sheet.PEOPLE)):
        form = FormSlot.form_id == done.get(ask, {}).get("form_id", "")
        if work in done and s.scalar(select(FormSlot.key).where(form, FormSlot.choice == LATER.id)):
            out |= set(done[work].get(ONE_BY_ONE) or sheet.waiting_ids(s, what))
    return out


# ---- 交代 ----


def about(done: dict[str, dict], key: str, question: dict | None) -> str:
    """答 key 这一步的问题时该去看哪里：页面上的一处（引用），「kind:」是头一类有内容的设定。没有可看的是空串。"""
    if key == "clash" and question:
        return done["check"]["ask"][int(question["slot"][1:])]["refs"][0]
    if key == "branch":
        return f"template:{done[BASE]['choice'].partition(':')[2]}"
    if key in ("last_resort", "hero_ok"):
        return done["hero"]["hero"]
    return {BASE: "template:", "twist": "kind:", "leftover": "kind:", "world_ok": "kind:"}.get(key, "")


def report(done: dict[str, dict]) -> dict:
    """到现在定了什么、为什么、改了哪几处，给确认卡和最后的交代用。
    decided [{title, value, by, why}]，by 同 asking；changed [{ref, name, note, mine}]，mine 是动了作者自己写的；
    clashes [{what, did}]；lines 存下的故事线候选；people 写了哪些人；
    hero_kept 为真是世界改过，但主角他亲手动过，所以没有重写，要跟他说一声；skills 是用了哪几个 Skill。"""
    base, why = done.get(BASE), {"twist": done.get("ideas", {}).get("why", "")}
    asked = [{"title": _BASE_TITLE, "key": BASE, "value": base["value"], "by": base["by"]}] if base else []
    why[BASE] = base.get("why", "") if base else ""
    works = [done.get(key, {}) for key in ("rewrite", "check", "fix", "recheck", ASKED)]
    return {
        "template": done.get("build", {}).get("template", ""),
        "decided": [
            {**{k: x[k] for k in ("title", "value", "by")}, "why": why.get(x["key"], "") if x["by"] == "ai" else ""}
            for x in [
                *asked,
                *(
                    x
                    for k in QUESTIONS
                    if k not in CONFIRMS
                    for x in _slots(done.get(k, {}))
                    if x["choice"] != _ANY_HERO.id
                ),
            ]
        ],
        "changed": [{k: x[k] for k in ("ref", "name", "note", "mine")} for w in works for x in w.get("changed", [])],
        "clashes": [x for w in works for x in w.get("clashes", [])],
        "lines": [x for w in works for x in w.get("lines", [])],
        "people": done.get("hero", {}).get("people", []),
        "hero_kept": done.get("hero", {}).get("kept", False),
        "skills": skills_used(done),
    }
