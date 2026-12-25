"""表单跟着它问的那样东西走：卡、卷没了，问到一半的表单也不留。怎么问在 asking 包。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.storage.models import Card, Form, Volume

_OWNERS = {"card": Card, "volume": Volume}


def drop(s: Session, scope: str) -> None:
    """删掉 scope（card:<卡id> / volume:<卷id>）的全部表单；和删那样东西放在同一个事务里。"""
    for form in s.scalars(select(Form).where(Form.scope == scope)):
        s.delete(form)


def unfinished(s: Session) -> list[Form]:
    """没问完的，先开的在前。撤销建卡、建卷不经过 drop，那些已经没有主人的不算。"""
    rows = s.scalars(select(Form).where(Form.state != "done").order_by(Form.created))
    return [form for form in rows if _owner_exists(s, form.scope)]


def _owner_exists(s: Session, scope: str) -> bool:
    kind, _, obj_id = scope.partition(":")
    return kind not in _OWNERS or s.get(_OWNERS[kind], obj_id) is not None
