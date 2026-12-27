"""写完一章，程序从正文里记下的：插曲、伏笔、谁想要什么、写到了哪几个作者想看的场景、谁出了场。

都不用作者点头，页面上照样能改。作者动过的就是他的，重写这一章时不动；没动过的由 drop 拿掉，照新的正文重记。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage import cardstore, ids, mdsections, route, seeds
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Card, Chapter, Character, Seed
from novel_platform.storage.timeline import Timeline


def drop(s: Session, chapter_id: str) -> None:
    """这一章要重写、重新记、删掉：上一次记下的先拿掉。没有这一章就什么都不做。"""
    if s.get(Chapter, chapter_id) is None:
        return
    route.drop_noted(s, chapter_id)
    for person in s.scalars(select(Character)):
        if any(x["chapter_id"] == chapter_id for x in person.wants):
            person.wants = [x for x in person.wants if x["chapter_id"] != chapter_id]
    card = _card(s, chapter_id)
    if any(x.get("used_in") == chapter_id for x in card.scenes):
        card.scenes = [{**x, "used_in": ""} if x.get("used_in") == chapter_id else x for x in card.scenes]
    s.flush()


def wanted_before(s: Session, chapter_id: str) -> dict[str, str]:
    """这一章开始前，谁想要什么、还没得到 {人物引用: 那样东西}。"""
    order = Timeline(s)
    here = order.chapter(chapter_id).at
    people = s.scalars(select(Character).where(Character.state != fields.REJECTED))
    return {fields.ref_of(x): want["text"] for x in people if (want := want_at(order, x, here))}


def want_at(order: Timeline, person: Character, until: tuple) -> dict | None:
    """到那时候为止（until 见 Timeline.until），他想要什么、还没得到 {text, chapter_id}：看写完的章里最近写到的一次。没有是 None。"""
    told = [
        (place.at, x) for x in person.wants if (place := order.chapter(x["chapter_id"])) and place.at in order.written
    ]
    last = max((x for x in told if x[0] < until), key=lambda x: x[0], default=(None, None))[1]
    return last if last and last["text"] else None


def last_seen(s: Session) -> dict[str, dict]:
    """每个人物最后在哪一章出场 {人物引用: {chapter_id, no 全书第几章}}，照故事的先后，不照写的先后。没出场过的不在里面。"""
    people = dict(s.execute(select(Chapter.id, Chapter.people)).all())
    told = enumerate((chapter_id for _, chapter_id in Timeline(s).chapters), 1)
    return {ref: {"chapter_id": chapter_id, "no": no} for no, chapter_id in told for ref in people[chapter_id]}


def scenes_left(s: Session, chapter_id: str) -> list[str]:
    """作者想看、这张卡里还没写到的场景。"""
    return [x["text"] for x in _card(s, chapter_id).scenes if not x.get("used_in")]


def keep(
    s: Session,
    chapter_id: str,
    body: str,
    *,
    result: str,
    asides: list[dict],
    planted: list[dict],
    closed: dict[str, str],
    wants: dict[str, str],
    scenes: list[str],
) -> None:
    """result 是这一章主要写的那件事带来了什么；asides 每项 {quote 正文原句, 加 route_cells.StepCells 的几格}；planted 每项 {what, quote}；
    closed 是 {伏笔 id: 怎么收的}；wants 是 {人物引用: 想要的，空串是得到了或不想要了}；scenes 是写到了的场景的原话。"""
    route.note_result(s, chapter_id, result)
    for x in asides:
        route.note_aside(s, chapter_id, {k: v for k, v in x.items() if k != "quote"}, x["quote"])
    for x in planted:
        if not _known(s, chapter_id, x):
            seeds.add(s, x["what"], chapter_id, noted=True, quote=x["quote"])
    for seed_id, how in closed.items():
        seeds.close(s, seed_id, chapter_id, how, noted=True)
    wanting = _want(s, chapter_id, wants)
    if scenes:
        card = _card(s, chapter_id)
        card.scenes = [
            {**x, "used_in": chapter_id} if x["text"] in scenes and not x.get("used_in") else x for x in card.scenes
        ]
    # 看得出想要什么的，也是出了场的：一个字的名字、换了叫法的，光找名字数不出来
    named = [ids.make_ref(fields.PERSON, person_id) for person_id, _ in cardstore.people_named_in(s, body)]
    s.get_one(Chapter, chapter_id).people = list(dict.fromkeys([*named, *wanting]))
    s.flush()


def _card(s: Session, chapter_id: str) -> Card:
    return s.get_one(Card, s.get_one(Chapter, chapter_id).card_id)


def _known(s: Session, chapter_id: str, x: dict) -> bool:
    """这一笔已经有了：这一章记过同一句原文，或还有一笔没收的说的就是它。"""
    for seed in s.scalars(select(Seed)):
        here = seed.chapter_id == chapter_id
        same = mdsections.bare(seed.what) == mdsections.bare(x["what"])
        if (here and seed.quote == x["quote"]) or (same and (here or not seeds.is_closed(seed))):
            return True
    return False


def _want(s: Session, chapter_id: str, wants: dict[str, str]) -> list[str]:
    """一章记一条，返回记了的人。得到了的也记：不然看起来他还想要更早那一章写的。主角不记。"""
    noted = []
    for ref, text in wants.items():
        person = s.get_one(Character, ids.id_of(ref))
        others = [x for x in person.wants if x["chapter_id"] != chapter_id]
        if person.tier != fields.TIERS[-1] and (text or others):
            person.wants = [*others, {"text": text, "chapter_id": chapter_id}]
            noted.append(ref)
    return noted
