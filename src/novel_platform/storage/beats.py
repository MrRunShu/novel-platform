"""节拍表（beats 表）的存取：一卷里按顺序排的场景，每个场景一个节拍，可以挂线、挂伏笔。

节拍表是故事卡的上一层：作者先排场景，再把相邻的几个场景合成一张建议卡（compose_card）。
"这个节拍的卡已经写完"不存，由卡的章现算（is_card_done 只此一处）；"节拍有没有卡"看 card_id：
卡被拒绝时 cardplan.reject_card 把节拍的 card_id 置空（id 记在卡的 released_beats 上），撤销拒绝时再挂回。
AI 提的节拍以 state == "pending" 落库，采纳、拒绝走 /pending（storage/pending.py 按 PENDING_MODELS 分发到这里）。

对外一律是字典；校验都在这里的入口函数里做一次。
"""

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, ids, lines, novels, plan, seeds
from novel_platform.storage.files import stamp
from novel_platform.storage.models import LINE_KINDS, Beat, Card, Chapter, Line, Seed, Volume

PENDING_MODELS = (Beat,)  # 待确认的表；storage/pending.py 按 id 在这里找
TEXT_MAX = 200
TEXT_FIELDS = {
    "who": "谁",
    "place": "在什么地方",
    "goal": "场景目标",
    "conflict": "冲突",
    "outcome": "结果和价值的变化",
    "plant": "埋下什么",
    "why": "理由",
    "change": "主角变化",
    "note": "备注",
}
FIELDS = (*TEXT_FIELDS, "line_id", "kind", "close_seed_id")  # 作者、AI 能给的字段
TITLE_MAX = 20  # 合成的卡的标题：取第一个节拍的目标，最多这么多字
NOT_ADJACENT = "只能合并相邻的节拍"


def is_card_done(beat: Beat, card_chapters: list[str]) -> bool:
    """节拍所在的卡全部写完：卡有章，章的状态全是 done。card_chapters 是这张卡每一章的状态。
    只表示卡写完，不表示节拍并入了正文。待确认的节拍永远不算。口径可能要改，所以只在这一处。"""
    return beat.state == "" and bool(card_chapters) and all(status == plan.DONE for status in card_chapters)


# ---- 校验 ----


def _checked(s: Session, current: dict, given: dict) -> dict:
    """current 是现有的值（新增时是空值），given 是这次要改的；返回校验过的整套字段。
    挂线必须有种类、不挂线种类必须空；把线改成不挂而没提种类时，种类跟着清空。"""
    unknown = sorted(set(given) - set(FIELDS))
    if unknown:
        raise InvalidInput(f"节拍没有这些字段：{'、'.join(unknown)}")
    if given.get("line_id", True) is None:
        given = {"kind": "", **given}
    merged = {**current, **given}
    out = {key: plan.check_text(merged[key], label, TEXT_MAX) for key, label in TEXT_FIELDS.items()}
    if not out["goal"]:
        raise InvalidInput("场景目标不能空")
    line_id, kind = merged["line_id"], merged["kind"]
    if line_id is None:
        if kind:
            raise InvalidInput("不挂线的节拍没有种类")
    else:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到这条线")
        if kind not in LINE_KINDS:
            raise InvalidInput(f"挂线的节拍要选种类：{' / '.join(LINE_KINDS)}")
    seed_id = merged["close_seed_id"]
    if seed_id is not None:
        ids.check_id(seed_id, "伏笔")
        seed = s.get(Seed, seed_id)
        if seed is None:
            raise NotFound("找不到这笔伏笔")
        if not seeds.is_planted(seed):
            raise InvalidInput("这笔伏笔还没埋下，不能收")
    return {**out, "line_id": line_id, "kind": kind if line_id else "", "close_seed_id": seed_id}


def _row(s: Session, beat_id) -> Beat:
    ids.check_id(beat_id, "节拍")
    row = s.get(Beat, beat_id)
    if row is None:
        raise NotFound("找不到这个节拍")
    return row


def _in_volume(s: Session, volume: str) -> list[Beat]:
    return list(s.scalars(select(Beat).where(Beat.volume_id == volume).order_by(Beat.position)))


def _renumber(s: Session, volume: str) -> None:
    s.flush()
    for position, row in enumerate(_in_volume(s, volume), 1):
        row.position = position


# ---- 读 ----


