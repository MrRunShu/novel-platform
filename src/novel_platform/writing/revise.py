"""照挑出来的毛病改正文：只交回要改的那几段。AI 自己检查、连读，和作者提意见，都走这一个函数。

程序守住的：作者写过的段落不许动，只有他点了名的才行；改完不能超过字数上限。发生什么、停在哪里不许变，靠提示词和改完再查一遍。
"""

import logging
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from functools import partial

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import joined, section
from novel_platform.skills import library, retrieve
from novel_platform.storage import paragraphs
from novel_platform.storage.mdsections import bare
from novel_platform.userskills.offer import Offer
from novel_platform.userskills.store import Shelf
from novel_platform.writing.bundle import Material
from novel_platform.writing.check import BLOCK, HARD_LIMIT, TOO_LONG, han_count

_GIVEN = ("style", "settings", "story", "end_state", "thought")  # 改稿时给看写章材料里的哪几段
_HEAD = re.compile(r"^【(第\s*(\d+)\s*段|改不了\s*(\d+))】(.*)$", re.MULTILINE)
_NUMBER = re.compile(r"^[ \t　]*[［\[]\d+[］\]][ \t　]*", re.MULTILINE)  # 照着材料把段的编号也抄回来了
_WHY = re.compile(r"^[ \t　]*为什么：(.*)$\n?", re.MULTILINE)
_DROPPED = "（删掉）"
_GAVE_UP = "AI 试了两次没改出来"  # 给作者看；哪里不合格是说给模型听的，只记日志
_log = logging.getLogger(__name__)


@dataclass
class Revision:
    """thought 是动手前怎么想的；edits 是 [{index, before, after, why}]；stuck 是改不了的几处 {第几处: 为什么}；
    skills 是用到的技巧名，user_skills 是用上了作者装的哪几个 Skill。"""

    thought: str = ""
    edits: list[dict] = field(default_factory=list)
    stuck: dict[int, str] = field(default_factory=dict)
    skills: list[str] = field(default_factory=list)
    user_skills: list[str] = field(default_factory=list)


def revise(
    model: BaseChatModel,
    material: Material,
    body: str,
    problems: list[dict],
    *,
    allowed: Collection[int],
    shelf: Shelf,
    more: str = "",
    heard: Callable[[list[int]], None] | None = None,
) -> Revision:
    """problems 见 check，审核挑的另有 sort 哪一类内容；allowed 是能动哪几段；shelf 是作者装的 Skill；more 是接在后面的另一份提示词；
    heard 边写边收到现在写到了哪几段（从 0 数），最后一段还在写；带着 Skill 时说不出。
    写得不够好的，拿那个毛病去搜技巧；写错了的不搜。"""
    skills, offer = _skills([x for x in problems if not x["wrong"]]), Offer(shelf)
    blocks = paragraphs.split(body)
    listed = [
        f"{n}. {_where(x)}{f'（{sort}）' if (sort := x.get('sort')) else ''}{x['text']}"
        for n, x in enumerate(problems, 1)
    ]
    numbered = [f"［{i + 1}］{'' if i in allowed else '（不能动）'}{x}" for i, x in enumerate(blocks)]
    user = joined(
        offer.section(),
        material.text(*_GIVEN),
        section("可以参考的写法", library.render(skills)),
        section("正文", "\n\n".join(numbered)),
        section("要改的地方", "\n".join(listed)),
    )
    whole = any(x.get("kind") == TOO_LONG for x in problems)  # 压短整章，动多少段都行
    most = len(blocks) if whole else len(problems) * 3 + 2
    parse = partial(_read, body=body, blocks=blocks, allowed=allowed, asked=len(problems), most=most)
    lenient = partial(parse, strict=False)
    system = load_prompt("chapter_revise") + (load_prompt(more) if more else "")
    given = {"system": system, "block": BLOCK, "lenient": lenient, "tools": offer.tools(), "looked": offer.again}
    if heard:
        given["heard"] = lambda reply: heard([int(x[2]) - 1 for x in _HEAD.finditer(reply) if x[2]])
    found = ask(model, "chapter_revise", user, parse, format_retries=1, **given)
    found.skills, found.user_skills = [x.name for x in skills], offer.used
    return found


