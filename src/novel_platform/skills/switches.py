"""写章按开关加载 05 格的技巧，以及题材短名单。

开关名单是数据（prompts/skill_switches.json）：A 类由卡规划给每章勾选，B 类由程序按章的位置判断。
两类都是「开关名 -> 条目名列表」；改名单不用改程序。"""

import json
from functools import cache
from pathlib import Path

from novel_platform.skills import library

_SWITCHES_FILE = library.PROMPTS_DIR / "skill_switches.json"
_GENRES_FILE = library.PROMPTS_DIR / "genres.json"


@cache
def _read(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def switch_names() -> list[str]:
    """A 类开关名，卡规划从里面给每章勾选。"""
    return list(_read(_SWITCHES_FILE)["A"])


def read_genres_whitelist() -> list[str]:
    return list(_read(_GENRES_FILE))


def derived_switches(position_ctx: dict) -> list[str]:
    """B 类：按章的位置和内容判断出的开关名。

    position_ctx = {"volume_no", "card_no", "chapter_no": int, "is_last": bool, "genres": [str],
                    "plants": 这一章计划埋或已埋伏笔, "closes": 这一章计划收伏笔, "closes_line": 章计划里有一条线收了这条线}"""
    first_in_card = position_ctx["chapter_no"] == 1
    found = {
        "全书第一章": first_in_card and position_ctx["volume_no"] == 1 and position_ctx["card_no"] == 1,
        "一张卡的第一章": first_in_card,
        "一张卡的最后一章": position_ctx["is_last"],
        "这一章埋伏笔": position_ctx["plants"],
        "这一章埋伏笔且书是悬疑": position_ctx["plants"] and "悬疑" in position_ctx["genres"],
        "这一章收伏笔": position_ctx["closes"],
        "这一章收线": position_ctx["closes_line"],
    }
    return [name for name, hit in found.items() if hit]


def switched_skills(root: Path, selected: list[str], derived: list[str]) -> list[library.Skill]:
    """勾选的（A 类）和判断出的（B 类）开关对应的条目，去重；条目不在库里就跳过。"""
    table = _read(_SWITCHES_FILE)
    entry_names = [
        entry
        for group, names in (("A", selected), ("B", derived))
        for name in names
        for entry in table[group].get(name, [])
    ]
    by_name = {s.name: s for s in library.load_library(root)}
    return [by_name[n] for n in dict.fromkeys(entry_names) if n in by_name]
