"""scope：一份对话或一条流程挂在哪个对象上。流程只认 world / volume:<卷号>，聊天再多一种 card:<卷号>:<编号>。
这里只校验形状；对象在不在由用到它的一方查。"""

from typing import Optional

from novel_platform import errors
from novel_platform.storage import plan

VOLUME_PREFIX = "volume:"
_CARD_PREFIX = "card:"


def parse_scope(scope: str) -> tuple[str, Optional[str]]:
    """'world' -> ('world', None)；'volume:<NN>' -> ('volume', 'NN')；其它一律 InvalidInput。"""
    if scope == "world":
        return "world", None
    if isinstance(scope, str) and scope.startswith(VOLUME_PREFIX):
        volume = scope[len(VOLUME_PREFIX) :]
        plan.check_volume(volume)
        return "volume", volume
    raise errors.InvalidInput(f"scope 必须是 world 或 volume:<两位卷号>：{scope!r}")


def parse_chat_scope(scope: str) -> tuple[str, Optional[str], Optional[str]]:
    """聊天的 scope：(种类, 卷号, 卡编号)，世界观是 ('world', None, None)，卷是 ('volume', 'NN', None)。"""
    if isinstance(scope, str) and scope.startswith(_CARD_PREFIX):
        volume, _, card_id = scope[len(_CARD_PREFIX) :].partition(":")
        plan.check_volume(volume)
        plan.check_card_id(card_id)
        return "card", volume, card_id
    kind, volume = parse_scope(scope)
    return kind, volume, None
