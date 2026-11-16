"""scope：一份对话或一条流程挂在哪个对象上。流程只认 world / volume:<卷id>，聊天再多一种 card:<卡id>。
这里只校验形状；对象在不在由用到它的一方查。"""

from typing import Optional

from novel_platform import errors
from novel_platform.storage import plan

VOLUME_PREFIX = "volume:"
_CARD_PREFIX = "card:"


def parse_scope(scope: str) -> tuple[str, Optional[str]]:
    """'world' -> ('world', None)；'volume:<卷id>' -> ('volume', 卷id)；其它一律 InvalidInput。"""
    if scope == "world":
        return "world", None
    if isinstance(scope, str) and scope.startswith(VOLUME_PREFIX):
        volume = scope[len(VOLUME_PREFIX) :]
        plan.check_volume_id(volume)
        return "volume", volume
    raise errors.InvalidInput(f"scope 必须是 world 或 volume:<卷id>：{scope!r}")


def parse_chat_scope(scope: str) -> tuple[str, Optional[str], Optional[str]]:
    """聊天的 scope：(种类, 卷id, 卡id)。世界观是 ('world', None, None)，卷是 ('volume', 卷id, None)，
    卡是 ('card', None, 卡id)：卡 id 全书唯一，它在哪一卷由用到的一方查。"""
    if isinstance(scope, str) and scope.startswith(_CARD_PREFIX):
        card_id = scope[len(_CARD_PREFIX) :]
        plan.check_card_id(card_id)
        return "card", None, card_id
    kind, volume = parse_scope(scope)
    return kind, volume, None
