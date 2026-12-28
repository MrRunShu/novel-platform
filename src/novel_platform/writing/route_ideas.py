"""审核提议改图的四种：加一章、删一章、几章合成一章、立一个转折点。怎么读、怎么存、作者采纳以后各自怎么落。

存在提它的那次审核的 ideas 里，每条：
  id、op 哪一种、chapter_id 说的是哪一章（加一章是加在它后面，合成是头一章）、chapter_ids 合成的哪几章（别的是空的）
  text 为什么、how 怎么改、affects 会影响哪几章、revised 照作者的话改过
  what 加的一章写什么、kinds 是哪几种事、choice 转折点怎么选、effect 会怎样
  merged 合好的一章 {title, body, of 合的时候这几章是什么样}，还没合是 None
  state open 等他定 / taken 采纳了 / ignored 不要，change_id 采纳它的那次改动（撤了就又摆出来；删、合不能撤，是空的）
"""

from hashlib import sha1
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, Conflict, InvalidInput, NotFound
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Numbers, Picks
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import Reply
from novel_platform.storage import (
    authors,
    changelog,
    changes,
    chapter_notes,
    chapterstore,
    ids,
    mdsections,
    novels,
    proposals,
    refs,
    reviews,
    route,
    route_cells,
)
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.writing.check import BLOCK, HARD_LIMIT, han_count
from novel_platform.writing.desk import Desk
from novel_platform.writing.draft import UNFINISHED

if TYPE_CHECKING:
    from novel_platform.service import Service

ADD, DROP, MERGE, TURN = "add", "drop", "merge", "turn"
NAMES = {ADD: "加一章", DROP: "删一章", MERGE: "几章合成一章", TURN: "立一个转折点"}  # 模型怎么叫它们
OPEN, TAKEN, IGNORED = "open", "taken", "ignored"
TURNING = "转折点"
_KINDS = [x for x in route_cells.POINT_KINDS if x != route_cells.OTHERS_VIEW]  # 他人视角还要写明是谁的，提议里不写
_NEXT_CHARS = 600


# ---- 读模型写的 ----


class Said(Reply):
    """改图的几格；审出来的和照作者的话重写的都有。"""

    what: str = Field("", alias="写什么")
    kinds: Picks[str] = Field([], alias="类型")
    chapters: Numbers = Field([], alias="哪几章")
    choice: str = Field("", alias="怎么选")
    effect: str = Field("", alias="会怎样")


def read(op_name: str, said: Said, chapter_id: str, numbers: dict[int, str]) -> dict:
    """模型写的几格 -> 一条提议里说怎么改的那几格。numbers 是 {第几章: 章 id}，按先后。不够落到图上的抛 AgentOutputError。"""
    op = next((k for k, v in NAMES.items() if v == op_name.strip()), None)
    if op is None:
        raise AgentOutputError(f"「改图」只能是{'、'.join(NAMES.values())}，不是「{op_name}」")
    wanted = {ADD: ("写什么", said.what), TURN: ("怎么选", said.choice)}.get(op)
    if wanted and not wanted[1].strip():
        raise AgentOutputError(f"{op_name}要写「{wanted[0]}」")
    picked: list[str] = []
    if op == MERGE:
        order, asked = list(numbers), sorted(set(said.chapters))
        at = [order.index(n) for n in asked if n in numbers]
        if len(at) < 2 or len(at) < len(asked) or at[-1] - at[0] != len(at) - 1:
            raise AgentOutputError("几章合成一章，「哪几章」要写挨着的两章以上")
        picked = [numbers[n] for n in asked]
        chapter_id = picked[0]
    kinds = [x for x in said.kinds if x in _KINDS]
    where = {"op": op, "chapter_id": chapter_id, "chapter_ids": picked}
    return where | {"what": said.what.strip(), "kinds": kinds, "choice": said.choice.strip(), "effect": said.effect}


