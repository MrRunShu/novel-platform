"""HTTP 入口：请求体、路由、应用工厂。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，生成一章要等模型几十秒，不会卡住别的请求。
"""

import logging
from pathlib import Path
from typing import Annotated, Literal, Optional, Union

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from novel_platform import errors, storage
from novel_platform.config import load_settings
from novel_platform.llm import PROMPTS_DIR, ModelSelector
from novel_platform.parsing import parse_guide, parse_plan_guide
from novel_platform.service import Service

# ---- 请求体：只描述前端发来的 JSON，Pydantic 在入口检查字段和类型 ----

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # 空串和纯空白一律 422


class NovelCreate(BaseModel):
    title: NonBlank


class BodyIn(BaseModel):
    body: str


class ModelChoiceIn(BaseModel):
    provider: str
    model: NonBlank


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


class PlanStartIn(BaseModel):
    target: Literal["outline", "card"]
    idea: str = ""


class CardIn(BaseModel):
    position: str = ""  # 合法性由 storage 校验
    body: NonBlank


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


@router.put("/novels/{novel_id}")
def rename_novel(novel_id: str, body: NovelCreate, request: Request):  # 字段和新建相同（title），复用
    storage.rename(_svc(request).root, novel_id, body.title)
    return {"ok": True}


@router.delete("/novels/{novel_id}")
def delete_novel(novel_id: str, request: Request):
    _svc(request).delete_novel(novel_id)
    return {"ok": True}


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


# ---- 章节规划：固定段（outline、cards、start）与 {card_id} 不冲突 ----

@router.get("/novels/{novel_id}/plan")
def get_plan(novel_id: str, request: Request):
    root = _svc(request).root
    return {"outline": storage.read_outline(root, novel_id), "cards": storage.read_cards(root, novel_id)}


@router.put("/novels/{novel_id}/plan/outline")
def put_outline(novel_id: str, body: BodyIn, request: Request):
    storage.write_outline(_svc(request).root, novel_id, body.body)
    return {"ok": True}


@router.post("/novels/{novel_id}/plan/cards")
def add_card(novel_id: str, body: CardIn, request: Request):
    root = _svc(request).root
    card_id = storage.new_card_id(root, novel_id)
    storage.add_card(root, novel_id, card_id, body.position, body.body)
    return {"id": card_id}


@router.put("/novels/{novel_id}/plan/cards/{card_id}")
def put_card(novel_id: str, card_id: str, body: CardIn, request: Request):
    storage.write_card(_svc(request).root, novel_id, card_id, body.position, body.body)
    return {"ok": True}


@router.post("/novels/{novel_id}/plan/start")
def start_plan(novel_id: str, body: PlanStartIn, request: Request):
    return _svc(request).start_plan(novel_id, body.target, body.idea)


@router.get("/novels/{novel_id}/plan/pending")
def pending_plan(novel_id: str, request: Request):
    return _svc(request).pending_plan(novel_id)


@router.post("/novels/{novel_id}/plan/reply")
def reply_plan(novel_id: str, body: dict, request: Request):
    # 回复的形状由 service 校验（world_replies.PLAN_REPLY），这里原样转交，不合格是 400
    return _svc(request).reply_plan(novel_id, body)


@router.get("/novels/{novel_id}/plan/cards/{card_id}")
def get_card(novel_id: str, card_id: str, request: Request):
    return storage.read_card(_svc(request).root, novel_id, card_id)


@router.delete("/novels/{novel_id}/plan/cards/{card_id}")
def delete_card(novel_id: str, card_id: str, request: Request):
    storage.delete_card(_svc(request).root, novel_id, card_id)
    return {"ok": True}


# ---- 应用工厂 ----

_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


class NoCacheStaticFiles(StaticFiles):
    """没有缓存头时浏览器会按启发式规则好一阵不重新验证，改了前端后会得到新旧 JS 模块混用而白屏。
    no-cache 是"可缓存但每次用前必须验证"，仍能拿到 304。200 和 304 都经过 file_response，所以只重写它。"""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


_STATUS = {  # 异常类型 -> HTTP 状态码；路由里不写 try/except
    errors.InvalidInput: 400,
    errors.NotFound: 404,
    errors.LLMError: 502,
    errors.AgentOutputError: 502,
}


def create_app(service: Optional[Service] = None, models: Optional[ModelSelector] = None) -> FastAPI:
    """测试时传入用假模型的 Service（和可选的 ModelSelector）；运行时不传，按 .env 配置创建。"""
    if service is None:
        s = load_settings()
        models = ModelSelector(s, s.data_dir)
        logging.getLogger("uvicorn.error").info(f"当前模型：{models.describe()}")  # uvicorn 默认把这个 logger 打到终端
        # 每次取模型时才按当前选择创建（有缓存）：没配 key 也能启动；没配 key 时每次调用都报错（异常不缓存）；密钥只在启动时读入，补上后需重启
        guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
        plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
        service = Service(s.data_dir, models.get_model, guide, plan_guide)

    app = FastAPI(title="网文自动生成平台")
    app.state.service = service
    app.state.models = models
    app.include_router(router)

    @app.exception_handler(errors.NovelPlatformError)
    async def _handle(_: Request, exc: errors.NovelPlatformError):
        return JSONResponse({"error": type(exc).__name__, "detail": str(exc)}, status_code=_STATUS.get(type(exc), 500))

    if _FRONTEND_DIR.is_dir():
        # 必须最后挂载："/" 会匹配所有路径，先挂的话会盖住 /api
        app.mount("/", NoCacheStaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")
    return app
