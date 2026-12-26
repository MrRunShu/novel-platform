"""卷纲写给模型看是什么样：推卡、想点子、补卷纲、聊天都从这里拿。只有补卷纲的看得到格子的名字，推卡只看到几句平常话。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import deduction, mdsections, route, volumes
from novel_platform.storage.models import Card, Line, Seed, Volume

_FOR_CARDS = {
    "premise": "讲什么",
    "ending": "写到什么算完",
    "pull": "读者盼着看什么在变",
    "pressure": "什么在挡、怎么越来越难",
    "shape": "走势",
}
_WHO = {volumes.USER: "作者写的", volumes.AI: "AI 写的"}


def for_cards(s: Session, volume_id: str | None) -> str:
    """推这一卷里的卡、给它想点子时看的。不在卷里是空串。"""
    if volume_id is None:
        return ""
    found = volumes.read(s, volume_id)
    told = [f"{title}：{found['cells'][k]['text']}" for k, title in _FOR_CARDS.items() if found["cells"][k]["text"]]
    waiting = [x["text"] for x in owed(found)]
    told += [f"读者盼着、还没兑现的：{'；'.join(waiting)}"] if waiting else []
    walked = [x.forward for x in _cards(s, volume_id) if x.forward]
    told += [f"前面的故事卡已经走到：{'；'.join(walked)}"] if walked else []
    if found["cells"]["ending"]["text"]:
        told.append("一卷由好几张故事卡走完，别把卷末的事提前演掉")
    return "\n".join(told)


def owed(volume: dict) -> list[dict]:
    """这一卷答应兑现、还没兑现的几件事。volume 是 volumes.read 的结果。"""
    return [x for x in volume["debts"] if x["plan"] == volumes.PAY and not x["paid_card_id"]]


def cells(volume: dict, keys=tuple(volumes.CELLS)) -> str:
    """卷纲写了的几格，写明是谁写的。"""
    rows = ((volumes.CELLS[k].title, volume["cells"][k]) for k in keys)
    return "\n".join(f"- {title}（{_WHO[x['by']]}）：{x['text']}" for title, x in rows if x["text"])


def whole(s: Session, volume_id: str) -> str:
    """整份卷纲，聊天里用。"""
    found = volumes.read(s, volume_id)
    debts = [
        f"- 读者盼着的事（{'这一卷兑现' if x['plan'] == volumes.PAY else '留给以后'}）：{x['text']}"
        for x in found["debts"]
    ]
    return "\n".join(filter(None, [cells(found), *debts]))


def carried(s: Session, before: list[str]) -> str:
    """前面留下的：before 是排在前面的卡（按先后），取最后那张停在哪、没完的线、没收的伏笔、说好留给以后的事。"""
    if not before:
        return ""
    card = s.get(Card, before[-1])
    steps = route.read(s, card.id).steps
    told = [f"上一个故事「{mdsections.card_title(card.body)}」：{deduction.earlier_cards(s, [card.id])[0]['story']}"]
    if steps:
        told.append(f"最后一步：{steps[-1]['result']}{'。' + steps[-1]['situation'] if steps[-1]['situation'] else ''}")
    if card.volume_id and (ending := volumes.read(s, card.volume_id)["cells"]["ending"]["text"]):
        told.append(f"上一卷写到这里算完：{ending}")
    open_lines = s.scalars(select(Line.name).where(Line.state == "", Line.end_step_id.is_(None)).order_by(Line.serial))
    open_seeds = s.scalars(
        select(Seed.what).where(Seed.planted, Seed.closed_chapter_id.is_(None)).order_by(Seed.created)
    )
    for label, found in (
        ("没完的故事线", open_lines),
        ("没收的伏笔", open_seeds),
        ("说好留给以后的", _kept(s, before)),
    ):
        if texts := list(found):
            told.append(f"{label}：{'；'.join(texts)}")
    return "\n".join(told)


def _kept(s: Session, before: list[str]) -> list[str]:
    ids = s.scalars(select(Card.volume_id).where(Card.id.in_(before), Card.volume_id.is_not(None)).distinct())
    return [x["text"] for i in ids for x in volumes.read(s, i)["debts"] if x["plan"] == volumes.KEEP]


def _cards(s: Session, volume_id: str) -> list[Card]:
    return list(s.scalars(select(Card).where(Card.volume_id == volume_id).order_by(Card.position)))


def cards_before(s: Session, volume_id: str, approved: list[str]) -> list[str]:
    """排在这一卷前面的卡。approved 是 Timeline.approved：全书的卡按先后。"""
    at = s.get_one(Volume, volume_id).position
    top = select(Card.id).outerjoin(Volume, Volume.id == Card.volume_id)
    earlier = set(s.scalars(top.where((Volume.position < at) | (Card.volume_id.is_(None) & (Card.position < at)))))
    return [x for x in approved if x in earlier]
