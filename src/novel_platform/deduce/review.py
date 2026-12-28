"""审核 agent：干净的上下文，只看材料和推出来的结果，看不到推演是怎么想的。只挑问题，不改。

每条意见都要指到哪一步、哪几个字：引的原话对不上就重问一次。还对不上的，整张图的留下、只是不带原话（漏洞本身可能是真的）；
审一步的丢掉：为它重写一步不值得。
"""

from collections.abc import Callable
from functools import partial

from langchain_core.language_models import BaseChatModel

from novel_platform.deduce.material import Material, numbered, step_text
from novel_platform.deduce.replies import Fault, parse
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import extract_json
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer

_BLOCK = "推演审核"


def one_step(model: BaseChatModel, m: Material, offer: Offer, *, arrived: bool) -> list[Fault]:
    """刚推出来的一步的意见，about 是哪一问：变故、选择、结果、规则，说到了的另有终点。同一问可以有几条。"""
    step = m.route.steps[m.n - 1]
    claim = f"它说到这里就到了。{m.goal()}" if arrived else ""
    user = joined(
        m.story(), m.now(), m.look_near(step), section("要看的这一步", numbered(step)), section("终点", claim)
    )
    asked = {"变故", "选择", "结果", "规则", *(["终点"] if arrived else [])}

    def read(reply: str, strict: bool) -> list[Fault]:
        faults = _faults(reply, "问题", lambda x: step_text(step), strict)
        return [x for x in faults if x.quote and x.about in asked]

    return _ask(model, "review_step", user, read, offer)


def after_rejoin(
    model: BaseChatModel, m: Material, first: int, changed: list[int], affected: dict[str, list[str]], offer: Offer
) -> list[tuple[str, Fault]]:
    """换过中间一段以后，从第 first 步起说不通的 [(步 id, 意见)]。changed 是换过第几步，affected 是程序找到的线索 {步 id: [原因]}。"""
    clues = [f"- 第 {x['n']} 步：{'；'.join(affected[x['id']])}" for x in m.route.steps if x["id"] in affected]
    user = joined(
        m.whole(),
        section(
            "要看的", f"第 {first} 步到第 {len(m.route.steps)} 步。刚换过的是第 {'、'.join(map(str, changed))} 步。"
        ),
        section("程序对出来的变化", "\n".join(clues)),
    )

    def read(reply: str, strict: bool) -> list[tuple[str, Fault]]:
        return [(s["id"], x) for s, x in _on_steps(m, reply, "说不通", strict) if s["n"] >= first]

    return _ask(model, "review_rejoin", user, read, offer)


def whole(
    model: BaseChatModel, m: Material, tips: str, offer: Offer
) -> tuple[list[tuple[str, Fault]], list[tuple[str, Fault]]]:
    """整张图 (漏洞, 可以更好的)，每条是 (步 id, 意见)。tips 是搜来的写作技巧，只给第二份用。"""
    user = joined(m.whole(), section("找「可以更好」时可以参考的写作技巧", tips))

    def read(reply: str, strict: bool):
        holes, better = (_on_steps(m, reply, key, strict) for key in ("漏洞", "可以更好"))
        return [(s["id"], x) for s, x in holes], [(s["id"], x) for s, x in better]

    return _ask(model, "review_route", user, read, offer)


def clashes(model: BaseChatModel, new: str, steps: list[dict], offer: Offer) -> list[tuple[str, Fault]]:
    """新收进来的设定和前面的卡里哪几步对不上 [(步 id, 意见)]。steps 是只挑出来的相关的几步。"""
    coded = {f"A{n}": x for n, x in enumerate(steps, 1)}
    told = "\n".join(f"{code}｜{step_text(x)}" for code, x in coded.items())

    def read(reply: str, strict: bool) -> list[tuple[str, Fault]]:
        faults = _faults(reply, "对不上", lambda x: step_text(coded[x.step]) if x.step in coded else "", strict)
        return [(coded[x.step]["id"], x) for x in faults]

    user = joined(section("新定下来的设定", new), section("前面已经有的剧情", told))
    return _ask(model, "review_clash", user, read, offer)


def _ask(model: BaseChatModel, role: str, user: str, read: Callable, offer: Offer):
    """read 收 (回复, strict)：重问过一次还有对不上的，就照能用的收。"""
    strict, lenient = partial(read, strict=True), partial(read, strict=False)
    return ask(model, role, user, strict, format_retries=1, block=_BLOCK, lenient=lenient, offer=offer)


def _on_steps(m: Material, reply: str, key: str, strict: bool) -> list[tuple[dict, Fault]]:
    steps = {str(x["n"]): x for x in m.route.steps}
    faults = _faults(reply, key, lambda x: step_text(steps[x.step]) if x.step in steps else "", strict)
    return [(steps[x.step], x) for x in faults]


def _faults(reply: str, key: str, text_of: Callable[[Fault], str], strict: bool) -> list[Fault]:
    """回复里 key 这一份意见。text_of 给出这条意见说的那一步的文字，说的步不存在是空串。"""
    given = extract_json(reply).get(key)
    if not isinstance(given, list):
        raise AgentOutputError(f"要有「{key}」这一份列表，没有就写空列表")
    out, wrong = [], []
    for data in given:
        try:
            fault = parse(Fault, data)
        except AgentOutputError as exc:
            wrong.append(str(exc))
            continue
        text = text_of(fault)
        if bare(fault.quote) in bare(text):
            out.append(fault)
            continue
        wrong.append(f"「{fault.quote}」不是那一步里的字，原话要逐字照抄，步号要写对")
        if text:
            out.append(fault.model_copy(update={"quote": ""}))
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    return out
