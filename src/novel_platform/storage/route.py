"""剧情路线图：一张故事卡的阶段、步、每步的变化，和步对应哪几章。别的模块读写都只经过这里。

读：read 给一份完整的图（Route，见 route_graph），手里有什么、谁知道什么、哪几步受影响，都从它现算；只看阶段、步、章用 look，快得多。
写：每个函数收 Session，在调用方的事务里做；by 说是谁写的（USER 或 AI）。先后怎么排、步属于哪个阶段见 route_order。
AI 展开梗概得来的草稿不在这两个里，另用 read_drafts。

受影响不存成标记。一步写下的时候记住它靠着的东西当时是什么样，以后和现在的比，对不上就是受影响。标记只有三种方式消失：
真的恢复了（改回去、撤销、接回来又有了）；这一步真的重推了（choose，或 cut 以后 add_step）；作者或审核说没关系（settle）。
前一步不算插曲：插曲只是挂在章上，后面的步不接着它。
"""

from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from itertools import pairwise

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, ids, mdsections, route_graph, seeds, setting_changes, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.files import stamp
from novel_platform.storage.models import (
    Chapter,
    Character,
    Entry,
    Issue,
    Line,
    PersonItem,
    Stage,
    Step,
    StepChange,
    StepChapter,
    StepLine,
    StepUse,
)
from novel_platform.storage.route_cells import (
    AI,
    KNOWS,
    SLOW,
    STORY,
    USER,
    ChangeHead,
    Option,
    StageCells,
    StepCells,
    check,
)
from novel_platform.storage.route_graph import (
    HOLD,
    Route,
    hold_ref,
    look,
    read,
    read_drafts,
    step_numbers,
    volume_routes,
)
from novel_platform.storage.route_order import column_of, columns, keep_stage_order

__all__ = [
    "AI",
    "HOLD",
    "KNOWS",
    "USER",
    "Route",
    "add_stage",
    "add_step",
    "assign_line",
    "choose",
    "closed_by",
    "confirm_stage",
    "cut",
    "delete_stage",
    "drop_noted",
    "edit_stage",
    "edit_step",
    "end_stage",
    "group",
    "hold_ref",
    "let_go",
    "let_go_chapter",
    "link_lead_in",
    "look",
    "merge",
    "note_aside",
    "note_result",
    "noted_quotes",
    "noted_result",
    "numbered",
    "outcome_of",
    "read",
    "read_drafts",
    "register",
    "rename_hold",
    "reopen_stage",
    "set_chapters",
    "set_range",
    "settle",
    "split",
    "stage_card",
    "steady",
    "step_card",
    "step_numbers",
    "tell_what_stays",
    "volume_routes",
]  # fmt: skip

_LISTED = 30  # 报错时最多列出手里多少样东西


# ---- 写：公用的 ----


def _row(s: Session, model: type, obj_id: str, label: str):
    row = s.get(model, ids.check_id(obj_id, label))
    if row is None:
        raise NotFound(f"找不到这{label}")
    return row


def _step_row(s: Session, step_id: str) -> Step:
    return _row(s, Step, step_id, "一步")


def _stage_row(s: Session, stage_id: str) -> Stage:
    return _row(s, Stage, stage_id, "个阶段")


def _put(row: Stage | Step, cells: dict, by: str) -> dict:
    """写进行里，返回真的变了的几格 {格子: 原来的}。作者写过的格子，AI 不覆盖；步上他清空了的等于没写过，AI 照样填。"""
    if by == AI:
        cells = {k: v for k, v in cells.items() if k not in row.touched}
    changed = {k: getattr(row, k) for k, v in cells.items() if getattr(row, k) != v}
    for cell in changed:
        setattr(row, cell, cells[cell])
    if by == USER:
        row.touched = list(dict.fromkeys([*row.touched, *changed]))
        if isinstance(row, Step):
            row.noted = row.noted and not changed
            row.touched = [k for k in row.touched if getattr(row, k) not in ("", None, [])]
    return changed


def _outdate(s: Session, step_ids: list[str]) -> None:
    """这几步变了：对应的章跟不上了。程序从正文里记下的插曲不算（作者改过的也是，认得出靠它抄着正文原句）：正文本来就写着它。"""
    mine = StepChapter.step_id.in_(step_ids), Step.quote == ""
    theirs = select(StepChapter.chapter_id).join(Step, Step.id == StepChapter.step_id).where(*mine)
    s.execute(update(Chapter).where(Chapter.id.in_(theirs), Chapter.out_of_date.is_(False)).values(out_of_date=True))


# ---- 写：步 ----


