"""跟着软件一起放的推荐：recommended/ 里一个文件夹一份，加一份只加一个文件夹，这里不认识任何一份。

每份有 SKILL.md、来源.json，别人写的另有 LICENSE。不提前替作者装；装的时候和选文件进来的走同一条路。
"""

import json
from dataclasses import replace
from functools import cache
from pathlib import Path

from pydantic import BaseModel

from novel_platform.errors import NotFound
from novel_platform.userskills import reading
from novel_platform.userskills.reading import Found

FROM = "推荐"  # 装好以后，清单里「从哪来」写这个
_FOLDER = Path(__file__).parent / "recommended"
_ORIGIN = "来源.json"


class Origin(BaseModel):
    """谁写的、从哪来。自己整理的 url 是空的。"""

    category: str
    author: str
    license: str
    url: str = ""


@cache
def _all() -> dict[str, tuple[Found, Origin]]:
    return {x.name: _read(x) for x in sorted(_FOLDER.iterdir()) if x.is_dir()}


def _read(folder: Path) -> tuple[Found, Origin]:
    raw = {x.name: x.read_bytes() for x in folder.iterdir()}
    origin = Origin.model_validate(json.loads(raw[_ORIGIN]))
    [found], _ = reading.read([(f"{folder.name}/{name}", data) for name, data in raw.items() if name != _ORIGIN])
    # 许可证 reading 已经留着了，来源也跟着走
    return replace(found, category=origin.category, kept={**found.kept, _ORIGIN: raw[_ORIGIN]}), origin


def listing() -> list[dict]:
    """[{id, name, when, category}]。"""
    return [{"id": i, "name": x.name, "when": x.when, "category": x.category} for i, (x, _) in _all().items()]


def get(recommended_id: str) -> tuple[Found, Origin]:
    if recommended_id not in _all():
        raise NotFound("没有这一份推荐")
    return _all()[recommended_id]
