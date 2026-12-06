"""信息账本的路由：只读。账本由规划登记、写完后对照，作者暂时不手动增删改。"""

from fastapi import APIRouter

from novel_platform.api.common import Svc
from novel_platform.storage import ledger

router = APIRouter(prefix="/api/novels/{novel_id}")


@router.get("/ledger")
def get_ledger(novel_id: str, svc: Svc, volume: int | None = None):
    """{facts: [{id, text, knowings: [{id, who, chapter_id, chapter_label, done}]}]}；volume 是第几卷；书里没有参照线时 facts 为空。"""
    return ledger.list_ledger(svc.root, novel_id, volume=volume)
