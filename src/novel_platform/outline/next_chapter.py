"""这一章写什么：作者自己写一句（框由页面摆），或让 AI 给三条建议，他挑、改。定了以后补成一段给他看（brief），要写转折点的先问怎么选。

草稿的 body：{ideas: [Idea], turn: 阶段卡上头一个还没写的转折点，没有是空串, given: [前几批提过、没要的那几句],
             picked: [{n, text?, ends_stage?}], own, own_ends_stage, goal, write_turn 勾了「这一章写转折点」}。
             后五格是他先前挑的、写的、改过还没存的阶段目标：换过一批、从后面退回来时还在。
             ideas 是空的：他没让 AI 出主意，退回来的就是他写了字的那个框。
Idea：{text, kinds, viewpoint, why, uses: [引用], advance, ends_stage}。第几条从 1 数。
"""

from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from pydantic import Field, StrictBool, StrictInt

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.llm.client import load_prompt
from novel_platform.llm.context import joined, section
from novel_platform.llm.loose import Codes, Many, Yes, tell
from novel_platform.llm.parsing import NonEmptyStr, Point, Reply, read_loose
from novel_platform.outline import brief, drafting, material, turning
from novel_platform.outline.drafting import Answer, opinions, read_answer
from novel_platform.storage import drafts, novels
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer

if TYPE_CHECKING:
    from novel_platform.service import Service

_COUNT = 3
_LONG = 50  # 一条建议超过这么多字就请它写短：作者要一眼扫过三条，细节后面再补


class _Idea(Point):
    text: NonEmptyStr = Field(alias="写什么")
    why: str = Field("", alias="理由")
    uses: Codes = Field([], alias="用上")
    advance: Yes = Field(False, alias="走一步")
    ends_stage: Yes = Field(False, alias="阶段完了")


class _Ideas(Reply):
    ideas: Many[_Idea] = Field(alias="建议")


class _Kept(Answer):
    """留着的一条。text 是他改过的字，没改不给。"""

    n: StrictInt = Field(ge=1)
    text: fields.Sentence | None = None


class _Keep(Answer):
    keep: list[_Kept] = Field(title="留着的几条")


class _Picked(_Kept):
    """挑的一条。"""

    ends_stage: StrictBool | None = None  # 写完这一章，这个阶段就完了；他勾过、去掉过才给


class Chosen(Answer):
    """他在框里写的、在建议上挑的。"""

    picked: list[_Picked] = Field([], title="挑的几条")
    own: fields.Text = Field("", title="自己写的")
    own_ends_stage: StrictBool = Field(False, title="写完自己写的这一章，阶段就完了")
    turn: StrictBool = Field(False, title="这一章写转折点")
    turn_ends_stage: StrictBool | None = Field(None, title="写完转折点这一章，阶段就完了")
    goal: fields.Sentence | None = Field(None, title="阶段目标")


# ---- 起草 ----


