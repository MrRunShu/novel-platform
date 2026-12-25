"""伏笔（seeds 表）的存取：埋了什么、在哪章、打算在哪收、挂哪条线（可以不挂）。

伏笔有三种状态，都不存、由别的数据算（seed_status 只此一处）：计划中（规划时写下、还没写出来，planted 为假、也没有线上的记录）、
已埋（planted 为真，或有 record_id 指向埋下它的那条线上记录）、已收（有一条已确认的节点指着它收）。
伏笔视图（list_seeds）＝ seeds 表的行：伏笔只有这一处来源，和规划的「没收的伏笔」清单口径一致。

对外一律是字典；root/novel_id 开头的函数各开一个事务，收 Session 的函数给规划落库（cardplan）在自己的事务里用。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, chapterstore, checks, ids, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, Line, LineEntry, LineRecord, Seed, Step
from novel_platform.storage.timeline import Place, Timeline

PLANNED, PLANTED, CLOSED = "planned", "planted", "closed"
STATUSES = (PLANNED, PLANTED, CLOSED)
SEED_FIELDS = ("what", "plan_close", "line_id", "chapter_id", "close_chapter_id", "record_id")
_SNAPSHOT_COLUMNS = (
    "id",
    "what",
    "plan_close",
    "line_id",
    "chapter_id",
    "close_chapter_id",
    "record_id",
    "planted",
    "created",
)
CODE_PREFIX = "S"  # 给规划看的没收伏笔清单里的短编号 S1、S2……
CHAPTER_DONE = "这一章已经写完，计划里的伏笔不能再改"


# ---- 状态和位置 ----


def _closed_ids(s: Session) -> set[str]:
    """已收的伏笔 id：有一条已确认的记录，在某条线上收了它。"""
    return set(
        s.scalars(
            select(LineEntry.closes_seed_id)
            .join(LineRecord, LineRecord.id == LineEntry.record_id)
            .where(LineEntry.closes_seed_id.is_not(None), LineRecord.state == "")
        )
    )


def is_planted(seed: Seed) -> bool:
    return bool(seed.planted or seed.record_id)


def seed_status(seed: Seed, closed: set[str]) -> str:
    if seed.id in closed:
        return CLOSED
    return PLANTED if is_planted(seed) else PLANNED


def _place(s: Session, t: Timeline, seed: Seed) -> Place | None:
    """埋在哪：有线上的记录以记录为准。"""
    return t.place_of(s.get(LineRecord, seed.record_id) if seed.record_id else seed)


def _seed_dict(t: Timeline, seed: Seed, closed: set[str], line_names: dict[str, str], place: Place | None) -> dict:
    """place 是 _place 的结果，调用方要排序也要用，所以由它传进来。volume_id、volume_name 是埋在哪一卷
    （不在任何卷里、还没有位置都是 None、空串）；chapter_label、close_label 是 "卷名·卡名·全书第 3 章"。"""
    close_place = t.chapter(seed.close_chapter_id) if seed.close_chapter_id else None
    return {
        "id": seed.id,
        "what": seed.what,
        "plan_close": seed.plan_close,
        "line_id": seed.line_id,
        "line_name": line_names.get(seed.line_id, "") if seed.line_id else "",
        "chapter_id": seed.chapter_id,
        "close_chapter_id": seed.close_chapter_id,
        "record_id": seed.record_id,
        "planted": is_planted(seed),
        "status": seed_status(seed, closed),
        "volume_id": place.volume_id if place else None,
        "volume_name": place.volume_name if place else "",
        "chapter_label": place.label() if place else "",
        "close_label": close_place.label() if close_place else "",
    }


def _line_names(s: Session) -> dict[str, str]:
    return dict(s.execute(select(Line.id, Line.name)).all())


# ---- 校验 ----


def _alive(s: Session, model, obj_id, label: str):
    """可空外键的入口校验：None 原样放过，给了就必须存在。"""
    if obj_id is None:
        return None
    ids.check_id(obj_id, label)
    if s.get(model, obj_id) is None:
        raise NotFound(f"找不到这个{label}")
    return obj_id


def check_what(value) -> str:
    """伏笔「埋了什么」的校验（建、改、线上记录改埋下共用）：规整后的文字，空的报错。"""
    what = checks.check_text(value, "埋了什么", checks.TEXT_MAX)
    if not what:
        raise InvalidInput("伏笔埋了什么不能为空")
    return what


def _checked_fields(s: Session, fields: dict) -> dict:
    """伏笔字段的入口校验（建、改共用）：键必须在 SEED_FIELDS 里，返回规整后的值；没给的键不出现。"""
    unknown = set(fields) - set(SEED_FIELDS)
    if unknown:
        raise InvalidInput(f"伏笔没有这些字段可改：{', '.join(sorted(unknown))}")
    out = {}
    for name, value in fields.items():
        if name == "what":
            out[name] = check_what(value)
        elif name == "plan_close":
            out[name] = checks.check_text(value, "打算在哪收", checks.TEXT_MAX)
        elif name == "line_id":
            out[name] = _alive(s, Line, value, "线")
        elif name == "record_id":
            out[name] = _alive(s, LineRecord, value, "记录")
        else:
            out[name] = _alive(s, Chapter, value, "章")
    return out


def _seed_row(s: Session, seed_id) -> Seed:
    ids.check_id(seed_id, "伏笔")
    row = s.get(Seed, seed_id)
    if row is None:
        raise NotFound("找不到这笔伏笔")
    return row


def new_seed(s: Session, *, planted: bool = False, **fields) -> Seed:
    """加一笔伏笔（手动记、规划落库、线上记录埋下共用）。fields 取 SEED_FIELDS 里的。"""
    fields = _checked_fields(s, fields)
    if "what" not in fields:
        raise InvalidInput("伏笔要写埋了什么")
    row = Seed(id=ids.new_id(s), created=stamp(), planted=planted, **fields)
    s.add(row)
    s.flush()
    return row


# ---- 推演：打算埋在哪一步、收在哪一步 ----


def on_steps(s: Session, step_ids: list[str]) -> dict[str, dict]:
    """{步 id: {plants: 这一步埋下的, closes: 这一步收了的}}，每笔 {id, what}。"""
    out = {i: {"plants": [], "closes": []} for i in step_ids}
    mine = Seed.step_id.in_(step_ids) | Seed.close_step_id.in_(step_ids)
    for seed in s.scalars(select(Seed).where(mine).order_by(Seed.created)):
        for column, key in ((seed.step_id, "plants"), (seed.close_step_id, "closes")):
            if column in out:
                out[column][key].append({"id": seed.id, "what": seed.what})
    return out


def set_on_step(s: Session, step_id: str, plants: list[str], closes: list[str]) -> None:
    """这一步埋下哪几笔（几句话）、收了哪几笔（伏笔 id），整组换掉。"""
    let_go_steps(s, [step_id])
    for what in plants:
        new_seed(s, what=what).step_id = step_id
    for seed_id in closes:
        _seed_row(s, seed_id).close_step_id = step_id
    s.flush()


def let_go_steps(s: Session, step_ids: list[str]) -> None:
    """这几步要拿掉或重写：只打算埋、还没写进正文的伏笔跟着没，在这里收的又算没收。"""
    for seed in s.scalars(select(Seed).where(Seed.close_step_id.in_(step_ids))):
        seed.close_step_id = None
    for seed in s.scalars(select(Seed).where(Seed.step_id.in_(step_ids))):
        if is_planted(seed):
            seed.step_id = None
        else:
            s.delete(seed)
    s.flush()


def open_for(s: Session, card_id: str, step_ids: list[str]) -> list[dict]:
    """这张卡推到这里还没收的伏笔 [{id, what}]，先埋的在前：正文里埋下的、别的卡打算埋的，和 step_ids（到现在为止的步）埋的。
    后面定好的步会收的不在内：在这里收掉，那一步就没得收了。"""
    later = select(Step.id).where(Step.card_id == card_id, Step.id.not_in(step_ids))
    rows = select(Seed).where(Seed.close_step_id.is_(None)).order_by(Seed.created)
    closed, hidden = _closed_ids(s), set(s.scalars(later))
    return [
        {"id": x.id, "what": x.what}
        for x in s.scalars(rows)
        if x.id not in closed and x.step_id not in hidden and (is_planted(x) or x.step_id)
    ]


# ---- 读 ----


def _reference_line_ids(s: Session) -> set[str]:
    """参照线的 id：参照线不写进正文，它上面的伏笔不进伏笔视图，也不算"没收的伏笔"（两处口径一致，只在这里取）。"""
    return set(s.scalars(select(Line.id).where(Line.is_reference.is_(True))))


def list_seeds(root: Path, novel_id: str, *, status: str | None = None) -> list[dict]:
    """伏笔视图：seeds 表的行（计划中、手动记的、线上记录埋下的）。不列参照线上的伏笔。按埋下的先后，还没有位置的排最后。
    每项 {id, what, plan_close, line_id, line_name, status, volume_id, volume_name, chapter_label, close_label, record_id}。
    status 取 planned/planted/closed。"""
    if status is not None and status not in STATUSES:
        raise InvalidInput(f"伏笔的状态只能是 {' / '.join(STATUSES)}：{status!r}")
    with novels.session(root, novel_id) as s:
        closed, names = _closed_ids(s), _line_names(s)
        reference = _reference_line_ids(s)
        t = Timeline(s)
        items = []
        for seed in s.scalars(select(Seed)):
            if seed.line_id in reference:
                continue
            place = _place(s, t, seed)
            items.append(
                (place is None, place.at if place else (), seed.created, _seed_dict(t, seed, closed, names, place))
            )
        items.sort(key=lambda x: x[:3])
        return [item for *_, item in items if status is None or item["status"] == status]


def seeds_of_chapters(s: Session, chapter_ids: list[str]) -> dict[str, dict]:
    """章 id -> {plant: 这一章计划埋或已埋的伏笔, close: 计划在这一章收的伏笔}（伏笔字典同 list_seeds 里 kind 为 seed 的项）。"""
    closed, names, t = _closed_ids(s), _line_names(s), Timeline(s)
    out = {c: {"plant": [], "close": []} for c in chapter_ids}
    rows = s.scalars(
        select(Seed)
        .where(Seed.chapter_id.in_(chapter_ids) | Seed.close_chapter_id.in_(chapter_ids))
        .order_by(Seed.created, Seed.id)
    )
    for seed in rows:
        item = _seed_dict(t, seed, closed, names, _place(s, t, seed))
        if seed.chapter_id in out:
            out[seed.chapter_id]["plant"].append(item)
        if seed.close_chapter_id in out:
            out[seed.close_chapter_id]["close"].append(item)
    return out


def seeds_of_card_chapters(root: Path, novel_id: str, chapter_ids: list[str]) -> dict[str, dict]:
    """一批章一次取完伏笔：章 id -> {plant, close}（列章接口用，免得每章各开一个事务）。"""
    with novels.session(root, novel_id) as s:
        return seeds_of_chapters(s, chapter_ids)


def seeds_of_chapter(root: Path, novel_id: str, chapter_id: str) -> dict:
    """{plant, close}：这一章计划埋或已埋的、计划在这一章收的伏笔。"""
    with novels.session(root, novel_id) as s:
        _alive(s, Chapter, ids.check_id(chapter_id, "章"), "章")
        return seeds_of_chapters(s, [chapter_id])[chapter_id]


def _unclosed(s: Session) -> list[dict]:
    """已埋又没收的伏笔，按埋下的先后，编号 S1、S2……（给规划看；计划中的不算：它们还没发生）。"""
    closed, names, reference = _closed_ids(s), _line_names(s), _reference_line_ids(s)
    t = Timeline(s)
    found = []
    for seed in s.scalars(select(Seed)):
        if is_planted(seed) and seed.id not in closed and seed.line_id not in reference:
            place = _place(s, t, seed)
            found.append((place.at if place else (), seed.created, _seed_dict(t, seed, closed, names, place)))
    found.sort(key=lambda x: x[:2])
    return [{**item, "code": f"{CODE_PREFIX}{n}"} for n, (_, _, item) in enumerate(found, 1)]


def unclosed_seeds(root: Path, novel_id: str) -> list[dict]:
    with novels.session(root, novel_id) as s:
        return _unclosed(s)


def card_seeds(root: Path, novel_id: str, card_id: str) -> dict:
    """一张卡的伏笔面板：{unclosed: 全书没收的伏笔（每项多一个 close_here：计划在这张卡收）, planned_close: 计划在这张卡的章里收的伏笔}。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        chapter_ids = list(s.scalars(select(Chapter.id).where(Chapter.card_id == card_id)))
        here = {x["id"]: x for c in seeds_of_chapters(s, chapter_ids).values() for x in c["close"]}
        return {
            "unclosed": [{**x, "close_here": x["id"] in here} for x in _unclosed(s)],
            "planned_close": list(here.values()),
        }


