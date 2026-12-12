"""和书的内容无关的辅助路由：总览、最近打开、撤销、模板表、模型选择。"""

import re
from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from novel_platform import errors, overview, templates
from novel_platform.api.common import NonBlank, Svc
from novel_platform.llm.client import ModelSelector
from novel_platform.service import WORLD
from novel_platform.skills import switches
from novel_platform.storage import changes, novels, requests, state

router = APIRouter(prefix="/api")

_CHANGE_ID = re.compile(r"[0-9a-f]{12}")  # changes.append_log 生成的 id 的形状


class LastPositionIn(BaseModel):
    route: NonBlank = Field(max_length=300)
    label: str = Field(max_length=100)


class ModelChoiceIn(BaseModel):
    provider: str
    model: NonBlank


@router.get("/novels/{novel_id}/overview")
def get_overview(novel_id: str, svc: Svc):
    flow = svc.pending_flow(novel_id, WORLD, lock=False)  # 不等正在跑模型的那一步：总览要能随时打开
    return overview.overview(svc.root, novel_id, svc.steps, svc.categories, date.today(), flow)


@router.post("/novels/{novel_id}/opened")
def post_opened(novel_id: str, svc: Svc):
    state.mark_opened(svc.root, novel_id)
    return {"ok": True}


@router.put("/novels/{novel_id}/last-position")
def put_last_position(novel_id: str, body: LastPositionIn, svc: Svc):
    state.set_last_position(svc.root, novel_id, body.route, body.label)
    return {"ok": True}


@router.get("/novels/{novel_id}/requests")
def list_requests(novel_id: str, svc: Svc, session: str = "", chapter: str = ""):
    """模型调用的清单（形状见 storage/requests.py）：给 session 只列那个对话的（含它让 AI 干的活），给 chapter 只列写这一章的。"""
    return requests.listing(svc.root, novel_id, session, chapter)


@router.get("/novels/{novel_id}/requests/{request_id}")
def get_request(novel_id: str, request_id: str, svc: Svc):
    """一次调用发给模型的全部内容和回复。"""
    return requests.detail(svc.root, novel_id, request_id)


@router.post("/novels/{novel_id}/undo/{change_id}")
def undo(novel_id: str, change_id: str, svc: Svc):
    if not _CHANGE_ID.fullmatch(change_id):
        raise errors.InvalidInput("格式不对的改动")
    return {"ref": changes.undo_change(svc.root, novel_id, change_id, svc.categories)}


@router.get("/templates")
def get_templates():
    return templates.list_templates()


@router.get("/skill-switches")
def get_skill_switches():
    """章表每章能勾选的"有什么戏"名单。"""
    return switches.switch_names()


@router.get("/genres")
def get_genres():
    return novels.read_genres_whitelist()


# ---- 模型选择：密钥只在 .env，这里只选提供方和型号 ----


def _models(request: Request) -> ModelSelector:
    models = request.app.state.models
    if models is None:
        raise errors.InvalidInput("未启用模型选择")
    return models


@router.get("/model")
def get_model_choice(request: Request):
    m = _models(request)
    return {"current": m.current(), "options": m.options()}


@router.put("/model")
def put_model_choice(body: ModelChoiceIn, request: Request):
    m = _models(request)
    m.choose(body.provider, body.model)
    return {"current": m.current(), "options": m.options()}