def draft(
    service: "Service", novel_id: str, card_id: str, wish: str = "", keep: list[dict] = (), edits: dict | None = None
) -> dict:
    """提三条建议，返回这件活。摆着一份就是换一批：keep 是作者勾上留着的几条 [{n, text 改过才给}]，只换别的。
    edits 是他在卡上、在框里写的还没提交的（形状同 settle 的 answer）：给模型看；他自己写的、改过的目标、留着的几条怎么勾的，新的一批上还在。"""
    with novels.session(service.root, novel_id) as s:
        stage = drafting.open_stage(s, card_id)
        old = drafts.of_card(s, card_id)
        old = old if old and old["kind"] == drafts.CHAPTER else None
    if old is None:  # 接着没做成的那一次，那一份他后来丢掉了
        keep, edits = (), {k: v for k, v in (edits or {}).items() if k != "picked"}
    batch = old["body"]["ideas"] if old else []
    kept = _pick(batch, read_answer(_Keep, {"keep": list(keep)}).keep)
    if len(kept) == _COUNT:
        raise InvalidInput("三条都留着了，没有要换的")
    his = read_answer(Chosen, edits or {})
    changed = _pick(batch, his.picked)
    given = [*(old["body"]["given"] if old else []), *(x["text"] for n, x in enumerate(batch, 1) if n not in kept)]
    said, turn = opinions(old["said"] if old else [], wish), drafting.next_turn(stage)

    def think(model: BaseChatModel, dropped: list[str], offer: Offer) -> dict:
        m = material.read(service.root, novel_id, card_id)
        new = iter(_ask(model, m, list(kept.values()), given, said, dropped, offer, _shown(his, changed, batch)))
        placed = [(n, x) for n in range(1, _COUNT + 1) if (x := kept.get(n) or next(new, None))]
        still = {n: i for i, (n, _) in enumerate(placed, 1) if n in kept}  # 有几条没补上时，后面的往前挪
        picked = [
            x.model_dump(exclude={"text"}, exclude_none=True) | {"n": still[x.n]} for x in his.picked if x.n in still
        ]
        found = {"ideas": [x for _, x in placed], "turn": turn["text"] if turn else "", "given": given}
        return {**found, **_left(his), "picked": picked, material.MADE_FROM: m.marks}

    again = {"act": drafts.CHAPTER, "given": {"wish": wish, "keep": list(keep), "edits": edits}}
    label = "想这一章写什么"
    return drafting.start(
        service, novel_id, card_id, drafts.CHAPTER, label, think, said=said, stage_id=stage["id"], again=again
    )


def _shown(his: "Chosen", changed: dict[int, dict], batch: list[dict]) -> str:
    """他在卡上改过、自己写的，说给模型听。"""
    rows = [f"- 第 {n} 条改成了：{x['text']}" for n, x in changed.items() if x["text"] != batch[n - 1]["text"]]
    rows += [f"- 自己写了一条：{his.own}"] if his.own else []
    return "\n".join([*rows, *([f"- 阶段目标改成了：{his.goal}"] if his.goal else [])])


def _pick(ideas: list[dict], picked: list[_Kept]) -> dict[int, dict]:
    """{第几条: 那一条，换上他改过的}，照他给的先后。"""
    if any(x.n > len(ideas) for x in picked):
        raise InvalidInput("没有这一条建议")
    return {x.n: ideas[x.n - 1] | x.model_dump(exclude={"n"}, exclude_none=True) for x in picked}


def _ask(
    model: BaseChatModel,
    m: material.Material,
    kept: list[dict],
    given: list[str],
    said: list[str],
    dropped: list[str],
    offer: Offer,
    his: str,
) -> list[dict]:
    """要补的几条。最后一次还不够数的，有几条算几条。"""
    count, taken = _COUNT - len(kept), {bare(x) for x in [*given, *(x["text"] for x in kept)]}
    used = any(m.waiting.intersection(x["uses"]) for x in kept)
    asked = False
    text = joined(
        m.text,
        section("已经提过的", "\n".join(f"- {x}" for x in given)),
        section("已经定了的", "\n".join(f"- {x['text']}" for x in kept)),
        section("这次要几条", f"「已经定了的」留着，只补 {count} 条。" if kept else ""),
        section("作者在卡上改的，看得出他想要什么样的", his),
        section("作者的意见", "\n".join(f"- {x}" for x in said)),
    )

    def parse(reply: str, dropped: list[str] | None) -> list[dict]:
        nonlocal asked
        found = read_loose(_Ideas, reply, "建议", dropped).ideas
        again = [x.text for x in found if bare(x.text) in taken]
        new = [x for x in found if x.text not in again][:count]
        if not new or (len(new) < count and dropped is None):
            raise AgentOutputError(f"「{again[0]}」已经提过了，换别的" if again else f"这次要正好 {count} 条建议")
        if len(new) < count:
            for text in again:
                tell(dropped, "建议", text, "已经提过了")
            if not dropped:
                tell(dropped, f"{count - len(new)} 条建议", "", "只给了这么几条")
        ideas = [{**x.model_dump(), "uses": m.refs(x.uses, dropped)} for x in new]
        if dropped is None and (long := [x.text for x in new if len(x.text) > _LONG]):
            raise AgentOutputError(
                f"「{long[0][:12]}……」太长了。每条只写一句话，三十个字上下，说清是哪件事，不写经过和细节"
            )
        if m.waiting and not (
            used or asked or dropped is not None or any(m.waiting.intersection(x["uses"]) for x in ideas)
        ):
            asked = True
            raise AgentOutputError("至少一条要用上没收的伏笔或好久没出场的人，在「用上」里写它的编号")
        return ideas

    system = "\n\n".join(load_prompt(x).strip() for x in ("chapter_ideas", "chapter_kinds"))
    # 问到最后一次还没用上的也收下：建议本身是好的，作者能自己换
    return drafting.question(model, "chapter_ideas", m, text, parse, dropped, offer, system=system)


