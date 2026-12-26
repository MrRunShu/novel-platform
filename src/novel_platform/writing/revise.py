"""照挑出来的毛病改正文：只交回要改的那几段。AI 自己检查、连读，和作者提意见，都走这一个函数。

程序守住的：作者写过的段落不许动，只有他点了名的才行；改完不能超过字数上限。发生什么、停在哪里不许变，靠提示词和改完再查一遍。
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError
from novel_platform.llm.client import ask
from novel_platform.skills import library, retrieve
from novel_platform.storage import paragraphs
from novel_platform.writing.bundle import Material
from novel_platform.writing.check import BLOCK, HARD_LIMIT, han_count

_GIVEN = ("style", "settings", "story", "end_state", "thought")  # 改稿时给看写章材料里的哪几段
_HEAD = re.compile(r"^【(第\s*(\d+)\s*段|改不了\s*(\d+))】(.*)$", re.MULTILINE)
_DROPPED = "（删掉）"


@dataclass
class Revision:
    """thought 是动手前怎么想的；edits 是 [{index, before, after, why}]；stuck 是改不了的几处 {第几处: 为什么}；skills 是用到的技巧名。"""

    thought: str = ""
    edits: list[dict] = field(default_factory=list)
    stuck: dict[int, str] = field(default_factory=dict)
    skills: list[str] = field(default_factory=list)


def revise(
    model: BaseChatModel, material: Material, body: str, problems: list[dict], *, allowed: Collection[int]
) -> Revision:
    """problems 见 check；allowed 是能动哪几段。写得不够好的，拿那个毛病去搜技巧；写错了的不搜。"""
    skills = _skills([x for x in problems if not x["wrong"]])
    blocks = paragraphs.split(body)
    listed = [f"{n}. {_where(x)}{x['text']}" for n, x in enumerate(problems, 1)]
    numbered = [f"［{i + 1}］{'' if i in allowed else '（不能动）'}{x}" for i, x in enumerate(blocks)]
    parts = [
        ("可以参考的写法", library.render(skills)),
        ("正文", "\n\n".join(numbered)),
        ("要改的地方", "\n".join(listed)),
    ]
    user = "\n\n".join([material.text(*_GIVEN), *(f"## {title}\n{text}" for title, text in parts if text)])
    first = True

    def parse(reply: str) -> Revision:
        nonlocal first
        strict, first = first, False
        return _read(reply, body, blocks, allowed, len(problems), strict)

    found = ask(model, "chapter_revise", user, parse, format_retries=1, block=BLOCK)
    found.skills = [x.name for x in skills]
    return found


def _skills(weak: list[dict]) -> list[library.Skill]:
    if not weak:
        return []
    fields = [(x["kind"], f"{x['text']}（{x['quote']}）") for x in weak]
    return retrieve.find(retrieve.make_query("改正文里写得不够好的地方", fields=fields))


def _where(problem: dict) -> str:
    return f"第 {problem['index'] + 1} 段「{problem['quote']}」：" if problem["quote"] else ""


def _read(reply: str, body: str, blocks: list[str], allowed: Collection[int], asked: int, strict: bool) -> Revision:
    """回复是几段话，每段用一行【第 N 段】或【改不了 N】开头。不合规矩的改动，strict 时整份打回重问，不然不要那一处。"""
    heads = list(_HEAD.finditer(reply))
    out = Revision(thought=reply[: heads[0].start()].strip() if heads else "")
    wrong, taken = [], set()
    for head, following in zip(heads, [*heads[1:], None], strict=True):
        text = reply[head.end() : following.start() if following else None].strip()
        why = head[4].strip()
        if head[3]:
            if 1 <= int(head[3]) <= asked:
                out.stuck[int(head[3])] = why or text
            continue
        index = int(head[2]) - 1
        if index not in allowed or index >= len(blocks):
            wrong.append(f"第 {index + 1} 段不能动")
        elif index in taken or not text:
            wrong.append(f"第 {index + 1} 段要写一次，写出改好的整段；要删就写{_DROPPED}")
        else:
            taken.add(index)
            after = "" if text == _DROPPED else text
            out.edits.append({"index": index, "before": blocks[index], "after": after, "why": why})
    out.edits = [x for x in out.edits if x["after"] != x["before"]]
    length = han_count(paragraphs.swap(body, out.edits))
    if length > max(HARD_LIMIT, han_count(body) - 1) and out.edits:
        wrong.append(f"改完有 {length} 个汉字，不能超过 {HARD_LIMIT}")
        out.edits = out.edits if strict else []
    if not out.edits and not out.stuck:
        wrong.append("没有写出要改的段落")
    if wrong and strict:
        raise AgentOutputError("；".join(wrong))
    return out
