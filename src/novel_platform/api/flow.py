"""固定步骤的流程路由：scope 是 world（开书）或 volume:<卷id>（卷页的主线、卷纲）。校验都在 service。"""

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from novel_platform.storage.plan import IDEA_MAX

router_flow = APIRouter(prefix="/api/novels/{novel_id}/flows")


class FlowStartIn(BaseModel):
    scope: str  # world 或 volume:<卷id>，由 service 校验
    # 依次要做的任务 id，是否存在由 service 校验：世界观要给；卷范围不用给，由 service 按还没做完的步排
    queue: list[str] | None = None
    idea: str = Field("", max_length=IDEA_MAX)  # 和卡上"我的想法"同一个上限：流程里的话会存进新卡
    skip_questions: bool = False


@router_flow.post("/start")
def start_flow(novel_id: str, body: FlowStartIn, request: Request):
    return request.app.state.service.start_flow(novel_id, body.scope, body.queue, body.idea, body.skip_questions)


@router_flow.get("/pending")
def pending_flow(novel_id: str, scope: str, request: Request):
    return request.app.state.service.pending_flow(novel_id, scope)


@router_flow.post("/reply")
def reply_flow(novel_id: str, scope: str, body: dict, request: Request):
    # 回复的形状由 service 校验（world_replies.FLOW_REPLY），这里原样转交，不合格是 400
    return request.app.state.service.reply_flow(novel_id, scope, body)
