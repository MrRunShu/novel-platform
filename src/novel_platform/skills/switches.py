"""「这章有什么戏」的开关：A 类由卡规划给每章勾选，名单是数据（prompts/skill_switches.json 的 A 列表）；
B 类由程序按章的位置判断（derived_switches）。开关只是名字：它们被写进写章的检索 query，让检索自己决定用哪些技巧，
不再有「开关 -> 技巧名」的映射。"""

import json
from functools import cache
from pathlib import Path


_SWITCHES_FILE = Path(__file__).resolve().parents[1] / "prompts" / "skill_switches.json"


@cache
def _read(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def switch_names() -> list[str]:
    """A 类开关名，卡规划从里面给每章勾选。"""
    return list(_read(_SWITCHES_FILE)["A"])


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
