"""节拍表的路由：读、手写一个、改、删、上移下移、合成建议卡、挂到故事卡、检验、撤销聊天里的一批改动。AI 提的节拍是待确认的，采纳和拒绝走 /pending（api/lines.py）。
校验都在 storage/beats.py 的入口函数里，这里不重复。
"""

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform.api.common import NonBlank, Svc
from novel_platform.storage import beats

router = APIRouter(prefix="/api/novels/{novel_id}")


class BeatIn(BaseModel):
    who: str = ""  # 谁
    place: str = ""  # 在什么地方
    line_id: str | None = None  # 挂哪条线，可以不挂
    goal: NonBlank  # 场景目标
    conflict: str = ""
    outcome: str = ""  # 结果和价值的变化
    plant: str = ""  # 埋下什么
    why: str = ""  # 理由
    change: str = ""  # 主角变化
    note: str = ""  # 备注
    close_seed_id: str | None = None  # 回收了哪笔伏笔


class BeatEditIn(BaseModel):
    """没给的不动；line_id 给 null 是改成不挂线。"""

    who: str | None = None
    place: str | None = None
    line_id: str | None = None
    goal: NonBlank | None = None
    conflict: str | None = None
    outcome: str | None = None
    plant: str | None = None
    why: str | None = None
    change: str | None = None
    note: str | None = None
    close_seed_id: str | None = None


class MoveIn(BaseModel):
    delta: int  # -1 上移，1 下移


class ComposeIn(BaseModel):
    beat_ids: list[str]


class ClaimIn(BaseModel):
    card_id: str | None  # null 是不挂卡


@router.get("/volumes/{volume}/beats")
def get_beats(novel_id: str, volume: str, svc: Svc):
    return beats.list_beats(svc.root, novel_id, volume)


@router.post("/volumes/{volume}/beats")
def post_beat(novel_id: str, volume: str, body: BeatIn, svc: Svc):
    """作者手写一个节拍：已确认（不是待确认）。"""
    return beats.add_beat(svc.root, novel_id, volume, body.model_dump())


@router.put("/beats/{beat_id}")
def put_beat(novel_id: str, beat_id: str, body: BeatEditIn, svc: Svc):
    beats.edit_beat(svc.root, novel_id, beat_id, body.model_dump(exclude_unset=True))
    return {"ok": True}


@router.delete("/beats/{beat_id}")
def delete_beat(novel_id: str, beat_id: str, svc: Svc):
    beats.delete_beat(svc.root, novel_id, beat_id)
    return {"ok": True}


@router.post("/beats/undo/{change_id}")
def undo_beats_edit(novel_id: str, change_id: str, svc: Svc):
    """撤销聊天里 AI 对一卷节拍表的一批改动（聊天「已改」行的撤销按钮）。"""
    beats.undo_edit(svc.root, novel_id, change_id)
    return {"ok": True}


@router.post("/beats/{beat_id}/move")
def move_beat(novel_id: str, beat_id: str, body: MoveIn, svc: Svc):
    beats.move_beat(svc.root, novel_id, beat_id, body.delta)
    return {"ok": True}


@router.put("/beats/{beat_id}/card")
def put_beat_card(novel_id: str, beat_id: str, body: ClaimIn, svc: Svc):
    """节拍卡上的「挂到故事卡…」：把这个节拍挂到这一卷的一张卡上，card_id 为 null 是不挂卡。"""
    beats.claim_beat(svc.root, novel_id, beat_id, body.card_id)
    return {"ok": True}


@router.post("/volumes/{volume}/beats/compose")
def compose_beats(novel_id: str, volume: str, body: ComposeIn, svc: Svc):
    """把一个或相邻的几个节拍合成一张建议卡，返回 {card_id}。"""
    return {"card_id": beats.compose_card(svc.root, novel_id, volume, body.beat_ids)}


@router.post("/volumes/{volume}/beats/check")
def check_beats(novel_id: str, volume: str, svc: Svc):
    """让 AI 检验这一卷的节拍表，返回 {links, items}。不存结果。"""
    return svc.check_beats(novel_id, volume)
