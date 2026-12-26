"""卷纲：一卷的十一格（一格一行），和读者盼着的几件大事。怎么问作者在 asking；建卷、删卷、排先后在 shelf。

作者写过的格子 AI 不覆盖；作者清空了就当没人写过。AI 写的每一格记着写它时靠的那几格是什么，和现在的不一样就是旧了
（stale，读的时候算），下次要用卷纲之前由 AI 重写；改回原样就不旧了。作者写的不会旧。
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, checks, ids
from novel_platform.storage.models import Card, VolumeCell, VolumeDebt
from novel_platform.storage.volumestore import volume_row

USER, AI = "user", "ai"
PAY, KEEP = "pay", "keep"
SHAPES = ("一路往上", "中间跌一下", "开头被压着", "一轮一轮", "轻松")


@dataclass(frozen=True)
class Cell:
    title: str
    limit: int = 500
    after: tuple[str, ...] = ()  # 靠哪几格写出来的


# 先后有意义：靠着别人的排在后面，_stale 一趟就能传到底
CELLS = {
    "premise": Cell("本卷梗概", 2000),
    "ending": Cell("完结条件", 500, ("premise",)),
    "pull": Cell("读者盼着看什么在变", 500, ("premise",)),
    "promise": Cell("读者冲着哪种乐趣来", 500, ("pull",)),
    "question": Cell("主角能不能做到", 500, ("premise", "ending")),
    "result": Cell("做成了没有、什么变了", 500, ("ending",)),
    "choice": Cell("卷末的选择", 500, ("result",)),
    "shape": Cell("走势", 500, ("result", "pull")),
    "turn": Cell("转折落在哪", 500, ("shape",)),
    "pressure": Cell("什么在挡、怎么越来越难", 500, ("premise", "shape")),
    "deep": Cell("更深的那个问题"),
}


def read(s: Session, volume_id: str) -> dict:
    """{id, name, shape, can_demote, cells: {格子: {text, by, stale}}, debts: [{id, text, plan, paid_card_id, by, stale}]}。
    十一格都在，没写的都是空串。"""
    volume = volume_row(s, volume_id)
    rows = _cells(s, volume_id)
    stale, ending = _stale(rows), _text(rows, "ending")
    empty = {"text": "", "by": ""}
    shown = Card.pending != cardstore.PENDING_REJECTED
    cards = list(s.scalars(select(Card.id).where(Card.volume_id == volume_id, shown)))
    return {
        "id": volume.id,
        "name": volume.name,
        "shape": volume.shape,
        "can_demote": cards == [volume.origin_card_id],
        "cells": {
            k: ({c: getattr(rows[k], c) for c in empty} if k in rows else empty) | {"stale": k in stale} for k in CELLS
        },
        "debts": [
            {k: getattr(x, k) for k in ("id", "text", "plan", "paid_card_id", "by")}
            | {"stale": x.by == AI and ("ending" in stale or x.based_on != ending)}
            for x in _debts(s, volume_id)
        ],
    }


def cells_text(volume: dict, keys=tuple(CELLS)) -> str:
    """写了的几格，写明是谁写的。volume 是 read 的结果。"""
    who = {USER: "作者写的", AI: "AI 写的"}
    rows = ((CELLS[k].title, volume["cells"][k]) for k in keys)
    return "\n".join(f"- {title}（{who[x['by']]}）：{x['text']}" for title, x in rows if x["text"])


def text(s: Session, volume_id: str) -> str:
    """整份卷纲。"""
    found = read(s, volume_id)
    debts = [
        f"- 读者盼着的事（{'这一卷兑现' if x['plan'] == PAY else '留给以后'}）：{x['text']}" for x in found["debts"]
    ]
    return "\n".join(filter(None, [cells_text(found), *debts]))


def _text(rows: dict[str, VolumeCell], key: str) -> str:
    return rows[key].text if key in rows else ""


def _stale(rows: dict[str, VolumeCell]) -> set[str]:
    """旧了的 AI 的格子：它靠着的变了，或它靠着的自己旧了；到作者写的那一格为止。"""
    out = set()
    for key, cell in CELLS.items():
        row = rows.get(key)
        if row and row.by == AI and any(x in out or row.based_on.get(x, "") != _text(rows, x) for x in cell.after):
            out.add(key)
    return out


def _cells(s: Session, volume_id: str) -> dict[str, VolumeCell]:
    return {x.key: x for x in s.scalars(select(VolumeCell).where(VolumeCell.volume_id == volume_id))}


def _debts(s: Session, volume_id: str) -> list[VolumeDebt]:
    order = select(VolumeDebt).where(VolumeDebt.volume_id == volume_id).order_by(VolumeDebt.position)
    return list(s.scalars(order))


def write_cells(
    s: Session,
    volume_id: str,
    texts: dict[str, str],
    by: str,
    *,
    shape: str = "",
) -> list[str]:
    """写几格，返回真的写了哪几格。作者写过的，by 是 AI 时跳过；作者口述、AI 代笔的算作者写的，by 填 USER。
    shape 是走势属于 SHAPES 里哪一种，跟着 "shape" 那一格走，说不清就空着。"""
    volume = volume_row(s, volume_id)
    if unknown := texts.keys() - CELLS.keys():
        raise InvalidInput(f"卷纲没有这几格：{'、'.join(sorted(unknown))}")
    if shape and shape not in SHAPES:
        raise InvalidInput(f"走势只能是：{'、'.join(SHAPES)}")
    texts = {k: checks.check_text(v, CELLS[k].title, CELLS[k].limit) for k, v in texts.items()}
    if texts.get("premise") == "":
        raise InvalidInput("本卷梗概不能空着")
    rows = _cells(s, volume_id)
    if by == AI:
        texts = {k: v for k, v in texts.items() if k not in rows or rows[k].by != USER}
    for key, text in texts.items():
        if text:
            row = rows.setdefault(key, VolumeCell(volume_id=volume_id, key=key))
            row.text, row.by = text, by
            s.add(row)
        elif key in rows:
            s.delete(rows.pop(key))
    for key in texts.keys() & rows.keys():
        rows[key].based_on = {x: _text(rows, x) for x in CELLS[key].after} if by == AI else {}
    if "shape" in texts:
        volume.shape = shape
    s.flush()
    return list(texts)


def set_debts(s: Session, volume_id: str, items: list[dict], by: str) -> None:
    """换掉读者盼着的几件大事，每件 {text, plan}，plan 是 PAY 这一卷兑现、KEEP 留给后面。
    只换 by 自己写的：AI 不动作者写的；已经兑现了的也不动。"""
    volume_row(s, volume_id)
    for item in items:
        if item.get("plan") not in (PAY, KEEP):
            raise InvalidInput("要说明是这一卷兑现，还是留给后面")
        if not checks.check_text(item.get("text"), "读者盼着的事", 500):
            raise InvalidInput("读者盼着的事不能为空")
    for old in _debts(s, volume_id):
        if old.by == by and old.paid_card_id is None:
            s.delete(old)
    s.flush()
    last = s.scalar(select(func.max(VolumeDebt.position)).where(VolumeDebt.volume_id == volume_id)) or 0
    ending = _text(_cells(s, volume_id), "ending")
    for n, item in enumerate(items, last + 1):
        debt = VolumeDebt(id=ids.new_id(s), volume_id=volume_id, position=n, text=item["text"].strip())
        debt.plan, debt.by, debt.based_on = item["plan"], by, ending if by == AI else ""
        s.add(debt)
    s.flush()


def pay_debt(s: Session, debt_id: str, card_id: str | None) -> None:
    """这件大事在哪张卡兑现了；None 是又不算了。"""
    debt = s.get(VolumeDebt, ids.check_id(debt_id, "大事"))
    if debt is None or (card_id is not None and s.get(Card, card_id) is None):
        raise NotFound("找不到这件大事或这张故事卡")
    debt.paid_card_id = card_id


def by_author(s: Session, volume_id: str) -> list[str]:
    """作者自己写了什么（叫法）：撤销升格会把它们丢掉，要先说。"""
    rows = _cells(s, volume_id)
    out = ["卷名"] if volume_row(s, volume_id).name else []
    out += [cell.title for key, cell in CELLS.items() if key in rows and rows[key].by == USER]
    return out + (["读者盼着的事"] if any(x.by == USER for x in _debts(s, volume_id)) else [])
