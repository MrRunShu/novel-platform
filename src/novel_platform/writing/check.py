"""找正文里的毛病：能数的程序数，别的问审核的模型。这里只找，不改正文（改在 revise）。

一处毛病是 {chapter_id, index 第几段, kind, wrong, quote 原句, text 说给改稿的人听的, against 依据}。
wrong 是写错了；不是就是写得不够好。引不出原句的不要：说不清是哪一句的，改也没法改。
"""

import json
import re
from functools import cache, partial

from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from novel_platform import recall
from novel_platform.config import PROMPTS_DIR
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import bulleted, joined, section
from novel_platform.llm.parsing import NonEmptyStr, extract_json, validate
from novel_platform.storage import paragraphs
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer
from novel_platform.writing.facts import Facts

BLOCK = "写章"
TARGET_WORDS = 2500  # 一章想写到多少个汉字
LENGTH = f"正文 2000 到 {TARGET_WORDS} 个汉字"  # 对写章的模型怎么说
HARD_LIMIT = 3000  # 一章的汉字数硬上限
_CUT_TO = 2800
_HAN = re.compile(r"[㐀-䶿一-鿿]")  # CJK 统一表意文字和扩展 A
# 模型写的类别：写错了的，和写得不够好的
STRANGER = "没交代的人"
_WRONG = ("对不上", "没停对", "不像他", STRANGER, "接不上", "缺前提")
_WEAK = ("水", "重复", "出戏", "可以更好")
CLICHE, TOO_LONG, TOO_EARLY = "套话", "太长", "露面太早"  # 程序数出来的几类
_HUSHED = "这一句牵涉读者还不该知道的事，别说破：只写看得见的动作和说出口的话，不下结论。"
_CLAUSE = re.compile(r"[^，。！？；：:;,!?\n]+")
# 哪句话里都有的字词：秘密里有、毛病里也有，不等于说破了
_PLAIN = r"(?:对不上|接不上|说不通|地方|[的了是在有都也就不没和与又还只这那个一些着过上下里他她它们])"
_TOLD = 0.5  # 秘密的一小句，说出了一半以上才算说破


def han_count(text: str) -> int:
    """汉字数：不数标点、数字、字母、空白。"""
    return len(_HAN.findall(text))


# 写完一章查过哪几样，给作者看的叫法 -> 类别
_ASPECTS = (
    ("前后对不对得上", ("对不上", "接不上", "缺前提", TOO_EARLY)),
    ("停的地方对不对", ("没停对",)),
    ("人物说话、做事像不像他自己", ("不像他",)),
    ("有没有你没见过的要紧人物", (STRANGER,)),
    ("有没有拖沓、重复的段落", ("水", "重复", "出戏", "可以更好")),
    ("字数和套话", (TOO_LONG, CLICHE)),
)


def tally(found: list[dict], left: list[dict], *, looked: bool, has_stop: bool) -> list[dict]:
    """查过的每一样各查出几处、留下几处没改好 [{what, found, left, failed}]。没查成的写明没查成；没说停在哪的，那一样没有查。
    套话多用了几次不留给作者。"""
    each = {(x["kind"], bare(x["quote"])) for x in found}
    return [
        {
            "what": what,
            "found": sum(kind in kinds for kind, _ in each),
            "left": sum(x["kind"] in kinds and x["kind"] != CLICHE for x in left),
            "failed": not looked,
        }
        for what, kinds in _ASPECTS
        if has_stop or kinds != ("没停对",)
    ]


# ---- 程序数的 ----


@cache
def _cliches() -> dict[re.Pattern, int]:
    """{写法: 一章里最多用几次}。"""
    data = json.loads((PROMPTS_DIR / "ai_words.json").read_text(encoding="utf-8"))
    return {re.compile(word): most for word, most in data.items()}


def counted(chapter_id: str, body: str, withheld: list[str]) -> list[dict]:
    """字数、套话用了几次、还不该露面的名字出现了没有。"""
    out, blocks = [], paragraphs.split(body)

    def add(kind: str, index: int, quote: str, text: str) -> None:
        said = {"kind": kind, "wrong": True, "quote": quote, "text": text, "against": ""}
        out.append({"chapter_id": chapter_id, "index": index, **said})

    if (length := han_count(body)) > HARD_LIMIT:
        text = f"这一章有 {length} 个汉字，要减到 {_CUT_TO} 以内。删重复的描写、绕圈的对话，发生的事和结尾都留着。"
        add(TOO_LONG, 0, "", text)
    for name in withheld:
        for i, block in enumerate(blocks):
            if name in block:
                add(TOO_EARLY, i, name, f"「{name}」这时还不该露面，换成不点名的写法，或者拿掉。")
    for pattern, most in _cliches().items():
        found = [(i, m[0]) for i, block in enumerate(blocks) for m in pattern.finditer(block)]
        if len(found) > most:
            where = "、".join(dict.fromkeys(f"第 {i + 1} 段" for i, _ in found))
            text = f"「{found[0][1]}」这一类写法用了 {len(found)} 次（{where}），留 {most} 次以内，别处直接写看见了什么、做了什么。"
            add(CLICHE, found[most][0], found[most][1], text)
    return out


# ---- 问模型的 ----


class _Said(BaseModel):
    kind: NonEmptyStr = Field(alias="类别")
    quote: NonEmptyStr = Field(alias="原句")
    text: NonEmptyStr = Field(alias="毛病")
    against: str = Field("", alias="依据")


