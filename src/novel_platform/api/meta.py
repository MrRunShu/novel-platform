"""和书的内容无关的辅助路由：总览、最近打开、撤销。"""

import webbrowser
from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform import next_step, overview
from novel_platform.api.common import Svc
from novel_platform.storage import changes, novels, requests, state

router = APIRouter(prefix="/api")


class PlaceIn(BaseModel):
    novel_id: str = ""  # 不给是放全部书的那个文件夹


class ConfirmIn(BaseModel):
    confirm: bool = False  # 作者看过清单、点了确定


@router.get("/storage")
def get_storage(svc: Svc):
    return {"dir": str(svc.root.resolve())}


@router.post("/storage/open")
def open_storage(body: PlaceIn, svc: Svc):
    """在资源管理器里打开放书的文件夹。打不开的书也能看它的文件夹。"""
    place = novels.any_dir(svc.root, body.novel_id) if body.novel_id else svc.root
    webbrowser.open(place.resolve().as_uri())
    return {"ok": True}


@router.get("/novels/{novel_id}/overview")
def get_overview(novel_id: str, svc: Svc):
    return overview.overview(svc.root, novel_id, date.today()) | {"next": next_step.look(svc, novel_id)}


@router.post("/novels/{novel_id}/opened")
def post_opened(novel_id: str, svc: Svc):
    state.mark_opened(svc.root, novel_id)
    changes.prune(svc.root, novel_id)  # 进书时清一次太早的改动记录
    return {"ok": True}


@router.get("/novels/{novel_id}/requests")
def list_requests(novel_id: str, svc: Svc, session: str = "", chapter: str = ""):
    """模型调用的清单（形状见 storage/requests.py）：给 session 只列那个对话的（含它让 AI 干的活），给 chapter 只列写这一章的。"""
    return requests.listing(svc.root, novel_id, session, chapter)


@router.get("/novels/{novel_id}/requests/{request_id}")
def get_request(novel_id: str, request_id: str, svc: Svc):
    """一次调用发给模型的全部内容和回复。"""
    return requests.detail(svc.root, novel_id, request_id)


@router.post("/novels/{novel_id}/changes/{change_id}/undo")
def undo_change(novel_id: str, change_id: str, svc: Svc, body: ConfirmIn | None = None):
    """撤销一次改动，返回 {done, lost, kept}（见 changes.undo）。done 为假是什么都没动：先把清单给作者看，
    他确定了再带 {confirm: true} 来一次。撤不了 400，说明原因；没有这次改动 404。"""
    return svc.undo_change(novel_id, change_id, confirm=bool(body and body.confirm))


@router.post("/novels/{novel_id}/changes/{change_id}/redo")
def redo_change(novel_id: str, change_id: str, svc: Svc, body: ConfirmIn | None = None):
    """恢复撤销过的改动；返回值和确认的办法同上。"""
    return svc.undo_change(novel_id, change_id, confirm=bool(body and body.confirm), back=True)
