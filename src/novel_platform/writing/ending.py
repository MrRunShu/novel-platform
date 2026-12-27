"""作者说一个阶段、一张故事卡写到这里结束：记下来，变了又变回去的不再问他，写好的几章在后台连起来读一遍。"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import changes, novels, refs, route, stage_end
from novel_platform.writing import polish, review
from novel_platform.writing.write_chapter import start_writing

if TYPE_CHECKING:
    from novel_platform.service import Service


def end_stage(service: "Service", novel_id: str, stage_id: str) -> dict:
    """「这个阶段到这里结束」。返回 {change_id, job}：job 是只连读这个阶段的活。现在不用读的是 None：
    只有一章；或还有章没写完，那就等它写完再读。已经结束过的、卡上正有别的活的，当场报错。"""
    with novels.session(service.root, novel_id) as s:
        card_id = route.stage_card(s, stage_id)
        stage = next((x for x in route.look(s, card_id).stages if x["id"] == stage_id), None)
    if stage is None:  # 还没采纳的草稿
        raise NotFound("找不到这个阶段")
    if stage["ended"]:
        raise InvalidInput("这个阶段已经结束了")
    name = f"「{stage['name']}」" if stage["name"] else ""
    summary = f"阶段{name}写到这里结束"
    return _end(service, novel_id, card_id, lambda s: stage_end.end_stage(s, stage_id), summary, stage_id)


def end_card(service: "Service", novel_id: str, card_id: str) -> dict:
    """「结束这张故事卡」。返回 {change_id, job}：job 是连读整张卡的活；一章都没有、还有章没写完的是 None。
    卡已经标成写完了也能调，只管连读。"""
    return _end(service, novel_id, card_id, lambda s: stage_end.end_card(s, card_id), "这张故事卡写完了", None)


def _end(
    service: "Service", novel_id: str, card_id: str, end: Callable[[Session], None], summary: str, stage_id: str | None
) -> dict:
    service.ensure_card_free(novel_id, card_id)
    target = refs.card_ref(card_id)
    with changes.editing(service.root, novel_id, by_author=True, summary=summary, target=target) as (s, change):
        end(s)
    job = None
    if review.ready(service.root, novel_id, card_id, stage_id):
        item = {"mode": polish.STAGE, "stage_id": stage_id} if stage_id else {"mode": polish.CARD}
        job = start_writing(service, novel_id, card_id, [item])
    return {"change_id": change.id, "job": job}
