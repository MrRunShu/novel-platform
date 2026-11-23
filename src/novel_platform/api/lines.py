"""线库的路由：线、线上的记录、待确认的采纳与拒绝。都是作者在页面上手动做的事，所以只有这几处写库；
AI 提出的东西以待确认落库，要经 /pending 才算数。校验都在 storage 的入口函数里，这里不重复。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform.api.common import NonBlank, Svc
from novel_platform.storage import lines, pending

router = APIRouter(prefix="/api/novels/{novel_id}")


class LineIn(BaseModel):
    name: NonBlank
    role: str = ""  # 线的作用；长度由 storage 校验


class LineEditIn(BaseModel):
    name: NonBlank | None = None  # 没给的不动
    role: str | None = None


class MergeIn(BaseModel):
    into: str  # 并入哪一条线


class RecordIn(BaseModel):
    kind: str  # 伏笔 / 进展 / 收束
    text: NonBlank  # 原文一段
    note: str = ""
    card_id: str | None = None
    chapter_id: str | None = None  # 给了章就以章所属的卡为准
    start: int | None = None  # 原文在章正文里的位置，成对给
    end: int | None = None


class EntryIn(BaseModel):
    line_id: str
    kind: str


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
    kind: str | None = None  # 只对线上的记录：采纳时改种类
    line: str | None = None  # 只对线上的记录：采纳时移到这条线


# ---- 线 ----


@router.get("/lines")
def list_lines(novel_id: str, svc: Svc):
    return lines.list_lines(svc.root, novel_id)


@router.post("/lines")
def create_line(novel_id: str, body: LineIn, svc: Svc):
    return lines.create_line(svc.root, novel_id, body.name, body.role)


@router.get("/lines/{line_id}")
def get_line(novel_id: str, line_id: str, svc: Svc):
    return lines.read_line(svc.root, novel_id, line_id)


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
    """记录整体属于哪些线、各是什么种类：汇流、改种类、移到别的线都是它。至少一条。"""
    lines.set_entries(svc.root, novel_id, record_id, [(e.line_id, e.kind) for e in body.entries])
    return {"ok": True}


@router.put("/records/{record_id}/span")
def put_span(novel_id: str, record_id: str, body: SpanIn, svc: Svc):
    """章页里改一条记录的范围：位置和原文一起改；不挂 Writable，只要这一章是写完的就行。返回 {start, end, text}。"""
    return lines.set_span(svc.root, novel_id, record_id, body.start, body.end)


@router.post("/records/{record_id}/spawn")
def spawn_line(novel_id: str, record_id: str, body: SpawnIn, svc: Svc):
    """收束的记录开启一条线（新建或已有）；返回这条线。"""
    return lines.spawn_line(svc.root, novel_id, record_id, name=body.name, role=body.role, line_id=body.line_id)


@router.delete("/records/{record_id}")
def delete_record(novel_id: str, record_id: str, svc: Svc, line: str | None = None):
    """删记录；给了 line 且记录还在别的线上，只把它从这条线上拿掉。"""
    lines.delete_record(svc.root, novel_id, record_id, line_id=line)
    return {"ok": True}


# ---- 待确认：线、线上的记录、资源、资源变化共用 ----


@router.post("/pending/{obj_id}/accept")
def accept_pending(novel_id: str, obj_id: str, svc: Svc, body: AcceptIn | None = None):
    body = body or AcceptIn()
    pending.accept(svc.root, novel_id, obj_id, kind=body.kind, line_id=body.line)
    return {"ok": True}


@router.post("/pending/{obj_id}/reject")
def reject_pending(novel_id: str, obj_id: str, svc: Svc):
    pending.reject(svc.root, novel_id, obj_id)
    return {"ok": True}
