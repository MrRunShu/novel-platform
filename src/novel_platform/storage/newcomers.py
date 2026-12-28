"""故事卡的梗概、阶段卡、写过的章里提到、书里还没有的人和东西：先在这里等作者定，他点了建才进设定。

一张故事卡一行，有这一行就是认过梗概了。一样是 {id, kind, name, named 有没有名字, intro, tier, main, main_new, stance, clash, from, state}；
state：等他定、建了、这次不用。这次不用的留着，以后不再提。
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.files import stamp
from novel_platform.storage.mdsections import bare
from novel_platform.storage.models import Newcomers

KINDS = PERSON, FACTION, PLACE, THING, LAW = ("人物", "势力", "地点", "物品", "规矩")
CELLS = ("kind", "name", "named", "intro", "tier", "main", "main_new", "stance", "clash", "from")
WAITING, TAKEN, REFUSED = "waiting", "taken", "refused"


def looked(s: Session, card_id: str) -> bool:
    """这张卡的梗概认过了没有。"""
    return s.get(Newcomers, card_id) is not None


def known(s: Session, card_id: str) -> list[str]:
    """摆过的都叫什么，定过没有都算：不再提第二遍。"""
    row = s.get(Newcomers, card_id)
    return [x["name"] for x in row.items] if row else []


def add(s: Session, card_id: str, things: list[dict]) -> int:
    """又认出来几样，和还没定的攒在一起，返回真加了几样；名字摆过的不加。things 每项有 CELLS 的几格。"""
    row = s.get(Newcomers, card_id)
    if row is None:
        row = Newcomers(card_id=card_id, items=[], parked=False, onward={}, created=stamp())
        s.add(row)
    names, new = {bare(x["name"]) for x in row.items}, []
    for x in things:
        if bare(x["name"]) not in names:
            names.add(bare(x["name"]))
            new.append({"id": uuid.uuid4().hex[:12], **{k: x[k] for k in CELLS}, "state": WAITING})
    if new:
        row.items = [*row.items, *new]
    s.flush()
    return len(new)


def waiting(s: Session) -> list[dict]:
    """每张卡上还等他定的 [{card_id, parked 他说先放着, things}]，没有等着的卡不在内。"""
    rows = s.scalars(select(Newcomers).order_by(Newcomers.created))
    found = ((x, [y for y in x.items if y["state"] == WAITING]) for x in rows)
    return [{"card_id": x.card_id, "parked": x.parked, "things": things} for x, things in found if things]


def of_card(s: Session, card_id: str) -> dict | None:
    return next((x for x in waiting(s) if x["card_id"] == card_id), None)


def park(s: Session, card_id: str) -> None:
    s.get_one(Newcomers, card_id).parked = True


def bring(s: Session, card_id: str, onward: dict) -> None:
    """头一张阶段卡起草时要带上的话，先记着：他也许过几天才答。"""
    s.get_one(Newcomers, card_id).onward = onward


def onward(s: Session, card_id: str) -> dict:
    row = s.get(Newcomers, card_id)
    return row.onward if row else {}


def settle(s: Session, card_id: str, taken: set[str], refused: set[str]) -> None:
    row = s.get_one(Newcomers, card_id)
    states = dict.fromkeys(taken, TAKEN) | dict.fromkeys(refused, REFUSED)
    row.items = [{**x, "state": states.get(x["id"], x["state"])} for x in row.items]
    row.parked = False
