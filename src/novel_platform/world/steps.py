"""开书的每一步做什么：先后在 STEPS，问作者的在 QUESTIONS，交给模型的在 WORKS。怎么一步步走、怎么停和接着在 opening。

一步要不要做由它自己看前面的结果定：用不着的，问题返回空的，活返回空的结果，都算走过了。
每一步的结果（done[步]）：问作者的是 {格子: asking 返回的那一格}，干活的是它自己写的那个字典；页面要看的由 report 整理。
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy.orm import Session

from novel_platform.asking import Option, Slot
from novel_platform.llm.models import Task
from novel_platform.storage import kinds, novels
from novel_platform.world import build, check, hero, library, sheet, twist
from novel_platform.world.sheet import Sheet

STEPS = (
    "genre", "genre_match", "base", "base_match", "branch", "five", "build",
    "ideas", "twist", "rewrite", "check", "clash", "fix", "recheck", "world_ok", "accept_world",
    "hero", "last_resort", "hero_ok", "accept_hero", "titles", "title", "name_book",
)  # fmt: skip


def next_step(done: dict[str, dict]) -> str:
    """第一个还没走过的；都走过了是空。"""
    return next((key for key in STEPS if key not in done), "")


@dataclass
class Book:
    """走到某一步时手里有的。"""

    root: Path
    novel_id: str
    model_for: Callable[[Task], BaseChatModel]
    done: dict[str, dict]

    def session(self):
        return novels.session(self.root, self.novel_id)

    def background(self) -> str:
        with self.session() as s:
            return sheet.background(s, self.novel_id)

    def sheet(self) -> Sheet:
        with self.session() as s:
            return Sheet(s)


Save = Callable[[Session], dict]  # 和「这一步走过了」同一个事务里写库，返回这一步的结果


@dataclass(frozen=True)
class Question:
    about: str  # 这件事是什么，给读作者话的模型看
    slots: Callable[[Book], list[Slot]]
    suggest: Callable[[Book, list[dict]], dict[str, list[Option]]] | None = None  # 他都不要时另想；不给就用通用的


@dataclass(frozen=True)
class Work:
    label: str  # 正在做什么，给作者看
    summary: str  # 做完以后改动列表里那一行
    run: Callable[[Book], Save]


def _nothing(s: Session) -> dict:
    return {}


# ---- 想写什么样的世界 ----

_SCRATCH = "scratch"
_FROM_SCRATCH = Option("从零开始，一条一条搭", "先回答几个问题，世界照你的回答来写", _SCRATCH)
_MOST = 6  # 一次最多列这么多个，更多的请他直接说


def _group_question(book: Book) -> list[Slot]:
    groups = library.shelf(book.root)[:_MOST]
    options = [Option(g["name"], g["lead"], f"g:{g['id']}") for g in groups]
    again = "先挑一类打底，后面都能改。没有合适的，直接说你想写的。"
    return [Slot("genre", "想写什么样的世界？", again, (*options, _FROM_SCRATCH), how="key")]


def _template_question(book: Book) -> list[Slot]:
    group = next((g for g in library.shelf(book.root) if f"g:{g['id']}" == chosen(book)), None)
    if group is None:
        return []
    options = [Option(t.name, t.one, f"t:{t.id}") for t in group["templates"][:_MOST]]
    title, again = f"「{group['name']}」里，写哪一种？", "哪一种最接近你想的？都不像就直接说。"
    return [Slot("base", title, again, (*options, _FROM_SCRATCH), how="key")]


def chosen(book: Book) -> str:
    """定下来的底子："t:<模板>"、_SCRATCH、空（没有这种模板，现写），或 "g:<大类>"（还要问是哪一种；问过了仍说不准，就现写）。"""
    choice = ""
    for match, ask in (("base_match", "base"), ("genre_match", "genre")):
        if found := book.done.get(match) or book.done.get(ask, {}).get(ask):
            choice = found["choice"]
            break
    group = next((g for g in library.shelf(book.root) if f"g:{g['id']}" == choice), None)
    return f"t:{group['templates'][0].id}" if group and len(group["templates"]) == 1 else choice


def _match_genre(book: Book) -> Save:
    slot = book.done["genre"]["genre"]
    if slot["choice"] == _SCRATCH or _clicked(slot):
        return _nothing
    if slot["by"] == "ai":
        if not slot["choice"].startswith("g:"):  # 他把列出来的大类都否了，这是另想的一种
            return _nothing
        with book.session() as s:
            words = sheet.author_words(s)
        if not words:  # 一句话都没说过，就用第一类里的第一份
            first = library.shelf(book.root)[0]["templates"][0]
            return lambda s: {"choice": f"t:{first.id}"}
        return _match(book, "\n".join(words), he_left_it=True)
    return _match(book, slot["words"])


def _match_base(book: Book) -> Save:
    slot = book.done["base"].get("base")
    if not slot or slot["choice"]:
        return _nothing
    return _match(book, slot["words"])


def _match(book: Book, said: str, *, he_left_it: bool = False) -> Save:
    found = build.match(book.model_for(Task.WORLD), library.shelf(book.root), said, he_left_it=he_left_it)
    return lambda s: found


def _clicked(slot: dict) -> bool:
    """在卡上点的，不是打字说的：打字说「某某类里的某一种」时，读话的模型也会认成那一类。"""
    return slot["by"] == "picked" and slot["words"] == slot["value"]


# ---- 铺底子之前还要问的 ----


def _template(book: Book) -> library.Template | None:
    kind, _, template_id = chosen(book).partition(":")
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
        slot = book.done["branch"][question.key]
        if slot["choice"] in {o.id for o in question.options}:
            out.append((slot["choice"], ""))
        else:
            out.append((question.options[0].id, f"{question.title}{slot['value']}"))
    return out


def _five_questions(book: Book) -> list[Slot]:
    return [Slot(*x) for x in _FIVE] if chosen(book) == _SCRATCH else []


def _build(book: Book) -> Save:
    template = _template(book)
    said = book.done.get("base_match") or book.done.get("genre_match") or {}
    if template:
        template = template.choose([option for option, _ in _branches(book)])
    else:
        answers = [x for key in ("genre", "base", "five") for x in book.done[key].values()]
        with book.session() as s:
            kind_list = kinds.list_kinds(s)
        told = "\n".join(f"- {x['title']}{x['value']}" for x in answers)
        template = build.write(book.model_for(Task.WORLD), book.background(), told, kind_list)
    tags = {key: said.get(key, "") for key in ("genre", "power", "tone")}

    def save(s: Session) -> dict:
        build.set_main(s, book.novel_id, template, tags)
        s.flush()
        parts = dict.fromkeys(template.entries, template)
        build.lay(book.root, book.novel_id, parts, systems=template.systems)
        return {"template": template.name}

    return save


# ---- 和别人不一样的那一处 ----

_CLASSIC = Option("就用经典的，不改", "先照这类书的老样子写", "classic")


def _ideas(book: Book) -> Save:
    if chosen(book) == _SCRATCH:  # 世界本来就是照他的回答写的
        return _nothing
    ideas, why = _think(book)
    return lambda s: {"ideas": [vars(x) for x in ideas], "why": why}


def _think(book: Book, refused: list[str] = ()) -> tuple[list[Option], str]:
    """选项的 id 是「大小:名字」，改设定时靠它知道要不要逐条过一遍。"""
    writer, reviewer = book.model_for(Task.WORLD), book.model_for(Task.REVIEW)
    ideas, why = twist.think(writer, reviewer, book.background(), book.sheet().text(), refused=refused)
    return [Option(f"{x.one}代价：{x.cost}", x.play, f"{x.size}:{x.name}") for x in ideas], why


def _twist_question(book: Book) -> list[Slot]:
    if not book.done["ideas"]:
        return []
    options = [Option(**x) for x in book.done["ideas"]["ideas"]]
    again = "挑一处动手就够了，别的照经典来。也可以说说你自己的点子。"
    return [Slot("twist", "想在哪一处和别人不一样？", again, (*options, _CLASSIC), how="key")]


def _other_ideas(book: Book, need: list[dict]) -> dict[str, list[Option]]:
    ideas, _ = _think(book, need[0]["refused"])
    return {"twist": ideas or [Option("先照经典的写，以后再说", "", "classic2")]}


def _rewrite(book: Book) -> Save:
    changes, size = [said for _, said in _branches(book) if said], ""
    slot = book.done["twist"].get("twist")
    if slot and not slot["choice"].startswith(_CLASSIC.id):
        size = "" if changes else slot["choice"].partition(":")[0]
        changes.append(slot["value"])
    if not changes:
        return _nothing
    got = twist.rewrite(book.model_for(Task.WORLD), book.background(), book.sheet(), changes, size)

    def save(s: Session) -> dict:
        changed = sheet.apply(s, got["ops"])
        s.flush()
        sheet.put_systems(book.root, book.novel_id, got["systems"])
        return {"changed": changed}

    return save


# ---- 查打架 ----

_ASK_AT_MOST = 2  # 一次最多拿这么多处去问作者，别的用推荐的改法
_KEEP = Option("保留，我是故意的", "两条都不动", "keep")


def _check(book: Book) -> Save:
    changed = book.done["rewrite"].get("changed")
    if not changed:
        return _nothing
    clashes = check.find(book.model_for(Task.WORLD), book.background(), book.sheet(), changed)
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
    clashes = check.find(book.model_for(Task.WORLD), book.background(), book.sheet(), focus, fixed["said"])
    return lambda s: _settle(s, book.novel_id, [(x, x["fixes"][0]) for x in clashes], clashes)


def _settle(s: Session, novel_id: str, settled: list[tuple[dict, dict]], found: list[dict]) -> dict:
    """照选定的改法改设定；found 里能长成故事线的存成候选。"""
    return {
        "changed": [x for _, fix in settled for x in sheet.apply(s, fix["ops"])],
        "clashes": [{"what": x["what"], "did": fix["text"]} for x, fix in settled],
        "lines": check.keep_lines(s, novel_id, found),
    }


# ---- 一键确认 ----

_YES = Option("采纳", "AI 写的和改的全部确认", "yes")
_ONE_BY_ONE = Option("逐条确认", "先往下走，稍后在世界观页一条一条看", "later")
_LEAVE = Option("先留着", "先往下走，稍后再改", "later2")


def _confirm(key: str, title: str) -> list[Slot]:
    return [Slot(key, title, "有要改的直接说，没有就采纳。", (_YES, _ONE_BY_ONE), how="key")]


def _world_confirm(book: Book) -> list[Slot]:
    with book.session() as s:
        waiting = sheet.waiting(s)
    return _confirm("world_ok", "整套世界观这样定，可以吗？") if waiting else []


def _accept(key: str) -> Callable[[Book], Save]:
    def run(book: Book) -> Save:
        slot = book.done[key].get(key)
        if not slot or slot["choice"] != _YES.id:
            return _nothing

        def save(s: Session) -> dict:
            sheet.accept_all(s, but_authors=slot["by"] == "ai")
            return {}

        return save

    return run


# ---- 主角 ----


def _hero(book: Book) -> Save:
    cast = hero.write(book.model_for(Task.WORLD), book.background(), book.sheet())
    resorts = [f"{x.does}代价：{x.cost}" for x in cast.last_resorts]
    return lambda s: {**hero.save(s, cast), "last_resorts": resorts}


def _last_resort_question(book: Book) -> list[Slot]:
    options = tuple(Option(x) for x in book.done["hero"]["last_resorts"])
    title, again = "主角的底牌，选哪一个？", "走到绝路时，他能拿出什么？"
    return [Slot("last_resort", title, again, options)] if options else []


def _accept_hero(book: Book) -> Save:
    accept, slot = _accept("hero_ok")(book), book.done["last_resort"].get("last_resort")

    def save(s: Session) -> dict:
        if slot:
            hero.set_last_resort(s, book.done["hero"]["hero"], slot["value"])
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
    return hero.titles(book.model_for(Task.WORLD), book.background(), book.sheet(), refused)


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
        row.title = row.title or slot["value"].strip("《》 \n")
        return {}

    return save


# ---- 两张表 ----


def suggest(book: Book, key: str, need: list[dict]) -> dict[str, list[Option]]:
    """作者没答上来、或都不要的那几格，另想几个候选。"""
    if own := QUESTIONS[key].suggest:
        return own(book, need)
    answered = [f"{x['title']}{x['value']}" for step in book.done.values() for x in _slots(step)]
    material = "\n".join([*answered, book.sheet().roster()])
    return build.answers(book.model_for(Task.WORLD), book.background(), material, need)


def _slots(step: dict) -> list[dict]:
    return [x for x in step.values() if isinstance(x, dict) and "by" in x]


QUESTIONS = {
    "genre": Question("开一本新书，定下写什么样的世界", _group_question),
    "base": Question("开一本新书，定下用哪一种世界打底", _template_question),
    "branch": Question("这类世界里还没定的事", _branch_question),
    "five": Question("从零搭一个世界，问清它的底子", _five_questions),
    "twist": Question("这本书在哪一处和同类书不一样", _twist_question, _other_ideas),
    "clash": Question("设定里互相打架的地方怎么改", _clash_question),
    "world_ok": Question("整套世界观要不要确认", _world_confirm, lambda book, need: {"world_ok": [_LEAVE]}),
    "last_resort": Question("主角走投无路时的底牌", _last_resort_question),
    "hero_ok": Question(
        "主角要不要确认",
        lambda book: _confirm("hero_ok", "主角这样写，可以吗？"),
        lambda book, need: {"hero_ok": [_LEAVE]},
    ),
    "title": Question(
        "给这本书起名", _title_question, lambda book, need: {"title": _think_titles(book, need[0]["refused"])}
    ),
}
WORKS = {
    "genre_match": Work("找合适的世界模板", "", _match_genre),
    "base_match": Work("找合适的世界模板", "", _match_base),
    "build": Work("搭世界的底子", "搭好了世界的底子", _build),
    "ideas": Work("想不一样的地方", "", _ideas),
    "rewrite": Work("改设定", "把不一样的地方改进了设定", _rewrite),
    "check": Work("检查设定有没有冲突", "改了互相冲突的设定", _check),
    "fix": Work("改有冲突的设定", "按选定的办法改了冲突的设定", _fix),
    "recheck": Work("再检查一遍", "改了互相冲突的设定", _recheck),
    "accept_world": Work("确认世界观", "确认了整套世界观", _accept("world_ok")),
    "hero": Work("写主角", "写了主角和点名的人物", _hero),
    "accept_hero": Work("确认主角", "确认了主角", _accept_hero),
    "titles": Work("想书名", "", _titles),
    "name_book": Work("定书名", "定了书名", _name_book),
}


# ---- 交代 ----


def report(done: dict[str, dict]) -> dict:
    """到现在定了什么、为什么、改了哪几处，给确认卡和最后的交代用。
    decided [{title, value, by, why}]，by 同 asking；changed [{ref, name, note, mine}]，mine 是动了作者自己写的；
    clashes [{what, did}]；lines 存下的故事线候选；people 写了哪些人。"""
    why = {"genre": done.get("genre_match", {}).get("why", ""), "twist": done.get("ideas", {}).get("why", "")}
    works = [done.get(key, {}) for key in ("rewrite", "check", "fix", "recheck")]
    return {
        "template": done.get("build", {}).get("template", ""),
        "decided": [
            {**{k: x[k] for k in ("title", "value", "by")}, "why": why.get(x["key"], "") if x["by"] == "ai" else ""}
            for key in STEPS
            if key in QUESTIONS and key not in ("world_ok", "hero_ok")
            for x in _slots(done.get(key, {}))
        ],
        "changed": [{k: x[k] for k in ("ref", "name", "note", "mine")} for w in works for x in w.get("changed", [])],
        "clashes": [x for w in works for x in w.get("clashes", [])],
        "lines": [x for w in works for x in w.get("lines", [])],
        "people": done.get("hero", {}).get("people", []),
    }
