"""审核的路由：一张卡审过的每一次、现在审一次、接着审停下的、把改过的一处换回来。规矩在 writing/reviewing.py。

停止用现成的 jobs 接口（每一次带着 job_id）。要作者定的几条在待处理里，用 inbox 的 act 答。
"""

from fastapi import APIRouter
from pydantic import Field

from novel_platform.api.common import Body, Svc
from novel_platform.storage import novels
from novel_platform.writing import review_record, reviewing, rework, route_ideas

router = APIRouter(prefix="/api/novels/{novel_id}")


class AskIn(Body):
    stage_id: str | None = None


class BackIn(Body):
    """哪一处，照列出来的 fixes 填。"""

    chapter_id: str
    round: int = Field(ge=0)
    index: int = Field(ge=0)


@router.get("/cards/{card_id}/reviews")
def listing(novel_id: str, card_id: str, svc: Svc):
    """先审的在前，每次 {id, why, reason, created, stage_id, chapters, state, job_id, step, round, at, dropped, error, fixes, opinions, ideas,
    skipped 审着时重写了、没看的几章 [{chapter_id, no, title}], skills 用上了哪几个 Skill}。
    升级以前写的、一直没审的几章单占一项，在最前面：why、id 都是 old，只有 chapters 有东西。
    state 就是那件活的状态，早就审完的是 done；fixes 每处的 state 是 now 还是改后的样子、back 换回来了、changed 后来又改过。"""
    return review_record.of_card(svc, novel_id, card_id)


@router.post("/cards/{card_id}/reviews")
def start(novel_id: str, card_id: str, svc: Svc, body: AskIn | None = None):
    """现在审一次。给了 stage_id 只审那个阶段，审过的也再审；不给是还没审过的，都审过了就是最后那个阶段。已经在审是 409。"""
    return {"job": reviewing.start_asked(svc, novel_id, card_id, body.stage_id if body else None)}


@router.post("/reviews/{review_id}/ideas/{idea_id}/restore")
def restore(novel_id: str, review_id: str, idea_id: str, svc: Svc):
    """忽略过的一条改图建议摆回来。已经落不到图上了是 409，说清为什么。"""
    with novels.session(svc.root, novel_id) as s:
        route_ideas.restore(s, review_id, idea_id)
    return {}


@router.post("/reviews/{review_id}/go-on")
def go_on(novel_id: str, review_id: str, svc: Svc):
    """接着审停下的、断掉的那一次。"""
    return {"job": reviewing.go_on(svc, novel_id, review_id)}


@router.post("/reviews/{review_id}/back")
def back(novel_id: str, review_id: str, body: BackIn, svc: Svc):
    """把改过的一处换回改前的样子，算作者改的，能撤。那一处后来又改过是 409。"""
    card_id, edit = review_record.edit_of(svc, novel_id, review_id, body.chapter_id, body.round, body.index)
    svc.ensure_card_free(novel_id, card_id)
    return {"change_id": rework.put_back(svc.root, novel_id, card_id, body.chapter_id, edit)}