# ---- 手动增删改 ----


def add_seed(root: Path, novel_id: str, what: str, **fields) -> dict:
    """手动记一笔伏笔。fields 取 SEED_FIELDS 里除 what 以外的：线（可不挂）、埋在哪章、打算在哪收、计划在哪章收、
    对应的线上记录（给了它就算已埋：给一条线上记录记一笔埋下）。"""
    if fields.get("record_id") and isinstance(what, str) and len(what.strip()) > checks.TEXT_MAX:
        # 线上记录原文可以到 2000 字，伏笔的 what 最长 TEXT_MAX：给记录建行时 what 取的是原文，超长就截断，不让用户收不了
        what = what.strip()[: checks.TEXT_MAX - 1] + "…"
    with novels.session(root, novel_id) as s:
        row = new_seed(s, what=what, **fields)
        t = Timeline(s)
        return _seed_dict(t, row, _closed_ids(s), _line_names(s), _place(s, t, row))


def edit_seed(root: Path, novel_id: str, seed_id: str, **fields) -> None:
    """改伏笔：改挂到别的线、改成不挂线（line_id 给 None）、改打算在哪收等；没给的不动。"""
    with novels.session(root, novel_id) as s:
        row = _seed_row(s, seed_id)
        for name, value in _checked_fields(s, fields).items():
            setattr(row, name, value)
        if "chapter_id" in fields:
            row.lost_after, row.lost_order = None, 0  # 作者重新说了埋在哪


