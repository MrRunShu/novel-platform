"""流程停在暂停点时，给页面看的"当前步"。聊天的 step 事件和总览的 world.flow 都从这一处取，两边的字段不会各写各的。"""


def step_view(paused: dict) -> dict:
    """paused 是流程暂停时的内容（graph.where 加上 kind）。phase 就是暂停的种类：question / review / error。"""
    return {
        "step_id": paused["task"],
        "title": paused["title"],
        "index": paused["index"],
        "total": len(paused["tasks"]),
        "phase": paused["kind"],
        "question": paused["question"],
        "skipped": paused["skipped"],
        "asked": paused["asked"],
        "followups": paused["followups"],
        "can_revise": paused.get("can_revise", False),
    }


def flow_summary(pending: dict) -> dict | None:
    """总览里的 world.flow：当前步加上待审的稿。没有进行中的流程返回 None。pending 是 Service.pending_flow 的返回。"""
    if not pending["pending"]:
        return None
    view = step_view(pending)
    view.pop("asked"), view.pop("followups")
    extra = {"preview": pending["preview"]} if "preview" in pending else {}  # 卷页主线的稿：刷新后建议卡还画得出来
    return {**view, "docs": pending.get("docs", []), **extra}
