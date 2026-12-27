"""伏笔：埋了什么、埋在哪、打算在哪收、真的收在哪。可以不挂线。

planted 为假的只是打算埋的：推演记在步上（step_id），那一步拿掉、重推了就跟着没。写进正文以后 planted 为真，位置看章。
收没收只看 closed_chapter_id（is_closed）；close_step_id、close_chapter_id 是打算收在哪。写进这几格的有三处：推演（set_on_step）、
写后更新对着正文（check_off，和带 noted 的 add、close），和作者自己（add、edit、close、reopen）。作者改过的就不再算程序记的（noted 变假）。

收 Session 的函数在调用方的事务里做。
"""

from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import chapterstore, checks, ids, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, Line, Seed, Step, StepChapter
from novel_platform.storage.timeline import Moment, Timeline

CODE_PREFIX = "S"  # 给 AI 看的没收伏笔清单里的短编号 S1、S2……
_NOT_WRITTEN = "这一章还没写。伏笔要写进正文才算埋下，等写完再记"


def is_closed(seed: Seed) -> bool:
    return seed.closed_chapter_id is not None


def _row(s: Session, seed_id: str) -> Seed:
    row = s.get(Seed, ids.check_id(seed_id, "伏笔"))
    if row is None:
        raise NotFound("找不到这笔伏笔")
    return row


def _sorted(s: Session, order: Timeline, rows) -> list[Seed]:
    """按埋下的先后，说不出埋在哪的排最后。"""

    def key(seed: Seed) -> tuple:
        place = order.place_of(seed)
        return (place is None, place.at if place else (), seed.created)

    return sorted(rows, key=key)


def _dict(s: Session, order: Timeline, seed: Seed) -> dict:
    line = seed.line_id and s.get(Line, seed.line_id)
    place = order.place_of(seed)
    cells = ("id", "what", "plan_close", "line_id", "chapter_id", "close_chapter_id", "closed_chapter_id", "planted")
    return {
        **{k: getattr(seed, k) for k in cells},
        "line_name": line.name if line else "",
        "chapter_label": place.label() if place else "",
        "closed": is_closed(seed),
    }


def board(s: Session, order: Timeline) -> list[dict]:
    """线库的伏笔页：正文里埋下的 [{id, text, line_id, planted, planned_close, closed, closed_text}]，只打算埋的不列。
    三个地方都是 {chapter_id, no 全书第几章}，没有是 None；埋的那一章删了，no 是它前面那一章的。"""

    def at(chapter_id: str | None) -> dict | None:
        return {"chapter_id": chapter_id, "no": order.number(chapter_id)} if chapter_id else None

    out = []
    for seed in _sorted(s, order, s.scalars(select(Seed).where(Seed.planted.is_(True)))):
        place, plan = order.place_of(seed), seed.close_chapter_id
        if plan is None and seed.close_step_id:
            theirs = select(StepChapter.chapter_id).where(StepChapter.step_id == seed.close_step_id)
            plan = min(s.scalars(theirs), key=order.number, default=None)
        closed = is_closed(seed)
        out.append(
            {
                "id": seed.id,
                "text": seed.what,
                "line_id": seed.line_id,
                "planted": {"chapter_id": seed.chapter_id, "no": place.chapter_no if place else 0},
                "planned_close": None if closed else at(plan),
                "closed": at(seed.closed_chapter_id),
                "closed_text": seed.closed_text,
            }
        )
    return out


def of_lines(s: Session) -> dict[str, list[dict]]:
    """{线 id: 它的伏笔 [{id, what, plant_step_id, close_step_id, closed}]}，线卡上用；打算埋的也在内。
    埋、收直接记在章上的，步取那一章写的第一步，换不出来是空串。"""
    first_step: dict[str, str] = {}
    links = select(StepChapter.chapter_id, StepChapter.step_id).join(Step, Step.id == StepChapter.step_id)
    for chapter_id, step_id in s.execute(links.order_by(Step.position)):
        first_step.setdefault(chapter_id, step_id)
    out: dict[str, list[dict]] = {}
    for seed in s.scalars(select(Seed).where(Seed.line_id.is_not(None)).order_by(Seed.created)):
        end = seed.closed_chapter_id or seed.close_chapter_id
        steps = {
            "plant_step_id": seed.step_id or first_step.get(seed.chapter_id, ""),
            "close_step_id": seed.close_step_id or first_step.get(end, ""),
        }
        out.setdefault(seed.line_id, []).append(
            {"id": seed.id, "what": seed.what, "closed": is_closed(seed), "closed_text": seed.closed_text, **steps}
        )
    return out


