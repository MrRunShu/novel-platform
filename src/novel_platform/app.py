"""HTTP 入口：应用工厂、异常到状态码的映射、静态页面。路由在 api_*.py。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，调模型要等几十秒，不会卡住别的请求。
"""

import asyncio
import logging
import os
import signal
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from novel_platform import errors
from novel_platform.api import books as api_books
from novel_platform.api import chapter_plans as api_chapter_plans
from novel_platform.api import chat_sessions as api_chat_sessions
from novel_platform.api import deduce as api_deduce
from novel_platform.api import inbox as api_inbox
from novel_platform.api import jobs as api_jobs
from novel_platform.api import lines as api_lines
from novel_platform.api import meta as api_meta
from novel_platform.api import opening as api_opening
from novel_platform.api import reading as api_reading
from novel_platform.api import route as api_route
from novel_platform.api import settings as api_settings
from novel_platform.api import stages as api_stages
from novel_platform.api import volumes as api_volumes
from novel_platform.api import world as api_world
from novel_platform.api.stream import router_chat
from novel_platform.api.telling import TellChanges
from novel_platform.config import Settings, load_settings
from novel_platform.jobs import Jobs
from novel_platform.llm import trace
from novel_platform.llm.client import PROMPTS_DIR
from novel_platform.llm.models import Models
from novel_platform.llm.parsing import parse_plan_guide
from novel_platform.llm.test_input import DryRun
from novel_platform.service import Service
from novel_platform.storage.app_settings import KeyringStore, SettingsStore

# ---- 应用工厂 ----

_log = logging.getLogger(__name__)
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
    errors.Conflict: 409,
    errors.Locked: 409,
    errors.BookVersionError: 409,
    errors.LLMError: 502,
    errors.AgentOutputError: 502,
}


def close_streams_on_exit(jobs: Jobs, loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
    """收到退出信号（Ctrl+C）时先关掉所有事件流，再交给原来的处理。返回一个函数，调用它就恢复原来的处理。
    事件流是一直开着的连接：不关，服务器会一直等它结束，退不出去，后面的收场也轮不到。
    信号只能在主线程里接；不在主线程（测试里的应用）就什么都不装。"""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous = {}

    def on_exit(number, frame) -> None:
        # 排到事件循环里做：信号会打断主线程正在跑的任何一句，当场做可能去等它自己拿着的锁
        loop.call_soon_threadsafe(jobs.close_streams)
        handler = previous[number]
        if callable(handler):
            handler(number, frame)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # 最后一个只有 Windows 有
        number = getattr(signal, name, None)
        if number is not None:
            previous[number] = signal.signal(number, on_exit)

    def restore() -> None:
        for number, handler in previous.items():
            signal.signal(number, handler)

    return restore


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """软件退出时的收场：叫停还在干的后台活，让它们把写到一半的存下；它们在库里记成「中断了」，下次打开可以接着来。"""
    jobs = app.state.service.jobs
    restore = close_streams_on_exit(jobs, asyncio.get_running_loop())
    try:
        yield
    finally:
        restore()
        await run_in_threadpool(jobs.shutdown)


def _default_model(models: Models) -> str:
    """启动时打在终端里的一句。没连模型、设置文件坏了都要能启动，不然没有地方改。"""
    try:
        return f"默认模型：{models.default_name()}"
    except errors.LLMError:
        return "尚未连接模型"
    except errors.InvalidInput as exc:
        return str(exc)


def _warm_up(models: Models) -> None:
    """先在后台把各家的包导入、模型资料查好（要几秒），免得第一次打开页面时等。"""
    with suppress(errors.InvalidInput):  # 设置文件坏了，打开页面时会说
        models.overview()


def _make_service(s: Settings) -> Service:
    trace.redact_logs()
    models = Models(SettingsStore(s.settings_file, KeyringStore()))
    logging.getLogger("uvicorn.error").info(_default_model(models))  # uvicorn 默认把这个 logger 打到终端
    try:
        models.install_skill_search()
    except errors.InvalidInput:  # 设置文件坏了，或钥匙串用不了：检索不可用，写作照常
        _log.warning("读不了设置或密钥，技巧检索没装上", exc_info=True)
    threading.Thread(target=_warm_up, args=(models,), daemon=True).start()
    plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
    return Service(s.data_dir, models, plan_guide)


def create_app(service: Optional[Service] = None) -> FastAPI:
    """测试时传入用假模型的 Service；运行时不传，按设置文件和 .env 创建。"""
    service = service or _make_service(load_settings())
    app = FastAPI(title="网文自动生成平台", lifespan=_lifespan)
    app.state.service = service
    app.add_middleware(trace.ActionTrace, root=service.root)
    app.add_middleware(TellChanges, jobs=service.jobs)
    app.include_router(api_books.router)
    app.include_router(api_volumes.router)
    app.include_router(api_stages.router)
    app.include_router(api_lines.router)
    app.include_router(api_chat_sessions.router)
    app.include_router(api_world.router)
    app.include_router(api_opening.router)
    app.include_router(api_meta.router)
    app.include_router(api_settings.router)
    app.include_router(api_jobs.router)
    app.include_router(api_route.router)
    app.include_router(api_chapter_plans.router)
    app.include_router(api_deduce.router)
    app.include_router(api_reading.router)
    app.include_router(api_inbox.router)
    app.include_router(router_chat)

    @app.exception_handler(errors.NovelPlatformError)
    async def _handle(_: Request, exc: errors.NovelPlatformError):
        known = next((c for c in type(exc).__mro__ if c in _STATUS), None)  # 子类（如 BadId）按父类算
        return JSONResponse(
            {"error": (known or type(exc)).__name__, "detail": str(exc)}, status_code=_STATUS.get(known, 500)
        )

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError):
        # 默认的 422 把收到的内容原样放进返回，里面可能有密钥
        kept = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        return JSONResponse({"detail": kept}, status_code=422)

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
