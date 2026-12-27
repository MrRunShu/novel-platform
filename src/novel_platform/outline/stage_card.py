"""阶段卡：起草一张、换一个转折点、定下来。

草稿的 body：
  新的一张  {name, situation, goal, pace, end_when, refs: [引用], turns: [{text, chapter_id}], before, last_after, given}
            last_after 是上一个阶段写完时主角什么样，定下来时存进上一张；given 是提过又换掉的转折点
  给已经定下的阶段提一个转折点（草稿的 stage_id 不空）  {turns: [新提的这一个], why, given}
"""

from typing import TYPE_CHECKING, Literal

from langchain_core.language_models import BaseChatModel
from pydantic import Field
from sqlalchemy.orm import Session

from novel_platform.errors import Conflict, InvalidInput
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import NonEmptyStr, Reply, read_reply
from novel_platform.outline import drafting, material
from novel_platform.outline.drafting import opinions
from novel_platform.storage import changes, drafts, novels, refs, route
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.route_cells import SLOW, STAGE_PACES, StageCells, check
from novel_platform.writing import ending

if TYPE_CHECKING:
    from novel_platform.service import Service

_MOST_REFS = 2
_NO_TURN_WHEN_SLOW = "舒缓的阶段不设转折点。要设，先把节奏改成平稳或紧凑"


class _Stage(Reply):
    name: fields.Name = Field(alias="名字")
    situation: NonEmptyStr = Field(alias="处境")
    goal: NonEmptyStr = Field(alias="阶段目标")
    pace: Literal[STAGE_PACES] = Field(alias="节奏")
    end_when: str = Field("", alias="结束条件")
    refs: list[str] = Field([], alias="引用")
    turn: fields.Text = Field("", alias="转折点")
    last_after: str = Field("", alias="上一阶段写完时")


class _Turn(Reply):
    text: fields.Text = Field("", alias="转折点")
    why: str = Field("", alias="来由")