def delete_seed(root: Path, novel_id: str, seed_id: str) -> None:
    """删伏笔。已经有节点收了它时不让删：外键会把那个节点的"收了哪一笔"悄悄清空。"""
    with novels.session(root, novel_id) as s:
        row = _seed_row(s, seed_id)
        if s.scalar(select(LineEntry.record_id).where(LineEntry.closes_seed_id == seed_id).limit(1)) is not None:
            raise InvalidInput("已经有节点收了这笔伏笔，先改那个节点")
        s.delete(row)


def mark_planted(s: Session, seed: Seed, chapter_id: str, record_id: str | None = None) -> None:
    """写完这一章后确认伏笔真的写出来了：置已埋、位置取这一章；对得上线上的记录时一并记下 record_id（成为那条记录埋下的伏笔）。"""
    seed.planted, seed.chapter_id = True, chapter_id
    if record_id is not None:
        seed.record_id = record_id


# ---- 规划落库 ----


def _plan_target(s: Session, seed_id) -> Seed:
    """规划要收的伏笔：必须存在、而且已经埋下。"""
    seed = _seed_row(s, seed_id)
    if not is_planted(seed):
        raise InvalidInput("规划要收的伏笔还没埋下")
    return seed


def apply_plan_seeds(s: Session, chapters: list[Chapter], specs: list[dict | None]) -> None:
    """规划落库：chapters 是这张卡落库后的章行（按章表先后），specs 和它一一对应，每项是
    {plant: [{what, plan_close, line_id(可空)}], close: [{seed_id} | {plant: [章号, 序号]}]}，没有要处理的（沿用的章）是 None。
    plant 建成"计划中"的伏笔、挂在这一章；close 把那笔伏笔的"计划在哪章收"设成这一章。
    {plant: [章号, 序号]} 指同一次规划里更早的某章写的第几笔 plant（章号从 1 起）。章已经落库、flush 过。"""
    made: dict[tuple[int, int], Seed] = {}
    for number, (row, spec) in enumerate(zip(chapters, specs, strict=True), 1):
        for index, item in enumerate((spec or {}).get("plant", []), 1):
            made[(number, index)] = new_seed(
                s,
                what=item["what"],
                plan_close=item.get("plan_close", ""),
                line_id=item.get("line_id"),
                chapter_id=row.id,
            )
    for number, (row, spec) in enumerate(zip(chapters, specs, strict=True), 1):
        for item in (spec or {}).get("close", []):
            if "seed_id" in item:
                seed = _plan_target(s, item["seed_id"])
            else:
                key = tuple(item["plant"])
                if key not in made or key[0] >= number:
                    raise InvalidInput(f"第 {number} 章要收的伏笔必须是更早的章里埋的：{list(key)}")
                seed = made[key]
            seed.close_chapter_id = row.id