def _dicts(s: Session, rows: list[Beat]) -> list[dict]:
    line_by = {x.id: x for x in s.scalars(select(Line).where(Line.id.in_({r.line_id for r in rows if r.line_id})))}
    seed_by = {
        x.id: x for x in s.scalars(select(Seed).where(Seed.id.in_({r.close_seed_id for r in rows if r.close_seed_id})))
    }
    card_by = {c.id: c for c in s.scalars(select(Card).where(Card.id.in_({r.card_id for r in rows if r.card_id})))}
    statuses: dict[str, list[str]] = {}
    for card_id, status in s.execute(select(Chapter.card_id, Chapter.status).where(Chapter.card_id.in_(list(card_by)))):
        statuses.setdefault(card_id, []).append(status)
    out = []
    for r in rows:
        line, seed, card = line_by.get(r.line_id), seed_by.get(r.close_seed_id), card_by.get(r.card_id)
        out.append(
            {
                "id": r.id,
                "position": r.position,
                "who": r.who,
                "place": r.place,
                "line": {"id": line.id, "name": line.name, "serial": line.serial} if line else None,
                "kind": r.kind if line else "",
                "goal": r.goal,
                "conflict": r.conflict,
                "outcome": r.outcome,
                "plant": r.plant,
                "why": r.why,
                "change": r.change,
                "note": r.note,
                "close_seed": {"id": seed.id, "what": seed.what} if seed else None,
                "state": r.state,
                "card": (
                    {"id": card.id, "title": plan.card_title(card.body), "pending": card.pending, "status": card.status}
                    if card
                    else None
                ),
                "card_done": is_card_done(r, statuses.get(r.card_id, [])) if card else False,
            }
        )
    return out


def list_beats(root: Path, novel_id: str, volume: str) -> list[dict]:
    """这一卷的节拍，按 position。每项：id、position、who、place、line {id,name,serial}|None、kind、goal、conflict、outcome、
    plant、why、change、note、close_seed {id,what}|None、state、card {id,title,pending,status}|None、card_done。"""
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        return _dicts(s, _in_volume(s, volume))


def planned_on_line(root: Path, novel_id: str, line_id: str) -> list[dict]:
    """挂在这条线上、还没写成正文的节拍（线页面的「计划中」）：已确认、所在卡没写完（is_card_done 为假）。
    待采纳的不算：is_card_done 对它们永远是假，不先排除就会把作者没采纳的提议当成计划。
    按卷号、节拍顺序排；每项是 list_beats 的样子再加 volume {id, position, name}。"""
    with novels.session(root, novel_id) as s:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到这条线")
        rows = s.execute(
            select(Beat, Volume)
            .join(Volume, Beat.volume_id == Volume.id)
            .where(Beat.line_id == line_id, Beat.state == "")
            .order_by(Volume.position, Beat.position)
        ).all()
        volume_of = {beat.id: {"id": v.id, "position": v.position, "name": v.name} for beat, v in rows}
        return [
            {**item, "volume": volume_of[item["id"]]}
            for item in _dicts(s, [beat for beat, _ in rows])
            if not item["card_done"]
        ]


# ---- 增删改 ----


def _append(s: Session, volume: str, fields: dict, state: str) -> Beat:
    """在事务里校验并加一个节拍在这一卷的末尾（add_beat、add_mainline 共用）。卷在不在由调用方先查。"""
    current = {key: "" for key in TEXT_FIELDS} | {"line_id": None, "kind": "", "close_seed_id": None}
    last = s.scalar(select(func.max(Beat.position)).where(Beat.volume_id == volume)) or 0
    row = Beat(
        id=ids.new_id(s),
        volume_id=volume,
        position=last + 1,
        state=state,
        created=stamp(),
        **_checked(s, current, fields),
    )
    s.add(row)
    s.flush()
    return row


def add_beat(root: Path, novel_id: str, volume: str, fields: dict, *, state: str = "") -> dict:
    """加一个节拍在这一卷的末尾。作者手写的 state 是空串（已确认），AI 提的传 "pending"。"""
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        return _dicts(s, [_append(s, volume, fields, state)])[0]


def add_mainline(root: Path, novel_id: str, volume: str, nodes: list[dict], line: dict | None) -> dict:
    """把这一卷的主线节点一次存下（一个事务：有一个节点被拒，线和节拍都不写，重试不会重复）。
    书里已有已确认的主线就往它上面加；没有就用 line {name, role} 新建一条主线。每个节点按顺序成为这一卷已确认的节拍，挂主线。
    存完把这一卷记为主线做完；已经做完的卷再存会被拒（防重复提交）。返回 {"line": {id,name,serial}, "beats": [节拍字典…]}。"""
    with novels.session(root, novel_id) as s:
        row = plan.volume_row(s, volume)
        if row.mainline_done:
            raise InvalidInput("这一卷的主线已经存过了")
        main = s.scalar(select(Line).where(Line.is_main, Line.state == ""))
        if main is None:
            if not line:
                raise InvalidInput("书里还没有主线，要先给主线起名")
            main = lines.new_line(s, novel_id, line.get("name"), line.get("role", ""), is_main=True)
        added = [_append(s, volume, {**node, "line_id": main.id}, "") for node in nodes]
        row.mainline_done = True
        return {"line": {"id": main.id, "name": main.name, "serial": main.serial}, "beats": _dicts(s, added)}


