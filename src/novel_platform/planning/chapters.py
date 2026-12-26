"""分章：把剧情路线图上的步分到各章，给每一章写一段话。在后台一件活里做，做一点存一点（storage/chapter_plans），断了能接着。

没有旧章要换，或作者说了完全不问，做完就生效；不然先等作者采纳，采纳以前章表不动。生效算一次改动，能整次撤。
开写前 sync_outline 把那段话和停在哪对好：作者改过那段话的重对停在哪；写过正文、步又改了的，重写前先照新的步重写那段话。
"""

import logging
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.jobs import Job
from novel_platform.llm import trace
from novel_platform.llm.models import Task
from novel_platform.planning import chapter_ai
from novel_platform.stopping import Stopped
from novel_platform.storage import changelog, changes, chapter_plans, chapterstore, issues, novels, refs, route

if TYPE_CHECKING:
    from novel_platform.service import Service

KIND = "plan"  # 这种活在 jobs 表里的名字
_LABEL = "分章"
_AT_ONCE = 8  # 一次最多写几章的话：再多，后面几章会越写越短
_log = logging.getLogger(__name__)


def start(service: "Service", novel_id: str, card_id: str, ask: str = "", auto: bool = False) -> dict:
    """开始分章，或接着上次没做完的，马上返回这件活。ask 是作者的意见；auto 是完全不问，做完直接生效。
    没有要分的步、这张卡正有别的活，当场报错。"""
    with novels.session(service.root, novel_id) as s:
        chapter_plans.open_pieces(route.read(s, card_id))
    model = service.model_for(novel_id, Task.PLOT, _LABEL)
    turn = changelog.current()  # 聊天里哪一句话起的头：跟着那一句退回

    def work(job: Job) -> None:
        with changelog.scope(turn):
            _work(job, service, card_id, model, ask, auto)

    return service.jobs.start(novel_id, card_id, KIND, _LABEL, work, {"n": 0, "of": 0, "auto": auto})


def _work(job: Job, service: "Service", card_id: str, model: BaseChatModel, ask: str, auto: bool) -> None:
    root, novel_id = service.root, job.novel_id
    with job.saving("split"), novels.session(root, novel_id) as s:
        plan = chapter_plans.begin(s, card_id, ask)
        found = route.read(s, card_id)
    job.progress(notes=plan["notes"])
    items = plan["items"]
    if not items[0]["chapters"]:
        items = chapter_ai.split(model, found, items, plan["ask"])
        _keep(job, service, plan["id"], items)
    for item, first in [(x, n) for x in items for n in range(0, len(x["chapters"]), _AT_ONCE)]:
        batch = item["chapters"][first : first + _AT_ONCE]
        if "story" in batch[0]:
            continue
        job.check()
        with novels.session(root, novel_id) as s:
            before = _before(s, items, item, first)
            text = chapter_ai.outline_material(s, found, item["after"], batch, before, plan["ask"])
        written = chapter_ai.write_outlines(model, text, found, batch, _shared(found, item, batch))
        item["chapters"][first : first + _AT_ONCE] = written
        _keep(job, service, plan["id"], items)
    job.check()
    _finish(job, service, card_id, plan["id"], auto)


def _shared(found: route.Route, item: dict, batch: list[dict]) -> set[str]:
    """有一截讲在这一批以外的章里的步。"""
    elsewhere = [x["step_ids"] for x in found.chapters if chapter_plans.locked(x)]
    elsewhere += [x["step_ids"] for x in item["chapters"] if x not in batch]
    return {step_id for step_ids in elsewhere for step_id in step_ids}


def _keep(job: Job, service: "Service", plan_id: str, items: list[dict]) -> None:
    chapters = [x for item in items for x in item["chapters"]]
    done = sum("story" in x for x in chapters)
    with job.saving("outline", n=done, of=len(chapters)), novels.session(service.root, job.novel_id) as s:
        chapter_plans.save(s, plan_id, items=deepcopy(items))


def _before(s: Session, items: list[dict], item: dict, first: int) -> dict | None:
    """紧挨在 item 的第 first 章前面的那一章：同一份方案里的，或排在它前面不动的那一章。没有是 None。"""
    if first:
        return item["chapters"][first - 1]
    earlier = items[: items.index(item)]
    if earlier and earlier[-1]["after"] == item["after"]:
        return earlier[-1]["chapters"][-1]
    if not item["after"]:
        return None
    fixed = chapterstore.outline_of(s, item["after"])
    return fixed if fixed["synced"] else {**fixed, "end_state": ""}


def _finish(job: Job, service: "Service", card_id: str, plan_id: str, auto: bool) -> None:
    with novels.session(service.root, job.novel_id) as s:
        at_once = auto or not chapter_plans.replaces(s, card_id)
    with job.saving("adopt" if at_once else "ready"), novels.session(service.root, job.novel_id) as s:
        chapter_plans.save(s, plan_id, state=chapter_plans.READY)
    if at_once:
        adopt(service, job.novel_id, card_id, job)


