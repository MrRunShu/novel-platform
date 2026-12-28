"""「梗概里的新内容」：故事里写到、书里还没有的人、势力、地点、物品、规矩，攒成一张卡请作者定。

认的时机：起草头一张阶段卡以前认梗概；审核完一次认那几章；阶段卡起草时 AI 顺带报上来的，定下那张卡才加进来。
AI 认出来的一样在 spotted。没认出来、没问成都不挡着往下走。他答过「这次不用」的不再提。存在 storage/newcomers。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.jobs import Job
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Many
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import Reply, read_loose
from novel_platform.outline import run, spotted
from novel_platform.outline.drafting import Answer, read_answer
from novel_platform.storage import (
    author_notes,
    cardstore,
    chapterstore,
    characters,
    drafts,
    entries,
    ids,
    kinds,
    newcomers,
    novels,
    route,
    setting_edit,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Character, Entry
from novel_platform.storage.newcomers import FACTION, LAW, PERSON, PLACE, THING
from novel_platform.userskills import chosen
from novel_platform.writing.write_chapter import KIND as WRITE

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "newcomers"  # 这种活在 jobs 表里的名字
OUTLINE = "梗概"  # 从哪里看到的
_KIND_IDS = {FACTION: kinds.FACTION, PLACE: kinds.PLACE, THING: kinds.THING, LAW: kinds.LAW}
_BLOCK = "定阶段和章"
_LOOKED_MOST = 12  # 一次最多摆这么多样
_log = logging.getLogger(__name__)


class _Found(Reply):
    things: Many[spotted.Thing] = Field([], alias="新的")


class _Choice(Answer):
    id: str
    do: Literal["build", "name", "skip"]
    name: fields.Name | None = None
    intro: fields.Text | None = None
    tier: Literal[("", *fields.TIERS)] | None = None
    main: str | None = None
    main_new: fields.Text | None = None
    stance: fields.Text | None = None


class _Answer(Answer):
    things: list[_Choice] = Field([], title="定下的几样")


def owner(card_id: str) -> str:
    """审核完了去认时占的位：不占着卡，他照样能往下写。"""
    return f"newcomers:{card_id}"


# ---- 认 ----


def first_stage(service: "Service", novel_id: str, card_id: str, wish: str = "") -> dict:
    """起草阶段卡，返回这件活。这张卡的头一张、梗概又还没认过的，先认一遍；没有新东西，认完自己接着起草，见 after。"""
    with novels.session(service.root, novel_id) as s:
        begun = route.look(s, card_id).stages or drafts.of_card(s, card_id) or newcomers.looked(s, card_id)
    if begun:
        return run.draft(service, novel_id, card_id, drafts.STAGE, wish)
    return look_at_card(service, novel_id, card_id, then=True, wish=wish)


def look_at_card(service: "Service", novel_id: str, card_id: str, *, then: bool = False, wish: str = "") -> dict:
    """认一遍这张卡的梗概。then：认完没有要他定的，就接着起草阶段卡，wish 是他对阶段卡说的。"""
    body = cardstore.read_card(service.root, novel_id, card_id)["body"]
    detail = {"then": then, "wish": wish}
    return _start(service, novel_id, card_id, card_id, body, OUTLINE, detail, keep=WRITE)


def look_at_chapters(service: "Service", novel_id: str, card_id: str, chapter_ids: list[str], told: str) -> dict | None:
    """审完的那几章认一遍；起不成就算了，不报错。told 是第几章到第几章。"""
    chapters = chapterstore.read_card_chapters(service.root, novel_id, card_id)
    text = joined(*(section(x["title"], x["body"]) for x in chapters if x["id"] in chapter_ids))
    if not text:
        return None
    try:
        return _start(service, novel_id, card_id, owner(card_id), text, told, {})
    except Exception:  # noqa: BLE001 只是顺带认一遍
        _log.info("审完没有认新内容", exc_info=True)
        return None


def _start(
    service, novel_id: str, card_id: str, slot: str, text: str, place: str, detail: dict, keep: str = ""
) -> dict:
    label = f"看{place}里有没有新的人和东西"
    model = service.model_for(novel_id, Task.PLOT, label)

    def work(job: Job) -> None:
        things = []
        with novels.session(service.root, novel_id) as s:
            material, have = _material(s, card_id, text)
        try:
            found = ask(model, "newcomers", material, _parse, 1, block=_BLOCK, lenient=lambda x: _parse(x, []))
            things = [spotted.as_row(x, place, have) for x in found]
        except (AgentOutputError, LLMError):
            _log.warning("没认成新内容", exc_info=True)
        with job.saving(), novels.session(service.root, novel_id) as s:
            newcomers.add(s, card_id, spotted.not_there(s, things)[:_LOOKED_MOST])
            if detail.get("then"):
                newcomers.bring(s, card_id, {"wish": detail["wish"], "skills": chosen.current()})

    return service.jobs.start(novel_id, slot, KIND, label, work, {"card_id": card_id, **detail}, keep=keep)


def _parse(reply: str, dropped: list[str] | None = None) -> list[spotted.Thing]:
    return read_loose(_Found, reply, "新内容", dropped).things


def _material(s: Session, card_id: str, text: str) -> tuple[str, dict[str, str]]:
    """(给模型看的, 书里的势力 {名字: 引用})。"""
    settings = setting_view.read(s, setting_view.PLAN, timeline.so_far(s))
    rows = [f"- {x['name']}（{x['kind']}）：{x['line']}" for x in settings.roster()]
    refused = [x["name"] for x in setting_edit.rejected(s)]
    refused += [x.rule or x.words for x in author_notes.alive(s, author_notes.NO)]
    told = joined(
        section("已经有的", "\n".join(rows)),
        section("作者不要的", "\n".join(f"- {x}" for x in refused)),
        section("提过的", "、".join(newcomers.known(s, card_id))),
        section("要认的这一段", text),
    )
    return told, {x["name"]: x["ref"] for x in settings.entries if x["kind_id"] == kinds.FACTION}


# ---- 认完、答完接着做什么 ----


def after(service: "Service", novel_id: str, job: dict) -> Callable[[], None] | None:
    """认完了：没有要他定的，就接着起草头一张阶段卡。"""
    detail = job["detail"]
    if not detail.get("then"):
        return None
    with novels.session(service.root, novel_id) as s:
        if newcomers.of_card(s, detail["card_id"]):
            return None
    return lambda: _go_on(service, novel_id, detail["card_id"])


def _go_on(service: "Service", novel_id: str, card_id: str) -> dict | None:
    """头一张阶段卡还没起草就起草，返回这件活。他当时说的话、指定的 Skill 照样带上；Skill 后来停用、删掉的不带。"""
    with novels.session(service.root, novel_id) as s:
        if route.look(s, card_id).stages or drafts.of_card(s, card_id) or cardstore.card_row(s, card_id).finished:
            return None
        onward = newcomers.onward(s, card_id)
    if service.jobs.holder(novel_id, card_id):
        return None
    with chosen.scope(x for x in onward.get("skills", []) if not service.skills.why_not(x["id"])):
        return run.draft(service, novel_id, card_id, drafts.STAGE, onward.get("wish", ""))


# ---- 摆给他看，收他的回答 ----


def shown(s: Session) -> list[dict]:
    """每张卡一份 {card_id, parked, things, factions}。后来别处已经建了同名的，不再摆。"""
    found = newcomers.waiting(s)
    there = {x for model in (Character, Entry) for x in s.scalars(select(model.name))} if found else set()
    wanted = select(Entry).where(Entry.kind_id == kinds.FACTION, Entry.state != fields.REJECTED).order_by(Entry.created)
    factions = [{"ref": fields.ref_of(x), "name": x.name} for x in s.scalars(wanted)] if found else []
    out = []
    for x in found:
        things = [{k: v for k, v in y.items() if k != "state"} for y in x["things"] if y["name"] not in there]
        if things:
            out.append({**x, "things": things, "factions": factions})
    return out


def put_off(service: "Service", novel_id: str, card_id: str) -> dict:
    """先放着：什么时候答都行。头一张阶段卡接着起草。"""
    with novels.session(service.root, novel_id) as s:
        newcomers.park(s, card_id)
    return go_on(service, novel_id, card_id)


def go_on(service: "Service", novel_id: str, card_id: str) -> dict:
    """答完了：头一张阶段卡还没起草的，接着起草，返回 {job}；不用起草是空的。"""
    job = _go_on(service, novel_id, card_id)
    return {"job": job} if job else {}


def settle(s: Session, card_id: str, answer: dict) -> list[str]:
    """他定了：现在建的写进设定，先记名字的只记名字和一句话，没写进来的算这次不用。返回建了哪几样的名字。
    要么都成，要么一样都不动。"""
    waiting = {x["id"]: x for x in (newcomers.of_card(s, card_id) or {"things": []})["things"]}
    chosen = {x.id: x for x in read_answer(_Answer, answer).things}
    if chosen.keys() - waiting.keys():
        raise InvalidInput("其中有一样已经定过了，请看现在的")
    made, built = [], {i: x for i, x in chosen.items() if x.do != "skip"}
    factions: dict[str, str] = {}  # 同一次里新建的势力，几个人归它只建一个
    order = sorted(built, key=lambda i: waiting[i]["kind"] != FACTION)
    for i in order:
        x, row = built[i], waiting[i]
        name = x.name or row["name"]
        intro = row["intro"] if x.intro is None else x.intro
        if row["kind"] != PERSON:
            ref = ids.make_ref(fields.ENTRY, _entry(s, _KIND_IDS[row["kind"]], name, intro))
            factions |= {name: ref} if row["kind"] == FACTION else {}
        else:
            cells = {"intro": intro}
            if x.do == "build":
                cells |= {k: row[k] if getattr(x, k) is None else getattr(x, k) for k in ("tier", "stance")}
                main = row["main"] if x.main is None else x.main
                new = (row["main_new"] if x.main_new is None else x.main_new).strip()
                if new and not (x.main or ""):
                    factions.setdefault(new, _faction(s, new))
                    made.append(new)
                    main = factions[new]
                cells["main"] = main or None
            setting_edit.accept(s, characters.create(s, name, source="ai", pending=True, **cells))
        made.append(name)
    newcomers.settle(s, card_id, set(built), waiting.keys() - built.keys())
    return list(dict.fromkeys(made))


def _faction(s: Session, name: str) -> str:
    """叫这个名字的势力，书里没有就建一个。"""
    same = select(Entry).where(Entry.kind_id == kinds.FACTION, Entry.name == name, Entry.state == "")
    found = s.scalar(same)
    return fields.ref_of(found) if found else ids.make_ref(fields.ENTRY, _entry(s, kinds.FACTION, name, ""))


def _entry(s: Session, kind_id: str, name: str, intro: str) -> str:
    entry_id = entries.create(s, kind_id, name, source="ai", pending=True, intro=intro)
    setting_edit.accept(s, entry_id)
    return entry_id
