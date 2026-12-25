"""一张卡、一章名下等作者确认的东西，和聊天里给一张卡提线。"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import cardstore, chapterstore, lines, novels, proposals
from novel_platform.storage.models import Line


def pending_proposals(root: Path, novel_id: str, card_id: str) -> dict:
    """这张卡名下待确认的 {records, settings, lines} 条数（口径见 proposals.pending_counts），加明细 items（见 proposals.pending_items）。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        return {**proposals.pending_counts(s, card.id), "items": proposals.pending_items(s, [], card.id)}


def pending_lines(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡上待作者确认的线 [{id, name, role, attached}]：聊天里提的、写完后提的新线；
    attached 是它挂没挂在这张卡上。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        return [
            {"id": i["id"], "name": i["name"], "role": i["text"], "attached": i["attached"]}
            for i in proposals.pending_items(s, [], card.id)
            if i["kind"] == "line"
        ]


def chapter_pending_items(root: Path, novel_id: str, card_id: str, chapter_id: str) -> list[dict]:
    """这一章名下待确认的东西（线记录、因此提出的新线、设定的变化），形状见 proposals.pending_items。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        chapterstore.chapter_row(s, card_id, chapter_id)
        return proposals.pending_items(s, [chapter_id])


def _attach_target(s: Session, ref) -> Line:
    """attach 里的线：线名，或线目录里的 ref（line:线id）；只认已确认的线。"""
    if not isinstance(ref, str) or not ref.strip():
        raise InvalidInput("attach 的每一项是线名，或线目录里的 ref")
    ref = ref.strip()
    line = s.get(Line, ref.removeprefix("line:")) if ref.startswith("line:") else None
    line = line or s.scalar(select(Line).where(Line.name == ref))
    if line is None or line.state != "":
        raise InvalidInput(f"线库里没有已确认的线「{ref}」；新线用 new_lines 提，待确认的线要等作者处理")
    return line


def propose_lines(root: Path, novel_id: str, card_id: str, new_lines: list, attach: list) -> dict:
    """聊天里给一张卡提线，一个事务，哪条不合格整个不做。
    new_lines [{name, role}]：建成待确认的新线（名字全书唯一，含待确认的），并挂到这张卡。
    attach [线名或线目录里的 ref]：把已确认的线挂到这张卡。已确认线的挂载是卡上随时可摘的设置，直接生效。
    返回 {created: [线名], attached: [线名], kept: [线名]}：kept 是本来就挂着的。"""
    if not isinstance(new_lines, list) or not isinstance(attach, list):
        raise InvalidInput("new_lines 和 attach 都必须是列表")
    if not new_lines and not attach:
        raise InvalidInput("new_lines 和 attach 至少要给一条")
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        order = list(card.attached_lines)
        result: dict = {"created": [], "attached": [], "kept": []}

        def mount(line: Line) -> None:
            if line.id in order:
                result["kept"].append(line.name)
                return
            order.append(line.id)
            result["attached"].append(line.name)

        for spec in new_lines:
            if not isinstance(spec, dict):
                raise InvalidInput("new_lines 的每一项要有 name 和 role")
            name = spec.get("name")
            if isinstance(name, str) and s.scalar(select(Line.id).where(Line.name == name.strip())):
                raise InvalidInput(
                    f"已有一条叫「{name.strip()}」的线（可能还在等作者确认）：已确认的请放进 attach，不要重复提"
                )
            line = lines.new_line(s, novel_id, name, spec.get("role", ""), state=lines.PENDING)
            result["created"].append(line.name)
            mount(line)
        for item in attach:
            mount(_attach_target(s, item))
        card.attached_lines = order
        return result
