"""阶段卡：起草一张、换一个转折点、定下来。

草稿的 body：
  新的一张  {name, situation, goal, pace, ending, refs: [引用], turns: [{text, chapter_id}], before,
             last_after, last_ending, last_outcome, given}
            last_ 开头的说的是上一个阶段：写完时主角什么样、最后怎么收的尾、目标的结果，定下来时存进上一张，头一个阶段都是空串；
            given 是提过又换掉的转折点
  给已经定下的阶段提一个转折点（草稿的 stage_id 不空）  {turns: [新提的这一个], why, given}
用过 Skill 的另有一格 skills，见 drafting.start。
"""

from typing import TYPE_CHECKING, Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.errors import AgentOutputError, Conflict, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Codes, Many, Pick, tell
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_loose
from novel_platform.outline import drafting, material, spotted
from novel_platform.outline.drafting import opinions
from novel_platform.storage import (
    card_names,
    cardstore,
    changes,
    chapterstore,
    drafts,
    novels,
    refs,
    route,
    seeds,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.mdsections import bare
from novel_platform.storage.route_cells import OUTCOMES, SLOW, STAGE_PACES, StageCells, check
from novel_platform.userskills.offer import Offer
from novel_platform.writing import ending

if TYPE_CHECKING:
    from novel_platform.service import Service

_MOST_REFS = 2
_SEEDS_TOLD = 8  # 写完一张故事卡的交代里，没收的伏笔最多说出名字的几个（最近的）
_LAST = {"last_after": "after", "last_ending": "ending", "last_outcome": "outcome"}  # 草稿里的格 -> 上一张阶段卡上的格
_TITLES = {k: x.title for k, x in StageCells.model_fields.items()}
_TITLES |= {"last_after": "上一阶段写完时", "last_ending": "上一阶段的结尾", "last_outcome": "上一阶段的目标"}
FRESH = "fresh"  # AI 说这张卡里头一次出现的人和东西，定下来才拿去问他，见 newcomers
_NOT_CELLS = {
    "why",
    "given",
    FRESH,
    drafting.SKILLS,
    drafting.CHOSEN,
    material.MADE_FROM,
}  # 草稿里记着、又不是阶段卡上的格子的
_NO_TURN_WHEN_SLOW = "舒缓的阶段不设转折点。要设，先把节奏改成平稳或紧凑"


class _Stage(Reply):
    name: fields.Name = Field(alias="名字")
    situation: NonEmptyStr = Field(alias="处境")
    goal: NonEmptyStr = Field(alias="阶段目标")
    pace: Pick[Literal[STAGE_PACES]] = Field(alias="节奏")
    ending: fields.Text = Field("", alias="结尾")
    refs: Codes = Field([], alias="引用")
    turn: fields.Text = Field("", alias="转折点")
    last_after: str = Field("", alias="上一阶段写完时")
    last_ending: fields.Text = Field("", alias="上一阶段的结尾")
    last_outcome: str = Field("", alias="上一阶段的目标")
    fresh: Many[spotted.Thing] = Field([], alias="新的")


class _Turn(Reply):
    text: fields.Text = Field("", alias="转折点")
    why: str = Field("", alias="来由")


def draft(service: "Service", novel_id: str, card_id: str, wish: str = "", edits: dict | None = None) -> dict:
    """起草下一张阶段卡，返回这件活；摆着一份就照 wish 重来。摆着的是给已定的阶段提的转折点，就换一个转折点。
    edits 是他在卡上改过、还没提交的几格（形状同 settle 的 answer）：给模型看，新的一份上也照他的。"""
    with novels.session(service.root, novel_id) as s:
        old = drafts.of_card(s, card_id)
        old = old if old and old["kind"] == drafts.STAGE else None
        if old is None or not old["stage_id"]:
            _last_ended(s, card_id)
        outdated = material.outdated(s, old) if old else []
        his = _his_cells(edits, old["body"]) if _is_new(old) else {}
        now = old["body"] | his if old else {}
        shown = material.stage_text(now, material.names_of(s, now["refs"])) if _is_new(old) else ""
    if old and old["stage_id"]:
        return another_turn(service, novel_id, stage_id=old["stage_id"], wish=wish, edits=edits)
    said = opinions(old["said"] if old else [], wish)
    given = _all_turns(old["body"]) if old else []

    def think(model: BaseChatModel, dropped: list[str], offer: Offer) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("你上次起草的，作者想重来", shown),
            section("其中作者自己改过的，照他的来，别的配合它", "、".join(_TITLES[x] for x in his)),
            section("上次写好以后改过的，照现在的写", "、".join(outdated)),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )

        def parse(reply: str, dropped: list[str] | None) -> dict:
            x = read_loose(_Stage, reply, "阶段卡", dropped)
            cells = x.model_dump(include={"name", "situation", "goal", "pace", "ending", *_LAST})
            cells |= _how_it_went(x, dropped) if m.stage else dict.fromkeys(_LAST, "")
            cells["turns"] = _as_turns([x.turn] if x.turn else [])
            cells["refs"] = m.refs(x.refs, dropped, chapters=True)[:_MOST_REFS]
            cells |= his
            if cells["pace"] == SLOW:
                cells["turns"] = []
            fresh = [spotted.as_row(y, spotted.STAGE, m.factions) for y in x.fresh]
            return {"before": _before(cells), **cells, "given": given, material.MADE_FROM: m.marks, FRESH: fresh}

        return drafting.question(model, "stage_card", m, text, parse, dropped, offer)

    again = {"act": drafts.STAGE, "given": {"wish": wish, "edits": edits}}
    return drafting.start(
        service, novel_id, card_id, drafts.STAGE, "起草阶段卡", think, said=said, stage_id=None, again=again
    )


