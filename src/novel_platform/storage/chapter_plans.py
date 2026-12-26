"""分章方案：步怎么归成章，和每章的那段话。做的时候、等作者采纳的时候都只存在这里，采纳了才换进章表；读章永远读 chapters。
哪些章不能动、哪几段步要分，也只在这里算。"""

from itertools import groupby

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import chapterstore, checks, ids, issues, route
from novel_platform.storage.files import stamp, today
from novel_platform.storage.filewrites import FileWrites
from novel_platform.storage.models import Chapter, ChapterPlan
from novel_platform.storage.route import Route
from novel_platform.storage.route_graph import outcome

WORKING, READY, USED, DROPPED = "working", "ready", "used", "dropped"
LEFT_OUT = "left_out"  # 步里有的事没有章讲到：issues 里问题的种类
_NOTHING = "没有要分的步：剧情路线图还是空的，或步都在写好的、你改过的章里了"
_NOT_READY = "没有等你采纳的分章方案"
_SAID_MAX = 2000  # 作者的意见、不要的原因最多多少字


def locked(chapter: dict) -> bool:
    """重新分章时不动的：写过正文的，作者改过、亲手加的。chapter 是 Route.chapters 的一项。"""
    return (
        chapter["status"] != chapterstore.PLANNED
        or bool(chapter["touched"])
        or chapter["source"] == checks.AUTHOR_SOURCE
    )


def open_pieces(found: Route) -> list[dict]:
    """空着要分的步 [{after, stage_id, step_ids}]，按先后：不动的章把步隔成几段，一段里换了阶段再隔开，所以章不会跨阶段。
    after 是排在它前面的那一章（不动的），None 是排在最前。等作者选的那一步和它后面的先不分。一段都没有就报错。"""
    waiting = next((x["n"] for x in found.steps if x["options"] and not x["choice"]), len(found.steps) + 1)
    number = {x["id"]: x["n"] for x in found.steps}
    pieces, after, told, freed = [], None, 0, set()  # told：前面的章写到第几步；freed：能重分的章占着的步
    for chapter in [*found.chapters, None]:
        mine = {number[x] for x in chapter["step_ids"]} if chapter else set()
        if chapter and not locked(chapter):
            freed |= mine
            continue
        following = min(mine) if mine else waiting if chapter is None else max({told, *freed}) + 1
        gap = sorted(n for n in {*range(told + 1, following), *freed} if n < waiting)
        for stage_id, steps in groupby((found.steps[n - 1] for n in gap), key=lambda x: x["stage_id"]):
            pieces.append({"after": after, "stage_id": stage_id, "step_ids": [x["id"] for x in steps]})
        told, freed = max({told, *gap, *mine}), set()
        after = chapter and chapter["id"]
    if not pieces:
        raise InvalidInput(_NOTHING)
    return pieces


def _base(found: Route) -> dict:
    """分的时候图是什么样。采纳时再算一遍，不一样就是有人改过。"""
    return {
        "steps": [[x["stage_id"], x["event"], outcome(x)] for x in found.steps],
        "chapters": [
            [x["id"], x["status"], locked(x), x["step_ids"], x["story"] if locked(x) else ""] for x in found.chapters
        ],
    }


def _last(s: Session, card_id: str) -> ChapterPlan | None:
    return s.scalar(select(ChapterPlan).where(ChapterPlan.card_id == card_id))


def _dict(row: ChapterPlan) -> dict:
    return {k: getattr(row, k) for k in ("id", "ask", "items", "notes")}


def report_untold(s: Session, card_id: str, chapter_id: str, left: list[str] = ()) -> None:
    """作者要删这一章，或不让它写某几步了（left 是还留着的）。和别的章合写的步，剩下的章要是都不能重新分，
    它讲的那一截就再也没有章写，记成一个问题。"""
    found = route.look(s, card_id)
    chapter = next((x for x in found.chapters if x["id"] == chapter_id), None)
    for step_id in chapter["step_ids"] if chapter else []:
        others = [x for x in found.chapters if x is not chapter and step_id in x["step_ids"]]
        if step_id not in left and others and all(map(locked, others)):
            text = f"第 {found.step(step_id)['n']} 步有一截没有章写了：{chapter['story'] or chapter['title']}"
            issues.add(s, LEFT_OUT, text, step_id=step_id)


def begin(s: Session, card_id: str, ask: str = "") -> dict:
    """开始分章，返回 {id, ask, items, notes}。上次做了一半、图没变、也没有新的意见，就接着那一份；不然换一份新的。
    没采纳的那一份的意见（含不要它的原因）接着算数。
    notes 说清哪几章跟不上剧情、又因为作者改过没有动。items 每项是 open_pieces 的一段加 chapters
    [{step_ids, about, title, story, end_state}]，还没归好的是空的。"""
    found = route.look(s, card_id)
    base, last, ask = _base(found), _last(s, card_id), checks.check_text(ask, "意见", _SAID_MAX)
    if last and last.state == WORKING and last.base == base and ask in ("", last.ask):
        return _dict(last)
    items = [{**piece, "chapters": []} for piece in open_pieces(found)]
    if last and last.state != USED:
        ask = "\n".join(dict.fromkeys(filter(None, [last.ask, ask])))
    s.execute(delete(ChapterPlan).where(ChapterPlan.card_id == card_id))
    stuck = [
        x["title"] or "没起名的一章"
        for x in found.chapters
        if x["out_of_date"] and x["status"] == chapterstore.PLANNED and locked(x)
    ]
    notes = [f"「{x}」跟不上剧情了，因为是你改过的，没有动。请自己改一下它的章纲" for x in stuck]
    plan = ChapterPlan(id=ids.new_id(s), card_id=card_id, ask=ask, base=base, items=items, notes=notes)
    plan.state, plan.created = WORKING, stamp()
    s.add(plan)
    s.flush()
    return _dict(plan)