def written(idea: dict, numbers: dict[str, int]) -> dict:
    """一条提议写回模型认得的样子，照作者的话重写时给它看。numbers 是 {章 id: 第几章}。"""
    told = {"改图": NAMES[idea["op"]], "写什么": idea["what"], "类型": idea["kinds"]}
    told |= {"哪几章": [numbers[i] for i in idea["chapter_ids"]], "怎么选": idea["choice"], "会怎样": idea["effect"]}
    return {k: v for k, v in told.items() if v}


# ---- 存、列 ----


def put(s: Session, review_id: str, chapter_id: str, text: str, how: str, affects: list[str], cells: dict) -> bool:
    """记下一条，返回记了没有。一样的已经摆着、作者不要过，或摆着的那条照他的话改过，都不再记。"""
    review = reviews.read(s, review_id)
    for row in reviews.listing(s, review["card_id"]):
        for old in row["ideas"]:
            same = _place(old) == _place(cells) and old["state"] in (OPEN, IGNORED)
            if same and (cells["op"] != ADD or old["revised"] or _bare(old) == _bare(cells)):
                return False
    more = {"id": ids.new_id(s), "text": text, "how": how, "affects": affects}
    state = {"revised": False, "merged": None, "state": OPEN, "change_id": ""}
    reviews.put(s, review_id, ideas=[*review["ideas"], {**cells, **more, **state}])
    return True


def _place(idea: dict) -> tuple:
    return idea["op"], idea["chapter_id"], tuple(idea["chapter_ids"])


def _bare(idea: dict) -> str:
    return mdsections.bare(idea["what"])


def waiting(s: Session) -> list[dict]:
    """全书等作者定的，先提的在前，每条另有 review_id、card_id。落不到图上了的（见 why_gone）不在内。"""
    rows = [{**x, "review_id": r["id"], "card_id": r["card_id"]} for r in reviews.listing(s) for x in r["ideas"]]
    undone = changes.undone_in(s, [x["change_id"] for x in rows if x["change_id"]])
    return [x for x in rows if (x["state"] == OPEN or undone.get(x["change_id"])) and not why_gone(s, x)]


def why_gone(s: Session, idea: dict) -> str:
    """说的那几章变了，这一条落不到图上了，是为什么；还能落是空串。每次现算：插的一章撤掉了，它就又摆出来。"""
    rows = [s.get(Chapter, i) for i in idea["chapter_ids"] or [idea["chapter_id"]]]
    if not all(rows):
        return "说的那一章已经没有了，这条建议收掉了"
    at = sorted(x.position for x in rows)
    if at[-1] - at[0] != len(at) - 1:
        return "这几章中间多了别的章，不挨着了，合不成一章，这条建议收掉了"
    return ""


def restore(s: Session, review_id: str, idea_id: str) -> None:
    """忽略过的一条摆回来。"""
    idea = next((x for x in reviews.read(s, review_id)["ideas"] if x["id"] == idea_id), None)
    if idea is None:
        raise NotFound("找不到这条建议")
    if idea["state"] != IGNORED:
        raise InvalidInput("这条建议没有忽略过")
    if gone := why_gone(s, idea):
        raise Conflict(gone)
    change(s, {**idea, "review_id": review_id}, state=OPEN)


def find(s: Session, idea_id: str) -> dict:
    """等作者定的这一条；定过了、没了就报错，收掉了的说清为什么。"""
    found = next((x for x in waiting(s) if x["id"] == idea_id), None)
    if found is None:
        every = (x for row in reviews.listing(s) for x in row["ideas"] if x["id"] == idea_id and x["state"] == OPEN)
        if (idea := next(every, None)) and (gone := why_gone(s, idea)):
            raise Conflict(gone)
        raise NotFound("找不到这条建议，可能已经定过了")
    return found


def change(s: Session, idea: dict, **cells) -> None:
    """改这一条的几格。idea 是 find 给的。"""
    rows = reviews.read(s, idea["review_id"])["ideas"]
    reviews.put(s, idea["review_id"], ideas=[{**x, **cells} if x["id"] == idea["id"] else x for x in rows])


# ---- 采纳 ----


