"""改了书就在这本书的事件流里说一声，同一本书开着的别的窗口听到就重读。写在中间件里：加一个写接口不用记得去说。"""

import re
from contextlib import suppress

from starlette.concurrency import run_in_threadpool

from novel_platform.errors import NovelPlatformError
from novel_platform.jobs import Jobs

CHANGED = "changed"  # 事件名；数据是 {by: 哪个窗口改的}
_BOOK_PATH = re.compile(r"/api/novels/([0-9a-f]{32})(?:/.*)?")


class TellChanges:
    """ASGI 中间件。请求头 x-window 是哪个窗口发的：它自己已经重读过，不用再读一遍。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        writes = scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH", "DELETE")
        found = _BOOK_PATH.fullmatch(scope["path"]) if writes else None
        if not found:
            return await self.app(scope, receive, send)
        status = 0

        async def watch(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, watch)
        if status < 400:
            by = dict(scope["headers"]).get(b"x-window", b"").decode("latin-1")
            await run_in_threadpool(self._tell, scope["app"].state.service.jobs, found[1], by)

    @staticmethod
    def _tell(jobs: Jobs, novel_id: str, by: str) -> None:
        with suppress(NovelPlatformError):  # 刚删掉的书没有人要听了
            jobs.feed(novel_id).publish(CHANGED, {"by": by})
