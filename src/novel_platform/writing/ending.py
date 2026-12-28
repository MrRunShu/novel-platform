"""作者说一个阶段、一张故事卡写到这里结束：记下来，变了又变回去的不再问他，写好的几章在后台审一遍。
这张卡正摆着、还没定的建议跟着作废：接下来该定的已经是另一件了。"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import changes, drafts, novels, refs, route, stage_end
from novel_platform.writing import reviewing

if TYPE_CHECKING:
    from novel_platform.service import Service


def end_stage(service: "Service", novel_id: str, stage_id: str) -> dict:
    """「这个阶段到这里结束」。返回 {change_id, job}：job 是审这个阶段的活。现在不审的是 None：
    还有章没写完，等它写完再审；正在审别的，审完接着审；没连模型。已经结束过的、卡上正有别的活的，当场报错。"""
    with novels.session(service.root, novel_id) as s:
        card_id = route.stage_card(s, stage_id)
        stage = next((x for x in route.look(s, card_id).stages if x["id"] == stage_id), None)
    if stage is None:  # 还没采纳的草稿
        raise NotFound("找不到这个阶段")
    if stage["ended"]:
        raise InvalidInput("这个阶段已经结束了")
    name = f"「{stage['name']}」" if stage["name"] else ""
    summary = f"阶段{name}写到这里结束"
    return _end(service, novel_id, card_id, lambda s: stage_end.end_stage(s, stage_id), summary)


def end_card(service: "Service", novel_id: str, card_id: str, *, last: dict | None = None) -> dict:
    """「结束这张故事卡」。返回 {change_id, job}：job 是审核的活，没有的是 None（同 end_stage）。
    last 是最后一个阶段写完以后才补的几格（写完时主角什么样、真写出来的结尾、目标的结果）。卡已经标成写完了也能调，只管审。"""

    def end(s: Session) -> None:
        if last:
            route.edit_stage(s, route.look(s, card_id).stages[-1]["id"], last, route.USER)
        stage_end.end_card(s, card_id)

    return _end(service, novel_id, card_id, end, "这张故事卡写完了")


def _end(service: "Service", novel_id: str, card_id: str, end: Callable[[Session], None], summary: str) -> dict:
    service.ensure_card_free(novel_id, card_id)
    target = refs.card_ref(card_id)
    with changes.editing(service.root, novel_id, by_author=True, summary=summary, target=target) as (s, change):
        end(s)
        if waiting := drafts.of_card(s, card_id):
            drafts.drop(s, waiting["id"])
    return {"change_id": change.id, "job": reviewing.start_due(service, novel_id, card_id)}