# ---- 定下来 ----


def begin(service: "Service", novel_id: str, card_id: str, box: dict) -> dict:
    """他在空框里写了一句，点了下一步，返回接着做的那件活。box 的形状同 settle 的 answer。"""
    with novels.session(service.root, novel_id) as s:
        stage, now = drafting.open_stage(s, card_id), drafts.of_card(s, card_id)
        turn = drafting.next_turn(stage)
    if now is None or now["kind"] != drafts.CHAPTER:
        now = {"card_id": card_id, "body": {"ideas": [], "turn": turn["text"] if turn else ""}}
    return _go_on(service, novel_id, now, read_answer(Chosen, box))


def settle(service: "Service", novel_id: str, found: dict, answer: dict) -> dict:
    """作者挑好了。answer 是 {picked: [{n, text 改过才给, ends_stage 勾过、去掉过才给}], own 自己写的, own_ends_stage,
    turn 这一章写转折点, turn_ends_stage 说的是整章，带到转折点那一份上, goal 改过的阶段目标}，都能不给。
    还不建章：写转折点的，先去问他怎么选；不写的，补成一段给他看。返回 {job, said}。"""
    return _go_on(service, novel_id, found, read_answer(Chosen, answer))


def _go_on(service: "Service", novel_id: str, found: dict, x: Chosen) -> dict:
    points = list(_pick(found["body"]["ideas"], x.picked).values())
    if x.own:
        own = {"text": x.own, "ends_stage": x.own_ends_stage}
        points.append({"kinds": [], "viewpoint": "", "uses": [], "advance": False, **own})
    given = {"points": points, "goal": x.goal or "", "picked": _left(x)}
    if not x.turn:
        if not points:
            raise InvalidInput("先挑一条，或者自己写一句")
        return {"job": brief.draft(service, novel_id, found["card_id"], **given), "said": _texts(points)}
    if not found["body"]["turn"]:
        raise InvalidInput("阶段卡上没有还没写的转折点")
    job = turning.draft(
        service, novel_id, found["card_id"], turn=found["body"]["turn"], ends_stage=x.turn_ends_stage, **given
    )
    return {"job": job, "said": "；".join(filter(None, ["写转折点", _texts(points)]))}


def _left(x: Chosen) -> dict:
    """他写的、挑的，照草稿里的几格记下。"""
    picked = [y.model_dump(exclude_none=True) for y in x.picked]
    return {
        "picked": picked,
        "own": x.own,
        "own_ends_stage": x.own_ends_stage,
        "goal": x.goal or "",
        "write_turn": x.turn,
    }


def _texts(points: list[dict]) -> str:
    return "；".join(x["text"] for x in points)


def told(body: dict, names: dict[str, str]) -> str:
    """这份草稿写给模型看。"""
    lines = []
    for n, x in enumerate(body["ideas"], 1):
        uses = "、".join(names[ref] for ref in x["uses"] if ref in names)
        lines.append(
            f"{n}. （{'、'.join(x['kinds'])}）{x['text']}"
            + (f"（用上：{uses}）" if uses else "")
            + ("（写完它，这个阶段就完了）" if x["ends_stage"] else "")
        )
    if not lines:
        lines = [f"他还在自己写这一章写什么。写到：{body['own']}" if body["own"] else "他还没写这一章写什么"]
    return "\n".join([*lines, *([f"也可以写转折点：{body['turn']}"] if body["turn"] else [])])