def adopt(service: "Service", novel_id: str, card_id: str, job: Job | None = None) -> str:
    """方案生效，返回这次改动的 id。作者点采纳时没有 job，这张卡上不能有别的活。"""
    if job is None:
        service.ensure_card_free(novel_id, card_id)
    record = changes.recording(service.root, novel_id, who="ai", kind=changes.PLAN, target=refs.card_ref(card_id))
    with record as change, novels.session_with_files(service.root, novel_id) as (s, files):
        change.summary = chapter_plans.adopt(s, files, card_id)
    if job:
        job.progress(summary=change.summary, change_id=change.id)
    return change.id


# ---- 写过正文的章，步又改了，作者要重写 ----

_HIS_WORDS = "第 {} 章的章纲是你改过的，讲的还是改动以前的剧情。请先改章纲，或选「照现在的章纲重写」"


def _rewriting(job: Job, service: "Service") -> bool:
    return service.jobs.read(job.novel_id, job.id)["detail"].get("mode") == "rewrite"


def _outdated(service: "Service", novel_id: str, card_id: str, chapter_id: str) -> bool:
    """写过正文、步又改过，那段话还是旧剧情，要先重写。是作者以前改的就不替他改，报错让他定；步改了以后他又改过，就照他的。"""
    with novels.session(service.root, novel_id) as s:
        chapter = next((x for x in route.read(s, card_id).chapters if x["id"] == chapter_id), None)
        if chapter is None:
            raise NotFound("找不到这一章")
        just_edited = not chapterstore.outline_of(s, chapter_id)["synced"]
    if not chapter["out_of_date"] or not chapter["step_ids"] or just_edited:
        return False
    if "story" in chapter["touched"]:
        raise InvalidInput(_HIS_WORDS.format(chapter["no"]))
    return True


def check_rewrites(service: "Service", novel_id: str, card_id: str, items: list[dict]) -> None:
    """开始写之前查一遍要重写的几章。items 每项 {mode, chapter_id, keep_outline}：keep_outline 是作者看过，说照现在的章纲重写。"""
    rewrites = [x for x in items if x["mode"] == "rewrite" and x["chapter_id"]]
    if rewrites:
        service.ensure_card_free(novel_id, card_id)
    for item in rewrites:
        if item["keep_outline"]:
            fields = {"out_of_date": False}
            chapterstore.update_chapter(service.root, novel_id, card_id, item["chapter_id"], fields)
        _outdated(service, novel_id, card_id, item["chapter_id"])


def _rewrite_story(job: Job, service: "Service", card_id: str, chapter_id: str, call: trace.Job) -> None:
    novel_id = job.novel_id
    with novels.session(service.root, novel_id) as s:
        found = route.read(s, card_id)
        at = next(n for n, x in enumerate(found.chapters) if x["id"] == chapter_id)
        mine = {"step_ids": found.chapters[at]["step_ids"], "about": "照现在的剧情写这一章"}
        after = found.chapters[at - 1]["id"] if at else None
        others = [x for x in found.chapters if x["id"] != chapter_id]  # 它自己不算「别的章已经讲过」
        found = replace(found, chapters=others)
        before = chapterstore.outline_of(s, after) if after else None
        text = chapter_ai.outline_material(s, found, after, [mine], before, "")
    shared = {step_id for x in others for step_id in x["step_ids"]}
    model = service.model_for(novel_id, Task.PLOT, call)
    new = chapter_ai.write_outlines(model, text, found, [mine], shared)[0]
    with job.saving(), novels.session(service.root, novel_id) as s:
        chapterstore.set_story(s, chapter_id, new["story"], new["end_state"])


# ---- 作者改过以后 ----


def sync_outline(job: Job, service: "Service", card_id: str, chapter_id: str, call: trace.Job) -> None:
    """作者改过那段话的章，开写前重对停在哪。原来安排在这一章、现在不讲了的事记成一个问题，写章不等它。
    没对成不挡写章：这一章就不带「停在」，写完也不拿旧的判错。"""
    novel_id = job.novel_id
    if _rewriting(job, service) and _outdated(service, novel_id, card_id, chapter_id):
        _rewrite_story(job, service, card_id, chapter_id, call)
    old = chapterstore.read_card_chapter(service.root, novel_id, card_id, chapter_id)
    if old["story_synced"] or not old["story"]:
        return
    with novels.session(service.root, novel_id) as s:
        found = route.read(s, card_id)
    chapter = {**old, "step_ids": next(x["step_ids"] for x in found.chapters if x["id"] == chapter_id)}
    try:
        end_state, dropped = chapter_ai.sync(service.model_for(novel_id, Task.PLOT, call), found, chapter)
    except Stopped:
        raise
    except NovelPlatformError:
        _log.warning("重对章纲失败", exc_info=True)
        return
    with job.saving(), novels.session(service.root, novel_id) as s:
        chapterstore.set_synced(s, chapter_id, end_state)
        for issue in issues.unsolved(s, card_id):
            if issue["kind"] == chapter_plans.LEFT_OUT and issue["chapter_id"] == chapter_id:
                issues.solve(s, issue["id"])
        if dropped:
            text = "这一章的章纲改过以后，步里的这几件事没有讲到：" + "；".join(dropped)
            issues.add(s, chapter_plans.LEFT_OUT, text, chapter_id=chapter_id)