def add_step(
    s: Session,
    stage_id: str,
    cells: dict,
    by: str,
    *,
    before_id: str | None = None,
    changes: list[dict] | None = None,
    uses: list[str] = (),
) -> str:
    """加一步，返回 id。排在这个阶段里 before_id 那一步前面，不给就排在这个阶段最后。cells 见 StepCells。
    changes、uses 见 register；不给 changes 就是还没登记（作者手写的、草稿里的）。
    插在同一章的两步中间，它就算进那一章，那一章标成跟不上。"""
    stage = _stage_row(s, stage_id)
    cells = _check_step(s, cells)
    if cells.get("choice") and not cells.get("choice_by"):
        cells["choice_by"] = by
    column = column_of(s, stage)
    before = column.end_of(stage)
    if before_id is not None:
        before = next((x for x in column.steps_in(stage) if x.id == before_id), None)
        if before is None:
            raise InvalidInput("要排在它前面的那一步不在这个阶段里")
    step = Step(id=ids.new_id(s), card_id=stage.card_id, draft_of=stage.draft_of, created=stamp())
    step.touched, step.options, step.registered = [], [], False
    _put(step, cells, by)
    column.put(step, before)
    steps, at = column.steps, column.steps.index(step)
    previous = steps[at - 1] if at else None
    step.follows = [outcome_of(_leading(steps, step))]
    s.add(step)
    stage.describe_dirty = True
    s.flush()
    if previous is not None and at + 1 < len(steps):
        _join_chapter(s, step, previous, steps[at + 1])
    if changes is not None:
        register(s, step.id, changes, uses)
    return step.id


def outcome_of(step: Step | None) -> str:
    return route_graph.outcome(step and {c.key: getattr(step, c.key) for c in Step.__table__.columns})


def _leading(steps: list[Step], step: Step) -> Step | None:
    """这一步接着的那一步，插曲不算（同 Route._leading）。"""
    return next((x for x in reversed(steps[: steps.index(step)]) if not x.aside), None)


def _join_chapter(s: Session, step: Step, previous: Step, following: Step) -> None:
    def chapters(x: Step) -> set[str]:
        return set(s.scalars(select(StepChapter.chapter_id).where(StepChapter.step_id == x.id)))

    s.add_all(StepChapter(step_id=step.id, chapter_id=c) for c in chapters(previous) & chapters(following))
    s.flush()
    _outdate(s, [step.id])


def _check_step(s: Session, cells: dict, step: Step | None = None) -> dict:
    """step 是要改的那一步，新加的不给。"""
    cells = check(StepCells, cells, step and {"kinds": step.kinds, "viewpoint": step.viewpoint})
    if cells.get("line_id") and s.get(Line, cells["line_id"]) is None:
        raise NotFound("找不到这条线")
    return cells


def edit_step(s: Session, step_id: str, cells: dict, by: str, *, wording_only: bool = False) -> list[str]:
    """改一步的几格，没给的不动；返回真的改了哪几格。作者写过的格子 AI 不覆盖。
    改的是故事本身时，对应的章标成跟不上，这一步要重新登记（registered 变假），下一步自然算受影响。
    只动了标点、空白不算；wording_only 是作者说只改字、意思没变，也不算。"""
    step = _step_row(s, step_id)
    before = outcome_of(step)
    changed = _put(step, _check_step(s, cells, step), by)
    if "choice" in changed and "choice_by" not in cells:
        step.choice_by = by if step.choice else ""
    if wording_only:
        steps = column_of(s, step).steps
        for following in steps[steps.index(step) + 1 :]:
            if _leading(steps, following) is step and before in following.follows:
                following.follows = [*following.follows, outcome_of(step)]
    elif any(
        mdsections.bare(old) != mdsections.bare(getattr(step, cell)) for cell, old in changed.items() if cell in STORY
    ):
        step.registered = False
        _outdate(s, [step_id])
        _describe_again(s, step)
    s.flush()
    return list(changed)


def assign_line(s: Session, step_ids: list[str], line_id: str | None) -> None:
    """作者把几步归到一条线，None 是不归任何线。以后推演不改它。"""
    for step in [_step_row(s, x) for x in step_ids]:
        if step.line_id == line_id:
            continue
        s.execute(update(Line).where(Line.end_step_id == step.id).values(end_step_id=None))
        s.execute(delete(StepLine).where(StepLine.step_id == step.id, StepLine.line_id == line_id))
        edit_step(s, step.id, {"line_id": line_id}, USER)
        step.touched = list(dict.fromkeys([*step.touched, "line_id"]))  # 移出来的空着也是他定的
    s.flush()


def _describe_again(s: Session, step: Step) -> None:
    column_of(s, step).stage_of(step).describe_dirty = True


