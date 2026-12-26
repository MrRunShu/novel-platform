"""一章、一张卡名下待确认的东西（模型提出、等作者确认）：列出来，和重写、删掉时的清理。全部收 Session、只依赖 models，
删章（chapterstore）、删卡（shelf）和重写（write_chapter）才能在自己的事务里调。
"""

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from novel_platform.storage import setting_fields as fields
from novel_platform.storage import setting_text
from novel_platform.storage.models import (
    Chapter,
    Character,
    Entry,
    Line,
    PersonItem,
    Seed,
    SettingChange,
    Step,
    StepChapter,
)

PENDING = "pending"  # 线、设定的变化共用：模型提出、等作者确认


def cards_of_lines(s: Session) -> dict[str, str]:
    """{待确认的线: 哪张卡带出来的}：它的步在哪张卡，还没有步的看说好用在哪张卡。"""
    out = {}
    for line_id, used_in in s.execute(select(Line.id, Line.used_in).where(Line.state == PENDING)):
        kind, _, card_id = used_in.partition(":")
        out |= {line_id: card_id} if kind == "card" else {}
    mine = select(Step.line_id, Step.card_id).join(Line, Line.id == Step.line_id).where(Line.state == PENDING)
    return out | dict(s.execute(mine).all())


def drop_for_chapters(s: Session, chapter_ids: list[str]) -> None:
    """这些章要被删掉：打算埋在这里、还没埋的伏笔（planted 为假）跟着删；已经埋下的留着（章没了只是失去位置）；
    计划在这些章收的伏笔，把"计划在哪章收"置空。要在删章之前调：章一删外键就把 chapter_id 置空，按章就找不到了。"""
    if not chapter_ids:
        return
    s.execute(delete(Seed).where(Seed.chapter_id.in_(chapter_ids), Seed.planted.is_(False)))
    s.execute(update(Seed).where(Seed.close_chapter_id.in_(chapter_ids)).values(close_chapter_id=None))


def _pending_in_scope(
    s: Session, chapter_ids: list[str], card_id: str | None
) -> tuple[list[Line], list[SettingChange], list[Entry | Character]]:
    """这些章（和这张卡）名下待确认的东西：(线, 设定的变化, 正文里新出现的人和设定)。
    清理（drop_proposals）、数条数（pending_counts）和列明细（pending_items）共用这一个选取条件，几处才不会对不上。"""
    change_scope = SettingChange.chapter_id.in_(chapter_ids)
    in_chapters = select(StepChapter.step_id).where(StepChapter.chapter_id.in_(chapter_ids))
    line_scope = Line.id.in_(select(Step.line_id).where(Step.id.in_(in_chapters)))
    if card_id is not None:
        in_card = select(Chapter.id).where(Chapter.card_id == card_id)
        change_scope = or_(change_scope, SettingChange.chapter_id.in_(in_card))
        line_scope = Line.id.in_([i for i, home in cards_of_lines(s).items() if home == card_id])
    lines = list(s.scalars(select(Line).where(line_scope, Line.state == PENDING).order_by(Line.serial)))
    waiting = select(SettingChange).where(change_scope, SettingChange.state == PENDING)
    changes = list(s.scalars(waiting.order_by(SettingChange.created)))
    born = select(SettingChange.person_id, SettingChange.entry_id).where(
        change_scope, SettingChange.field == fields.BORN
    )
    here = {obj_id for pair in s.execute(born) for obj_id in pair}
    arrived = [
        row
        for model in (Character, Entry)
        for row in s.scalars(select(model).where(model.state == PENDING, model.from_step == "").order_by(model.created))
        if row.id in here and row.prev is None
    ]
    return lines, changes, arrived


def pending_items(s: Session, chapter_ids: list[str], card_id: str | None = None) -> list[dict]:
    """_pending_in_scope 选出的东西，列成给界面的明细（采纳、拒绝都只需要 id，走 /pending）：
    {id, kind: line | setting, name, tag, text, note}。
      line     新线：name 线名，text 它最终要到哪里；
      setting  设定的变化：name「人物 · 哪一样」，tag 哪一栏，text 变成什么，note 为什么；
               正文里新出现的：name 名字，tag「新人物」「新设定」，text 一句话，note 人物是档位。"""
    lines, changes, arrived = _pending_in_scope(s, chapter_ids, card_id)
    items = [{"id": x.id, "kind": "line", "name": x.name, "tag": "", "text": x.role, "note": ""} for x in lines]
    items += [
        {"id": c.id, "kind": "setting", **dict(zip(("name", "tag", "text"), setting_text.told(s, c))), "note": c.why}
        for c in changes
    ]
    items += [
        {
            "id": x.id,
            "kind": "setting",
            "name": x.name,
            "tag": "新人物" if isinstance(x, Character) else "新设定",
            "text": x.intro,
            "note": getattr(x, "tier", ""),
        }
        for x in arrived
    ]
    return items


def pending_counts(s: Session, card_id: str) -> dict:
    """这张卡名下待作者确认的 {settings, lines} 各几条。"""
    kinds = [item["kind"] for item in pending_items(s, [], card_id)]
    return {"settings": kinds.count("setting"), "lines": kinds.count("line")}


def drop_proposals(
    s: Session, chapter_ids: list[str], card_id: str | None = None, *, clear_positions: bool = False, redo: bool = False
) -> None:
    """这些章要重写、回到待写或被删（给了 card_id 是整张卡要删）：模型对它们提出的待确认东西清掉——待确认的设定变化和
    因此一次变化都没有了的那一项、这些章里新出现的人和设定。新线跟着步走，不在这里清（删卡见 deduction.let_go）。
    只动这些章、这张卡涉及的。redo（重新更新）时，没问作者就收下的变化也清掉；clear_positions（重写、回到待写）时也清，
    并且清空作者点过头的那些的原文位置：只对旧正文有意义。调用时章、卡还在库里（删之前调）。"""
    _, changes, arrived = _pending_in_scope(s, chapter_ids, card_id)
    if clear_positions or redo:
        mine = SettingChange.chapter_id.in_(chapter_ids), SettingChange.auto, SettingChange.field != fields.BORN
        changes += s.scalars(select(SettingChange).where(*mine))
    if clear_positions:
        s.execute(update(SettingChange).where(SettingChange.chapter_id.in_(chapter_ids)).values(start=None, end=None))
    item_ids = [c.item_id for c in changes if c.item_id]
    for row in [*changes, *arrived]:
        s.delete(row)
    s.flush()
    with_change = select(SettingChange.item_id).where(SettingChange.item_id.is_not(None))
    s.execute(delete(PersonItem).where(PersonItem.id.in_(item_ids), PersonItem.id.not_in(with_change)))
