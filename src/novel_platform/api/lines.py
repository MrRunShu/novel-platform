"""线库的路由：线、线上的记录、待确认的采纳与拒绝。都是作者在页面上手动做的事，所以只有这几处写库；
AI 提出的东西以待确认落库，要经 /pending 才算数。校验都在 storage 的入口函数里，这里不重复。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform.api.common import NonBlank, Svc
from novel_platform.storage import beats, lines, pending, seeds, stages

router = APIRouter(prefix="/api/novels/{novel_id}")


class LineIn(BaseModel):
    name: NonBlank
    role: str = ""  # 线的作用；长度由 storage 校验
    is_main: bool = False  # 主线全书只有一条：设成主线会清掉别的线的
    is_long: bool = False  # 长线不提醒"几章没出现"
    is_reference: bool = False  # 参照线不写进正文，只给规划看
    main_impact: str = ""  # 怎么影响主线
    planned_clash: str = ""  # 会和哪条线相撞、大概在哪
    people_note: str = ""  # 涉及的主要人物，关系怎么变


class LineEditIn(BaseModel):
    name: NonBlank | None = None  # 没给的不动
    role: str | None = None
    is_main: bool | None = None
    is_long: bool | None = None
    is_reference: bool | None = None
    main_impact: str | None = None
    planned_clash: str | None = None
    people_note: str | None = None


class MergeIn(BaseModel):
    into: str  # 并入哪一条线


class RecordIn(BaseModel):
    text: NonBlank  # 原文一段
    note: str = ""
    card_id: str | None = None
    chapter_id: str | None = None  # 给了章就以章所属的卡为准
    start: int | None = None  # 原文在章正文里的位置，成对给
    end: int | None = None
    closes_seed_id: str | None = None  # 收了这一笔伏笔
    closes_line: bool = False  # 收了这条线；和 closes_seed_id 至多一个
    plants: list[str] = []  # 埋下了什么，每笔一句


class EntryIn(BaseModel):
    line_id: str
    relation: str | None = None  # "" 同属 / clash 相撞 / merge 汇流；没给沿用这条线上现有的
    closes_seed_id: str | None = None  # 收了的伏笔；没给沿用现有的，给 null 清空
    closes_line: bool | None = None  # 收了这条线；没给沿用现有的


class PlantIn(BaseModel):
    id: str | None = None  # 已有的那笔伏笔；不给是新加的一笔
    what: str


class MarksIn(BaseModel):
    """一个节点在一条线上的两个属性，一次改完：埋下了什么、收了什么。"""

    line_id: str
    plants: list[PlantIn] = []
    closes: str | None = None  # null 不收 / "line" 收了这条线 / 伏笔 id


class SeedIn(BaseModel):
    what: NonBlank  # 埋了什么
    plan_close: str = ""  # 打算在哪收
    line_id: str | None = None  # 挂哪条线，可以不挂
    chapter_id: str | None = None  # 埋在哪章
    close_chapter_id: str | None = None  # 计划在哪章收
    record_id: str | None = None  # 埋下它的那条线上记录；给了就算已埋


class SeedEditIn(BaseModel):
    """没给的不动；line_id 给 null 是改成不挂线。"""

    what: NonBlank | None = None
    plan_close: str | None = None
    line_id: str | None = None
    chapter_id: str | None = None
    close_chapter_id: str | None = None
    record_id: str | None = None


class EntriesIn(BaseModel):
    entries: list[EntryIn]


class SpanIn(BaseModel):
    start: int  # 在章正文（不含标题行）里的字符位置，终点不含
    end: int


class SpawnIn(BaseModel):
    name: str | None = None  # 新线的名字，和 line_id 二选一
    role: str = ""
    line_id: str | None = None  # 已有的线


class AcceptIn(BaseModel):
    line: str | None = None  # 只对线上的记录：采纳时移到这条线


def _given(model: BaseModel, name: str):
    """请求里明确给了的字段取它的值（含 null），没给的是 lines.KEEP：沿用现有的。"""
    return getattr(model, name) if name in model.model_fields_set else lines.KEEP


# ---- 线 ----


@router.get("/lines")
def list_lines(novel_id: str, svc: Svc):
    return lines.list_lines(svc.root, novel_id)


@router.post("/lines")
def create_line(novel_id: str, body: LineIn, svc: Svc):
    return lines.create_line(svc.root, novel_id, **body.model_dump())


@router.get("/lines/stages")
def get_line_stages(novel_id: str, svc: Svc):
    """线库的阶段视图：{columns, rows}。要写在 /lines/{line_id} 前面，否则 stages 会被当成线 id。"""
    return stages.stage_table(svc.root, novel_id)


@router.get("/lines/{line_id}")
def get_line(novel_id: str, line_id: str, svc: Svc):
    """线和它的记录，再加 nodes：挂在线上的全部已确认节拍，每个带节点状态 node 和分到的 record_ids
    （beats 引用 lines、lines 不引用 beats，所以在这里拼）。"""
    return {
        **lines.read_line(svc.root, novel_id, line_id),
        "nodes": beats.nodes_on_line(svc.root, novel_id, line_id),
    }


@router.put("/lines/{line_id}")
def put_line(novel_id: str, line_id: str, body: LineEditIn, svc: Svc):
    lines.edit_line(svc.root, novel_id, line_id, **body.model_dump(exclude_unset=True))
    return {"ok": True}


@router.delete("/lines/{line_id}")
def delete_line(novel_id: str, line_id: str, svc: Svc):
    lines.delete_line(svc.root, novel_id, line_id)
    return {"ok": True}


@router.post("/lines/{line_id}/merge")
def merge_line(novel_id: str, line_id: str, body: MergeIn, svc: Svc):
    """把这条线并入 into：记录和引用都挪过去，这条线消失。"""
    lines.merge_lines(svc.root, novel_id, line_id, body.into)
    return {"ok": True, "into": body.into}


# ---- 记录 ----


@router.post("/lines/{line_id}/records")
def add_record(novel_id: str, line_id: str, body: RecordIn, svc: Svc):
    """手动加一条已确认的记录。"""
    return lines.add_record(svc.root, novel_id, line_id, **body.model_dump())


@router.put("/records/{record_id}/entries")
def put_entries(novel_id: str, record_id: str, body: EntriesIn, svc: Svc):
    """记录整体属于哪些线：汇流、移到别的线都是它。至少一条。"""
    rows = [
        (e.line_id, _given(e, "relation"), _given(e, "closes_seed_id"), _given(e, "closes_line")) for e in body.entries
    ]
    lines.set_entries(svc.root, novel_id, record_id, rows)
    return {"ok": True}


@router.put("/records/{record_id}/marks")
def put_marks(novel_id: str, record_id: str, body: MarksIn, svc: Svc):
    """改一个节点在一条线上的「埋下了什么」「收了什么」，一个事务。"""
    plants = [p.model_dump() for p in body.plants]
    lines.set_marks(svc.root, novel_id, record_id, body.line_id, plants=plants, closes=body.closes)
    return {"ok": True}


@router.put("/records/{record_id}/span")
def put_span(novel_id: str, record_id: str, body: SpanIn, svc: Svc):
    """章页里改一条记录的范围：位置和原文一起改；不挂 Writable，只要这一章是写完的就行。返回 {start, end, text}。"""
    return lines.set_span(svc.root, novel_id, record_id, body.start, body.end)


@router.post("/records/{record_id}/spawn")
def spawn_line(novel_id: str, record_id: str, body: SpawnIn, svc: Svc):
    """收了这条线的记录开启一条线（新建或已有）；返回这条线。"""
    return lines.spawn_line(svc.root, novel_id, record_id, name=body.name, role=body.role, line_id=body.line_id)


@router.delete("/records/{record_id}")
def delete_record(novel_id: str, record_id: str, svc: Svc, line: str | None = None):
    """删记录；给了 line 且记录还在别的线上，只把它从这条线上拿掉。"""
    lines.delete_record(svc.root, novel_id, record_id, line_id=line)
    return {"ok": True}


# ---- 伏笔 ----


@router.get("/seeds")
def list_seeds(novel_id: str, svc: Svc, volume: int | None = None, status: str | None = None):
    """伏笔视图：seeds 表的行；volume 是埋在第几卷，status 取 planned/planted/closed。"""
    return seeds.list_seeds(svc.root, novel_id, volume=volume, status=status)


@router.post("/seeds")
def create_seed(novel_id: str, body: SeedIn, svc: Svc):
    return seeds.add_seed(svc.root, novel_id, **body.model_dump())


@router.put("/seeds/{seed_id}")
def put_seed(novel_id: str, seed_id: str, body: SeedEditIn, svc: Svc):
    seeds.edit_seed(svc.root, novel_id, seed_id, **body.model_dump(exclude_unset=True))
    return {"ok": True}


@router.delete("/seeds/{seed_id}")
def delete_seed(novel_id: str, seed_id: str, svc: Svc):
    seeds.delete_seed(svc.root, novel_id, seed_id)
    return {"ok": True}


# ---- 待确认：线、线上的记录、资源、资源变化共用 ----


@router.post("/pending/{obj_id}/accept")
def accept_pending(novel_id: str, obj_id: str, svc: Svc, body: AcceptIn | None = None):
    body = body or AcceptIn()
    pending.accept(svc.root, novel_id, obj_id, line_id=body.line)
    return {"ok": True}


@router.post("/pending/{obj_id}/reject")
def reject_pending(novel_id: str, obj_id: str, svc: Svc):
    pending.reject(svc.root, novel_id, obj_id)
    return {"ok": True}
