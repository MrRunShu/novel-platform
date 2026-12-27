"""对外的入口：起草、定下、接着断了的来。三种建议各自怎么做，在各自的文件里。"""

from typing import TYPE_CHECKING

from novel_platform.errors import InvalidInput
from novel_platform.outline import next_chapter, stage_card, turning
from novel_platform.storage import drafts, novels

if TYPE_CHECKING:
    from novel_platform.service import Service

_WAYS = {drafts.STAGE: stage_card, drafts.CHAPTER: next_chapter, drafts.TURN: turning}


def draft(service: "Service", novel_id: str, card_id: str, kind: str, wish: str = "", keep: list[dict] = ()) -> dict:
    """在后台起草一份建议，马上返回这件活；这张卡正摆着同一种的就是重来，wish 是作者的一句意见。做成了换掉原来的草稿。
    keep 只有 CHAPTER 用：换一批时勾上留着的几条 [{n 第几条, text 改过才给}]。现在还不该定这一种，当场报错说清。"""
    if kind not in _WAYS:
        raise InvalidInput("没有这一种建议")
    more = {"keep": keep} if kind == drafts.CHAPTER else {}
    return _WAYS[kind].draft(service, novel_id, card_id, wish, **more)


def settle(service: "Service", novel_id: str, draft_id: str, answer: dict) -> dict:
    """作者定下这一份，草稿随之没了。answer 的形状由草稿的种类定，见各文件的 settle；返回 {change_id?, chapter_id?, job?}。
    已经定过、换过的报 NotFound；卡上正有活报 Conflict。"""
    with novels.session(service.root, novel_id) as s:
        found = drafts.read(s, draft_id)
    service.ensure_card_free(novel_id, found["card_id"])
    return _WAYS[found["kind"]].settle(service, novel_id, found, answer)


def resume(service: "Service", novel_id: str, job: dict) -> dict:
    """停了、出错、中断的起草再来一次，返回新的那件活。job 是原来那件活的整行。"""
    act, given = job["detail"]["act"], job["detail"]["given"]
    if act == "another_turn":
        return stage_card.another_turn(service, novel_id, **given)
    return _WAYS[act].draft(service, novel_id, job["owner_id"], **given)
