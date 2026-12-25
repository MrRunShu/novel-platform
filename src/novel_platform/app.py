"""HTTP 入口：应用工厂、异常到状态码的映射、静态页面。路由在 api_*.py。运行：uvicorn --factory novel_platform.app:create_app

路由都用普通 def：FastAPI 放进线程池执行，调模型要等几十秒，不会卡住别的请求。
"""

import asyncio
import logging
import os
import signal
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from novel_platform import errors
from novel_platform.api import books as api_books
from novel_platform.api import chat_sessions as api_chat_sessions
from novel_platform.api import jobs as api_jobs
from novel_platform.api import ledger as api_ledger
from novel_platform.api import lines as api_lines
from novel_platform.api import meta as api_meta
from novel_platform.api import people as api_people
from novel_platform.api.stream import router_chat
from novel_platform.config import Settings, load_settings
from novel_platform.jobs import Jobs
from novel_platform.llm import trace
from novel_platform.llm.client import PROMPTS_DIR, ModelSelector
from novel_platform.llm.parsing import parse_guide, parse_plan_guide
from novel_platform.llm.test_input import DryRun
from novel_platform.service import Service
from novel_platform.skills import index, library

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
    errors.BookVersionError: 409,
    errors.LLMError: 502,
    errors.AgentOutputError: 502,
}


def _install_embedder(s: Settings) -> None:
    """配了 GOOGLE_API_KEY 和 GOOGLE_EMBED_MODEL 就把 Gemini 的向量接口交给技巧检索，并在后台先建好索引；没配就不装，检索不可用、写作照常。
    后台建索引：免得第一次打开待写章的聚焦页或第一轮聊天卡在建索引上。"""
    if not (s.google_api_key and s.google_embed_model):
        return
    try:
        # 在这里才 import：这个库很重，写在文件顶部会让所有测试和导入它的模块都变慢
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        # 没设请求超时：已装的 langchain-google-genai 4.4.3 里 request_options 字段没被用到，设了也不生效
        embeddings = GoogleGenerativeAIEmbeddings(model=s.google_embed_model, api_key=s.google_api_key)
    except Exception:  # 构造不出来也要能启动：和没配一样，检索不可用、写作照常
        logging.getLogger(__name__).warning("向量化器构造失败，技巧检索不可用", exc_info=True)
        return
    index.set_embedder(embeddings.embed_documents, embeddings.embed_query, f"google:{s.google_embed_model}")

    def warm_up() -> None:
        root = library.skills_dir()
        try:
            index.ensure(root, library.load_library(root), wait=True)
        except Exception:  # 建不成就等第一次检索时再试（那时失败会记警告）；预热失败不该有任何别的影响
            logging.getLogger(__name__).warning("技巧索引预热没成功", exc_info=True)

    threading.Thread(target=warm_up, daemon=True).start()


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


def create_app(service: Optional[Service] = None, models: Optional[ModelSelector] = None) -> FastAPI:
    """测试时传入用假模型的 Service（和可选的 ModelSelector）；运行时不传，按 .env 配置创建。"""
    if service is None:
        s = load_settings()
        models = ModelSelector(s, s.data_dir)
        logging.getLogger("uvicorn.error").info(f"当前模型：{models.describe()}")  # uvicorn 默认把这个 logger 打到终端
        # 每次取模型时才按当前选择创建（有缓存）：没配 key 也能启动；没配 key 时每次调用都报错（异常不缓存）；密钥只在启动时读入，补上后需重启
        guide = parse_guide((PROMPTS_DIR / "worldbuild_guide.json").read_text(encoding="utf-8"))
        plan_guide = parse_plan_guide((PROMPTS_DIR / "plan_guide.json").read_text(encoding="utf-8"))
        service = Service(s.data_dir, models.get_model, guide, plan_guide, s.check_chapter_end)
        _install_embedder(s)

    app = FastAPI(title="网文自动生成平台", lifespan=_lifespan)
    app.state.service = service
    app.state.models = models
    app.add_middleware(trace.ActionTrace, root=service.root)
    app.include_router(api_books.router)
    app.include_router(api_lines.router)
    app.include_router(api_ledger.router)
    app.include_router(api_chat_sessions.router)
    app.include_router(api_people.router)
    app.include_router(api_meta.router)
    app.include_router(api_jobs.router)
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
