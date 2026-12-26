"""「交给 AI」：一路把这张故事卡写完，推演 → 分章 → 写正文，一件做完接下一件。

只有作者在确认卡上点了开始才会这样。平常的活做完就停，交代后面带着下一步，等他自己点。
接力记在活的 detail.relay 上：空的是不接力；ask / auto 是接着做的那些活中途问不问他，和这一件活自己问不问是两回事。
停掉哪一件，后面的就都不做；点「接着来」会带着接力继续。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from novel_platform import deduce, next_step
from novel_platform.errors import Conflict, NovelPlatformError
from novel_platform.planning import chapters
from novel_platform.storage import chapterstore, deduction, novels, route
from novel_platform.world import opening
from novel_platform.writing import write_chapter

if TYPE_CHECKING:
    from novel_platform.service import Service

_KINDS = (deduce.KIND, chapters.KIND, write_chapter.KIND)  # 和 next_step 里这几步的 kind 同名
_STEPS_PER_CHAPTER = 2  # 只用来估章数
_log = logging.getLogger(__name__)


def plan(service: "Service", novel_id: str, card_id: str) -> tuple[str, str] | None:
    """从现在接力会做什么 (头一件的 kind, 给作者看的话)；现在接不了是 None。"""
    now = next_step.card_now(service, novel_id, card_id)
    first = next_step.decide(now)["kind"]
    if first not in _KINDS:
        return None
    with novels.session(service.root, novel_id) as s:
        found = route.look(s, card_id)
    unsplit = [x for x in found.steps if not x["chapter_ids"]]
    does = [not now.ended and "推演剧情", (not now.ended or unsplit) and "分章", "写正文"]
    count = _estimate(found, len(unsplit), now.ended)
    text = (
        f"接下来会一路做完：{'、'.join(filter(None, does))}，写到「{now.title}」的最后一章为止，"
        + (f"大约 {count} 章" if count else "几章要等剧情推完才知道，分好章会告诉你")
        + "。每写完一章在这里说一声，随时可以停。"
    )
    return first, text


def _estimate(found: route.Route, unsplit: int, ended: bool) -> int:
    """大约还要写几章；说不准是 0。"""
    written = sum(x["status"] == chapterstore.DONE for x in found.chapters)
    expected = [x["est_chapters"] for x in found.stages]
    if expected and all(expected) and sum(expected) > written:
        return sum(expected) - written
    return len(found.chapters) - written + -(-unsplit // _STEPS_PER_CHAPTER) if ended else 0


def go(service: "Service", novel_id: str, card_id: str, kind: str, mode: str) -> dict:
    """接力里的一件，返回这件活。mode 是中途问不问。"""
    auto = mode == deduction.AUTO
    if kind == deduce.KIND:
        return deduce.start(service, novel_id, card_id, mode=mode, relay=mode)
    if kind == chapters.KIND:
        return chapters.start(service, novel_id, card_id, auto=True, relay=mode)  # 他已经说了一路做完，分好就用
    if kind == write_chapter.KIND:
        return write_chapter.start_writing(service, novel_id, card_id, [], rest=True, auto=auto, relay=mode)
    raise Conflict("现在没有能接着做的，请看下一步。")


def after(service: "Service", novel_id: str, job: dict) -> Callable[[], None] | None:
    """一件活做完：留一份交代。在接力就返回接着做的那一件，不在就把下一步写在交代后面。"""
    following = None
    if job["kind"] in _KINDS:
        now = next_step.card_now(service, novel_id, job["owner_id"], but=job["id"])
        following = next_step.decide(now)
    elif job["kind"] == opening.KIND:  # 开完书接着写第一张故事卡
        following = next_step.decide(next_step.card_now(service, novel_id, None))
    mode = job["detail"].get("relay")
    # 做完还是同一步，就是没做到底：停下来让他看，不原地打转
    if not mode or following["kind"] not in _KINDS or following["kind"] == job["kind"]:
        service.chat.report(novel_id, job, following)
        return None
    service.chat.report(novel_id, job)

    def then() -> None:
        try:
            go(service, novel_id, job["owner_id"], following["kind"], mode)
        except NovelPlatformError as exc:
            _log.warning("没能接着做", exc_info=True)
            service.chat.tell(novel_id, "report", {"kind": job["kind"], "title": "停在这里了", "body": str(exc)})

    return then
