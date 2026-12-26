"""一张卡、一章名下等作者确认的东西。"""

from pathlib import Path

from novel_platform.storage import cardstore, chapterstore, novels, proposals


def pending_proposals(root: Path, novel_id: str, card_id: str) -> dict:
    """这张卡名下待确认的 {settings, lines} 条数（口径见 proposals.pending_counts），加明细 items（见 proposals.pending_items）。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        return {**proposals.pending_counts(s, card.id), "items": proposals.pending_items(s, [], card.id)}


def pending_lines(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡带出来的、待作者确认的线 [{id, name, role}]。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        waiting = proposals.pending_items(s, [], card.id)
        return [{"id": i["id"], "name": i["name"], "role": i["text"]} for i in waiting if i["kind"] == "line"]


def chapter_pending_items(root: Path, novel_id: str, card_id: str, chapter_id: str) -> list[dict]:
    """这一章名下待确认的东西（它的步带出来的新线、设定的变化），形状见 proposals.pending_items。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        chapterstore.chapter_row(s, card_id, chapter_id)
        return proposals.pending_items(s, [chapter_id])