def unclosed_seeds(root: Path, novel_id: str) -> list[dict]:
    """正文里埋了又没收的，按埋下的先后，编号 S1、S2……"""
    with novels.session(root, novel_id) as s:
        order = Timeline(s)
        rows = _sorted(s, order, s.scalars(select(Seed).where(Seed.planted, Seed.closed_chapter_id.is_(None))))
        return [{**_dict(s, order, x), "code": f"{CODE_PREFIX}{n}"} for n, x in enumerate(rows, 1)]


def seeds_of_chapters(s: Session, chapter_ids: list[str]) -> dict[str, dict]:
    """{章 id: {plant 埋在这一章的, close 打算在这一章收的}}，记在章上的和记在这一章的步上的都算。"""
    order, out = Timeline(s), {c: {"plant": [], "close": []} for c in chapter_ids}
    steps_of: dict[str, set] = {c: set() for c in chapter_ids}
    for x in s.scalars(select(StepChapter).where(StepChapter.chapter_id.in_(chapter_ids))):
        steps_of[x.chapter_id].add(x.step_id)
    for seed in s.scalars(select(Seed).order_by(Seed.created, Seed.id)):
        for chapter_id, step_ids in steps_of.items():
            if seed.chapter_id == chapter_id or (not seed.planted and seed.step_id in step_ids):
                out[chapter_id]["plant"].append(_dict(s, order, seed))
            if seed.close_chapter_id == chapter_id or seed.close_step_id in step_ids:
                out[chapter_id]["close"].append(_dict(s, order, seed))
    return out


