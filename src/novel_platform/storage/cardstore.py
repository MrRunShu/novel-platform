"""故事卡自己的格子：卡纲、出场的人物、待采纳的状态。
建卡、删卡、卡排在哪、属于哪一卷由 shelf 管；卡下面的章由 chapterstore 管。
对外一律是字典，不把 ORM 对象交给上层。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, mdsections, novels, volumestore
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Character
from novel_platform.storage.setting_fields import REJECTED

# 卡上的建议卡状态（库字段 pending）。AI 建的卡要给作者看一眼再算数；列表、总览、聊天里的建议卡都从它现算，不靠聊天记录。
# ""         普通卡（作者建的，或已采纳／开始写／亲手改过）
# "new"      新建的 AI 卡，还没被作者认可
# "rejected" 被拒绝：软删除，所有列表和计数都不显示，撤销就是改回 "new"
PENDING_STATES = ("", "new", "rejected")
NO_PENDING, PENDING_NEW, PENDING_REJECTED = PENDING_STATES
_MIN_NAME_CHARS = 2  # 1 个字的名字（如"休"）在正文里太容易误中（"休息"）


def check_card_id(card_id) -> None:
    ids.check_id(card_id, "故事卡")


def card_row(s: Session, card_id: str) -> Card:
    """返回 ORM 对象，只给要在同一个事务里接着改卡的 storage 兄弟模块用，不交给 storage 以外。"""
    check_card_id(card_id)
    row = s.get(Card, card_id)
    if row is None:
        raise NotFound("找不到这张故事卡")
    return row


def check_body(body) -> str:
    """卡纲：不能为空，返回去掉首尾空白的正文。"""
    if not isinstance(body, str) or not body.strip():
        raise InvalidInput("故事卡内容不能为空")
    return body.strip()


def card_dict(c: Card) -> dict:
    """一张卡对外的样子。volume_id 是它所在的卷，不属于任何卷是 None。"""
    return {
        "id": c.id,
        "volume_id": c.volume_id,
        "source": c.source,
        "created": c.created,
        "endpoint": c.endpoint,
        "pending": c.pending,
        "title": mdsections.card_title(c.body),
        "body": c.body,
        "preview": mdsections.core_preview(c.body),
        "core": mdsections.core_text(c.body),
        "people": list(c.people),
        "scenes": [dict(x) for x in c.scenes],  # 作者想看的场景 [{text, used_in 写在了哪一章}]
        "finished": c.finished,  # 作者说这张卡写完了
        "wishes": list(c.wishes),  # 作者对这张卡的长期要求，一句一条
    }


def new_card_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def card_volume(root: Path, novel_id: str, card_id: str) -> str | None:
    """这张卡在哪一卷；不属于任何卷是 None。卡不存在 NotFound。"""
    with novels.session(root, novel_id) as s:
        return card_row(s, card_id).volume_id


def read_card(root: Path, novel_id: str, card_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return card_dict(card_row(s, card_id))


def _check_column(s: Session, volume_id: str | None) -> None:
    """一列要么是书下那一列（None），要么是一卷：卷不存在要报错，不当成"没有卡"。"""
    if volume_id is not None:
        volumestore.volume_row(s, volume_id)


def read_cards(root: Path, novel_id: str, volume_id: str | None) -> list[dict]:
    """一列里的卡，按先后：volume_id 是卷就是这一卷的卡，None 是不属于任何卷的卡。被拒绝的不在内。"""
    with novels.session(root, novel_id) as s:
        _check_column(s, volume_id)
        rows = s.scalars(
            select(Card).where(Card.volume_id == volume_id, Card.pending != PENDING_REJECTED).order_by(Card.position)
        )
        return [card_dict(c) for c in rows]


def write_card(root: Path, novel_id: str, card_id: str, body: str, *, by_author: bool = False) -> None:
    """改卡纲；不动来源、创建日期。by_author 为真（作者亲手改）且"故事介绍"这一节确实变了，才记"作者改过"：
    AI 不再覆盖它。"""
    body = check_body(body)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        story = mdsections.STORY_SECTION
        if by_author and mdsections.section_text(card.body, story) != mdsections.section_text(body, story):
            checks.touch(card, "story")
        card.body, card.updated_at = body, stamp()


def set_scenes(s: Session, card_id: str, texts: list[str]) -> None:
    """作者改想看的场景：texts 是改好以后的整串，先后照它。写进正文了的每个只写一次，不许改、不许删，要原样带着。"""
    card = card_row(s, card_id)
    texts = list(dict.fromkeys(x.strip() for x in texts))
    written = {x["text"]: x for x in card.scenes if x["used_in"]}
    if gone := [x for x in written if x not in texts]:
        raise InvalidInput(f"「{gone[0]}」已经写进正文了，不能改、不能删")
    card.scenes = [written.get(x) or {"text": x, "used_in": None} for x in texts]
    s.flush()


def accept_card(root: Path, novel_id: str, card_id: str) -> dict:
    """认可：把"待采纳"清成普通卡，返回最新的卡。已经是普通卡或被拒绝的不动（不报错）。
    只由作者自己的动作触发：采纳、开始写、亲手改卡纲或章；AI 改的路径（聊天 edit_content、分章）不调它。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        if card.pending == PENDING_NEW:
            card.pending = NO_PENDING
        return card_dict(card)


def reject_card(root: Path, novel_id: str, card_id: str) -> None:
    """拒绝建议卡：软删除，章和终点原样留着，撤销就是改回去。认可以后不能再拒绝：卡可能已经写了章。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        if card.pending != PENDING_NEW:
            raise InvalidInput("这张卡已经认可或开始写了，不能再拒绝")
        card.pending = PENDING_REJECTED


def people_named_in(s: Session, text: str) -> list[tuple[str, str]]:
    """名字在 text 里出现过的人物 [(id, 名字)]。"""
    rows = s.execute(
        select(Character.id, Character.name).where(Character.state != REJECTED).order_by(Character.created)
    )
    return [(pid, name) for pid, name in rows if len(name) >= _MIN_NAME_CHARS and name in text]


def add_people_named_in(root: Path, novel_id: str, card_id: str, text: str) -> list[str]:
    """把名字在 text 里出现过的人物并进这张卡的 people，返回这次新加的人物名字。只加不减；
    不碰"作者改过"的标记，因为这是写章后的自动更新，不是作者亲手填的。同名的两个人物都算出场。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        have = set(card.people)
        found = [(pid, name) for pid, name in people_named_in(s, text) if pid not in have]
        if found:
            card.people = [*card.people, *(pid for pid, _ in found)]  # 重新赋值，JSON 列才会写回
        return [name for _, name in found]
