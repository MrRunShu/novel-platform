"""HTTP 入口：应用工厂、异常到状态码的映射、静态页面。路由在 api_*.py。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，调模型要等几十秒，不会卡住别的请求。
"""

import logging
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from novel_platform import errors
from novel_platform.api import beats as api_beats
from novel_platform.api import books as api_books
from novel_platform.api import chat_sessions as api_chat_sessions
from novel_platform.api import flow as api_flow
from novel_platform.api import ledger as api_ledger
from novel_platform.api import lines as api_lines
from novel_platform.api import meta as api_meta
from novel_platform.api import people as api_people
from novel_platform.api.stream import router_chat, router_stream
from novel_platform.config import load_settings
from novel_platform.llm import trace
from novel_platform.llm.client import PROMPTS_DIR, ModelSelector
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.llm.test_input import DryRun
from novel_platform.service import Service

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
        service = Service(
            s.data_dir, models.get_model, guide, plan_guide, s.check_chapter_end, get_pick_model=models.get_pick_model
        )

    app = FastAPI(title="网文自动生成平台")
    app.state.service = service
    app.state.models = models
    app.add_middleware(trace.ActionTrace, root=service.root)
    app.include_router(api_books.router)
    app.include_router(api_lines.router)
    app.include_router(api_ledger.router)
    app.include_router(api_beats.router)
    app.include_router(api_chat_sessions.router)
    app.include_router(api_flow.router_flow)
    app.include_router(api_people.router)
    app.include_router(api_meta.router)
    app.include_router(router_stream)
    app.include_router(router_chat)

    @app.exception_handler(errors.NovelPlatformError)
    async def _handle(_: Request, exc: errors.NovelPlatformError):
        known = next((c for c in type(exc).__mro__ if c in _STATUS), None)  # 子类（如 BadId）按父类算
        return JSONResponse(
            {"error": (known or type(exc)).__name__, "detail": str(exc)}, status_code=_STATUS.get(known, 500)
        )

    if os.environ.get("NOVEL_TEST_INPUTS") == "1":  # 测试用补充输入：没开时路由根本不存在
        from novel_platform.api import test_input as api_test_input

        app.include_router(api_test_input.router)

        @app.exception_handler(DryRun)
        async def _dry_run(_: Request, exc: DryRun):
            return JSONResponse({"dry_run": True, "system": exc.system, "user": exc.user})

    if _FRONTEND_DIR.is_dir():
        # 必须最后挂载："/" 会匹配所有路径，先挂的话会盖住 /api
        app.mount("/", NoCacheStaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")
    return app