def choose(s: Session, step_id: str, text: str, by: str, *, why: str = "") -> None:
    """换一个选择：text 是没选的选项之一就用它，不是就当新写的。原来的选择留进 options。作者选的，AI 不能换。
    结果、新情况、登记过的东西、还没点头的新设定都是跟着原来的选择来的，一起清空，等重新推出来。

    换选择和接着的重推要放在同一次改动里（changes.recording，隔了模型调用用 continuing）：分成两次，
    单独撤掉换选择，新结果会留下来配着旧选择。"""
    step = _step_row(s, step_id)
    text = check(StepCells, {"choice": text})["choice"]
    if not text:
        raise InvalidInput("要写明选了什么")
    if text == step.choice:
        return
    if step.choice and step.choice_by == USER and by == AI:
        raise InvalidInput("这一步的选择是作者定的，不能替他换")
    taken = next((x for x in step.options if x["text"] == text), None)
    options = [x for x in step.options if x is not taken]
    if step.choice:
        options.append(_as_option(step))
    step.options = options
    step.choice, step.choice_by = text, by
    step.choice_why = why or (taken["why"] if taken else "")
    step.done, step.result, step.situation, step.situation_good = None, "", "", None
    step.natural, step.natural_ok, step.registered = "", False, False
    step.touched = [x for x in step.touched if x not in STORY - {"event"}] + (["choice"] if by == USER else [])
    step.noted = step.noted and by != USER
    for part in (StepChange, StepUse):
        s.execute(delete(part).where(part.step_id == step_id))
    seeds.let_go_steps(s, [step_id])
    _outdate(s, [step_id])
    _describe_again(s, step)
    step.follows = _with(step.follows, outcome_of(_leading(column_of(s, step).steps, step)))
    setting_edit.drop_unused(s, [step_id])
    s.flush()


def _as_option(step: Step) -> dict:
    """这一步选了的那一条，写成没选的样子。"""
    return Option(text=step.choice, effect=step.result, why=step.choice_why, by=step.choice_by or AI).model_dump()


def _with(accepted: list, now) -> list:
    return accepted if now in accepted else [*accepted, now]


def register(s: Session, step_id: str, changes: list[dict], uses: list[str] = ()) -> list[dict]:
    """登记这一步让什么变了、靠什么成立，整组换掉。返回因此清掉的新设定 [{ref, name}]：还没点头、没有一步再用着的。

    changes 每项 {who, column, name 或 to, unit?, chapter_id?, 加 setting_changes.ItemContent 里这一栏能填的几格}；
    column 是 KNOWS 时只有 who（人物引用，或「读者」）和 name。同一样东西要一直用同一个叫法。
    uses 是 "entry:<id>"、"person:<id>"、holdings 里的 ref（要是这一步之前手里真有的），这一步自己带出来的新设定也要写上。
    变化里说到的人、被它改动的东西自动算进去。

    重新登记不会抹掉受影响的标记：原来就靠着的沿用当时的样子，已经受影响的就算这次没写也留着。
    所以 AI 用 edit_step 真改了一步、让它重新说得通，登记完要跟着 settle；用 choose 重推的不用。
    choose、edit_step、register 放在同一个事务里：中间断开，图上会留下没登记的半步。"""
    step = _step_row(s, step_id)
    if step.draft_of:
        raise InvalidInput("草稿采纳以后才能登记")
    rows = [StepChange(step_id=step.id, position=n, **_check_change(s, x)) for n, x in enumerate(changes, 1)]
    people = [x for row in rows for x in (row.who, row.to) if x and x.startswith(f"{fields.PERSON}:")]
    told = list(dict.fromkeys([*uses, *people]))
    _check_settings(s, step, told)
    touched = [hold_ref(x.who, x.column, x.to or x.name) for x in rows if not (x.delta and x.delta > 0)]
    mine = select(StepUse).where(StepUse.step_id == step.id)
    old = {x.target: {"ref": x.target, "auto": x.auto, "seen": x.seen} for x in s.scalars(mine)}
    new = {ref: {"ref": ref, "auto": ref not in told} for ref in [*told, *touched]}
    for part in (StepChange, StepUse):
        s.execute(delete(part).where(part.step_id == step.id))
    s.add_all(rows)
    step.registered = True
    s.flush()

    route = read(s, step.card_id)
    _check_holds(route, step_id, [x for x in uses if x not in old])
    was, now = route.footing(step_id, old.values())[1], route.footing(step_id, new.values())[1]
    for ref in old | new:
        before, after = old.get(ref), new.get(ref)
        if before and not (after and before["auto"] == after["auto"]) and route_graph.fits(before, was[ref]):
            before = None
        if before or after:
            seen = before["seen"] if before else [now[ref]]
            s.add(StepUse(step_id=step.id, target=ref, auto=(before or after)["auto"], seen=seen))
    s.flush()
    cleared = setting_edit.drop_unused(s)
    s.flush()
    return cleared


def _check_settings(s: Session, step: Step, refs: list[str]) -> None:
    for ref in refs:
        if ref.startswith(HOLD):
            continue
        found = fields.target(s, ref)
        if not isinstance(found, (Entry, Character)):
            raise InvalidInput("用到的只能是设定、人物，或手里的东西")
        origin = select(StepUse.target).where(StepUse.step_id == found.from_step)
        if found.from_step not in ("", step.id) and ref not in s.scalars(origin).all():
            found.from_step = step.id  # 原来带出它的那一步换掉了、不提它了，现在算这一步带出来的


def _check_holds(route: Route, step_id: str, refs: list[str]) -> None:
    """说要用的手里的东西，那时要真有；没有就把手里有什么列出来，给模型改正用。"""
    held = route.holdings(route.step(step_id)["n"] - 1)
    missing = [x for x in refs if x.startswith(HOLD) and x not in {h["ref"] for h in held}]
    if missing:
        have = (
            "；".join(f"{h['who_name']}的{route.name(h['ref'])}（{h['ref']}）" for h in held[:_LISTED]) or "什么都没有"
        )
        raise InvalidInput(f"这一步之前手里没有：{'、'.join(missing)}。这时有：{have}")


