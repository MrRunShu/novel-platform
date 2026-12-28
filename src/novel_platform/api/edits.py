"""最近的改动：作者在页面上直接动手改过的每一处，AI 读到了没有。规矩在 storage/page_edits.py。

清单的每一处 {id, kind: add | edit | del, text 作者认得出的那几个字, before 原来的, where 在哪里, ref 去哪看（没有是空串；要求的是 requirement:<id>，只有这里有这种引用）,
read AI 读过了, by_ai 删掉的原来是 AI 写的（只有 del 才可能是真）, direct 是「直接改好」的（不用告诉 AI，read 总是真）, changes 合着哪几次改动, time}，新的在前，最多 200 条；
unread（不含 direct）、total 是全部的数，last_batch 是最近一次一起读的那几处。读过以后书的事件流里有一个 edits {}。
"""

from fastapi import APIRouter

from novel_platform.api.common import Svc
from novel_platform.api.meta import ConfirmIn
from novel_platform.storage import page_edits

router = APIRouter(prefix="/api/novels/{novel_id}/edits")


@router.get("")
def list_edits(novel_id: str, svc: Svc):
    return page_edits.listing(svc.root, novel_id)


@router.post("/{edit_id}/undo")
def undo_edit(novel_id: str, edit_id: str, svc: Svc, body: ConfirmIn | None = None):
    """合着的几次改动一起撤，返回值和确认的办法同 POST changes/{id}/undo；已经没有这一处是 404。"""
    return svc.undo_edit(novel_id, edit_id, confirm=bool(body and body.confirm))
