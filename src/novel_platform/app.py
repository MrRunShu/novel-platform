"""HTTP 入口：请求体、路由、应用工厂。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，生成一章要等模型几十秒，不会卡住别的请求。
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Optional, Union

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from novel_platform import errors, storage
from novel_platform.config import load_settings
from novel_platform.llm import PROMPTS_DIR, deepseek
from novel_platform.parsing import parse_guide
from novel_platform.service import Service

# ---- 请求体：只描述前端发来的 JSON，Pydantic 在入口检查字段和类型 ----

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # 空串和纯空白一律 422


class NovelCreate(BaseModel):
    title: NonBlank


class BodyIn(BaseModel):
    body: str


class GenerateIn(BaseModel):
    instruction: str = ""


class _Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 多余字段 422：决定里不能夹带别的东西


class Approve(_Decision):
    action: Literal["approve"]


class Revise(_Decision):
    action: Literal["revise"]
    feedback: NonBlank


class Discard(_Decision):
    action: Literal["discard"]


ReviewIn = Annotated[Union[Approve, Revise, Discard], Field(discriminator="action")]


class WorldStartIn(BaseModel):
    mode: str  # detailed / quick，由 service 校验
    idea: str = ""
    step: Optional[str] = None


# ---- 路由 ----

router = APIRouter(prefix="/api")


def _svc(request: Request) -> Service:
    return request.app.state.service


@router.get("/novels")
def list_novels(request: Request):
    return storage.list_all(_svc(request).root)


@router.post("/novels")
def create_novel(body: NovelCreate, request: Request):
    return {"novel_id": storage.create(_svc(request).root, body.title)}


@router.get("/novels/{novel_id}")
def get_novel(novel_id: str, request: Request):
    root = _svc(request).root
    return {"title": storage.get_meta(root, novel_id)["title"], "chapters": storage.list_chapters(root, novel_id)}


@router.get("/novels/{novel_id}/docs")
def get_docs(novel_id: str, request: Request):
    svc = _svc(request)
    return storage.read_docs(svc.root, novel_id, svc.doc_names)


@router.put("/novels/{novel_id}/docs/{name}")
def put_doc(novel_id: str, name: str, body: BodyIn, request: Request):
    svc = _svc(request)
    storage.write_docs(svc.root, novel_id, {name: body.body}, svc.doc_names)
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
    return storage.get_chapter(_svc(request).root, novel_id, no)


@router.post("/novels/{novel_id}/worldbuild/start")
def start_worldbuild(novel_id: str, body: WorldStartIn, request: Request):
    return _svc(request).start_worldbuild(novel_id, body.mode, body.idea, body.step)


@router.get("/novels/{novel_id}/worldbuild/pending")
def pending_worldbuild(novel_id: str, request: Request):
    return _svc(request).pending_worldbuild(novel_id)


@router.post("/novels/{novel_id}/worldbuild/reply")
def reply_worldbuild(novel_id: str, body: dict, request: Request):
    # 回复的形状由 service 校验（world_replies），这里原样转交，不合格是 400
    return _svc(request).reply_worldbuild(novel_id, body)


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
        guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
        service = Service(s.data_dir, lru_cache(maxsize=1)(lambda: deepseek(s.deepseek_api_key, s.deepseek_model)), guide)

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