def edit_beat(root: Path, novel_id: str, beat_id: str, fields: dict) -> None:
    """改节拍：只改给了的字段。"""
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        current = {key: getattr(row, key) for key in FIELDS} | {
            "kind": row.kind if row.line_id else ""
        }  # 线被删后种类是残留
        for key, value in _checked(s, current, fields).items():
            setattr(row, key, value)


def delete_beat(root: Path, novel_id: str, beat_id: str) -> None:
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        volume = row.volume_id
        s.delete(row)
        _renumber(s, volume)


def move_beat(root: Path, novel_id: str, beat_id: str, delta: int) -> None:
    """上移（-1）、下移（1）一格，只在同一组里动：同一张卡的节拍是一组，没有卡的节拍是一组。已经在边上就不动、不报错。"""
    if delta not in (-1, 1):
        raise InvalidInput("delta 只能是 -1 或 1")
    with novels.session(root, novel_id) as s:
        row = _row(s, beat_id)
        rows = _in_volume(s, row.volume_id)
        members = [r for r in rows if r.card_id == row.card_id]
        there = members.index(row) + delta
        if 0 <= there < len(members):
            other = members[there]
            row.position, other.position = other.position, row.position


# ---- 合成建议卡 ----


def _idea_text(chosen: list[Beat]) -> str:
    rows = []
    for n, beat in enumerate(chosen, 1):
        parts = [f"{TEXT_FIELDS[key]}：{getattr(beat, key)}" for key in TEXT_FIELDS if getattr(beat, key)]
        rows.append(f"{n}. " + "；".join(parts))
    return "\n".join(rows)


def compose_card(root: Path, novel_id: str, volume: str, beat_ids: list[str]) -> str:
    """把相邻的几个节拍合成一张建议卡，返回新卡 id。至少两个、都在这一卷、都还没有卡、都已确认，
    而且在这一卷的节拍序列里连续（中间不能夹别的节拍）。先校验，再建卡，再给节拍记卡 id；
    建卡后发现有节拍被删了：把新卡拒绝掉，抛 InvalidInput，不留没人认领的卡。"""
    wanted = list(dict.fromkeys(beat_ids))
    if len(wanted) < 2:
        raise InvalidInput("至少选两个节拍")
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume)
        everything = _in_volume(s, volume)
        for beat_id in wanted:
            ids.check_id(beat_id, "节拍")
        chosen = [b for b in everything if b.id in wanted]
        if len(chosen) != len(wanted):
            raise InvalidInput("有节拍不在这一卷里")
        if any(b.state for b in chosen):
            raise InvalidInput("待确认的节拍要先采纳")
        if any(b.card_id for b in chosen):
            raise InvalidInput("有节拍已经合成过卡")
        first = everything.index(chosen[0])
        if everything[first : first + len(chosen)] != chosen:
            raise InvalidInput(NOT_ADJACENT)
        title = chosen[0].goal[:TITLE_MAX]
        body = plan.idea_card_body(title, _idea_text(chosen))
    card = plan.add_card(
        root, novel_id, plan.new_card_id(root, novel_id), "", body, source="ai", pending=plan.PENDING_NEW, volume=volume
    )
    with novels.session(root, novel_id) as s:
        rows = [s.get(Beat, beat_id) for beat_id in wanted]
        if all(rows):
            for row in rows:
                row.card_id = card["id"]
            return card["id"]
    cardplan.reject_card(root, novel_id, card["id"], volume=volume)  # 校验之后有节拍被删了：不留没人认领的建议卡
    raise InvalidInput("有节拍已经被删了，请刷新后重选")


# ---- 待确认（storage/pending.py 按 PENDING_MODELS 分发到这里）----


def accept(root: Path, novel_id: str, obj_id: str) -> None:
    with novels.session(root, novel_id) as s:
        lines.pending_row(s, obj_id, PENDING_MODELS).state = ""


def reject(root: Path, novel_id: str, obj_id: str) -> None:
    """拒绝：删掉这个节拍。"""
    with novels.session(root, novel_id) as s:
        row = lines.pending_row(s, obj_id, PENDING_MODELS)
        volume = row.volume_id
        s.delete(row)
        _renumber(s, volume)
