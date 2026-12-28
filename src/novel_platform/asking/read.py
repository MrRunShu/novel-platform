"""读懂作者的一句话：拆成几段，每段归一类。只归类，不决定下一步。"""

import logging
import re
from functools import partial
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from novel_platform.asking import ledger
from novel_platform.asking.ledger import EXAMPLE, Part
from novel_platform.asking.quote import original
from novel_platform.errors import AgentOutputError, LLMError
from novel_platform.llm.client import ask
from novel_platform.llm.context import joined, section
from novel_platform.llm.parsing import read_reply, validate
from novel_platform.storage.models import Form, FormSlot

_log = logging.getLogger(__name__)

# 整句就是这些话时不用问模型（去掉标点和句尾语气词以后比）
_LEAVE = {
    "随便", "随便你", "随你", "你来", "你定", "你来定", "你决定", "都行", "都可以", "无所谓", "看着办", "你看着办",
    "不知道", "想不到", "想不出", "想不出来", "没想法", "没想好",
}  # fmt: skip
_REST = {"你直接弄", "你直接弄完", "后面都你来", "后面都随便", "剩下的你来", "剩下都你来", "都交给你", "全交给你"}
_REJECT = {"都不要", "都不行", "都不好", "都不喜欢", "一个都不要", "换一批"}


class _Reply(BaseModel):
    parts: list[Any]


def read(
    form: Form,
    text: str,
    model: BaseChatModel,
    last_reply: str = "",
    before: list[FormSlot] = (),
    told: list[tuple[str, str]] = (),
) -> list[Part] | None:
    """作者这句话拆成的段；没读懂（调用失败，或两次都不成形）是 None。before 是别的表单里他已经答过的格子，改主意时只能 change；
    told 是他前面说过、记着的话 [(id, 话)]，他说哪句不算数时从这里认。"""
    if part := whole_sentence(form, text):
        return [part]
    codes = {f"n{n}": note_id for n, (note_id, _) in enumerate(told, 1)}
    take = partial(_parse, form=form, text=text, before=before, codes=codes)
    try:
        return ask(
            model,
            "read_author",
            _input(form, text, last_reply, before, told),
            partial(take, strict=True),
            format_retries=1,
            lenient=partial(take, strict=False),  # 重问过还有不合格的段，就只丢那几段，别的照用
            block="读懂作者的话",
        )
    except (AgentOutputError, LLMError) as exc:
        _log.warning("作者这句话没读懂，整句留着：%s", exc)
        return None


def whole_sentence(form: Form, text: str) -> Part | None:
    """整句就是「随便」「都不要」这类话时，不问模型就认得。"""
    bare = re.sub(r"[\W_]+", "", text).rstrip("吧啊呀啦了呗嘛")
    slot = ledger.current(form)
    key = slot.key if slot else ""
    if bare in _LEAVE or bare in _REST:
        return Part(kind="leave", words=text, slot=key, rest=bare in _REST, sure=True)
    if bare in _REJECT and slot and ledger.live(slot):
        return Part(kind="reject", words=text, slot=key, sure=True)
    return None


def _parse(
    reply: str, form: Form, text: str, before: list[FormSlot], codes: dict[str, str], *, strict: bool
) -> list[Part]:
    parts, problems = [], []
    for data in read_reply(_Reply, reply, "拆段").parts:
        try:
            parts.append(_checked(validate(Part, data, "这一段"), form, text, before, codes))
        except AgentOutputError as exc:
            problems.append(str(exc))
    if problems and strict:
        raise AgentOutputError("；".join(problems))
    return parts


def _checked(part: Part, form: Form, text: str, before: list[FormSlot], codes: dict[str, str]) -> Part:
    """对得上原话、格子和选项的一段：words 换回作者的原字，没写 slot 的补上正在问的那一格。"""
    words = original(part.words, text)
    if not words:
        raise AgentOutputError(f"words 要从作者这句话里逐字照抄，这一段不是：「{part.words}」")
    if part.kind == "unsay":
        if unknown := [x for x in part.which if x not in codes]:
            raise AgentOutputError(f"「他前面说过的」里没有编号 {'、'.join(unknown)}")
        return part.model_copy(update={"words": words, "which": [codes[x] for x in part.which], "slot": ""})
    if part.example:  # 记下来也带着这句，以后谁读到都知道不是定下的
        value = part.value and f"{part.value}{EXAMPLE}"
        part = part.model_copy(update={"value": value})
    here = ledger.current(form)
    if part.kind == "his":  # 没写是哪一格，就是 AI 最近替他定的那一格
        here = next((x for x in reversed((*before, *form.slots)) if x.by == "ai"), here)
    key = part.slot or (here.key if here else "")
    part = part.model_copy(update={"words": words, "slot": key})
    if part.kind not in ("answer", "change", "reject", "his"):
        return part
    slot = next((x for x in (*form.slots, *before) if x.key == key), None)
    if slot in before and part.kind == "answer":
        return part.model_copy(update={"kind": "idea", "slot": ""})  # 说的还是以前那件事，没说要改成别的
    if slot is None:
        raise AgentOutputError(f"slot 没有「{key}」，只能是：{'、'.join(x.key for x in form.slots)}")
    if part.choice and part.choice not in {c["id"] for c in ledger.live(slot)}:
        raise AgentOutputError(f"{key} 没有选项「{part.choice}」，没选就留空")
    if part.kind == "change" and not (part.value or part.choice):
        raise AgentOutputError("change 要在 value 里写改成什么；只说不好、没说改成什么的是 reject")
    if part.kind == "reject" and not (slot.by or ledger.live(slot)):
        raise AgentOutputError(f"{key} 还没有答案也没有选项，reject 的 slot 要写他嫌的那一格")
    return part


def _input(form: Form, text: str, last_reply: str, before: list[FormSlot], told: list[tuple[str, str]]) -> str:
    slots = []
    for slot in (*before, *form.slots):
        slots.append(f"- {slot.key}：{slot.title}（{f'已填：{slot.value}' if slot.by else '还没填'}）")
        # 答过的也列：他刚选完就说「换成另一个」
        slots += [f"  - 选项 {c['id']}：{c['text']}{c['effect'] and '，' + c['effect']}" for c in ledger.live(slot)]
    return joined(
        section("在问什么事", form.about),
        section("各格", "\n".join(slots)),
        section("正在等他回答的", _waiting(form)),
        section("他前面说过的", "\n".join(f"- n{n}：{words}" for n, (_, words) in enumerate(told, 1))),
        section("AI 上一句话", last_reply or "没有"),
        section("作者这句话", text),
    )


def _waiting(form: Form) -> str:
    slot = ledger.current(form)
    if slot is None:
        return "没有"
    return f"{slot.key}：{form.pending['title']}" if form.state == "asking" else f"没有。正在给 {slot.key} 准备选项"
