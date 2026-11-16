"""流程路由：世界观补完、卷纲、故事卡生成共用，按 scope 区分。校验都在 service。"""

from fastapi import APIRouter, Request
from pydantic import BaseModel

router_flow = APIRouter(prefix="/api/novels/{novel_id}/flows")


class FlowStartIn(BaseModel):
    scope: str  # world / volume:<NN>，由 service 校验
    queue: list[str]  # 依次要做的任务 id，是否存在由 service 校验
    idea: str = ""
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
