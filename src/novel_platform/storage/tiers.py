"""人物升档：写完一张卡以后提出来（suggest），作者点头就升（raise_tier），升完提醒他把这个人的细节补上。
提的和提醒的都是一条建议（issues），在待处理里和别的建议放一起。谁该升由整张卡的检查来看，那一次顺带问，不另花一次调用。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput
from novel_platform.storage import chapterstore, ids, issues, setting_changes, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Chapter, Character, StepChapter, StepUse
from novel_platform.storage.timeline import Timeline

RAISE, DETAILS = "该升档", "补细节"  # issues 里问题的种类
TIERS = ("工具人", "次要人物", "主要人物", "主角")  # 从轻到重
_CELLS = {"identity": "身份和经历", "manner": "办事方式", "stance": "立场", "last_resort": "底牌", "secret": "秘密"}


def _rank(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else -1


def suggest(s: Session, card_id: str, person_ref: str, tier: str, why: str) -> str | None:
    """这个人在这张卡里担的事，该升到 tier 了，why 是一句理由。不是往上升的、他忽略过的不提，返回 None。"""
    person = fields.target(s, person_ref)
    if _rank(tier) <= _rank(person.tier):
        return None
    text = f"{person.name}可以从{person.tier or '没定档'}升为{tier}：{why}"
    return issues.add(s, RAISE, text, card_id=card_id, about=[person_ref], weak=True, suggestion=tier)


def raise_tier(s: Session, issue_id: str) -> str | None:
    """作者点了头：从这张卡最后写完的那一章起升档（一章都没写就直接改），返回提醒补细节的那条建议；没什么要补的是 None。"""
    issue = issues.open_one(s, issue_id)
    if issue.kind != RAISE:
        raise InvalidInput("这不是升档的建议")
    ref, tier, why = issue.about[0], issue.suggestion, issue.text.partition("：")[2]
    done = select(Chapter.id).where(Chapter.card_id == issue.card_id, Chapter.status == chapterstore.DONE)
    last = s.scalars(done.order_by(Chapter.position.desc())).first()
    if last:
        setting_changes.add(s, ref, "tier", last, value=tier, why=why)
    else:
        setting_edit.edit(s, ref, {"tier": tier})
    issues.solve(s, issue_id)
    return _remind(s, issue.card_id, ref, tier)


def _remind(s: Session, card_id: str, ref: str, tier: str) -> str | None:
    person: Character = fields.target(s, ref)
    empty = [label for cell, label in _CELLS.items() if not getattr(person, cell)]
    if not empty:
        return None
    order = Timeline(s)
    used = select(StepChapter.chapter_id, StepUse.target).join(StepUse, StepUse.step_id == StepChapter.step_id)
    numbers = sorted({n for c, target in s.execute(used) if target == ref and (n := order.number(c))})
    where = f"，他在第 {'、'.join(map(str, numbers))} 章出过场" if numbers else ""
    text = f"{person.name}升为{tier}了，可以把细节补上{where}。还空着：{'、'.join(empty)}"
    return issues.add(s, DETAILS, text, card_id=card_id, about=[ids.make_ref(fields.PERSON, person.id)], weak=True)
