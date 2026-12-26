"""后台活的路由：开始写章、停止、接着写，这本书的活的现状和事件流（SSE）。校验都在 write_chapter、Jobs 里。

页面的用法：先 GET jobs 拿现状和位置（cursor），再 GET events?after=<cursor> 往后听；连接断了浏览器自己重连，
带着最后收到的事件 id，接着听。收到 reset 就重新 GET jobs。事件清单见 novel_platform/jobs.py。
"""

from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from novel_platform import deduce
from novel_platform.planning import chapters, promote, stages, volume_plan
from novel_platform.writing.write_chapter import MODES, resume_writing, start_writing

router = APIRouter(prefix="/api/novels/{novel_id}")
_CHAPTERS = "/cards/{card_id}/chapters"
_ITEMS_MAX = 50


# 每种活怎么接着做：(服务, 书, 占着谁, 活的 detail) -> 新的那件活。写章按章的现状接，另走 resume_writing
_AGAIN = {
    chapters.KIND: lambda svc, nid, owner, d: chapters.start(svc, nid, owner, auto=d["auto"]),
    deduce.KIND: lambda svc, nid, owner, d: deduce.resume(svc, nid, owner),
    promote.KIND: lambda svc, nid, owner, d: promote.resume(svc, nid, owner),
    volume_plan.KIND: lambda svc, nid, owner, d: volume_plan.resume(svc, nid, owner)["job"],
    stages.DESCRIBE: lambda svc, nid, owner, d: stages.describe(svc, nid, owner, d["change_id"]),
    stages.EXPAND: lambda svc, nid, owner, d: stages.expand(svc, nid, owner, **d),
}


class WriteItem(BaseModel):
    mode: Literal[tuple(MODES)]
    chapter_id: str | None = None  # continue、rewrite 要写的章；new 可以不给。形状由 chapterstore 校验
    idea: str = Field("", max_length=2000)
    keep_outline: bool = False  # 重写时：章纲是作者改过的旧剧情，他看过，说就照它写


class WriteIn(BaseModel):
    items: list[WriteItem] = Field(default_factory=list, max_length=_ITEMS_MAX)  # 按顺序要写的章
    rest: bool = False  # items 写完后，接着把这张卡没写的章都写完


@router.post(_CHAPTERS + "/write")
def write(novel_id: str, card_id: str, body: WriteIn, request: Request):
    """在后台开始写章，马上返回这件活；进度从事件流看。请求不合法、这张卡正有别的活在干是 400。"""
    service, items = request.app.state.service, [item.model_dump() for item in body.items]
    chapters.check_rewrites(service, novel_id, card_id, items)
    return {"job": start_writing(service, novel_id, card_id, items, rest=body.rest)}


@router.get("/jobs")
def jobs(novel_id: str, request: Request):
    """这本书的活的现状：{cursor, jobs}。每张卡留着它最近一件活（在跑的、等作者的、做完的、停了的、出错的、中断的）。"""
    return request.app.state.service.jobs.snapshot(novel_id)


@router.post("/jobs/{job_id}/stop")
def stop(novel_id: str, job_id: str, request: Request):
    """叫停一件活，不等它收尾（收尾完事件流里会有它最后的样子）。已经结束的、不认识的也返回 ok。"""
    request.app.state.service.jobs.stop(novel_id, job_id)
    return {"ok": True}


@router.post("/jobs/{job_id}/resume")
def resume(novel_id: str, job_id: str, request: Request):
    """接着一件停了、出错、中断的活，返回新的那件活。写章是接着写、重写还是只补更新由后端按章的现状定。"""
    service = request.app.state.service
    job = service.jobs.read(novel_id, job_id)
    again = _AGAIN.get(job["kind"]) if job else None
    if again:
        return {"job": again(service, novel_id, job["owner_id"], job["detail"])}
    return {"job": resume_writing(service, novel_id, job_id)}


@router.delete("/jobs/{job_id}")
def dismiss(novel_id: str, job_id: str, request: Request):
    """不再留着一件已经结束的活的结果（页面上"放弃本次"）。还在跑的不动。"""
    request.app.state.service.jobs.dismiss(novel_id, job_id)
    return {"ok": True}


def _listen(
    novel_id: str,
    request: Request,
    after: str | None = None,
    last_event_id: Annotated[str | None, Header()] = None,
) -> AsyncIterator:
    """放在依赖里：书不存在在开始流之前就抛出，走普通的 404；进了流函数再抛，页面只会看到空的 200。
    重连时浏览器带的 Last-Event-ID 比地址里的 after 新，先用它。"""
    return request.app.state.service.jobs.listen(novel_id, last_event_id or after)


@router.get("/events", response_class=EventSourceResponse)
async def events(stream: Annotated[AsyncIterator, Depends(_listen)]):
    async for position, name, data in stream:
        yield ServerSentEvent(id=position, event=name, data=data)