def save(s: Session, plan_id: str, **cells) -> None:
    """存下做到哪了：items、notes（要告诉作者的话）、state。"""
    row = s.get(ChapterPlan, plan_id)
    if row is None:
        raise NotFound("找不到这份分章方案")
    for name, value in cells.items():
        setattr(row, name, value)
    s.flush()


def look(s: Session, card_id: str) -> dict | None:
    """给页面看的没处理完的方案：{state, ask, notes, stale, kept 不动的章, replaced 会换掉的章, chapters 新的章}；没有是 None。
    新的章每项 {title, story, first, last}，后两个是从第几步到第几步；还没写到的，前两个是空的。stale 是图又改过，采纳不了。"""
    plan = _last(s, card_id)
    if plan is None or plan.state in (USED, DROPPED):
        return None
    found = route.look(s, card_id)
    number = {x["id"]: x["n"] for x in found.steps}
    old = [{**{k: x[k] for k in ("id", "no", "title", "story")}, "locked": locked(x)} for x in found.chapters]
    return {
        **{k: getattr(plan, k) for k in ("state", "ask", "notes")},
        "stale": plan.base != _base(found),
        "kept": [x for x in old if x["locked"]],
        "replaced": [x for x in old if not x["locked"]],
        "chapters": [
            {
                **{k: chapter.get(k, "") for k in ("title", "story")},
                "first": number.get(chapter["step_ids"][0]),
                "last": number.get(chapter["step_ids"][-1]),
            }
            for item in plan.items
            for chapter in item["chapters"]
        ],
    }


def drop(s: Session, card_id: str, reason: str = "") -> None:
    """不要这一份。原因留给下一次分章。"""
    plan = _last(s, card_id)
    if plan is None or plan.state in (USED, DROPPED):
        raise InvalidInput(_NOT_READY)
    reason = checks.check_text(reason, "原因", _SAID_MAX)
    plan.state, plan.ask = DROPPED, "\n".join(filter(None, [plan.ask, reason]))


def replaces(s: Session, card_id: str) -> bool:
    """采纳会不会换掉已有的章。不会的话做完就能直接生效。"""
    return any(not locked(x) for x in route.look(s, card_id).chapters)


def adopt(s: Session, files: FileWrites, card_id: str) -> str:
    """方案换进章表，返回一句做了什么。不动的章一格不改；步的范围没变的章留着原来的 id，挂在它上面的东西不丢。
    分章以后步或章又改过就整份拒绝。"""
    plan = _last(s, card_id)
    if plan is None or plan.state != READY:
        raise InvalidInput(_NOT_READY)
    found = route.look(s, card_id)
    changed = [say for key, say in (("steps", "剧情的步"), ("chapters", "章")) if plan.base[key] != _base(found)[key]]
    if changed:
        raise InvalidInput(f"这份分章做好以后，{'和'.join(changed)}又改过，对不上了，章没有动。请重新分一次")
    old = [x for x in found.chapters if not locked(x)]
    kept = [x["id"] for x in found.chapters if locked(x)]
    placed, steps_of = {after: [] for after in (None, *kept)}, {}
    for item in plan.items:
        for new in item["chapters"]:
            same = next((x for x in old if x["step_ids"] == new["step_ids"] and x["id"] not in steps_of), None)
            row = s.get(Chapter, same["id"]) if same else _new_row(s, card_id)
            for cell in ("title", "story", "end_state"):
                setattr(row, cell, new[cell])
            row.out_of_date, row.story_synced = False, True
            steps_of[row.id] = new["step_ids"]
            placed[item["after"]].append(row)
    chapterstore.drop_chapters(s, files, card_id, [x["id"] for x in old if x["id"] not in steps_of])
    chapterstore.renumber([*placed[None], *(x for i in kept for x in (s.get(Chapter, i), *placed[i]))])
    s.flush()
    route.set_chapters(s, card_id, steps_of)
    plan.state = USED
    if not old:
        return f"分成了 {len(steps_of)} 章"
    left = f"，{len(kept)} 章写过的、你改过的没动" if kept else ""
    return f"重新分章：{len(old)} 章换成 {len(steps_of)} 章{left}"


def _new_row(s: Session, card_id: str) -> Chapter:
    row = Chapter(id=ids.new_id(s), card_id=card_id, position=0, source="ai", created=today(), touched=[])
    row.status = chapterstore.PLANNED
    s.add(row)
    return row