def _check_change(s: Session, given: dict) -> dict:
    out = check(ChangeHead, {k: v for k, v in given.items() if k in ChangeHead.model_fields})
    column = out["column"]
    content = {k: v for k, v in given.items() if k not in ChangeHead.model_fields}
    for who in filter(None, (out["who"], out.get("to"))):
        if who.startswith(f"{fields.PERSON}:"):
            fields.target(s, who)
        elif "/" in who or ":" in who:
            raise InvalidInput("人名里不能有「/」和「:」")
    if out.get("to" if column == fields.RELATION else "name") in (None, ""):
        raise InvalidInput("关系要写明对谁" if column == fields.RELATION else "要写明是哪一样")
    if out.get("chapter_id"):
        _row(s, Chapter, out["chapter_id"], "一章")
    if column != KNOWS:
        if not content:  # 没写内容：资源是持有，别的名字就是全部，和 characters.add_item 一样
            content = {"status": fields.HELD} if column == fields.RESOURCE else {"value": out.get("name")}
        return out | setting_changes.check_item(s, column, content).model_dump()
    if content:
        raise InvalidInput("谁知道了什么，只写是谁和哪件事")
    return out


def rename_hold(s: Session, who: str, column: str, old: str, new: str) -> None:
    """作者给人物的一项改了名：各张图里说的是同一样东西，跟着改。图里他已经有另一样叫这个名字就不许改：两样合起来数目会错。"""
    before, after = hold_ref(who, column, old), hold_ref(who, column, new)
    s.flush()
    same = [x for x in s.scalars(select(StepChange).where(StepChange.column == column)) if x.who == who]
    uses = [x for x in s.scalars(select(StepUse)) if x.target in (before, after)]
    if any(x.name == new for x in same) or any(x.target == after for x in uses):
        raise InvalidInput(f"剧情路线图里他已经有一样叫「{new}」的{column}，换个名字")
    for change in same:
        if change.name == old:
            change.name = new
    for use in uses:
        s.add(StepUse(step_id=use.step_id, target=after, auto=use.auto, seen=use.seen))
        s.delete(use)
    for issue in s.scalars(select(Issue)):
        if before in issue.about:
            issue.about = sorted(after if x == before else x for x in issue.about)
    s.flush()


@contextmanager
def steady(s: Session, tables: set[str]) -> Iterator[list[dict]]:
    """倒着还原改动时包在外面，tables 是动到哪几张表。给出一张清单，还原完里面是没照样还原的分界（形状见 restore）。
    阶段的先后不许因此倒过来（见 route_order.keep_stage_order）；撤回来的步、留下的步用着的旧叫法，改成那样东西现在的名字。"""
    names = _item_names(s) if tables & {"steps", "step_changes", "step_uses", "person_items"} else {}
    with keep_stage_order(s, tables) as notes:
        yield notes
    if not names:
        return
    s.expire_all()
    now = _item_names(s)
    taken = {x[:3] for x in now.values()}
    for item_id, (who, column, name, old_names) in now.items():
        was = names[item_id][2] if item_id in names else name
        for old in dict.fromkeys([was, *old_names]):
            if old != name and (who, column, old) not in taken:
                with suppress(InvalidInput):  # 图里两个叫法都有了，说不清是不是同一样，不动
                    rename_hold(s, who, column, old, name)


def _item_names(s: Session) -> dict[str, tuple]:
    rows = s.execute(select(PersonItem).where(PersonItem.name != "")).scalars()
    return {x.id: (ids.make_ref(fields.PERSON, x.person_id), x.column, x.name, x.old_names) for x in rows}


def settle(s: Session, step_ids: list[str]) -> None:
    """作者或审核说没关系：这几步靠着的东西是现在这样也说得通，不再算受影响。
    原来的样子照样算说得通，所以以后撤回去也不会又冒出标记。"""
    if not step_ids:
        return
    route = read(s, _step_row(s, step_ids[0]).card_id)
    for step_id in {x["id"] for x in route.steps}.intersection(step_ids):
        follows, now = route.footing(step_id)
        step = s.get(Step, step_id)
        step.follows = _with(step.follows, follows)
        for use in s.scalars(select(StepUse).where(StepUse.step_id == step_id)):
            if not route_graph.fits({"seen": use.seen}, now[use.target]):
                use.seen = [*use.seen, now[use.target]]
    s.flush()