def seeds_of_chapter(root: Path, novel_id: str, chapter_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return seeds_of_chapters(s, [chapter_id])[chapter_id]


# ---- 推演：打算埋在哪一步、收在哪一步 ----


def new_seed(s: Session, what: str, *, line_id: str | None = None) -> Seed:
    """一笔打算埋的。"""
    row = Seed(id=ids.new_id(s), what=_check_what(what), line_id=line_id, planted=False, created=stamp())
    s.add(row)
    s.flush()
    return row


def on_steps(s: Session, step_ids: list[str]) -> dict[str, dict]:
    """{步 id: {plants: 这一步埋下的, closes: 这一步收了的, recalls: 这一步提到的}}，每笔 {id, what}。"""
    out = {i: {"plants": [], "closes": [], "recalls": []} for i in step_ids}
    mine = Seed.step_id.in_(step_ids) | Seed.close_step_id.in_(step_ids)
    for seed in s.scalars(select(Seed).where(mine).order_by(Seed.created)):
        for column, key in ((seed.step_id, "plants"), (seed.close_step_id, "closes")):
            if column in out:
                out[column][key].append({"id": seed.id, "what": seed.what})
    recalling = select(Step.id, Step.recalls).where(Step.id.in_(step_ids))
    recalled = {step_id: seed_ids for step_id, seed_ids in s.execute(recalling) if seed_ids}
    wanted = {x for seed_ids in recalled.values() for x in seed_ids}
    what = dict(s.execute(select(Seed.id, Seed.what).where(Seed.id.in_(wanted))).all()) if wanted else {}
    for step_id, seed_ids in recalled.items():
        out[step_id]["recalls"] = [{"id": x, "what": what[x]} for x in seed_ids if x in what]
    return out


def set_on_step(s: Session, step_id: str, plants: list[str], closes: list[str]) -> None:
    """这一步埋下哪几笔（几句话，挂在这一步的线上）、收了哪几笔（伏笔 id），整组换掉。"""
    let_go_steps(s, [step_id])
    line_id = s.get_one(Step, step_id).line_id
    for what in plants:
        new_seed(s, what, line_id=line_id).step_id = step_id
    for seed_id in closes:
        _row(s, seed_id).close_step_id = step_id
    s.flush()


def let_go_steps(s: Session, step_ids: list[str]) -> None:
    """这几步要拿掉或重写：只打算埋、还没写进正文的伏笔跟着没；在这里收的伏笔、在这里完的线又算没收、没完。"""
    s.execute(update(Line).where(Line.end_step_id.in_(step_ids)).values(end_step_id=None))
    for seed in s.scalars(select(Seed).where(Seed.close_step_id.in_(step_ids))):
        seed.close_step_id = None
    for seed in s.scalars(select(Seed).where(Seed.step_id.in_(step_ids))):
        if seed.planted:
            seed.step_id = None
        else:
            s.delete(seed)
    s.flush()


def open_for(s: Session, card_id: str, step_ids: list[str]) -> list[dict]:
    """这张卡推到这里还没收的伏笔 [{id, what}]，先埋的在前：正文里埋下的、别的卡打算埋的，和 step_ids（到现在为止的步）埋的。
    后面定好的步会收的不在内：在这里收掉，那一步就没得收了。"""
    later = select(Step.id).where(Step.card_id == card_id, Step.id.not_in(step_ids))
    open_now = select(Seed).where(Seed.close_step_id.is_(None), Seed.closed_chapter_id.is_(None))
    hidden = set(s.scalars(later))
    return [
        {"id": x.id, "what": x.what}
        for x in s.scalars(open_now.order_by(Seed.created))
        if x.step_id not in hidden and (x.planted or x.step_id)
    ]


# ---- 写后更新，和作者自己 ----


def planned_in(s: Session, chapter_id: str) -> list[dict]:
    """这一章打算埋、打算收的伏笔 [{id, what, closes 是收, closed 收掉了}]，写完以后对着正文看。
    已经在别的章埋下、收掉的不在里面：一步跨几章时，每章都会列到它。"""
    here = seeds_of_chapters(s, [chapter_id])[chapter_id]
    out = [
        {"id": x["id"], "what": x["what"], "closes": False, "closed": x["closed"]}
        for x in here["plant"]
        if not x["planted"] or x["chapter_id"] == chapter_id
    ]
    out += [
        {"id": x["id"], "what": x["what"], "closes": True, "closed": x["closed"]}
        for x in here["close"]
        if x["closed_chapter_id"] in (None, chapter_id)
    ]
    return out


def check_off(s: Session, chapter_id: str, planned: dict, written: bool, quote: str = "") -> None:
    """planned_in 的一笔在这一章写出来了没有，quote 是正文原句。没写出来的退回打算：这一章重写过，上一稿里也许有过。
    原来就没有打算在哪一步埋的（作者手记的、程序从正文里记的）、已经在别的章收了的，不退：退了就哪里都看不到它了。"""
    seed = s.get_one(Seed, planned["id"])
    if planned["closes"]:
        seed.closed_chapter_id = chapter_id if written else None
        seed.closed_text = seed.closed_text if written else ""
    elif written:
        seed.planted, seed.chapter_id, seed.quote = True, chapter_id, quote
    elif seed.step_id and seed.closed_chapter_id in (None, chapter_id):
        seed.planted = False


def drop_noted(s: Session, chapter_id: str) -> None:
    """这一章要重写、重新记：程序从上一稿里记下的伏笔拿掉，程序看出来在这一章收了的又算没收。
    作者改过的、挂了线的、别的章收了或打算收的留着。"""
    planned = {x["id"] for x in seeds_of_chapters(s, [chapter_id])[chapter_id]["close"]}
    for seed in s.scalars(select(Seed).where(Seed.closed_chapter_id == chapter_id, Seed.id.not_in(planned))):
        seed.closed_chapter_id, seed.closed_text = None, ""
    for seed in untouched(s, chapter_id):
        s.delete(seed)
    s.flush()


def untouched(s: Session, chapter_id: str) -> list[Seed]:
    """程序从这一章里记下、别处还没用上的。"""
    return [
        x
        for x in s.scalars(select(Seed).where(Seed.chapter_id == chapter_id, Seed.noted, Seed.line_id.is_(None)))
        if not {x.closed_chapter_id, x.close_chapter_id, x.close_step_id} - {None, chapter_id}
    ]


def open_until(s: Session, moment: Moment) -> list[dict]:
    """到那时候为止正文里埋下、还没收的 [{id, what, chapter_no 全书第几章埋的（那一章删了、前面也没有章是 0）, label 埋在哪,
    closed_later, noted 是程序从正文里记的}]，先埋的在前。
    那以后才埋的不在内，那以后才收的仍算没收（closed_later）：在前面的故事卡接着写时，后面的事还没有发生。
    只打算收、还没收的也算没收。"""
    order = Timeline(s)
    until = order.until(moment)
    out = []
    for seed in _sorted(s, order, s.scalars(select(Seed).where(Seed.planted.is_(True)))):
        place, end = order.place_of(seed), order.chapter(seed.closed_chapter_id)
        if place and place.at < until and not (end and end.at < until):
            told = {"chapter_no": place.chapter_no, "label": place.label(), "closed_later": is_closed(seed)}
            out.append({"id": seed.id, "what": seed.what, "noted": seed.noted, **told})
    return out


_TOLD = 30  # 程序记的，最多列最近的这么多个


def shortened(every: list[dict], keep: set[str]) -> list[dict]:
    """every 是 open_until 的结果，截短了给 AI 看：作者手记的、keep 里的（伏笔 id）都留；程序从正文里记的一章就有几个，只留最近的。"""
    first = {x["id"] for x in every if not x["noted"] or x["id"] in keep}
    told = first | {x["id"] for x in [x for x in every if x["id"] not in first][-_TOLD:]}
    return [x for x in every if x["id"] in told]


def referred(refs: list[str]) -> set[str]:
    """引用里的伏笔的 id。"""
    return {ids.id_of(x) for x in refs if x.startswith("seed:")}


def _check_what(what) -> str:
    what = checks.check_text(what, "埋了什么", checks.TEXT_MAX)
    if not what:
        raise InvalidInput("伏笔埋了什么不能为空")
    return what


def _chapter(s: Session, chapter_id: str) -> Chapter:
    row = s.get(Chapter, ids.check_id(chapter_id, "章"))
    if row is None:
        raise NotFound("找不到这一章")
    return row


def _written(s: Session, chapter_id: str) -> str:
    if _chapter(s, chapter_id).status != chapterstore.DONE:
        raise InvalidInput(_NOT_WRITTEN)
    return chapter_id


def add(s: Session, what: str, chapter_id: str, line_id: str | None = None, *, noted: bool = False, quote="") -> str:
    """记一笔埋在正文里的，返回 id。noted 是程序从正文里看出来的，不是作者记的；quote 是正文原句。"""
    row = new_seed(s, what)
    row.planted, row.quote = True, quote
    edit(s, row.id, chapter_id=chapter_id, line_id=line_id)
    row.noted = noted
    s.flush()
    return row.id


def edit(s: Session, seed_id: str, **cells) -> None:
    """作者改 what、chapter_id 埋在哪、line_id 挂哪条线（None 是不挂），没给的不动。"""
    row = _row(s, seed_id)
    if "what" in cells:
        row.what = _check_what(cells["what"])
    if "line_id" in cells:
        if cells["line_id"] is not None and s.get(Line, cells["line_id"]) is None:
            raise NotFound("找不到这条线")
        row.line_id = cells["line_id"]
    if "chapter_id" in cells:
        row.chapter_id = _written(s, cells["chapter_id"])
        row.lost_after, row.lost_order = None, 0
    row.noted = False
    s.flush()


def close(s: Session, seed_id: str, chapter_id: str, text: str = "", *, noted: bool = False) -> None:
    """收在这一章。章写完了就是收了；还没写的算打算收在那里。
    noted 是程序从正文里看出来的：只记收在哪，不算有人这么打算过，重写时靠这个认出来（drop_noted）。"""
    row = _row(s, seed_id)
    row.closed_text = checks.check_text(text, "怎么收的", checks.TEXT_MAX)
    row.closed_chapter_id = chapter_id if _chapter(s, chapter_id).status == chapterstore.DONE else None
    if not noted:
        row.close_chapter_id = chapter_id
        row.noted = False
    s.flush()


def reopen(s: Session, seed_id: str) -> None:
    """又算没收，打算收在哪也一起清掉。"""
    row = _row(s, seed_id)
    row.closed_chapter_id = row.close_chapter_id = row.close_step_id = None
    row.closed_text = ""
    row.noted = False
    s.flush()


def remove(s: Session, seed_id: str) -> None:
    s.delete(_row(s, seed_id))
    s.flush()
