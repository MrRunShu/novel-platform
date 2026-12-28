"""对外的入口：起草、定下、照一句话重来、接着断了的来，和摆给作者看的样子。三种建议各自怎么做，在各自的文件里。"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.outline import brief, drafting, material, next_chapter, stage_card, turning
from novel_platform.outline.material import names_of
from novel_platform.storage import chapterstore, drafts, novels, route
from novel_platform.storage import jobs as job_store
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills import chosen

if TYPE_CHECKING:
    from novel_platform.service import Service

_NAMES = {
    drafts.STAGE: "阶段卡",
    drafts.CHAPTER: "这一章的建议",
    drafts.TURN: "转折点",
    drafts.BRIEF: "这一章写什么那段话",
}
_WAYS = {drafts.STAGE: stage_card, drafts.CHAPTER: next_chapter, drafts.TURN: turning, drafts.BRIEF: brief}
_NOT_SHOWN = {drafting.BACK, drafting.CHOSEN, material.MADE_FROM, stage_card.FRESH}


def draft(
    service: "Service",
    novel_id: str,
    card_id: str,
    kind: str,
    wish: str = "",
    keep: list[dict] = (),
    edits: dict | None = None,
) -> dict:
    """在后台起草一份建议，马上返回这件活；这张卡正摆着同一种的就是重来，wish 是作者的一句意见。做成了换掉原来的草稿。
    keep 只有 CHAPTER 用：换一批时勾上留着的几条 [{n 第几条, text 改过才给}]。现在还不该定这一种，当场报错说清。
    edits 是他在摆着的那一份上改过、还没提交的，形状同 settle 的 answer。同一种的上一回没做成，那一回他说的要求接着算数。"""
    if kind not in _WAYS:
        raise InvalidInput("没有这一种建议")
    if keep and kind != drafts.CHAPTER:
        raise InvalidInput("只有这一章的几条建议能留几条、换几条")
    failed = _failed(service, novel_id, card_id)
    if failed and failed["detail"]["act"] == kind and not failed["detail"]["given"].get("points"):
        return resume(service, novel_id, failed, wish, keep, edits)
    more = {"keep": keep} if kind == drafts.CHAPTER else {}
    return _WAYS[kind].draft(service, novel_id, card_id, wish, edits=edits, **more)


@contextmanager
def same_skills(service: "Service", novel_id: str, draft_id: str) -> Iterator[None]:
    """在里面重来、照它开写，照样用作者为这一份指定过的 Skill，加上他这一回指定的。后来停用、删掉的不带，在对话里说一声。"""
    with novels.session(service.root, novel_id) as s:
        picked, left = drafts.read(s, draft_id)["body"].get(drafting.CHOSEN, []), []
    for x in picked:
        if why := service.skills.why_not(x["id"]):
            service.chat.tell(novel_id, "skill_off", {"names": [x["name"]], "why": why})
        else:
            left.append(x)
    now = chosen.current()
    with chosen.scope([*now, *(x for x in left if x["id"] not in {y["id"] for y in now})]):
        yield


def _failed(service: "Service", novel_id: str, card_id: str) -> dict | None:
    """这张卡上没做成的那次起草；没有是 None。做成了就清掉了，不会找到早先的。"""
    with novels.session(service.root, novel_id) as s:
        return job_store.broken(s, card_id, drafting.KIND)


def redo(service: "Service", novel_id: str, card_id: str, wish: str, keep: list[dict] = ()) -> dict:
    """照作者的一句话重来，返回新的那件活。正想着的先停下，带上这句话从头想；摆着草稿的，换一份同一种的，keep 见 draft；
    什么都没摆、上一回没做成的，再来一回。都没有的报错。别的活占着卡是 Conflict。"""
    job = service.jobs.holder(novel_id, card_id)
    if job and job["kind"] == drafting.KIND:
        service.jobs.stop_and_wait(novel_id, card_id)
        job = service.jobs.read(novel_id, job["id"])
        if job["state"] != job_store.DONE:
            return resume(service, novel_id, job, wish, keep)
    with novels.session(service.root, novel_id) as s:
        found = drafts.of_card(s, card_id)
    if found:
        return draft(service, novel_id, card_id, found["kind"], wish, keep)
    if failed := _failed(service, novel_id, card_id):
        return resume(service, novel_id, failed, wish, keep)
    raise InvalidInput("现在没有摆着要他定的，没有可以重来的")


def drop(service: "Service", novel_id: str, draft_id: str) -> None:
    """他先不定：丢掉这一份，退回到上一步，他写的、挑的都在。没有上一步的就只是丢掉。"""
    with novels.session(service.root, novel_id) as s:
        found = drafts.read(s, draft_id)
        drafts.drop(s, draft_id)
        drafting.go_back(s, found)


def settle(service: "Service", novel_id: str, draft_id: str, answer: dict) -> dict:
    """作者定下这一份，草稿随之没了。answer 的形状由草稿的种类定，见各文件的 settle；
    返回 {said 他定了什么，一句话, change_id?, chapter_id?, job?}。已经定过、换过的报 NotFound；卡上正有活报 Conflict。"""
    with novels.session(service.root, novel_id) as s:
        found = drafts.read(s, draft_id)
    service.ensure_card_free(novel_id, found["card_id"])
    if found["kind"] != drafts.BRIEF:
        return _WAYS[found["kind"]].settle(service, novel_id, found, answer)
    with same_skills(service, novel_id, draft_id):  # 挑的时候说了用哪个，等的是写正文；中间隔着这一份
        return brief.settle(service, novel_id, found, answer)


_CELLS = {  # 嘴上定的时候能顺口改的格子；last_ 开头的是上一个阶段的
    drafts.STAGE: ("name", "situation", "goal", "pace", "ending", "turn", "last_after", "last_ending", "last_outcome"),
    drafts.CHAPTER: ("goal",),
    drafts.TURN: ("what",),
    drafts.BRIEF: ("weight", "stop", "goal", "only_first"),
}


def answer(
    given: dict, *, picked: list[dict], own: str, cells: dict, turn: bool, finish: bool, ends_stage: bool | None
) -> dict:
    """作者嘴上选定的，换成 settle 要的 answer。given 是 shown 的那一份，picked 是 [{n 第几条、第几种，从 1 数, text 改过才给}]，
    cells 是他顺口改的格子（见 _CELLS）。
    说的和摆着的对不上（在阶段卡上挑第几条、转折点挑了两种）报错，让聊天 AI 问清楚，不猜。"""
    kind = given["kind"]
    names = [x["name"] for x in given["body"]["names"]] if kind == drafts.BRIEF else []
    if unknown := cells.keys() - {*_CELLS[kind], *names}:
        can = "、".join([*_CELLS[kind], *names])
        raise InvalidInput(f"{_NAMES[kind]}上不能这样改：{'、'.join(sorted(unknown))}；cells 能改的只有 {can}")
    odd = {drafts.STAGE: picked or own or turn, drafts.BRIEF: own or turn or finish}
    if odd.get(kind, finish):
        raise InvalidInput(f"摆着的是{_NAMES[kind]}，和他说的对不上，先问清楚他要定什么")
    ends = {} if ends_stage is None else {"ends_stage": ends_stage}
    if kind == drafts.STAGE:
        cells = dict(cells)
        if "turn" in cells:
            turn_text = cells.pop("turn")
            cells["turns"] = [{"text": turn_text}] if turn_text else []
        return cells | ({"finish": True} if finish else {})
    if kind == drafts.CHAPTER:
        picks = {"picked": [{**x, **ends} for x in picked], "own": own, "turn": turn, **cells}
        picks |= {"own_ends_stage": ends_stage} if own and ends else {}
        return picks | ({"turn_ends_stage": ends_stage} if turn and ends else {})
    if kind == drafts.BRIEF:
        lines = [{"id": x["id"]} for x in given["body"]["lines"]]
        if any("text" not in x or not 1 <= x["n"] <= len(lines) for x in picked):
            raise InvalidInput("那段话是整段定的，不用挑。他要改哪一句，picked 写第几句和改好以后完整的一句")
        for x in picked:
            lines[x["n"] - 1]["text"] = x["text"]
        renamed = [{"name": x, "to": cells[x]} for x in names if x in cells]
        cells = {k: v for k, v in cells.items() if k not in names} | (
            {"only_first": True} if "only_first" in cells else {}
        )
        return cells | ends | ({"lines": lines} if picked else {}) | ({"names": renamed} if renamed else {})
    if len(picked) + bool(own) != 1:
        raise InvalidInput("转折点只能选一种，先问清楚是哪一种")
    return {**cells, **ends, **({"own": own} if own else {"pick": picked[0]})}


def resume(
    service: "Service", novel_id: str, job: dict, wish: str = "", keep: list[dict] = (), edits: dict | None = None
) -> dict:
    """停了、出错、中断的起草再来一次，返回新的那件活。job 是原来那件活的整行；wish 是作者又说的一句，接在他原来说的后面，
    keep、edits 见 draft，给了就换掉原来那次的。"""
    act, given = job["detail"]["act"], job["detail"]["given"]
    if keep and act != drafts.CHAPTER:
        raise InvalidInput("只有这一章的几条建议能留几条、换几条")
    given = {
        **given,
        "wish": "\n".join(dict.fromkeys(filter(None, [given["wish"], wish]))),
        **({"keep": keep} if keep else {}),
        **({"edits": edits} if edits else {}),
    }
    if act == "another_turn":
        return stage_card.another_turn(service, novel_id, **given)
    return _WAYS[act].draft(service, novel_id, job["owner_id"], **given)


# ---- 摆给作者看 ----


def box(service: "Service", novel_id: str, card_id: str) -> dict:
    """定这一章的空框要的 {no, stage, turn, own, goal, write_turn, from}：stage、no 同 shown，turn 是还没写的头一个转折点，
    后几格是先替他填好的，见 brief.box。现在还不该定这一章，报错说清。不问模型。"""
    with novels.session(service.root, novel_id) as s:
        stage, now = drafting.open_stage(s, card_id), route.look(s, card_id)
        turn = drafting.next_turn(stage)
        return {
            "no": Timeline(s).next_no(card_id, chapterstore.blank(now.chapters)),
            "stage": {k: stage[k] for k in ("id", "n", "name", "goal")},
            "turn": turn["text"] if turn else "",
            **brief.box(s, card_id),
        }


def shown(s: Session, found: dict) -> dict:
    """一份草稿要给作者看的全部，不用再去别处查 {id, kind, body, said, no, stage, can_finish, names, stale}：
    no 是第几：新的阶段卡是第几个阶段，这一章、转折点是全书第几章；给已定的阶段加转折点的，是那个阶段第几个。
    stage 是正在写的（要加转折点的）那个阶段 {id, n, name, goal}，新的阶段卡是 None；
    can_finish 是能不能选「结束这张故事卡」；names 是 body 里用到的引用叫什么 {引用: 名字}，不在了的没有；
    stale 是写好以后又改过的叫什么，见 material.outdated。"""
    body, now = found["body"], route.look(s, found["card_id"])
    stages = now.stages
    stage = next((x for x in stages if x["id"] == found["stage_id"]), None)
    if found["kind"] == drafts.STAGE:
        no = stage["n"] if stage else len(stages) + 1
    else:
        no = Timeline(s).next_no(found["card_id"], chapterstore.blank(now.chapters))
    hidden = brief.HIDDEN if found["kind"] == drafts.BRIEF else set()
    used = [*body.get("refs", []), *(ref for x in body.get("ideas", body.get("points", [])) for ref in x["uses"])]
    return {
        **{k: found[k] for k in ("id", "kind", "said")},
        "body": {k: v for k, v in body.items() if k not in _NOT_SHOWN | hidden},
        "no": no,
        "stage": stage and {k: stage[k] for k in ("id", "n", "name", "goal")},
        "can_finish": found["kind"] == drafts.STAGE and stage is None and bool(stages),
        "names": names_of(s, used),
        "stale": material.outdated(s, found),
    }


def told(given: dict) -> str:
    """shown 的那一份写成文字，给聊天 AI 看。"""
    return _WAYS[given["kind"]].told(given["body"], given["names"])