def take(service: "Service", novel_id: str, idea: dict) -> dict:
    """作者点了采纳，图变成说的样子。加一章、立转折点回 {change_id}，能撤；删一章是作者自己删章的那条路，不能撤，回 {}；
    合成一章要先合好（写在 merged），换上以后在后台重新记变化，回 {job}，也不能撤。"""
    service.ensure_card_free(novel_id, idea["card_id"])
    if idea["op"] == MERGE:
        return {"job": _swap_in(service, novel_id, idea)}
    if idea["op"] == DROP:
        with changelog.scope(None):  # 不能撤的事，也不跟着聊天那句话退回
            service.delete_chapter(novel_id, idea["card_id"], idea["chapter_id"])
        with novels.session(service.root, novel_id) as s:
            change(s, idea, state=TAKEN)
        return {}
    act, summary = {ADD: (_add, "加了一章"), TURN: (_turn, "立了一个转折点")}[idea["op"]]
    target = refs.card_ref(idea["card_id"])
    record = changes.recording(service.root, novel_id, who="user", summary=summary, target=target)
    with record as made, novels.session(service.root, novel_id) as s:
        act(s, idea)
        change(s, idea, state=TAKEN, change_id=made.id)
    return {"change_id": made.id}


def _add(s: Session, idea: dict) -> None:
    """排在说的那一章后面，要写的那件事接在那一章的事后面。前面一件事都没有（没画图的卡），就写进章纲。"""
    card_id, found = idea["card_id"], route.look(s, idea["card_id"])
    earlier = found.chapters[: [x["id"] for x in found.chapters].index(idea["chapter_id"]) + 1]
    told = {i for x in earlier for i in x["step_ids"]}
    last = next((x for x in reversed(found.steps) if x["id"] in told), None)
    story = "" if last else idea["what"]
    chapter_id = chapterstore.plan_chapter(s, card_id, source="ai", after_id=idea["chapter_id"], story=story)
    if last is None:
        return
    following = found.following(last["id"])
    before_id = following["id"] if following and following["stage_id"] == last["stage_id"] else None
    cells = {"event": idea["what"], "kinds": idea["kinds"]}
    step_id = route.add_step(s, last["stage_id"], cells, route.USER, before_id=before_id)
    route.set_chapters(s, card_id, {chapter_id: [step_id]})


def _turn(s: Session, idea: dict) -> None:
    """正文没跟着变：那一章标成跟不上，要不要重写由他。"""
    step = main_step(s, idea["card_id"], idea["chapter_id"])
    if step is None:
        raise InvalidInput("图上没有这一章写的事，立不了转折点")
    cells = {"turning": True, "choice": idea["choice"]} | ({"result": idea["effect"]} if idea["effect"] else {})
    route.edit_step(s, step["id"], cells, route.USER)
    stage = next(x for x in route.look(s, idea["card_id"]).stages if x["id"] == step["stage_id"])
    turn = {"text": step["event"] or idea["choice"], "chapter_id": idea["chapter_id"]}
    route.edit_stage(s, stage["id"], {"turns": [*stage["turns"], turn]}, route.USER)


def main_step(s: Session, card_id: str, chapter_id: str) -> dict | None:
    """这一章主要写的那件事；图上没有是 None。"""
    return next((x for x in route.look(s, card_id).steps if chapter_id in x["chapter_ids"] and not x["aside"]), None)


# ---- 几章合成一章 ----


