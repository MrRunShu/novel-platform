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

from novel_platform.config import PROMPTS_DIR
from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import bulleted, joined, section
from novel_platform.llm.parsing import NonEmptyStr, extract_json, validate
from novel_platform.storage import paragraphs
from novel_platform.storage.mdsections import bare
from novel_platform.writing.facts import Facts

BLOCK = "写章"
TARGET_WORDS = 2500  # 一章想写到多少个汉字
LENGTH = f"正文 2000 到 {TARGET_WORDS} 个汉字"  # 对写章的模型怎么说
HARD_LIMIT = 3000  # 一章的汉字数硬上限
_CUT_TO = 2800
_HAN = re.compile(r"[㐀-䶿一-鿿]")  # CJK 统一表意文字和扩展 A
# 模型写的类别：写错了的，和写得不够好的
_WRONG = ("对不上", "没停对", "不像他", "接不上", "缺前提")
_WEAK = ("水", "重复", "出戏", "可以更好")
CLICHE, TOO_LONG, TOO_EARLY = "套话", "太长", "露面太早"  # 程序数出来的几类
_SECRET_RUN = 3  # 连着几个字和秘密里的一样，就算说破了
_HUSHED = "这一句碰到了读者还不该知道的事，或者和它对不上。只写看得见的动作和说出口的话，别下结论。"


def han_count(text: str) -> int:
    """汉字数：不数标点、数字、字母、空白。"""
    return len(_HAN.findall(text))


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
        if at := _find(said.quote, bodies):
            cells = {"chapter_id": at[0], "index": at[1], "wrong": said.kind in _WRONG}
            out.append({**cells, **said.model_dump(include={"kind", "quote", "text", "against"})})
        else:
            wrong.append(f"正文里没有「{said.quote[:30]}」：原句要逐字照抄，只抄一段里的")
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    return out


def _find(quote: str, bodies: dict[str, str]) -> tuple[str, int] | None:
    """原句在哪一章第几段；标点、空白抄得不一样也认得出。一样的句子有几处时取最后一处：说重复的、说结尾的，要改的都是它。"""
    wanted = bare(quote)
    blocks = ((c, i, x) for c, body in bodies.items() for i, x in enumerate(paragraphs.split(body)))
    places = [(c, i) for c, i, x in blocks if wanted and wanted in bare(x)]
    return places[-1] if places else None


def ask_review(
    model: BaseChatModel, role: str, user: str, bodies: dict[str, str], tool: BaseTool | None = None
) -> tuple[list[dict], dict]:
    """问一次审核，返回 (问题, 整份回复)。原句引不到的重问一次，还引不到就丢掉那一条。"""

    def parse(reply: str, *, strict: bool = True) -> tuple[list[dict], dict]:
        data = extract_json(reply)
        return read_problems(data, bodies, strict=strict), data

    system = f"{load_prompt(role)}{load_prompt('check_rules')}"
    return ask(model, role, user, parse, 1, block=BLOCK, system=system, tool=tool, lenient=partial(parse, strict=False))


def chapter_problems(
    model: BaseChatModel,
    facts: Facts,
    body: str,
    *,
    previous: dict | None,
    earlier: list[str],
    end_state: str,
    seen: str,
) -> list[dict]:
    """刚写好的一章里的毛病，要紧的在前。previous 是上一章；earlier 是这张卡前面各章的概述；
    seen 是写章的人看得到的全部文字：交出去的毛病里不会有他没看过的秘密。"""
    chapter_id = facts.chapter["id"]
    user = joined(
        section("这一章要写的", facts.chapter["story"].strip()),
        section("停在", end_state),
        section("这一章里会发生的变化", bulleted(facts.planned())),
        section("前面几章讲了什么", bulleted(earlier)),
        section("上一章", f"{previous['title']}\n\n{previous['body']}".strip() if previous else ""),
        section("人物和设定（这一章开始前的样子）", facts.settings),
        section("谁知道什么", bulleted(facts.known())),
        section("读者还不知道的秘密", facts.secrets),
        section("这时还不该露面的", "、".join(facts.withheld)),
        section("要看的正文", body.strip()),
    )
    found, _ = ask_review(model, "chapter_check", user, {chapter_id: body})
    return [_hushed(x, facts.hidden, seen + body) for x in found] + counted(chapter_id, body, facts.withheld)


def _hushed(problem: dict, hidden: list[str], seen: str) -> dict:
    """毛病或它的依据里有写章的人没看过的秘密，就整句换成不说破的：依据碰到了秘密，毛病里多半换个说法也说了。
    原话留在依据里，给作者看。"""
    secrets, known = {bare(x) for x in hidden if x}, bare(seen)
    said = bare(f"{problem['text']}。{problem['against']}")
    runs = {said[i : i + _SECRET_RUN] for i in range(len(said) - _SECRET_RUN + 1)}
    told = any(run in x for run in runs if run not in known for x in secrets)
    if not told and not any(x in said and x not in known for x in secrets):
        return problem
    return {**problem, "text": _HUSHED, "against": f"{problem['text']} {problem['against']}".strip()}