def cut(s: Session, first_id: str, last_id: str) -> dict:
    """拿掉从 first_id 到 last_id 的步（可以是同一步）。前后的步一格都不动；没有步再用着的新设定一起拿掉。

    重推这一段时先 cut，再把新的步一步步 add_step 进去。返回 {stage_id, before_id, dropped}：前两样就是要传给 add_step 的位置，
    中途停了也接得上；dropped 是拿掉的每一步 [{event, choice, choice_by, options}]，options 里已经带上它原来选的那一条，
    放进新的步，作者走过的路就还看得到。
    接回去以后看 affected，没问题的 settle。只是删步的话，那个阶段空了可以 delete_stage。"""
    column = column_of(s, _step_row(s, first_id))
    if column.rows[0].draft_of:
        raise InvalidInput("草稿里的步不能这样拿掉")
    steps = column.steps
    first, last = route_graph.span([x.id for x in steps], first_id, last_id)
    gone, following = steps[first : last + 1], steps[last + 1 : last + 2]
    stages = {id(x): x for x in map(column.stage_of, gone)}.values()
    home = column.stage_of(gone[0])
    before_id = next((x.id for x in following if column.stage_of(x) is home), None)
    dropped = [
        {
            **{k: getattr(x, k) for k in ("event", "choice", "choice_by")},
            "options": [*x.options, *([_as_option(x)] if x.choice else [])],
        }
        for x in gone
    ]
    _outdate(s, [x.id for x in gone])
    for stage in stages:
        stage.describe_dirty = True
        emptied = all(x in gone for x in column.steps_in(stage))
        if emptied and stage is not home and not stage.premise and not any(getattr(stage, k) for k in stage.touched):
            s.delete(stage)
    seeds.let_go_steps(s, [x.id for x in gone])
    for step in gone:
        s.delete(step)
    s.flush()
    setting_edit.drop_unused(s)
    s.flush()
    return {"stage_id": home.id, "before_id": before_id, "dropped": dropped}


# ---- 写：写完一章，程序记下的插曲 ----


def note_aside(s: Session, chapter_id: str, cells: dict, quote: str) -> None:
    """正文里自己冒出来的一件小事，排在这一章最后；quote 是正文原句。这一章已经有一样的就不重复记。
    故事没有因此改，所以章不标跟不上，阶段的介绍也不用重写。
    没有点的章说不出该排在哪，不记；旧书里一步跨几章、排在哪都会让章和步的先后倒过来的，也不记。"""
    mine = _steps_of(s, chapter_id)
    cells = check(StepCells, {**cells, "aside": True, "noted": True})
    if not mine or any(x.quote == quote or mdsections.bare(x.event) == mdsections.bare(cells["event"]) for x in mine):
        return
    column = column_of(s, mine[0])
    order = {x["id"]: n for n, x in enumerate(look(s, mine[0].card_id).chapters)}
    told = defaultdict(set)
    for step_id, told_in in s.execute(select(StepChapter.step_id, StepChapter.chapter_id)):
        if told_in in order:
            told[step_id].add(order[told_in])
    here = order[chapter_id]
    # 排在它前面的步都不能写到后面的章，排在它后面的都不能写在前面的章
    until = next((n for n, x in enumerate(column.steps) if any(c > here for c in told[x.id])), len(column.steps))
    if any(c < here for x in column.steps[until:] for c in told[x.id]):
        return
    last = max((x for x in column.steps[:until] if x in mine), key=column.steps.index, default=None)
    if last is not None:
        rows = column.rows[column.rows.index(last) + 1 :]
    else:
        rows = column.rows[column.rows.index(column.steps[until]) :]
    step = Step(id=ids.new_id(s), card_id=mine[0].card_id, created=stamp(), registered=True, quote=quote)
    step.touched, step.options = [], []
    _put(step, cells, AI)
    column.put(step, rows[0] if rows else None)
    step.follows = [outcome_of(_leading(column.steps, step))]
    s.add(step)
    s.flush()
    s.add(StepChapter(step_id=step.id, chapter_id=chapter_id))
    s.flush()


def noted_result(step: dict) -> bool:
    """这一步的结果是写完以后从正文里记的，不是定好要写的：办成没有还空着，作者也没写过。step 见 Route.steps。"""
    return bool(step["result"]) and step["done"] is None and "result" not in step["touched"]


def note_result(s: Session, chapter_id: str, result: str) -> None:
    """这一章主要的那个点写出来以后带来了什么，空串是拿掉。作者写过、推演推出来的不动。
    剧情没有因此改：章不标跟不上，后面的步也不算受影响。"""
    found = look(s, _row(s, Chapter, chapter_id, "一章").card_id)
    main = next((x for x in found.steps if chapter_id in x["chapter_ids"] and not x["aside"]), None)
    if main and main["done"] is None and (not main["result"] or noted_result(main)) and main["result"] != result:
        registered = _step_row(s, main["id"]).registered
        edit_step(s, main["id"], {"result": result}, AI, wording_only=True)
        _step_row(s, main["id"]).registered = registered
        s.flush()


def drop_noted(s: Session, chapter_id: str) -> None:
    """这一章要重写、重新记：上一次从正文里记下的插曲、伏笔、影响拿掉，作者动过的、归了线的留着。
    不走 cut：剧情没有改，章不能因此标成跟不上。"""
    gone = _untouched(s, chapter_id)
    seeds.let_go_steps(s, [x.id for x in gone])
    for step in gone:
        s.delete(step)
    seeds.drop_noted(s, chapter_id)
    note_result(s, chapter_id, "")
    s.flush()


