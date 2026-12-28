"""把正文切成一块一块来搜：几段并成一块，段不拆开；一段自己就太长的，才按句子拆。"""

import re

from novel_platform.storage import paragraphs

SIZE = 400  # 一块大约多少字。实测过（一本书 100 章、30 题，2026-12-28），再切小反而找得差
_SENTENCE_END = re.compile(r"(?<=[。！？!?…”」』\n])(?![。！？!?…”」』’）\n])")


def split(body: str) -> list[str]:
    parts = []
    for block in paragraphs.split(body):
        parts += [block] if len(block) <= SIZE else _packed(_SENTENCE_END.split(block), "")
    return _packed(parts, "\n\n")


def _packed(parts: list[str], between: str) -> list[str]:
    """挨着的几份并成一份，只要并完不超过 SIZE。"""
    out: list[str] = []
    for part in parts:
        if out and len(out[-1]) + len(between) + len(part) <= SIZE:
            out[-1] += between + part
        else:
            out.append(part)
    return out