def merge(desk: Desk, idea: dict) -> dict:
    """写出合好的一章 {title, body, of}，不动书里的。"""
    chapters = [chapterstore.read_card_chapter(*desk.at, i) for i in idea["chapter_ids"]]
    every = chapterstore.read_card_chapters(*desk.at)
    after = next((x for x in every if x["position"] > chapters[-1]["position"]), None)
    with novels.session(desk.root, desk.novel_id) as s:
        order = Timeline(s)
        told = "\n\n".join(f"### 第 {order.shown(x)} 章 {x['title']}\n{x['body'].strip()}" for x in chapters)
    user = joined(
        desk.material(chapters[0]["id"]).text("style", "previous", "spec"),
        section("后一章的开头", after["body"].strip()[:_NEXT_CHARS] if after else ""),
        section("怎么合", "\n".join(filter(None, [idea["text"], idea["how"]]))),
        section("要合的几章", told),
    )

    def parse(reply: str, *, strict: bool = True) -> tuple[str, str]:
        title, body = mdsections.parse_chapter_text(reply.strip())
        if not body.strip():
            raise AgentOutputError("第一行写「# 章名」，下面写正文")
        if strict and han_count(body) > HARD_LIMIT:
            raise AgentOutputError(f"正文有 {han_count(body)} 个汉字，不能超过 {HARD_LIMIT}")
        return title.strip(), body.strip()

    model = desk.model(Task.WRITING)
    given = {"block": BLOCK, "lenient": lambda x: parse(x, strict=False), "offer": desk.offer()}
    title, body = ask(model, "chapter_merge", user, parse, 1, **given)
    return {"title": title or chapters[0]["title"], "body": body, "of": {x["id"]: _print(x["body"]) for x in chapters}}


def _print(body: str) -> str:
    return sha1(body.encode()).hexdigest()


def _swap_in(service: "Service", novel_id: str, idea: dict) -> dict:
    """头一章换成合好的正文，别的几章删掉，它们写的事归到头一章；再在后台查一遍、重新记变化。"""
    root, card_id, merged = service.root, idea["card_id"], idea["merged"]
    if not merged:
        raise InvalidInput("还没有合好的一章")
    first, *others = idea["chapter_ids"]
    chapters = {i: chapterstore.read_card_chapter(root, novel_id, card_id, i) for i in idea["chapter_ids"]}
    if any(x["status"] != chapterstore.DONE or _print(x["body"]) != merged["of"][i] for i, x in chapters.items()):
        with novels.session(root, novel_id) as s:
            change(s, idea, merged=None)
        raise Conflict("这几章后来又改过，合好的那一份对不上了。请再点一次采纳，重新合")
    with changelog.scope(None), novels.session_with_files(root, novel_id) as (s, _):
        _gather(s, card_id, first, others)
        proposals.drop_proposals(s, [first, *others], clear_positions=True)  # 从旧正文里提的、收下的，等下照新正文重记
        for chapter_id in others:
            service.delete_chapter(novel_id, card_id, chapter_id)
        s.expire_all()
        chapter_notes.drop(s, first)
        chapterstore.finish_chapter(root, novel_id, card_id, first, merged["title"], merged["body"])
        fields = {"work": {**chapterstore.NEW_WORK}, "update_error": UNFINISHED}
        chapterstore.update_chapter(root, novel_id, card_id, first, fields)
        text = mdsections.chapter_text(merged["title"], merged["body"])
        authors.mark(root, novel_id, refs.chapter_ref(first), text, "ai")
        change(s, idea, state=TAKEN)
    return service.retry_chapter_update(novel_id, card_id, first)


def _gather(s: Session, card_id: str, first: str, others: list[str]) -> None:
    """别的几章写的事、「写完它阶段就完了」都归到头一章：不先归过去，删章会把它们一起拿掉，阶段又算没写完。"""
    steps = {x["id"]: x["step_ids"] for x in route.look(s, card_id).chapters}
    every = list(dict.fromkeys(i for x in (first, *others) for i in steps[x]))
    route.set_chapters(s, card_id, {first: every, **{x: [] for x in others}})
    home, rows = s.get_one(Chapter, first), [s.get_one(Chapter, x) for x in others]
    story = "\n".join(filter(None, [x.story for x in (home, *rows)]))
    chapterstore.set_story(s, first, story[: chapterstore.STORY_MAX], rows[-1].end_state)
    if any(x.ends_stage for x in rows):
        home.ends_stage = True
        for row in rows:
            row.ends_stage = False
    s.flush()


def numbers_of(root: Path, novel_id: str, card_id: str) -> dict[int, str]:
    """{第几章: 章 id}，这张卡写完的，按先后。"""
    chapters = chapterstore.read_card_chapters(root, novel_id, card_id, statuses=(chapterstore.DONE,))
    with novels.session(root, novel_id) as s:
        order = Timeline(s)
        return {order.shown(x): x["id"] for x in chapters}
