"""正文和记下的对不上时留的几种问题，作者点了「解决」怎么办。查出来的在 chapter_update。

OTHERWISE 没照打算写：照正文改路线图那一步，正文不动。GONE 作者点过头的一处记录，引的原文后来改掉了：去掉那处记录。
"""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import changes, characters, ids, issues, novels, route, setting_changes, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Issue, SettingChange, Step, StepChange, StepUse

OTHERWISE, GONE = "没照打算写", "原文没了"  # issues 里问题的种类
UNTOLD = "没写到数目"  # 只提醒：打算里得到、用掉的，正文一句没提，后面就不知道还剩多少


def settle(root: Path, novel_id: str, issue_id: str) -> str:
    """返回改动的 id。"""
    with changes.recording(root, novel_id, who="user") as change, novels.session(root, novel_id) as s:
        issue = issues.open_one(s, issue_id)
        change.summary = SETTLE[issue.kind][0]
        SETTLE[issue.kind][1](s, issue)
        issues.solve(s, issue_id)
    return change.id


def _follow_text(s: Session, issue: Issue) -> None:
    """这一步登记的那样变化换成正文记下的，还没点头的一起算他点了头；结果后面注一句，后面的步才接得上。
    作者写过的结果不加字。"""
    rows = list(s.scalars(select(StepChange).where(StepChange.step_id == issue.step_id).order_by(StepChange.position)))
    registered, found = [], None
    for row in rows:
        head = {k: getattr(row, k) for k in ("who", "column", "name", "to", "unit", "chapter_id")}
        told = None if row.column == route.KNOWS else _told(s, issue, row)
        found = found or told
        content = (
            setting_changes.ItemContent.model_validate(told or row).model_dump() if row.column != route.KNOWS else {}
        )
        registered.append({k: v for k, v in (head | content).items() if v not in (None, "", False)})
    if found is None:
        raise InvalidInput("正文里记下的那一处已经不在了，忽略这个问题就行")
    uses = select(StepUse.target).where(StepUse.step_id == issue.step_id, StepUse.auto.is_(False))
    route.register(s, issue.step_id, registered, list(s.scalars(uses)))
    note = found.why or found.quote
    if note not in (result := s.get_one(Step, issue.step_id).result):
        cells = {"result": f"{result}（正文里写的是：{note}）"}
        route.edit_step(s, issue.step_id, cells, route.AI, wording_only=True)
    if found.state == fields.PENDING:
        setting_edit.accept(s, found.id)


def _told(s: Session, issue: Issue, row: StepChange) -> SettingChange | None:
    """这一章的正文里，同一个人的同一样东西记成了什么。"""
    if not row.who.startswith(f"{fields.PERSON}:"):
        return None
    item = characters.find_item(s, ids.id_of(row.who), row.column, ids.id_of(row.to) if row.to else row.name)
    same = SettingChange.chapter_id == issue.chapter_id, SettingChange.quote == issue.quote
    return item and s.scalar(select(SettingChange).where(SettingChange.item_id == item.id, *same))


def _forget(s: Session, issue: Issue) -> None:
    mine = SettingChange.chapter_id == issue.chapter_id, SettingChange.quote == issue.quote
    for row in s.scalars(select(SettingChange).where(*mine, SettingChange.state == "", SettingChange.start.is_(None))):
        setting_changes.delete(s, row.id)


SETTLE = {OTHERWISE: ("照正文改了剧情", _follow_text), GONE: ("去掉了一处记录", _forget)}