def draft(service: "Service", novel_id: str, card_id: str, wish: str = "") -> dict:
    """起草下一张阶段卡，返回这件活；摆着一份就照 wish 重来。摆着的是给已定的阶段提的转折点，就换一个转折点。"""
    with novels.session(service.root, novel_id) as s:
        old = drafts.of_card(s, card_id)
        old = old if old and old["kind"] == drafts.STAGE else None
        if old is None or not old["stage_id"]:
            _last_ended(s, card_id)
        shown = material.stage_text(old["body"], material.names_of(s, old["body"]["refs"])) if _is_new(old) else ""
    if old and old["stage_id"]:
        return another_turn(service, novel_id, stage_id=old["stage_id"], wish=wish)
    said = opinions(old["said"] if old else [], wish)
    given = _all_turns(old["body"]) if old else []

    def think(model: BaseChatModel) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("你上次起草的，作者想重来", shown),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )

        def parse(reply: str) -> dict:
            x = read_reply(_Stage, reply, "阶段卡")
            cells = x.model_dump(include={"name", "situation", "goal", "pace", "end_when", "last_after"})
            cells["last_after"] = x.last_after if m.stage else ""
            cells["turns"] = _as_turns([x.turn] if x.turn and x.pace != SLOW else [])
            cells["refs"] = m.refs(x.refs, chapters=True)[:_MOST_REFS]
            return {**cells, "before": _before(cells), "given": given}

        return drafting.question(model, "stage_card", m, text, parse)

    again = {"act": drafts.STAGE, "given": {"wish": wish}}
    return drafting.start(
        service, novel_id, card_id, drafts.STAGE, "起草阶段卡", think, said=said, stage_id=None, again=again
    )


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
    service: "Service", novel_id: str, stage_id: str | None = None, draft_id: str | None = None, wish: str = ""
) -> dict:
    """只换、只提一个转折点，别的格不动，返回这件活。draft_id 是还没定下的阶段卡：换掉它的头一个转折点，没有就加上。
    stage_id 是已经定下的阶段：新提的存成草稿，作者点头才加到阶段卡上；这张卡摆着别的草稿时不提。"""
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
        cells = next(x for x in route.look(s, card_id).stages if x["id"] == stage_id) if stage_id else old["body"]
        if cells["pace"] == SLOW:
            raise InvalidInput(_NO_TURN_WHEN_SLOW)
        shown = material.stage_text(cells, material.names_of(s, cells["refs"]))
    said = opinions(old["said"] if old else [], wish)
    given = _all_turns(old["body"]) if old else []
    known = list(dict.fromkeys([*given, *(x["text"] for x in cells["turns"])]))

    def think(model: BaseChatModel) -> dict:
        m = material.read(service.root, novel_id, card_id)
        text = joined(
            m.text,
            section("要提转折点的阶段", shown),
            section("已经提过的", "\n".join(f"- {x}" for x in known)),
            section("作者的意见", "\n".join(f"- {x}" for x in said)),
        )
        found = drafting.question(model, "stage_turn", m, text, lambda x: read_reply(_Turn, x, "转折点"))
        if not found.text:
            raise InvalidInput("没有想出像样的转折点。可以说一句想要什么样的，再提一次")
        turns = _as_turns([found.text])
        if stage_id:
            return {"turns": turns, "why": found.why, "given": given}
        return {**old["body"], "turns": turns + old["body"]["turns"][1:], "given": given}

    at = {"draft_id": draft_id} if draft_id else {"stage_id": stage_id}
    again = {"act": "another_turn", "given": {**at, "wish": wish}}
    return drafting.start(
        service, novel_id, card_id, drafts.STAGE, "想转折点", think, said=said, stage_id=stage_id, again=again
    )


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
    if unknown := answer.keys() - (body.keys() - {"why", "given"}):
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
            return {"change_id": change.id, "said": "；".join(added)}
        cells = {k: v for k, v in body.items() if k != "given"} | answer
        if "before" not in answer:
            cells["before"] = _before(cells)
        last_after = cells.pop("last_after")
        if last := _last_ended(s, card_id):
            route.edit_stage(s, last["id"], {"after": last_after}, route.USER)
        cells = check(StageCells, cells)
        there = material.names_of(s, cells["refs"])  # 起草以后删掉的，不再带上
        cells["refs"] = [x for x in cells["refs"] if x in there]
        cells["turns"] = [] if cells["pace"] == SLOW else _as_turns([x["text"] for x in cells["turns"]])
        route.add_stage(s, card_id, cells, route.USER)
    return {"change_id": change.id, "said": cells["name"]}


def _finish(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    with novels.session(service.root, novel_id) as s:
        last = _last_ended(s, found["card_id"])
    if last is None or found["stage_id"]:
        raise InvalidInput("还在写第一个阶段，不能结束" if last else "一个阶段都还没写，不能结束")
    last_after = answer.get("last_after", found["body"]["last_after"])
    return ending.end_card(service, novel_id, found["card_id"], last_after=last_after) | {"said": "结束这张故事卡"}


def _last_ended(s: Session, card_id: str) -> dict | None:
    """上一个阶段，写完了的；这是头一个就是 None。还没写完的报错。"""
    last = drafting.last_stage(s, card_id)
    if last and not last["ended"]:
        raise InvalidInput(f"「{last['name']}」这个阶段还没写完，写完再定下一张")
    return last


def _add_turns(s: Session, stage_id: str, given: list[dict]) -> list[str]:
    new = _as_turns([x["text"] for x in check(StageCells, {"turns": given})["turns"]])
    stage = next(x for x in route.look(s, route.stage_card(s, stage_id)).stages if x["id"] == stage_id)
    route.edit_stage(s, stage_id, {"turns": [*stage["turns"], *new]}, route.USER)
    return [x["text"] for x in new]
