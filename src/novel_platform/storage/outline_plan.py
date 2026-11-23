"""卷纲和故事卡"让 AI 提方向"的中间状态：AI 提的三个方向（卷：volumes.outline_directions，卡：cards.directions），
和选定方向后 AI 写的卷纲草稿（volumes.outline_proposal）。都是"等作者批准"的东西，不是正式内容。

状态机的规则只在这里：选定方向要先原子认领（取走并清掉）再去调模型，失败了再还原；
草稿同理，采纳前先原子取走，所以连点两次只会落一次。卡一旦有了章，它的方向就不再有意义，读到时顺手清掉。
"""

from pathlib import Path

from sqlalchemy import func, select

from novel_platform.errors import InvalidInput
from novel_platform.storage import novels, plan
from novel_platform.storage.models import Card, Chapter

VOLUME, CARD = "volume", "card"
NO_DIRECTIONS = "现在没有等你选的方向"
NO_PROPOSAL = "没有等你确认的卷纲建议"
DIRECTION_COUNT = 3


def _holder(s, kind: str, owner: str, volume: str):
    """存方向的那一行和它的列名：卷的行用卷 id，卡的行用卡 id。"""
    if kind == VOLUME:
        return plan.volume_row(s, owner), "outline_directions"
    return plan.card_row(s, owner, volume), "directions"


def _has_chapters(s, card_id: str) -> bool:
    return bool(s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id)))


def read(root: Path, novel_id: str, kind: str, owner: str, *, volume: str) -> list[dict] | None:
    """等作者选的方向 [{title, desc}]，没有是 None。卡有了章就没有意义了，顺手清掉。"""
    with novels.session(root, novel_id) as s:
        row, column = _holder(s, kind, owner, volume)
        found = getattr(row, column)
        if found and kind == CARD and _has_chapters(s, owner):
            setattr(row, column, None)
            return None
        return list(found) if found else None


def put(root: Path, novel_id: str, kind: str, owner: str, items: list[dict] | None, *, volume: str) -> None:
    """存（覆盖）方向；None 就是清除。"""
    with novels.session(root, novel_id) as s:
        row, column = _holder(s, kind, owner, volume)
        setattr(row, column, items)


def claim(root: Path, novel_id: str, kind: str, owner: str, index: int, *, volume: str) -> tuple[dict, list[dict]]:
    """原子认领第 index 个方向：取走并清掉所有方向，返回 (选中的方向, 原来的全部方向，调用失败时用 restore 还回去)。
    已经没有方向（别处刚选过、清过）或序号不对都是 InvalidInput，所以连点只有一次能认领到。"""
    with novels.session(root, novel_id) as s:
        row, column = _holder(s, kind, owner, volume)
        found = getattr(row, column)
        if kind == CARD and found and _has_chapters(s, owner):
            setattr(row, column, None)
            found = None
        if not found:
            raise InvalidInput(NO_DIRECTIONS)
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(found):
            raise InvalidInput(f"方向的序号要在 0 到 {len(found) - 1} 之间")
        setattr(row, column, None)
        return dict(found[index]), list(found)


def restore(root: Path, novel_id: str, kind: str, owner: str, items: list[dict], *, volume: str) -> None:
    """认领后调模型失败：把方向还回去。这期间已经有新的方向就不盖它。"""
    with novels.session(root, novel_id) as s:
        row, column = _holder(s, kind, owner, volume)
        if not getattr(row, column):
            setattr(row, column, items)


def volume_state(root: Path, novel_id: str, volume: str) -> dict:
    """这一卷里等作者处理的：{directions: 卷的方向|None, proposal: 卷纲草稿|None, cards: {卡 id: 方向}}。
    聊天里的方向卡、卷纲建议卡从它现算；有了章的卡不算。只读，不清。"""
    with novels.session(root, novel_id) as s:
        row = plan.volume_row(s, volume)
        cards = {}
        for card in s.scalars(select(Card).where(Card.volume_id == volume, Card.pending != plan.PENDING_REJECTED)):
            if card.directions and not _has_chapters(s, card.id):
                cards[card.id] = list(card.directions)
        return {
            "directions": list(row.outline_directions) if row.outline_directions else None,
            "proposal": dict(row.outline_proposal) if row.outline_proposal else None,
            "cards": cards,
        }


def read_proposal(root: Path, novel_id: str, volume: str) -> dict | None:
    """选定方向后 AI 写的卷纲草稿 {direction: {title, desc}, body}，没有是 None。"""
    with novels.session(root, novel_id) as s:
        found = plan.volume_row(s, volume).outline_proposal
        return dict(found) if found else None


def put_proposal(root: Path, novel_id: str, volume: str, proposal: dict | None) -> None:
    with novels.session(root, novel_id) as s:
        plan.volume_row(s, volume).outline_proposal = proposal


def take_proposal(root: Path, novel_id: str, volume: str) -> dict:
    """原子取走草稿（采纳前先取）：已经没有就是 InvalidInput，不会二次落库。"""
    with novels.session(root, novel_id) as s:
        row = plan.volume_row(s, volume)
        found = row.outline_proposal
        if not found:
            raise InvalidInput(NO_PROPOSAL)
        row.outline_proposal = None
        return dict(found)


def restore_proposal(root: Path, novel_id: str, volume: str, proposal: dict) -> None:
    """采纳落库失败：把草稿还回去，这期间已有新的草稿就不盖它。"""
    with novels.session(root, novel_id) as s:
        row = plan.volume_row(s, volume)
        if not row.outline_proposal:
            row.outline_proposal = proposal