def noted_quotes(s: Session, chapter_id: str) -> list[str]:
    """drop_noted 会拿掉的那些，引的是正文哪几句。"""
    return [x.quote for x in [*_untouched(s, chapter_id), *seeds.untouched(s, chapter_id)]]


def _untouched(s: Session, chapter_id: str) -> list[Step]:
    lined = set(s.scalars(select(StepLine.step_id)))
    return [x for x in _steps_of(s, chapter_id) if x.noted and x.line_id is None and x.id not in lined]


def _steps_of(s: Session, chapter_id: str) -> list[Step]:
    s.flush()
    return list(s.scalars(select(Step).join(StepChapter).where(StepChapter.chapter_id == chapter_id)))


# ---- 写：阶段 ----


def add_stage(s: Session, card_id: str, cells: dict, by: str, *, draft_of: str | None = None) -> str:
    """在这张卡最后加一个阶段，返回 id。推出来的步先放进一个没有名字的阶段，归完再起名；只写梗概的就只填 premise。
    draft_of 是 AI 展开的那一张只有梗概的阶段：加的是草稿，采纳以前不在 read 里。"""
    cardstore.card_row(s, card_id)
    if draft_of is not None and _stage_row(s, draft_of).card_id != card_id:
        raise NotFound("找不到这个阶段")
    stage = Stage(id=ids.new_id(s), card_id=card_id, draft_of=draft_of)
    stage.touched, stage.unconfirmed = [], []
    _put(stage, _no_turns_when_slow(check(StageCells, cells), []), by)
    column_of(s, stage).put(stage, None)
    s.add(stage)
    s.flush()
    return stage.id


def edit_stage(s: Session, stage_id: str, cells: dict, by: str, *, confirmed: bool = False) -> list[str]:
    """改阶段的几格，返回真的改了哪几格。作者改过的 AI 不覆盖；AI 改的进 unconfirmed，等作者认，confirmed 为真就不用等。"""
    stage = _stage_row(s, stage_id)
    changed = _put(stage, _no_turns_when_slow(check(StageCells, cells), stage.turns), by)
    if by == USER:
        stage.unconfirmed = [x for x in stage.unconfirmed if x not in cells]
    else:
        stage.describe_dirty = False
        if not confirmed:
            stage.unconfirmed = list(dict.fromkeys([*stage.unconfirmed, *changed]))
    s.flush()
    return list(changed)


def _no_turns_when_slow(cells: dict, now: list[dict]) -> dict:
    """舒缓的阶段不设转折点：定成舒缓时，还没写的去掉，写过的留着。now 是阶段上现在的几个。"""
    if cells.get("pace") != SLOW:
        return cells
    return {**cells, "turns": [x for x in cells.get("turns", now) if x["chapter_id"]]}


def end_stage(s: Session, stage_id: str, by: str) -> None:
    """这个阶段写完了。"""
    _put(_stage_row(s, stage_id), {"ended": True}, by)
    s.flush()


def reopen_stage(s: Session, stage_id: str) -> None:
    """收尾的那一章没了，这个阶段又算没写完。作者自己说结束的、后面已经有阶段的不退：没有别的办法再让它写完。"""
    stage = s.get(Stage, stage_id)
    if stage and look(s, stage.card_id).stages[-1]["id"] == stage_id:
        _put(stage, {"ended": False}, AI)
        s.flush()


def closed_by(s: Session, chapter_ids: list[str]) -> dict[str, str]:
    """这几章里，写完它阶段就完了的 {章 id: 阶段 id}。"""
    ending = s.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids), Chapter.ends_stage)).all()
    out = {}
    for chapter in ending:
        found = look(s, chapter.card_id)
        out[chapter.id] = next(x["stage_id"] for x in found.chapters if x["id"] == chapter.id)
    return {chapter_id: stage_id for chapter_id, stage_id in out.items() if stage_id}


def let_go_chapter(s: Session, chapter_id: str) -> None:
    """这一章马上要被删：只写在它里面的点跟着没。写完它阶段就完了的，见 reopen_stage。"""
    chapter = _row(s, Chapter, chapter_id, "一章")
    found, closed = look(s, chapter.card_id), closed_by(s, [chapter_id])
    gone = [x["id"] for x in found.steps if x["chapter_ids"] == [chapter_id]]
    seeds.let_go_steps(s, gone)
    for step_id in gone:
        s.delete(_step_row(s, step_id))
    for stage_id in closed.values():
        reopen_stage(s, stage_id)
    s.flush()
    setting_edit.drop_unused(s)
    s.flush()


def link_lead_in(s: Session, stage_id: str, step_id: str, *, ask: str = "") -> None:
    """「中间的事」就是这一步；不是哪一步时 step_id 空着，ask 是 asking 等作者说怎么办、noted 只记着。"""
    stage = _stage_row(s, stage_id)
    stage.lead_in_step_id, stage.lead_in_ask = step_id, ask
    s.flush()


def stage_card(s: Session, stage_id: str) -> str:
    """这个阶段（草稿也行）在哪张卡里。"""
    return _stage_row(s, stage_id).card_id


def step_card(s: Session, step_id: str) -> str:
    return _step_row(s, step_id).card_id