def update_chapter_plan(root: Path, novel_id: str, card_id: str, chapter_id: str, fields: dict) -> None:
    """改章计划：fields 里的 plant、close 是这一章的伏笔，其余交给 chapterstore 改章字段，同一个事务全成功或全不改。
    plant 是 [{id(可空), what, plan_close, line_id}]：带 id 的改那一笔，不带的新建，这一章原有的计划中伏笔不在里面的删掉；
    close 是 [{seed_id}]：整体替换"计划在这一章收"的伏笔。写完的章不能再改这两项。"""
    rest = {k: v for k, v in fields.items() if k not in ("plant", "close")}
    with novels.session(root, novel_id) as s:
        row = chapterstore.apply_chapter_fields(s, card_id, chapter_id, rest)
        if fields.get("plant") is None and fields.get("close") is None:
            return
        if row.status == chapterstore.DONE:
            raise InvalidInput(CHAPTER_DONE)
        if fields.get("plant") is not None:
            _replace_planned(s, row, fields["plant"])
        if fields.get("close") is not None:
            _replace_closes(s, row, fields["close"])


def _replace_planned(s: Session, chapter: Chapter, items) -> None:
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise InvalidInput("本章埋的伏笔必须是列表，每一项是 {what, plan_close, line_id}")
    mine = {x.id: x for x in s.scalars(select(Seed).where(Seed.chapter_id == chapter.id, Seed.planted.is_(False)))}
    keep = set()
    for item in items:
        fields = {k: item[k] for k in ("what", "plan_close", "line_id") if k in item}
        if item.get("id") is None:
            new_seed(s, chapter_id=chapter.id, **fields)
        elif item["id"] in mine:
            keep.add(item["id"])
            for name, value in _checked_fields(s, fields).items():
                setattr(mine[item["id"]], name, value)
        else:
            raise InvalidInput("只能改这一章计划埋的伏笔")
    for seed_id, seed in mine.items():
        if seed_id not in keep:
            s.delete(seed)