def _skills(weak: list[dict]) -> list[library.Skill]:
    if not weak:
        return []
    fields = [(x["kind"], f"{x['text']}（{x['quote']}）") for x in weak]
    return retrieve.find(retrieve.make_query("改正文里写得不够好的地方", fields=fields))


def _where(problem: dict) -> str:
    return f"第 {problem['index'] + 1} 段「{problem['quote']}」：" if problem["quote"] else ""


def _read(
    reply: str, *, body: str, blocks: list[str], allowed: Collection[int], asked: int, most: int, strict: bool = True
) -> Revision:
    """回复是几段话，每段用一行【第 N 段】或【改不了 N】开头；most 是最多动几段。不合规矩的改动，strict 时整份打回重问，
    不然不要那一处；一处都不能用，就把原因当成改不了的理由。"""
    heads = list(_HEAD.finditer(reply))
    out = Revision(thought=reply[: heads[0].start()].strip() if heads else "")
    wrong, taken = [], set()
    ends = [*(x.start() for x in heads[1:]), len(reply)]
    for head, end in zip(heads, ends, strict=False):  # 一个标题都没有时，ends 多一个
        text, beside = _NUMBER.sub("", reply[head.end() : end]).strip(), head[4].strip()
        if head[3]:
            if 1 <= int(head[3]) <= asked:
                out.stuck[int(head[3])] = beside or text
            continue
        why = "；".join(x.strip() for x in _WHY.findall(text))
        text, index = _WHY.sub("", text).strip(), int(head[2]) - 1
        if index not in allowed or index >= len(blocks):
            wrong.append(f"第 {index + 1} 段不能动")
        elif beside:  # 分不清哪一行是正文：收错了，批注会写进书里，正文反而丢了
            wrong.append(f"【第 {index + 1} 段】这一行后面不要写字，理由另起一行写「为什么：」")
        elif index in taken or not text:
            wrong.append(f"第 {index + 1} 段要写一次，写出改好的整段；要删就写{_DROPPED}")
        elif "【第" in text or "【改不了" in text:
            wrong.append(f"第 {index + 1} 段里混进了别的标题：【】开头的一行只写一段")
        else:
            taken.add(index)
            after = "" if bare(text) == bare(_DROPPED) else text
            out.edits.append({"index": index, "before": blocks[index], "after": after, "why": why})
    out.edits = [x for x in out.edits if x["after"] != x["before"]]
    if strict and len(out.edits) > most:
        wrong.append(f"动了 {len(out.edits)} 段，太多了：只改有毛病的几段，和因此对不上的别处")
    refused = _unfit(body, out.edits) if out.edits else ""
    if refused:
        wrong.append(refused)
        out.edits = []
    if not out.edits and not out.stuck:
        wrong = wrong or ["没有写出要改的段落"]
        if not strict:
            _log.warning("改稿没有一处能用：%s", "；".join(wrong))
        why = f"{_GAVE_UP}：{refused}" if refused else f"{_GAVE_UP}，可以写一句想怎么改"
        out.stuck = dict.fromkeys(range(1, asked + 1), why)
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    return out


def _unfit(body: str, edits: list[dict]) -> str:
    """改完的整章为什么不能要；能要是空串。本来就太长的，只要没有更长就收。"""
    after = paragraphs.swap(body, edits)
    if not after.strip():
        return "改完一段都不剩了"
    length = han_count(after)
    return f"改完有 {length} 个汉字，不能超过 {HARD_LIMIT}" if length > max(HARD_LIMIT, han_count(body)) else ""