def _how_it_went(x: _Stage, dropped: list[str] | None) -> dict:
    """上一个阶段怎么收的尾，{last_ending, last_outcome}。"""
    said = bare(x.last_outcome)
    outcome = next((o for o in OUTCOMES if said.startswith(bare(o))), "")
    wrong = [] if x.last_ending else [("上一阶段的结尾", "", "没有写")]
    if not outcome:
        wrong.append(("上一阶段的目标", x.last_outcome, f"只能照抄四种里的一种：{'；'.join(OUTCOMES)}"))
    if wrong and dropped is None:
        raise AgentOutputError("；".join(f"「{label}」{why}" for label, _, why in wrong))
    for each in wrong:
        tell(dropped, *each)
    return {"last_ending": x.last_ending, "last_outcome": outcome}


def _his_cells(edits: dict | None, body: dict) -> dict:
    """他在卡上改过的几格，对过的。合不合格和定下来时一样看；是不是在结束这张故事卡，重来时用不上。"""
    edits = {k: v for k, v in (edits or {}).items() if k != "finish"}
    if unknown := edits.keys() - (body.keys() - _NOT_CELLS):
        raise InvalidInput(f"阶段卡上没有这几格：{'、'.join(sorted(unknown))}")
    last = check(StageCells, {_LAST[k]: v for k, v in edits.items() if k in _LAST})
    mine = check(StageCells, {k: v for k, v in edits.items() if k not in _LAST})
    return mine | {k: last[_LAST[k]] for k in edits if k in _LAST}


def _is_new(old: dict | None) -> bool:
    return old is not None and not old["stage_id"]


def _as_turns(texts: list[str]) -> list[dict]:
    return [{"text": x, "chapter_id": None} for x in texts]


def _all_turns(body: dict) -> list[str]:
    return [*body["given"], *(x["text"] for x in body["turns"])]


def _before(cells: dict) -> str:
    """这个阶段开始时主角什么样：就是上一个阶段写完时的样子；头一个阶段是他这时的处境。"""
    return cells["last_after"] or cells["situation"]


# ---- 只提一个转折点 ----


