"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from datetime import date
from pathlib import Path

from novel_platform.next_step import next_step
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


def _volume_summary(root: Path, novel_id: str, volume: dict) -> dict:
    cards = card_items(root, novel_id, volume["id"])
    return {
        **volume,
        "has_outline": docs.has_content(plan.read_outline(root, novel_id, volume=volume["id"])),
        "cards": len(cards),
        "chapters": sum(c["chapters"] for c in cards),
    }


def volume_list(root: Path, novel_id: str) -> list[dict]:
    """[{id, name, has_outline, cards, chapters}]，按卷的顺序；chapters 只数写完的。"""
    return [_volume_summary(root, novel_id, v) for v in plan.list_volumes(root, novel_id)]


def world_block(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> dict:
    """世界观补完的站清单（是否做完）和各份设定有没有内容。steps 是指导文件里的 [{id, title}]。"""
    done = set(state.world_done(root, novel_id))
    found = docs.list_docs(root, novel_id, categories)
    return {
        "steps": [{"id": s["id"], "title": s["title"], "done": s["id"] in done} for s in steps],
        "docs": [
            {
                "id": d["id"],
                "kind": d["kind"],
                "name": d["name"],
                "category": d["category"],
                "has_content": docs.has_content(d["text"]),
            }
            for d in found
        ],
        # 全新的书：设定、派系、人物都没写，也没补完过任何一站。聊天开场按它决定要不要自动开始补完
        "empty": not done and not any(docs.has_content(d["text"]) or d.get("people") for d in found),
    }


def _card_totals(root: Path, novel_id: str) -> tuple[int, int]:
    """全书的 (故事卡数, 写完的章数)。只查库不读正文：一本书里某章文件坏了，也不影响书架。"""
    volumes = volume_list(root, novel_id)
    return sum(v["cards"] for v in volumes), sum(v["chapters"] for v in volumes)


def shelf_item(root: Path, entry: dict, steps: list[dict]) -> dict:
    """书架上的一本书。entry 是 novels.list_all 的一项 {novel_id, title, created_at}。"""
    novel_id = entry["novel_id"]
    done = set(state.world_done(root, novel_id))
    cards, chapters = _card_totals(root, novel_id)
    return {
        **entry,
        "progress": {
            "world_done": sum(s["id"] in done for s in steps),  # 只数指导文件里还有的站
            "world_total": len(steps),
            "volumes": len(plan.list_volumes(root, novel_id)),
            "cards": cards,
            "chapters": chapters,
        },
        "last_position": state.get_last_position(root, novel_id),
    }


def overview(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str], today: date) -> dict:
    return {
        "title": novels.get_meta(root, novel_id)["title"],
        "next": next_step(root, novel_id, steps),
        "world": world_block(root, novel_id, steps, categories),
        "volumes": volume_list(root, novel_id),
        "changes": changes.read_changes(root, novel_id, RECENT_CHANGES),
        "usage": state.usage_summary(root, novel_id, today),
        "last_position": state.get_last_position(root, novel_id),
    }
