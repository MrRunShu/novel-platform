"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

import re
from datetime import date
from pathlib import Path

from novel_platform.flow.next_step import next_step
from novel_platform.storage import changes, docs, novels, plan, state

RECENT_CHANGES = 10


def card_item(root: Path, novel_id: str, volume: str, card: dict) -> dict:
    """卡片加上章数和"有新章"（有写完的章不在作者看过的集合里）。"""
    chapters = plan.chapter_index(root, novel_id, card["id"], volume=volume)
    finished = {c["id"] for c in chapters if not c["partial"]}
    return {
        **card,
        "chapters": len(finished),
        "partial_chapters": len(chapters) - len(finished),
        "has_new": bool(finished - state.get_seen(root, novel_id, card["id"])),
    }


def card_items(root: Path, novel_id: str, volume: str) -> list[dict]:
    return [card_item(root, novel_id, volume, c) for c in plan.read_cards(root, novel_id, volume=volume)]


def _volume_status(has_outline: bool, cards: int, cards_writing: int) -> str:
    """书脊的三种状态：
    done    所有故事卡都完成，且至少有一张卡；
    writing 还有施工中的卡；
    empty   没有卷纲也没有任何故事卡（还没开始）；
    其余（有卷纲、还没有卡）算 writing：已经动手了，只是卡还没拆出来。"""
    if cards and not cards_writing:
        return "done"
    if cards or has_outline:
        return "writing"
    return "empty"


def _volume_summary(root: Path, novel_id: str, volume: dict) -> dict:
    cards = card_items(root, novel_id, volume["id"])
    has_outline = docs.has_content(plan.read_outline(root, novel_id, volume=volume["id"]))
    cards_done = sum(1 for c in cards if c["status"] == "已完成")
    cards_writing = len(cards) - cards_done
    return {
        **volume,
        "has_outline": has_outline,
        "cards": len(cards),
        "cards_done": cards_done,
        "cards_writing": cards_writing,
        "chapters": sum(c["chapters"] for c in cards),
        "status": _volume_status(has_outline, len(cards), cards_writing),
    }


def volume_list(root: Path, novel_id: str) -> list[dict]:
    """[{id, name, position, has_outline, cards, cards_done, cards_writing, chapters, status}]，按卷的顺序；
    chapters 只数写完的；cards_writing 是没完成的卡数；status 见 _volume_status。"""
    return [_volume_summary(root, novel_id, v) for v in plan.list_volumes(root, novel_id)]


SUMMARY_MAX = 60
MIN_LINE_CHARS = 6
_PLACEHOLDERS = {"待定", "暂无", "无", "未定", "tbd"}
_MD_MARKS = [
    (re.compile(r"!?\[([^\]]*)\]\([^)]*\)"), r"\1"),  # 链接、图片只留文字
    (re.compile(r"^\s*(?:>\s*|[-*+]\s+|\d+[.)]\s+)+"), ""),  # 引用、列表符
    (re.compile(r"[*_`~]+"), ""),  # 加粗、斜体、代码
    (re.compile(r"[|]"), " "),  # 表格线
    (re.compile(r"\s+"), " "),
]


def _plain(line: str) -> str:
    for pattern, repl in _MD_MARKS:
        line = pattern.sub(repl, line)
    return line.strip()


def _informative(plain: str) -> bool:
    """去符号后够长、且不是"书名：（待定）"这种只有占位值的行。"""
    value = re.split(r"[：:]", plain, maxsplit=1)[-1]
    value = re.sub(r"[（）()\s。.]", "", value).lower()
    return len(plain) >= MIN_LINE_CHARS and value not in _PLACEHOLDERS and not set(plain) <= set("-=—· ")


def _first_sentence(text: str) -> str:
    """第一行有信息的正文里的第一句（去掉 Markdown 符号，跳过标题和占位行）；总览的世界观卡用它当设定摘要。"""
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        plain = _plain(raw)
        if _informative(plain):
            sentence = re.match(r"[^。！？!?]*[。！？!?]?", plain).group()
            return sentence if len(sentence) <= SUMMARY_MAX else sentence[:SUMMARY_MAX] + "…"
    return ""


def world_block(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> dict:
    """世界观补完的站清单（是否做完）和各份设定有没有内容、第一句摘要。steps 是指导文件里的 [{id, title, intro}]。"""
    done = set(state.world_done(root, novel_id))
    found = docs.list_docs(root, novel_id, categories)
    return {
        "steps": [{**s, "done": s["id"] in done} for s in steps],
        "docs": [
            {
                "id": d["id"],
                "kind": d["kind"],
                "name": d["name"],
                "category": d["category"],
                "has_content": docs.has_content(d["text"]),
                "summary": _first_sentence(d["text"]),
            }
            for d in found
        ],
        # 全新的书：设定、派系、人物都没写，也没补完过任何一站。聊天开场按它决定要不要自动开始补完
        "empty": not done and not any(docs.has_content(d["text"]) or d.get("people") for d in found),
    }


def _book_totals(root: Path, novel_id: str) -> tuple[int, int, list[int]]:
    """全书的 (故事卡数, 写完的章数, 每卷的章数)。只查库不读正文：一本书里某章文件坏了，也不影响书架。"""
    volumes = volume_list(root, novel_id)
    return sum(v["cards"] for v in volumes), sum(v["chapters"] for v in volumes), [v["chapters"] for v in volumes]


def shelf_item(root: Path, entry: dict, steps: list[dict]) -> dict:
    """书架上的一本书。entry 是 novels.list_all 的一项 {novel_id, title, created_at}。"""
    novel_id = entry["novel_id"]
    done = set(state.world_done(root, novel_id))
    cards, chapters, volume_chapters = _book_totals(root, novel_id)
    return {
        **entry,
        "progress": {
            "world_done": sum(s["id"] in done for s in steps),  # 只数指导文件里还有的站
            "world_total": len(steps),
            "volumes": len(volume_chapters),
            "cards": cards,
            "chapters": chapters,
        },
        "volume_chapters": volume_chapters,  # 按卷顺序，书架书卡上的迷你书脊用
        "last_opened": state.get_last_opened(root, novel_id),
        "last_position": state.get_last_position(root, novel_id),
    }


def overview(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str], today: date) -> dict:
    return {
        **novels.get_meta(root, novel_id),  # title（可为空串）和 created_at
        "next": next_step(root, novel_id, steps),
        "world": world_block(root, novel_id, steps, categories),
        "volumes": volume_list(root, novel_id),
        "changes": changes.read_changes(root, novel_id, RECENT_CHANGES),
        "usage": state.usage_summary(root, novel_id, today),
        "last_position": state.get_last_position(root, novel_id),
    }
