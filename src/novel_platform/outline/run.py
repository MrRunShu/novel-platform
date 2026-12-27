"""对外的入口：起草、定下、照一句话重来、接着断了的来，和摆给作者看的样子。三种建议各自怎么做，在各自的文件里。"""

from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.outline import drafting, next_chapter, stage_card, turning
from novel_platform.outline.material import names_of
from novel_platform.storage import drafts, novels, route
from novel_platform.storage import jobs as job_store
from novel_platform.storage.timeline import Timeline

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


def redo(service: "Service", novel_id: str, card_id: str, wish: str) -> dict:
    """照作者的一句话重来，返回新的那件活。正想着的先停下，带上这句话从头想；摆着草稿的，换一份同一种的。
    两样都没有的报错。别的活占着卡是 Conflict。"""
    job = service.jobs.holder(novel_id, card_id)
    if job and job["kind"] == drafting.KIND:
        service.jobs.stop_and_wait(novel_id, card_id)
        job = service.jobs.read(novel_id, job["id"])
        if job["state"] != job_store.DONE:
            return resume(service, novel_id, job, wish)
    with novels.session(service.root, novel_id) as s:
        found = drafts.of_card(s, card_id)
    if found is None:
        raise InvalidInput("现在没有摆着要他定的，没有可以重来的")
    return draft(service, novel_id, card_id, found["kind"], wish)


def settle(service: "Service", novel_id: str, draft_id: str, answer: dict) -> dict:
    """作者定下这一份，草稿随之没了。answer 的形状由草稿的种类定，见各文件的 settle；
    返回 {said 他定了什么，一句话, change_id?, chapter_id?, job?}。已经定过、换过的报 NotFound；卡上正有活报 Conflict。"""
    with novels.session(service.root, novel_id) as s:
        found = drafts.read(s, draft_id)
    service.ensure_card_free(novel_id, found["card_id"])
    return _WAYS[found["kind"]].settle(service, novel_id, found, answer)


def resume(service: "Service", novel_id: str, job: dict, wish: str = "") -> dict:
    """停了、出错、中断的起草再来一次，返回新的那件活。job 是原来那件活的整行；wish 是作者又说的一句，接在他原来说的后面。"""
    act, given = job["detail"]["act"], job["detail"]["given"]
    given = {**given, "wish": "\n".join(filter(None, [given["wish"], wish]))}
    if act == "another_turn":
        return stage_card.another_turn(service, novel_id, **given)
    return _WAYS[act].draft(service, novel_id, job["owner_id"], **given)


# ---- 摆给作者看 ----


def shown(s: Session, found: dict) -> dict:
    """一份草稿要给作者看的全部，不用再去别处查 {id, kind, body, said, no, stage, can_finish, names}：
    no 是第几：新的阶段卡是第几个阶段，这一章、转折点是全书第几章；给已定的阶段加转折点的，是那个阶段第几个。
    stage 是正在写的（要加转折点的）那个阶段 {id, n, name, goal}，新的阶段卡是 None；
    can_finish 是能不能选「结束这张故事卡」；names 是 body 里用到的引用叫什么 {引用: 名字}，不在了的没有。"""
    body, stages = found["body"], route.look(s, found["card_id"]).stages
    stage = next((x for x in stages if x["id"] == found["stage_id"]), None)
    if found["kind"] == drafts.STAGE:
        no = stage["n"] if stage else len(stages) + 1
    else:
        no = Timeline(s).next_no(found["card_id"])
    used = [*body.get("refs", []), *(ref for x in body.get("ideas", body.get("points", [])) for ref in x["uses"])]
    return {
        **{k: found[k] for k in ("id", "kind", "body", "said")},
        "no": no,
        "stage": stage and {k: stage[k] for k in ("id", "n", "name", "goal")},
        "can_finish": found["kind"] == drafts.STAGE and stage is None and bool(stages),
        "names": names_of(s, used),
    }


def told(given: dict) -> str:
    """shown 的那一份写成文字，给聊天 AI 看。"""
    return _WAYS[given["kind"]].told(given["body"], given["names"])
