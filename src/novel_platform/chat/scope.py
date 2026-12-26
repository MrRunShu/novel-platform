"""scope：聊天时作者在哪个页面上（world / volume:<卷id> / card:<卡id>）。
这里只校验形状；对象在不在由用到它的一方查。"""

from typing import Optional

from novel_platform import errors
from novel_platform.storage import cardstore, volumestore

WORLD = "world"  # 世界观页，也是开书流程的 scope
_VOLUME_PREFIX = "volume:"
_CARD_PREFIX = "card:"


def parse_chat_scope(scope: str) -> tuple[str, Optional[str], Optional[str]]:
    """(种类, 卷id, 卡id)。世界观是 ('world', None, None)，卷是 ('volume', 卷id, None)，
    卡是 ('card', None, 卡id)：卡 id 全书唯一，它在哪一卷由用到的一方查。其它一律 InvalidInput。"""
    if scope == WORLD:
        return WORLD, None, None
    if isinstance(scope, str) and scope.startswith(_VOLUME_PREFIX):
        volume = scope[len(_VOLUME_PREFIX) :]
        volumestore.check_volume_id(volume)
        return "volume", volume, None
    if isinstance(scope, str) and scope.startswith(_CARD_PREFIX):
        card_id = scope[len(_CARD_PREFIX) :]
        cardstore.check_card_id(card_id)
        return "card", None, card_id
    raise errors.InvalidInput(f"scope 必须是 world、volume:<卷id> 或 card:<卡id>：{scope!r}")
