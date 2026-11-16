"""总览页和书架要的聚合数据：只读 storage、只做汇总，不碰 HTTP，也不写任何东西。"""

from datetime import date
from pathlib import Path

from novel_platform.errors import InvalidInput
from novel_platform.next_step import next_step
from novel_platform.storage import changes, docs, novels, plan, state

RECENT_CHANGES = 10


def chapter_counts(root: Path, novel_id: str, volume: str, card_id: str) -> tuple[int, int]:
    """(已写完的章数, 未写完的章数)。"""
    chapters = plan.read_card_chapters(root, novel_id, card_id, volume=volume)
    partial = sum(c["partial"] for c in chapters)
    return len(chapters) - partial, partial


def card_item(root: Path, novel_id: str, volume: str, card: dict) -> dict:
    """卡片加上章数和"有新章"（已写完章数超过作者上次看到的）。"""
    done, partial = chapter_counts(root, novel_id, volume, card["id"])
    return {
        **card,
        "chapters": done,
        "partial_chapters": partial,
        "has_new": done > state.get_seen(root, novel_id, volume, card["id"]),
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
    """[{id, name, has_outline, cards, chapters}]，卷号升序；chapters 只数写完的。"""
    return [_volume_summary(root, novel_id, v) for v in plan.list_volumes(root, novel_id)]


def world_block(root: Path, novel_id: str, steps: list[dict], categories: dict[str, str]) -> dict:
    """世界观补完的站清单（是否做完）和各份设定有没有内容。steps 是指导文件里的 [{id, title}]。"""
    done = set(state.world_done(root, novel_id))
    return {
        "steps": [{"id": s["id"], "title": s["title"], "done": s["id"] in done} for s in steps],
        "docs": [
            {"name": d["name"], "category": d["category"], "has_content": docs.has_content(d["text"])}
            for d in docs.list_docs(root, novel_id, categories)
        ],
    }


def _card_totals(root: Path, novel_id: str) -> tuple[int | None, int | None]:
    """全书的 (故事卡数, 写完的章数)。读不出来（比如文件被另存成别的编码）就是 (None, None)：一本坏书不能让整个书架打不开。"""
    try:
        volumes = volume_list(root, novel_id)
    except InvalidInput:
        return None, None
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