def _replace_closes(s: Session, chapter: Chapter, items) -> None:
    if not isinstance(items, list) or not all(isinstance(i, dict) and "seed_id" in i for i in items):
        raise InvalidInput("本章收的伏笔必须是列表，每一项是 {seed_id}")
    wanted = {i["seed_id"] for i in items}
    for seed_id in wanted:
        _plan_target(s, seed_id).close_chapter_id = chapter.id
    for seed in s.scalars(select(Seed).where(Seed.close_chapter_id == chapter.id, Seed.id.not_in(wanted))):
        seed.close_chapter_id = None


# ---- 重新规划的快照：拒绝重新规划时把计划中的伏笔原样还原 ----


def snapshot(s: Session, chapter_ids: list[str]) -> dict:
    """这些章名下计划中的伏笔（所有列）；加计划在这些章收的其他伏笔 [{seed_id, chapter_id}]（章被换掉后外键会把它们置空）。已埋的伏笔不进快照。"""
    own = list(s.scalars(select(Seed).where(Seed.chapter_id.in_(chapter_ids), Seed.planted.is_(False))))
    own_ids = {x.id for x in own}
    closing = s.scalars(select(Seed).where(Seed.close_chapter_id.in_(chapter_ids)))
    return {
        "seeds": [{c: getattr(x, c) for c in _SNAPSHOT_COLUMNS} for x in own],
        "closings": [{"seed_id": x.id, "chapter_id": x.close_chapter_id} for x in closing if x.id not in own_ids],
    }


def restore(s: Session, snap: dict) -> None:
    """还原快照：已经没了的计划中伏笔按原 id 加回（线、章、记录有不在了的，那一项置空），还在的把"计划在哪章收"改回去。
    要在快照里的章已经还原之后调。"""

    def alive(model, obj_id):
        return obj_id if obj_id is not None and s.get(model, obj_id) is not None else None

    for d in snap["seeds"]:
        links = {
            "line_id": alive(Line, d["line_id"]),
            "chapter_id": alive(Chapter, d["chapter_id"]),
            "close_chapter_id": alive(Chapter, d["close_chapter_id"]),
            "record_id": alive(LineRecord, d["record_id"]),
        }
        if (row := s.get(Seed, d["id"])) is None:
            s.add(Seed(**{**d, **links}))
        else:
            row.close_chapter_id = links["close_chapter_id"]
    s.flush()
    for c in snap["closings"]:
        if (row := s.get(Seed, c["seed_id"])) is not None:
            row.close_chapter_id = alive(Chapter, c["chapter_id"])
