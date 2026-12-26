"""查出来的问题：程序的检查、审核 AI 都往这里记。作者有三种处理：解决、留作故事线、忽略。

同一件事忽略过、留作故事线了，就不再出现。“同一件事”是：同一处（哪一步、哪一章、哪张卡）、同一条检查、牵涉同样几样东西；
查的人说不出牵涉什么，就看那句话去掉标点空白是不是一样。步重推过是新的步，会重新查。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, lines
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Chapter, Issue, Step

OPEN, SOLVED, LINE, IGNORED = "open", "solved", "line", "ignored"
_TEXT_MAX = 2000


def add(
    s: Session,
    kind: str,
    text: str,
    *,
    card_id: str | None = None,
    step_id: str | None = None,
    chapter_id: str | None = None,
    about: list[str] = (),
    weak: bool = False,
    suggestion: str = "",
    quote: str = "",
) -> str | None:
    """记一个问题，返回它的 id。同一件事还开着就返回原来那条的；作者忽略过、留作故事线了的不记，返回 None。
    kind 是哪一条检查；about 是牵涉哪几样东西（引用），说得出就给，换个说法也认得出是同一件。
    给了步或章就不用给卡。weak 是没写错、只是写得不够好。"""
    text = checks.check_text(text, "问题", _TEXT_MAX)
    if not text:
        raise InvalidInput("要写明是什么问题")
    if step_id:
        card_id = s.scalar(select(Step.card_id).where(Step.id == step_id))
    elif chapter_id:
        card_id = s.scalar(select(Chapter.card_id).where(Chapter.id == chapter_id))
    if card_id is None and (step_id or chapter_id):
        raise NotFound("找不到出问题的那一步或那一章")
    place = {"card_id": card_id, "step_id": step_id, "chapter_id": chapter_id}
    issue = Issue(id=ids.new_id(s), kind=kind, text=text, about=sorted(set(about)), weak=weak, state=OPEN, **place)
    issue.suggestion = checks.check_text(suggestion, "建议", _TEXT_MAX)
    issue.quote, issue.created = checks.check_text(quote, "原句", _TEXT_MAX), stamp()
    for old in s.scalars(select(Issue).filter_by(kind=kind, **place).where(Issue.state != SOLVED)):
        if _same(old, issue):
            return old.id if old.state == OPEN else None
    s.add(issue)
    s.flush()
    return issue.id


def _same(one: Issue, other: Issue) -> bool:
    if one.about or other.about:
        return one.about == other.about
    return _bare(one.text) == _bare(other.text)


def _bare(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def unsolved(s: Session, card_id: str | None = None) -> list[dict]:
    """还没处理的，先查出来的在前；不给卡是全书的。"""
    rows = select(Issue).where(Issue.state == OPEN).order_by(Issue.created)
    if card_id is not None:
        rows = rows.where(Issue.card_id == card_id)
    cells = ("id", "card_id", "step_id", "chapter_id", "kind", "about", "weak", "text", "suggestion", "quote")
    return [{k: getattr(row, k) for k in cells} for row in s.scalars(rows)]


def open_one(s: Session, issue_id: str) -> Issue:
    """还没处理的这一个；处理过了、不在了就报错。"""
    issue = s.get(Issue, ids.check_id(issue_id, "问题"))
    if issue is None:
        raise NotFound("找不到这个问题")
    if issue.state != OPEN:
        raise InvalidInput("这个问题已经处理过了")
    return issue


def solve(s: Session, issue_id: str) -> None:
    """解决了。以后又查出来会再记。"""
    open_one(s, issue_id).state = SOLVED


def ignore(s: Session, issue_id: str) -> None:
    open_one(s, issue_id).state = IGNORED


def keep_as_line(s: Session, novel_id: str, issue_id: str, name: str) -> str:
    """留作故事线：线库里多一条候选（lines.CANDIDATE），作用就是这个问题那句话。返回线的 id。"""
    issue = open_one(s, issue_id)
    line = lines.new_line(s, novel_id, name, issue.text[: checks.TEXT_MAX], state=lines.CANDIDATE)
    issue.state, issue.line_id = LINE, line.id
    s.flush()
    return line.id
