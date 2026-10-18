"""HTTP 入口：请求体、路由、应用工厂。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，生成一章要等模型几十秒，不会卡住别的请求。
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Optional, Union

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints

from novel_platform import errors, storage
from novel_platform.config import load_settings
from novel_platform.llm import deepseek
from novel_platform.service import Service

# ---- 请求体：只描述前端发来的 JSON，Pydantic 在入口检查字段和类型 ----

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # 空串和纯空白一律 422


class NovelCreate(BaseModel):
    title: NonBlank


class BodyIn(BaseModel):
    body: str


class FactIn(BaseModel):
    chapter_no: int
    text: NonBlank


class FactIdsIn(BaseModel):
    fact_ids: list[int]


class GenerateIn(BaseModel):
    instruction: str = ""


class _Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 多余字段 422：决定里不能夹带别的东西


class Approve(_Decision):
    action: Literal["approve"]
    accepted: list[StrictInt] = []  # 要确认的新事实下标，其余存为未确认；下标是否越界由 Service 判断（400）


class Revise(_Decision):
    action: Literal["revise"]
    feedback: NonBlank


class Discard(_Decision):
    action: Literal["discard"]


ReviewIn = Annotated[Union[Approve, Revise, Discard], Field(discriminator="action")]


# ---- 路由 ----

router = APIRouter(prefix="/api")


def _svc(request: Request) -> Service:
    return request.app.state.service


def _db(request: Request, novel_id: str):
    return storage.novel(_svc(request).root, novel_id)


@router.get("/novels")
def list_novels(request: Request):
    return storage.list_all(_svc(request).root)


@router.post("/novels")
def create_novel(body: NovelCreate, request: Request):
    return {"novel_id": storage.create(_svc(request).root, body.title)}


@router.get("/novels/{novel_id}")
def get_novel(novel_id: str, request: Request):
    with _db(request, novel_id) as db:
        return {"state": storage.snapshot(db), "chapters": storage.list_chapters(db)}


@router.put("/novels/{novel_id}/sections/{name}")
def set_section(novel_id: str, name: str, body: BodyIn, request: Request):
    with _db(request, novel_id) as db:
        storage.set_section(db, name, body.body)
    return {"ok": True}


@router.post("/novels/{novel_id}/facts")
def add_fact(novel_id: str, body: FactIn, request: Request):
    with _db(request, novel_id) as db:
        return storage.add_fact(db, body.chapter_no, body.text, confirmed=True)


@router.delete("/novels/{novel_id}/facts/{fact_id}")
def delete_fact(novel_id: str, fact_id: int, request: Request):
    with _db(request, novel_id) as db:
        storage.delete_fact(db, fact_id)
    return {"ok": True}


@router.post("/novels/{novel_id}/facts/confirm")
def confirm_facts(novel_id: str, body: FactIdsIn, request: Request):
    with _db(request, novel_id) as db:
        storage.confirm_facts(db, body.fact_ids)
    return {"ok": True}


@router.post("/novels/{novel_id}/chapters/generate")
def generate_chapter(novel_id: str, body: GenerateIn, request: Request):
    return _svc(request).generate_chapter(novel_id, body.instruction)


# 必须注册在 /chapters/{no} 之前，否则 "pending" 会被当成章号
@router.get("/novels/{novel_id}/chapters/pending")
def pending_chapter(novel_id: str, request: Request):
    return _svc(request).pending_chapter(novel_id)


@router.post("/novels/{novel_id}/chapters/review")
def review_chapter(novel_id: str, body: ReviewIn, request: Request):
    return _svc(request).review_chapter(novel_id, body.model_dump())


@router.get("/novels/{novel_id}/chapters/{no}")
def get_chapter(novel_id: str, no: int, request: Request):
    with _db(request, novel_id) as db:
        return storage.get_chapter(db, no)


# ---- 应用工厂 ----

_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
_STATUS = {  # 异常类型 -> HTTP 状态码；路由里不写 try/except
    errors.InvalidInput: 400,
    errors.NotFound: 404,
    errors.LLMError: 502,
    errors.AgentOutputError: 502,
}


def create_app(service: Optional[Service] = None) -> FastAPI:
    """测试时传入用假模型的 Service；运行时不传，按 .env 配置创建。"""
    if service is None:
        s = load_settings()
        # 第一次用到时才创建模型：没配 key 也能启动；没配 key 时每次调用都报错（异常不缓存）；key 在启动时读入，补上 key 后需重启
        service = Service(s.data_dir, lru_cache(maxsize=1)(lambda: deepseek(s.deepseek_api_key, s.deepseek_model)))

    app = FastAPI(title="网文自动生成平台")
    app.state.service = service
    app.include_router(router)

    @app.exception_handler(errors.NovelPlatformError)
    async def _handle(_: Request, exc: errors.NovelPlatformError):
        return JSONResponse({"error": type(exc).__name__, "detail": str(exc)}, status_code=_STATUS.get(type(exc), 500))

    if _FRONTEND_DIR.is_dir():
        # 必须最后挂载："/" 会匹配所有路径，先挂的话会盖住 /api
        app.mount("/", StaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")
    return app