def read_problems(reply: dict, bodies: dict[str, str], *, strict: bool) -> list[dict]:
    """回复里的「问题」。原句在 bodies（{章 id: 正文}）里找不到的，strict 时整份打回重问，不然丢掉那一条。"""
    if not isinstance(reply.get("问题"), list):
        raise AgentOutputError("要有「问题」这一份列表，没有问题就写空列表")
    out, wrong = [], []
    for data in reply["问题"]:
        try:
            said = validate(_Said, data, "一处问题")
            if said.kind not in _WRONG + _WEAK:
                raise AgentOutputError(f"没有「{said.kind}」这一类")
        except AgentOutputError as exc:
            wrong.append(str(exc))
            continue
        if at := find(said.quote, bodies):
            cells = {"chapter_id": at[0], "index": at[1], "wrong": said.kind in _WRONG}
            out.append({**cells, **said.model_dump(include={"kind", "quote", "text", "against"})})
        else:
            wrong.append(f"正文里没有「{said.quote[:30]}」：原句要逐字照抄，只抄一段里的")
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    return out


def find(quote: str, bodies: dict[str, str]) -> tuple[str, int] | None:
    """原句在哪一章第几段；标点、空白抄得不一样也认得出。一样的句子有几处时取最后一处：说重复的、说结尾的，要改的都是它。"""
    wanted = bare(quote)
    blocks = ((c, i, x) for c, body in bodies.items() for i, x in enumerate(paragraphs.split(body)))
    places = [(c, i) for c, i, x in blocks if wanted and wanted in bare(x)]
    return places[-1] if places else None


def ask_review(
    model: BaseChatModel,
    role: str,
    user: str,
    bodies: dict[str, str],
    tool: BaseTool | None = None,
    *,
    offer: Offer,
) -> tuple[list[dict], dict]:
    """问一次审核，返回 (问题, 整份回复)。原句引不到的重问一次，还引不到就丢掉那一条。
    offer 是带着的 Skill：只多给它看的角度，类别和格式照旧由 parse 查。"""

    def parse(reply: str, *, strict: bool = True) -> tuple[list[dict], dict]:
        data = extract_json(reply)
        return read_problems(data, bodies, strict=strict), data

    system = f"{load_prompt(role)}{load_prompt('check_rules')}"
    given = {"system": system, "tools": [tool] if tool else [], "lenient": partial(parse, strict=False), "offer": offer}
    return ask(model, role, user, parse, 1, block=BLOCK, **given)


def chapter_problems(
    model: BaseChatModel,
    facts: Facts,
    body: str,
    *,
    recalled: list[recall.Passage],
    previous: dict | None,
    earlier: list[str],
    end_state: str,
    seen: str,
    offer: Offer,
) -> list[dict]:
    """刚写好的一章里的毛病，要紧的在前。recalled 是为了对这一章的说法去前文里搜到的；previous 是上一章；earlier 是这张卡前面各章的概述；
    seen 是写章的人看得到的全部文字：交出去的毛病里不会有他没看过的秘密。"""
    chapter_id = facts.chapter["id"]
    user = joined(
        section("这一章要写的", facts.chapter["story"].strip()),
        section("停在", end_state),
        section("这一章里会发生的变化", bulleted(facts.planned())),
        section("前面几章讲了什么", bulleted(earlier)),
        section("前文里相关的原文", recall.render(recalled)),
        section("上一章", f"{previous['title']}\n\n{previous['body']}".strip() if previous else ""),
        section("人物和设定（这一章开始前的样子）", facts.settings),
        section("谁知道什么", bulleted(facts.known())),
        section("读者还不知道的秘密", facts.secrets),
        section("这时还不该露面的", "、".join(facts.withheld)),
        section("要看的正文", body.strip()),
    )
    found, _ = ask_review(model, "chapter_check", user, {chapter_id: body}, offer=offer)
    return [_hushed(x, facts.hidden, seen + body) for x in found] + counted(chapter_id, body, facts.withheld)


def _hushed(problem: dict, hidden: list[str], seen: str) -> dict:
    """毛病里把写章的人没看过的秘密说了出来，就拿掉说破的那几小句，别的照旧交给他；原话留在依据里，给作者看。
    依据他看不到，里面有秘密不要紧。"""
    clauses = _CLAUSE.findall(problem["text"])
    kept = [x for x in clauses if not _tells(x, hidden, bare(seen))]
    if len(kept) == len(clauses):
        return problem
    left = "，".join(kept) or f"它的毛病是「{problem['kind']}」，写不圆就拿掉。"
    return {**problem, "text": _HUSHED + left, "against": f"{problem['text']} {problem['against']}".strip()}


def _tells(clause: str, hidden: list[str], known: str) -> bool:
    """这一小句说出了秘密没有：一字不差说了整样（名字、短的一句），或者说出了秘密里一小句的大半。平常的字词、他看得到的都不算。"""
    said = bare(clause)
    if any(x in said and x not in known for x in map(_core, hidden) if x):
        return True
    for secret in (x for text in hidden for x in _CLAUSE.findall(text)):
        parts = {x for x in _pairs(secret) if x not in known}
        told = parts & _pairs(clause)
        if len(told) > 1 and len(told) >= len(parts) * _TOLD:
            return True
    return False


def _core(text: str) -> str:
    """去掉头尾的平常字词；只剩一个字的不算。"""
    core = re.sub(f"^{_PLAIN}+|{_PLAIN}+$", "", bare(text))
    return core if len(core) > 1 else ""


def _pairs(text: str) -> set[str]:
    """去掉平常字词以后，挨着的两个字两个字一组。"""
    said = bare(re.sub(_PLAIN, "", text))
    return {said[i : i + 2] for i in range(len(said) - 1)}