def another_turn(
    service: "Service",
    novel_id: str,
    stage_id: str | None = None,
    draft_id: str | None = None,
    wish: str = "",
    edits: dict | None = None,
) -> dict:
    """只换、只提一个转折点，别的格不动，返回这件活。draft_id 是还没定下的阶段卡：换掉它的头一个转折点，没有就加上。
    stage_id 是已经定下的阶段：新提的存成草稿，作者点头才加到阶段卡上；这张卡摆着别的草稿时不提。
    edits 同 draft：节奏按他改过的算，他改过的都留着，只有换掉的那个转折点例外。"""
    if (stage_id is None) == (draft_id is None):
        raise InvalidInput("要说清给哪一张阶段卡提转折点")
    with novels.session(service.root, novel_id) as s:
        if draft_id:
            old = drafts.read(s, draft_id)
            if old["kind"] != drafts.STAGE:
                raise InvalidInput("这不是阶段卡")
            card_id, stage_id = old["card_id"], old["stage_id"]
        else:
            card_id = route.stage_card(s, stage_id)
            old = drafts.of_card(s, card_id)
            if old and (old["kind"] != drafts.STAGE or old["stage_id"] != stage_id):
                raise Conflict("先定完聊天里摆着的这一件，再提转折点")
        body = old["body"] | _his_cells(edits, old["body"]) if old else {"turns": [], "given": []}
        cells = next(x for x in route.look(s, card_id).stages if x["id"] == stage_id) if stage_id else body
        if stage_id:
            _can_add_turn(s, cells)
        if cells["pace"] == SLOW:
            raise InvalidInput(_NO_TURN_WHEN_SLOW)
        shown = material.stage_text(cells, material.names_of(s, cells["refs"]))
    said = opinions(old["said"] if old else [], wish)
    given = list(dict.fromkeys([*(_all_turns(old["body"]) if old else []), *(x["text"] for x in body["turns"])]))
    known = list(dict.fromkeys([*given, *(x["text"] for x in cells["turns"])]))

    def think(model: BaseChatModel, dropped: list[str], offer: Offer) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("要提转折点的阶段", shown),
            section("已经提过的", "\n".join(f"- {x}" for x in known)),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )

        def parse(reply: str, dropped: list[str] | None) -> _Turn:
            return read_loose(_Turn, reply, "转折点", dropped)

        found = drafting.question(model, "stage_turn", m, text, parse, dropped, offer)
        if not found.text:
            raise InvalidInput("没有想出像样的转折点。可以说一句想要什么样的，再提一次")
        turns = _as_turns([found.text])
        if stage_id:
            return {"turns": turns, "why": found.why, "given": given, material.MADE_FROM: m.marks}
        before = {} if "before" in (edits or {}) else {"before": _before(body)}
        return {**body, **before, "turns": turns + body["turns"][1:], "given": given}

    at = {"draft_id": draft_id} if draft_id else {"stage_id": stage_id}
    again = {"act": "another_turn", "given": {**at, "wish": wish, "edits": edits}}
    return drafting.start(
        service, novel_id, card_id, drafts.STAGE, "想转折点", think, said=said, stage_id=stage_id, again=again
    )


def _can_add_turn(s: Session, stage: dict) -> None:
    if cardstore.card_row(s, route.stage_card(s, stage["id"])).finished:
        raise InvalidInput("这张故事卡已经结束了，不能再加转折点")
    if stage["ended"]:
        raise InvalidInput("这个阶段已经写完了，不能再加转折点")


def told(body: dict, names: dict[str, str]) -> str:
    """这份草稿写给模型看。"""
    if "goal" in body:
        return material.stage_text(body, names)
    return "\n".join([*(f"加一个转折点：{x['text']}" for x in body["turns"]), f"来由：{body['why']}"])


# ---- 定下来 ----