def confirm_stage(s: Session, stage_id: str) -> None:
    """作者认了 AI 重写的名称、介绍。"""
    _stage_row(s, stage_id).unconfirmed = []


def delete_stage(s: Session, stage_id: str) -> None:
    """删一个没有步的阶段，它展开出来的草稿一起删。有步的先 cut 或并进别的阶段。草稿的阶段连它的步一起删。"""
    stage = _stage_row(s, stage_id)
    steps = column_of(s, stage).steps_in(stage)
    if steps and not stage.draft_of:
        raise InvalidInput("这个阶段里还有步")
    for step in steps:
        s.delete(step)
    s.delete(stage)
    s.flush()


def set_range(s: Session, stage_id: str, first_id: str, last_id: str) -> None:
    """调分界：这个阶段改成从 first_id 到 last_id，多出来的给前后的阶段，不够的从前后的阶段拿。
    不能把旁边的阶段拿空（那是合并），也不能让头尾的步没有阶段可去（那是拆分）。"""
    stage = _stage_row(s, stage_id)
    column = column_of(s, stage)
    steps, mine = column.steps, column.steps_in(stage)
    first, last = route_graph.span([x.id for x in steps], first_id, last_id)
    if not mine or first > steps.index(mine[-1]) or last < steps.index(mine[0]):
        raise InvalidInput("范围要和这个阶段现在的步有重合")
    start, end = steps.index(mine[0]), steps.index(mine[-1])
    before = column.stage_of(steps[start - 1]) if start else None
    after = column.stage_of(steps[end + 1]) if end + 1 < len(steps) else None
    if (first > start and before is None) or (last < end and after is None):
        raise InvalidInput("移出去的步没有相邻的阶段可以放，请用「从此处拆分」")
    outside = [column.stage_of(x) for x in steps[:first] + steps[last + 1 :]]
    if any(x is not stage and x not in outside for x in map(column.stage_of, steps[first : last + 1])):
        raise InvalidInput("不能把旁边的阶段整个拿走，请用「与前一张合并」")
    if first != start:
        column.move_border(stage, steps[first])
        before.describe_dirty = stage.describe_dirty = True
    if last != end:
        column.move_border(after, steps[last + 1])
        after.describe_dirty = stage.describe_dirty = True
    s.flush()


def split(s: Session, step_id: str) -> str:
    """从这一步起拆成新的阶段，返回新阶段的 id。原来的名称和介绍归步多的那一半，等 AI 重写。"""
    step = _step_row(s, step_id)
    column = column_of(s, step)
    old = column.stage_of(step)
    mine = column.steps_in(old)
    at = mine.index(step)
    if at == 0:
        raise InvalidInput("这一步已经是阶段的第一步了")
    new = Stage(id=ids.new_id(s), card_id=old.card_id, draft_of=old.draft_of, name="", intro="")
    new.touched, new.unconfirmed = [], []
    column.put(new, step)
    if len(mine) - at > at:
        named = ("name", "intro")
        for cell in named:
            setattr(new, cell, getattr(old, cell))
            setattr(old, cell, "")
        for marks in ("touched", "unconfirmed"):
            setattr(new, marks, [x for x in getattr(old, marks) if x in named])
            setattr(old, marks, [x for x in getattr(old, marks) if x not in named])
    old.describe_dirty = new.describe_dirty = True
    s.add(new)
    s.flush()
    return new.id


def merge(s: Session, stage_id: str) -> str:
    """并进前一个阶段，返回前一个的 id。名称和介绍：作者写过的留下，两边都是作者写的就拼起来，都不是就留步多的那一张的。
    梗概拼起来，预计章数相加；作者写的「中间的事」现在落在阶段里面，接进介绍。带着草稿的梗概张要先采纳或丢掉草稿。"""
    stage = _stage_row(s, stage_id)
    column = column_of(s, stage)
    at = column.stages.index(stage)
    if at == 0:
        raise InvalidInput("前面没有阶段可以合并")
    into = column.stages[at - 1]
    if s.scalar(select(Stage.id).where(Stage.draft_of.in_([stage.id, into.id])).limit(1)):
        raise InvalidInput("这张梗概还有没采纳的草稿，先采纳或忽略草稿再合并")
    longer = stage if len(column.steps_in(stage)) > len(column.steps_in(into)) else into
    if "lead_in" in stage.touched and stage.lead_in:
        stage.intro = "\n".join(filter(None, [stage.lead_in, stage.intro if "intro" in stage.touched else ""]))
        stage.touched = list(dict.fromkeys([*stage.touched, "intro"]))
    for cell, gap in (("name", "、"), ("intro", "\n"), ("premise", "\n")):
        _blend(into, stage, cell, gap, longer)
    if stage.est_chapters:
        into.est_chapters = (into.est_chapters or 0) + stage.est_chapters
        if "est_chapters" in stage.touched:
            into.touched = list(dict.fromkeys([*into.touched, "est_chapters"]))
    if column.steps_in(stage):
        into.describe_dirty = True
    s.delete(stage)
    s.flush()
    return into.id


