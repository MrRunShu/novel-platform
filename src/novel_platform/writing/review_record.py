"""一次审核给作者看的样子：审的哪几章，走到哪了，改过的每一处，要他定的几条。三处来源在这里拼：reviews 表、那件活、各章的 rounds。"""

from typing import TYPE_CHECKING

from novel_platform.errors import NotFound
from novel_platform.storage import chapterstore, novels, paragraphs, reviews, route
from novel_platform.storage import jobs as store
from novel_platform.storage.models import Chapter, Issue
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import reviewing, route_ideas

if TYPE_CHECKING:
    from novel_platform.service import Service

NOW, BACK, CHANGED = "now", "back", "changed"  # 改过的一处：还是改后的样子 / 换回了改前 / 后来又改过


def of_card(service: "Service", novel_id: str, card_id: str) -> list[dict]:
    """这张卡的每一次，先审的在前；形状见 api/reviews.py。升级以前写的、一直没审的几章也占一项，why 是 old，在最前面。"""
    with novels.session(service.root, novel_id) as s:
        rows, old = reviews.listing(s, card_id), reviews.before_upgrade(s, card_id)
    chapters = chapterstore.read_card_chapters(service.root, novel_id, card_id)
    jobs = service.jobs.snapshot(novel_id)["jobs"]
    with novels.session(service.root, novel_id) as s:
        order, found = Timeline(s), route.look(s, card_id)
        stage_of = {x["id"]: x["stage_id"] for x in found.chapters}
        chapters = [x for x in chapters if x["id"] in stage_of]  # 刚读完就被删掉、合掉的
        open_ideas = {x["id"] for x in route_ideas.waiting(s)}
        rounds = {x["id"]: (s.get_one(Chapter, x["id"]).work or {}).get("rounds", []) for x in chapters}
        before = [
            _shown(s, _OLD, [x for x in chapters if x["id"] in old], rounds, order, stage_of, open_ideas)
            | _progress(None)
        ]
        return (before if old else []) + [
            _shown(s, row, [x for x in chapters if x["id"] in row["chapter_ids"]], rounds, order, stage_of, open_ideas)
            | _progress(reviewing.job_of(jobs, row["id"]), done=row["done"])
            for row in rows
        ]


_OLD = {"id": reviews.OLD, "why": reviews.OLD, "created": "", "ideas": [], **reviews.NOTES, "opinions": []}


def one(service: "Service", novel_id: str, review_id: str, *, done: bool = False) -> dict:
    """done：那件活正要收尾，当它已经审完。"""
    with novels.session(service.root, novel_id) as s:
        card_id = reviews.read(s, review_id)["card_id"]
    found = next((x for x in of_card(service, novel_id, card_id) if x["id"] == review_id), None)
    if found is None:
        raise NotFound("找不到这一次审核")
    return {**found, "state": store.DONE} if done else found


def _progress(job: dict | None, *, done: bool = True) -> dict:
    """done：审完了没有。没审完、那件活也不要了的，还是停着的，不能说成审完。"""
    if job is None:
        return {
            "state": store.DONE if done else store.STOPPED,
            "job_id": None,
            "step": "",
            "round": 0,
            "at": None,
            "dropped": 0,
            "error": "",
        }
    detail = job["detail"]
    return {"job_id": job["id"], **{k: job[k] for k in ("state", "step", "error")}} | {
        k: detail[k] for k in ("round", "at", "dropped")
    }


def _shown(s, row: dict, chapters: list[dict], rounds: dict, order: Timeline, stage_of: dict, open_ideas: set) -> dict:
    listed = [{"id": x["id"], "no": order.shown(x), "title": x["title"]} for x in chapters]
    asked = {x["issue_id"]: x for x in row["opinions"]}
    opinions = [
        {
            **{k: v for k, v in asked[i].items() if k != "issue_id"},
            "id": i,
            "chapter_id": issue.chapter_id,
            "text": issue.text,
            "how": issue.suggestion,
            "quote": issue.quote,
            "state": issue.state,
        }
        for i in asked
        if (issue := s.get(Issue, i))
    ]
    kept = (
        "id",
        "op",
        "chapter_id",
        "chapter_ids",
        "what",
        "kinds",
        "choice",
        "effect",
        "text",
        "how",
        "affects",
        "revised",
    )
    ideas = [
        {k: x[k] for k in kept}
        | {"state": route_ideas.OPEN if x["id"] in open_ideas else _settled(x)}
        | {"gone": route_ideas.why_gone(s, x) if x["state"] == route_ideas.OPEN else ""}
        for x in row["ideas"]
    ]
    return {
        **{k: row[k] for k in ("id", "why", "created")},
        "reason": reviews.WHY[row["why"]],
        "stage_id": stage_of.get(chapters[-1]["id"]) if chapters else None,
        "chapters": listed,
        "skipped": [
            {"chapter_id": x["id"], "no": order.shown(x), "title": x["title"]}
            for x in chapters
            if x["id"] in row["skipped"]
        ],
        "skills": row["skills"],
        "fixes": [y for x in chapters for y in _fixes(row["id"], x, rounds[x["id"]], order.shown(x))],
        "opinions": opinions,
        "ideas": ideas,
    }


def _settled(idea: dict) -> str:
    """不在等他定的里面：定过了，或说的那一章没了（gone）。"""
    return "gone" if idea["state"] == route_ideas.OPEN else idea["state"]


def _fixes(review_id: str, chapter: dict, rounds: list[dict], no: int) -> list[dict]:
    blocks = paragraphs.split(chapter["body"])
    return [
        {
            "chapter_id": chapter["id"],
            "no": no,
            "round": n,
            "index": m,
            **{k: edit[k] for k in ("before", "after", "why")},
            "state": _state(blocks, edit),
        }
        for n, x in enumerate(rounds)
        if x.get("review_id") == review_id
        for m, edit in enumerate(x["edits"])
    ]


def _state(blocks: list[str], edit: dict) -> str:
    after = paragraphs.split(edit["after"])
    if edit["before"] in blocks:
        return BACK
    here = any(blocks[n : n + len(after)] == after for n in range(len(blocks))) if after else True
    return NOW if here else CHANGED


def edit_of(service: "Service", novel_id: str, review_id: str, chapter_id: str, n: int, m: int) -> tuple[str, dict]:
    """(哪张卡, 那一处改动)。n 是第几轮，m 是那一轮第几处，都照 fixes 里给的。"""
    with novels.session(service.root, novel_id) as s:
        card_id = reviews.read(s, review_id)["card_id"]
    rounds = chapterstore.read_work(service.root, novel_id, card_id, chapter_id)["rounds"]
    if n >= len(rounds) or rounds[n].get("review_id") != review_id or m >= len(rounds[n]["edits"]):
        raise NotFound("找不到这一处，这一章可能重写过了")
    return card_id, rounds[n]["edits"][m]
