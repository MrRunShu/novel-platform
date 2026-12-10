"""线库的阶段视图：竖着线、横着阶段，每格是这条线在这一段里的记录。

阶段的分法（列）：前面已经过去的卷合成一列（kind earlier，带每卷的子列表供点开展开），当前卷每 STAGE_CARDS 张卡一段
（kind stage），当前卷之后的卷各一列（kind volume）。"当前卷"是最后一个还有待写章或写到一半的章的卷，没有就取最后一卷。
只调用 lines 对外的函数；不含参照线和待确认的线、记录。
"""

from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import lines, novels, plan
from novel_platform.storage.models import Card, Chapter, Volume

STAGE_CARDS = 5  # 当前卷里几张卡算一段
CELL_TEXT_MAX = 34  # 格里每条记录最多显示几个字


def _volume_label(position: int, name: str) -> str:
    return name or f"第 {position} 卷"


def _span_label(volume_no: int, first: int, last: int) -> str:
    cards = f"第 {first} 张卡" if first == last else f"第 {first}–{last} 张卡"
    return f"第 {volume_no} 卷 · {cards}"


def _columns(root: Path, novel_id: str) -> list[dict]:
    """列：[{label, kind, card_ids, keys, children?}]。keys 是这一列包含的 (卷号, 卡号)，记录按它落进列。"""
    with novels.session(root, novel_id) as s:
        volumes = list(s.execute(select(Volume.id, Volume.position, Volume.name).order_by(Volume.position)))
        cards = list(
            s.execute(
                select(Card.id, Card.volume_id, Card.position)
                .where(Card.pending != plan.PENDING_REJECTED)
                .order_by(Card.position)
            )
        )
        unwritten = set(
            s.scalars(
                select(Card.volume_id).join(Chapter, Chapter.card_id == Card.id).where(Chapter.status != plan.DONE)
            )
        )
    if not volumes:
        return []
    by_volume = {v_id: [(c_id, pos) for c_id, vol, pos in cards if vol == v_id] for v_id, _, _ in volumes}
    current = next((p for v_id, p, _ in reversed(volumes) if v_id in unwritten), volumes[-1][1])

    def whole(v_id: str, position: int, name: str, kind: str) -> dict:
        found = by_volume[v_id]
        return {
            "label": _volume_label(position, name),
            "kind": kind,
            "volume_no": position,
            "card_ids": [c for c, _ in found],
            "keys": [(position, p) for _, p in found],
        }

    earlier = [whole(v_id, p, n, "volume") for v_id, p, n in volumes if p < current]
    out = []
    if earlier:
        out.append(
            {
                "label": "前面的卷",
                "kind": "earlier",
                "card_ids": [c for col in earlier for c in col["card_ids"]],
                "keys": [k for col in earlier for k in col["keys"]],
                "children": earlier,
            }
        )
    for v_id, position, name in volumes:
        if position == current:
            found = by_volume[v_id]
            for start in range(0, len(found), STAGE_CARDS):
                part = found[start : start + STAGE_CARDS]
                out.append(
                    {
                        "label": _span_label(position, part[0][1], part[-1][1]),
                        "kind": "stage",
                        "volume_no": position,
                        "card_ids": [c for c, _ in part],
                        "keys": [(position, p) for _, p in part],
                    }
                )
        elif position > current:
            out.append(whole(v_id, position, name, "volume"))
    return out


def _summary(record: dict, line_id: str) -> dict:
    """格里的一条记录：{record_id, closes_line（收了这条线，格里打结）, text(截断), related}。related 是记录在别的线上的 [{line_id, line_name, relation, direction}]：
    相撞、汇流只要两行里有一行标了就算（relation），direction 是 in（这一行是被挂上来的那条线）或 out（是记录原本在的线）。"""
    mine = next(e for e in record["entries"] if e["line_id"] == line_id)
    related = []
    for other in record["also_in"]:
        relation = mine["relation"] or other["relation"]
        related.append(
            {
                "line_id": other["line_id"],
                "line_name": other["line_name"],
                "relation": relation,
                "direction": "in" if mine["relation"] else "out",
            }
        )
    text = record["text"]
    return {
        "record_id": record["id"],
        "closes_line": record["closes_line"],
        "text": text if len(text) <= CELL_TEXT_MAX else text[:CELL_TEXT_MAX] + "…",
        "related": related,
    }


def stage_table(root: Path, novel_id: str) -> dict:
    """{columns: [{label, kind, volume_no?, card_ids, children?}], rows: [{line_id, name, serial, open, is_main, is_long, cells, child_cells}]}。
    cells 和 columns 一一对应，每格是 _summary 的列表（空格是空列表）；child_cells 只在有 earlier 列时有，和那一列的 children 对应。"""
    columns = _columns(root, novel_id)
    where = {key: i for i, col in enumerate(columns) for key in col["keys"]}
    earlier = next((i for i, col in enumerate(columns) if col["kind"] == "earlier"), None)
    child_where = (
        {key: j for j, child in enumerate(columns[earlier]["children"]) for key in child["keys"]}
        if earlier is not None
        else {}
    )
    rows = []
    for line in lines.list_lines(root, novel_id):
        if line["state"] != "" or line["is_reference"]:
            continue
        cells = [[] for _ in columns]
        child_cells = [[] for _ in columns[earlier]["children"]] if earlier is not None else []
        for record in lines.read_line(root, novel_id, line["id"])["records"]:
            if record["state"] != "":
                continue
            key = (record["vol_no"], record["card_no"])
            if key in where:
                item = _summary(record, line["id"])
                cells[where[key]].append(item)
                if where[key] == earlier:
                    child_cells[child_where[key]].append(item)
        rows.append(
            {
                "line_id": line["id"],
                "name": line["name"],
                "serial": line["serial"],
                "open": line["open"],
                "is_main": line["is_main"],
                "is_long": line["is_long"],
                "cells": cells,
                **({"child_cells": child_cells} if earlier is not None else {}),
            }
        )
    return {
        "columns": [{k: v for k, v in col.items() if k != "keys"} for col in columns],
        "rows": rows,
    }