def _blend(into: Stage, stage: Stage, cell: str, gap: str, longer: Stage) -> None:
    """合并时一格留谁的：作者写过的优先，梗概都算作者写的。标记跟着字走。"""
    written = [x for x in (into, stage) if getattr(x, cell) and (cell in x.touched or cell == "premise")]
    source = written or [next((x for x in (longer, into, stage) if getattr(x, cell)), into)]
    unconfirmed = not written and cell in source[0].unconfirmed
    setattr(into, cell, gap.join(dict.fromkeys(getattr(x, cell) for x in source)))
    into.touched = [x for x in into.touched if x != cell] + ([cell] if any(cell in x.touched for x in source) else [])
    into.unconfirmed = [x for x in into.unconfirmed if x != cell] + ([cell] if unconfirmed else [])


def group(s: Session, first_id: str, last_id: str) -> str:
    """这几步归成一个阶段，返回它的 id：头尾落在别的阶段中间就先拆开，再把中间的都并起来。"""
    step = _step_row(s, first_id)
    column = column_of(s, step)
    steps = column.steps
    first, last = route_graph.span([x.id for x in steps], first_id, last_id)
    if last + 1 < len(steps) and column.stage_of(steps[last + 1]) is column.stage_of(steps[last]):
        split(s, steps[last + 1].id)
    if first and column.stage_of(steps[first - 1]) is column.stage_of(steps[first]):
        split(s, first_id)
    column = column_of(s, step)
    home, stage_id = column.stage_of(steps[first]).id, column.stage_of(steps[last]).id
    while stage_id != home:
        stage_id = merge(s, stage_id)
    return home


# ---- 写：步和章 ----


def set_chapters(s: Session, card_id: str, steps_of: dict[str, list[str]]) -> None:
    """这几章各写哪几步 {章 id: [步 id]}，没提到的章不动。全卡合起来，章的先后不能和步的先后倒过来。"""
    route = look(s, card_id)
    step_no = {x["id"]: x["n"] for x in route.steps}
    chapter_no = {x["id"]: n for n, x in enumerate(route.chapters)}
    if not steps_of.keys() <= chapter_no.keys() or any(x not in step_no for xs in steps_of.values() for x in xs):
        raise NotFound("找不到这一章或这一步")
    wanted = {x["id"]: x["step_ids"] for x in route.chapters} | steps_of
    pairs = sorted((step_no[x], chapter_no[c]) for c, xs in wanted.items() for x in xs)
    if any(earlier[1] > later[1] for earlier, later in pairwise(pairs)):
        raise InvalidInput("前面的步不能写在后面的章里")
    s.execute(delete(StepChapter).where(StepChapter.chapter_id.in_(steps_of)))
    s.add_all(StepChapter(step_id=x, chapter_id=c) for c, xs in steps_of.items() for x in dict.fromkeys(xs))
    s.flush()


# ---- 删卡 ----


def numbered(s: Session, stage_ids: list[str]) -> dict[str, dict[str, tuple[int, str]]]:
    """这几个阶段在的那几张卡，每一步是第几步、什么时候加的 {阶段 id: {步 id: (第几步, 时间)}}，一张卡只取一个阶段。
    撤销之前先记下，给 tell_what_stays 用。"""
    cards = {x.card_id: x.id for x in s.scalars(select(Stage).where(Stage.id.in_(stage_ids), Stage.draft_of.is_(None)))}
    return {
        stage_id: {x["id"]: (x["n"], s.get(Step, x["id"]).created) for x in look(s, card_id).steps}
        for card_id, stage_id in cards.items()
    }


def tell_what_stays(s: Session, kept: list[dict], before: dict[str, dict[str, tuple[int, str]]]) -> None:
    """撤销拿掉了几步，后来接着它们推的还在：在清单里说清留下的是第几步。"""
    for stage_id, steps in before.items():
        alive = set(s.scalars(select(Step.id).where(Step.id.in_(steps))))
        held = any(x["table"] == "stages" and x["key"].get("id") == stage_id and x["column"] is None for x in kept)
        gone = max((made for i, (_, made) in steps.items() if i not in alive), default="" if held else None)
        left = [n for i, (n, made) in steps.items() if i in alive and gone is not None and made > gone]
        if not left:
            continue
        kept[:] = [
            x for x in kept if x["table"] != "stages" or x["column"] is not None
        ]  # 「阶段下面还挂着东西」他看不懂
        which = f"第 {min(left)}～{max(left)} 件事" if len(left) > 1 else f"第 {left[0]} 件事"
        told = {"label": f"路线图上的{which}", "name": "", "reason": "接着这几件写的，会留在图上"}
        kept.append({"table": "stages", "key": {"id": stage_id}, "column": None, **told})


def let_go(s: Session, card_id: str) -> None:
    """这张卡马上要被删。阶段、步、问题由外键带走，这里只管它带出来、还没点头的新设定，和只打算埋的伏笔。"""
    steps = [x.id for x in columns(s, [card_id])[card_id][0].steps]
    setting_edit.drop_unused(s, steps)
    seeds.let_go_steps(s, steps)