def settle(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    """作者点头，返回 {change_id}。answer 是他改过的几格，没给的照草稿；{finish: true} 是不再往下写，这张故事卡到此结束，
    另返回 job：整张卡连读的活，不用读是 None。"""
    body, answer = found["body"], dict(answer)
    finish = answer.pop("finish", False)
    if unknown := answer.keys() - (body.keys() - _NOT_CELLS):
        raise InvalidInput(f"阶段卡上没有这几格：{'、'.join(sorted(unknown))}")
    if finish:
        return _finish(service, novel_id, found, answer)
    card_id = found["card_id"]
    summary = "定了一个转折点" if found["stage_id"] else "定了一张阶段卡"
    target = refs.card_ref(card_id)
    with changes.editing(service.root, novel_id, by_author=True, summary=summary, target=target) as (s, change):
        drafts.drop(s, found["id"])
        if found["stage_id"]:
            added = _add_turns(s, found["stage_id"], answer.get("turns", body["turns"]))
            drafts.remember(s, change.id, found, body | {"turns": _as_turns(added)})
            return {"change_id": change.id, "said": "；".join(added)}
        cells = {k: v for k, v in body.items() if k not in _NOT_CELLS} | answer
        if "before" not in answer:
            cells["before"] = _before(cells)
        went = _went(cells)
        if last := _last_ended(s, card_id):
            route.edit_stage(s, last["id"], went, route.USER)
        cells = check(StageCells, cells)
        there = material.names_of(s, cells["refs"])  # 起草以后删掉的，不再带上
        cells["refs"] = [x for x in cells["refs"] if x in there]
        cells["turns"] = _as_turns([x["text"] for x in cells["turns"]])
        his = body | answer
        drafts.remember(s, change.id, found, his | {"turns": _as_turns([x["text"] for x in his["turns"]])})
        route.add_stage(s, card_id, cells, route.USER)
        text = "".join(str(cells[k]) for k in ("situation", "goal", "ending", "turns"))
        spotted.from_stage(s, card_id, [x for x in body.get(FRESH, []) if x["name"] in text])
    return {"change_id": change.id, "said": cells["name"]}


def _finish(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    with novels.session(service.root, novel_id) as s:
        last = _last_ended(s, found["card_id"])
    if last is None or found["stage_id"]:
        raise InvalidInput("还在写第一个阶段，不能结束" if last else "一个阶段都还没写，不能结束")
    went = _went(found["body"] | answer)
    return ending.end_card(service, novel_id, found["card_id"], last=went) | {
        "said": "结束这张故事卡",
        "after": _account(service, novel_id, found["card_id"]),
    }


def _account(service: "Service", novel_id: str, card_id: str) -> dict:
    """整张故事卡写完了的交代：写了多少，还有哪些伏笔没收。形状同 chat/reports.py。"""
    with novels.session(service.root, novel_id) as s:
        now = route.look(s, card_id)
        done = [x["id"] for x in now.chapters if x["status"] == chapterstore.DONE]
        left = seeds.open_until(s, timeline.after_chapter(done[-1])) if done else []
    turns = sum(x["turning"] and bool(x["chapter_ids"]) for x in now.steps)
    told = f"{len(now.stages)} 张阶段卡，{len(done)} 章，{turns} 个转折点。"
    if left:
        more = f"，另有 {len(left) - _SEEDS_TOLD} 个" if len(left) > _SEEDS_TOLD else ""
        named = "".join(f"「{x['what']}」" for x in left[-_SEEDS_TOLD:])
        told += f"\n还没收的伏笔 {len(left)} 个：{named}{more}，会带到下一张故事卡。"
    else:
        told += "\n埋下的伏笔都收了。"
    return {
        "kind": "finish",
        "title": f"{card_names.mark(card_id)}写完了",
        "body": told,
        "link": refs.card_ref(card_id),
    }


def _went(cells: dict) -> dict:
    """从 cells 里取出说上一个阶段的几格，换成那张阶段卡上的叫法。"""
    return {theirs: cells.pop(ours) for ours, theirs in _LAST.items()}


def _last_ended(s: Session, card_id: str) -> dict | None:
    """上一个阶段，写完了的；这是头一个就是 None。还没写完的报错。"""
    last = drafting.last_stage(s, card_id)
    if last and not last["ended"]:
        raise InvalidInput(f"「{last['name']}」这个阶段还没写完，写完再定下一张")
    return last


def _add_turns(s: Session, stage_id: str, given: list[dict]) -> list[str]:
    new = _as_turns([x["text"] for x in check(StageCells, {"turns": given})["turns"]])
    stage = next(x for x in route.look(s, route.stage_card(s, stage_id)).stages if x["id"] == stage_id)
    _can_add_turn(s, stage)
    if stage["pace"] == SLOW:  # 提好以后他又改成舒缓了
        raise InvalidInput(_NO_TURN_WHEN_SLOW)
    route.edit_stage(s, stage_id, {"turns": [*stage["turns"], *new]}, route.USER)
    return [x["text"] for x in new]
