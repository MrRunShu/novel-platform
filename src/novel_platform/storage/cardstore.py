"""故事卡自己的格子：卡纲、终点、控制台里作者填的几格、待采纳的状态、规划输入的指纹。
建卡、删卡、卡排在哪、属于哪一卷由 shelf 管；卡下面的章由 chapterstore 管。
对外一律是字典，不把 ORM 对象交给上层。
"""

import hashlib
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import checks, ids, mdsections, novels, proposals, volumestore
from novel_platform.storage.files import stamp
from novel_platform.storage.models import Card, Character
from novel_platform.storage.setting_fields import REJECTED

# 卡上的建议卡状态（库字段 pending）。AI 规划完的结果要摆给作者看一眼再算数，所以一张卡可以"待采纳"；
# 状态放在卡自己身上，列表、总览、聊天里的建议卡都从它现算，不靠聊天记录。
# ""         普通卡（作者建的，或已采纳／开始写／亲手改过）
# "new"      新建的 AI 卡，还没被作者认可
# "replan"   已有的卡被重新规划，规划前的样子存在 snapshot 里，等作者采纳
# "rejected" 被拒绝：软删除，所有列表和计数都不显示，撤销就是改回 "new"
PENDING_STATES = ("", "new", "replan", "rejected")
NO_PENDING, PENDING_NEW, PENDING_REPLAN, PENDING_REJECTED = PENDING_STATES
QUESTION_ANSWER_MAX = 2000
_MIN_NAME_CHARS = 2  # 1 个字的名字（如"休"）在正文里太容易误中（"休息"）


def check_card_id(card_id) -> None:
    ids.check_id(card_id, "故事卡")


def card_row(s: Session, card_id: str) -> Card:
    """返回 ORM 对象，只给要在同一个事务里接着改卡的 storage 兄弟模块用，不交给 storage 以外。"""
    check_card_id(card_id)
    row = s.get(Card, card_id)
    if row is None:
        raise NotFound("找不到这张故事卡")
    return row


def check_body(body) -> str:
    """卡纲：不能为空，返回去掉首尾空白的正文。"""
    if not isinstance(body, str) or not body.strip():
        raise InvalidInput("故事卡内容不能为空")
    return body.strip()


def card_dict(c: Card) -> dict:
    """一张卡对外的样子。volume_id 是它所在的卷，不属于任何卷是 None。"""
    return {
        "id": c.id,
        "volume_id": c.volume_id,
        "source": c.source,
        "created": c.created,
        "endpoint": c.endpoint,
        "pending": c.pending,
        "entered": c.entered,
        "ai_touched": c.ai_touched,
        "title": mdsections.card_title(c.body),
        "body": c.body,
        "preview": mdsections.core_preview(c.body),
        "core": mdsections.core_text(c.body),
        "story": mdsections.story_preview(c.body),
        "why": mdsections.section_text(c.body, mdsections.WHY_SECTION),
        "idea": c.idea,
        "people": list(c.people),
        "attached_lines": list(c.attached_lines),
        "questions": list(c.questions),  # touched 是后台标记，不出库
        "planned_inputs": c.planned_inputs,
        "planned_at": c.planned_at,
    }


def new_card_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def card_volume(root: Path, novel_id: str, card_id: str) -> str | None:
    """这张卡在哪一卷；不属于任何卷是 None。卡不存在 NotFound。"""
    with novels.session(root, novel_id) as s:
        return card_row(s, card_id).volume_id


def read_card(root: Path, novel_id: str, card_id: str) -> dict:
    with novels.session(root, novel_id) as s:
        return card_dict(card_row(s, card_id))


def _check_column(s: Session, volume_id: str | None) -> None:
    """一列要么是书下那一列（None），要么是一卷：卷不存在要报错，不当成"没有卡"。"""
    if volume_id is not None:
        volumestore.volume_row(s, volume_id)


def read_cards(root: Path, novel_id: str, volume_id: str | None) -> list[dict]:
    """一列里的卡，按先后：volume_id 是卷就是这一卷的卡，None 是不属于任何卷的卡。被拒绝的不在内。"""
    with novels.session(root, novel_id) as s:
        _check_column(s, volume_id)
        rows = s.scalars(
            select(Card).where(Card.volume_id == volume_id, Card.pending != PENDING_REJECTED).order_by(Card.position)
        )
        return [card_dict(c) for c in rows]


def latest_card(root: Path, novel_id: str, volume_id: str | None) -> dict | None:
    """这一列（同 read_cards）里正文最后被写的一张；没有卡返回 None。时间相同按 id 取大的，结果才稳定。"""
    with novels.session(root, novel_id) as s:
        _check_column(s, volume_id)
        card = s.scalars(
            select(Card)
            .where(Card.volume_id == volume_id, Card.pending != PENDING_REJECTED)
            .order_by(Card.updated_at.desc(), Card.id.desc())
            .limit(1)
        ).first()
        return card_dict(card) if card else None


def write_card(root: Path, novel_id: str, card_id: str, body: str, *, by_author: bool = False) -> None:
    """改卡纲；不动来源、创建日期。by_author 为真（作者亲手改）且"故事介绍"这一节确实变了，才记"作者改过"：
    重新规划不再覆盖它。"""
    body = check_body(body)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        story = mdsections.STORY_SECTION
        if by_author and mdsections.section_text(card.body, story) != mdsections.section_text(body, story):
            checks.touch(card, "story")
        card.body, card.updated_at = body, stamp()


def set_card_endpoint(root: Path, novel_id: str, card_id: str, text: str, *, by_author: bool = True) -> None:
    """卡的终点；空串表示清除。by_author 为假（AI 按批注改、撤销）时不记"作者改过"。"""
    text = checks.check_text(text, "终点", checks.TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        card.endpoint = text
        if by_author:
            checks.touch(card, "endpoint")


def accept_card(root: Path, novel_id: str, card_id: str) -> dict:
    """认可：把"待采纳"清成普通卡，返回最新的卡。已经是普通卡或被拒绝的不动（不报错）。
    清 pending 只有这里（经 Service.mark_accepted）；另外 cardplan.reject_card 还原 replan 卡时也会把 pending 清成
    普通卡，但那是"回到规划前"，不是认可。snapshot 只对 replan 有意义，认可后就没用了，一并清掉。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        if card.pending in (PENDING_NEW, PENDING_REPLAN):
            card.pending = NO_PENDING
            card.snapshot = None
        return card_dict(card)


def mark_entered(root: Path, novel_id: str, card_id: str) -> None:
    """作者进过这张卡的页面。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id).entered = True


# ---- 控制台：卡纲页上作者自己填的几格 ----


def _check_people(s: Session, value) -> list[str]:
    if not isinstance(value, list):
        raise InvalidInput("对应的人物必须是列表")
    out = []
    for person_id in value:
        ids.check_id(person_id, "人物")
        if s.get(Character, person_id) is None:
            raise NotFound("找不到对应的人物")
        if person_id not in out:
            out.append(person_id)
    return out


def _answer_questions(card: Card, answers) -> list[dict]:
    """answers 是 [{index, answer}]：index 是问题在 questions 里的序号（从 0 起），答案写在问题自己那一格。"""
    if not isinstance(answers, list):
        raise InvalidInput("答案必须是列表")
    questions = [dict(q) for q in card.questions]
    for item in answers:
        index = item.get("index") if isinstance(item, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(questions):
            raise InvalidInput(f"没有第 {index!r} 个问题（共 {len(questions)} 个，序号从 0 起）")
        questions[index]["a"] = checks.check_text(item.get("answer"), "答案", QUESTION_ANSWER_MAX)
    return questions


def set_card_console(root: Path, novel_id: str, card_id: str, fields: dict) -> None:
    """卡的控制台：{idea, people, attached_lines, answers} 里给了哪些就改哪些，都是作者亲手填的。一次全成功或全不改。"""
    unknown = set(fields) - {"idea", "people", "attached_lines", "answers"}
    if unknown:
        raise InvalidInput(f"卡的控制台没有这些格子：{', '.join(sorted(unknown))}")
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        if "people" in fields:
            card.people = _check_people(s, fields["people"])
        if "attached_lines" in fields:
            card.attached_lines = checks.check_line_ids(s, fields["attached_lines"])
        if "answers" in fields:
            card.questions = _answer_questions(card, fields["answers"])
        if "idea" in fields:
            checks.put_idea(card, fields["idea"])


def add_people_named_in(root: Path, novel_id: str, card_id: str, text: str) -> list[str]:
    """把名字在 text 里出现过的人物并进这张卡的 people，返回这次新加的人物名字。只加不减；
    不碰"作者改过"的标记，因为这是写章后的自动更新，不是作者亲手填的。同名的两个人物都算出场。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        have = set(card.people)
        rows = s.execute(
            select(Character.id, Character.name).where(Character.state != REJECTED).order_by(Character.created)
        ).all()
        found = [(pid, name) for pid, name in rows if len(name) >= _MIN_NAME_CHARS and name in text and pid not in have]
        if found:
            card.people = [*card.people, *(pid for pid, _ in found)]  # 重新赋值，JSON 列才会写回
        return [name for _, name in found]


# ---- 规划的输入 ----


def read_planning_inputs(root: Path, novel_id: str, card_id: str) -> dict:
    """规划的输入里存在库里、卡纲页上看得到的几格：{tone, idea, people, attached_lines, questions, rejected_lines}。
    tone 是卡所在的卷的基调，卡不属于任何卷是空串；后五项是卡上的。questions 是 [{q, a}]，
    rejected_lines 是作者拒绝过的新线 [{name, role}]：取同一列（同一卷，或都不属于任何卷）里所有卡记下的并集
    （同名只留一条，上限同 REJECTED_LINES_MAX、丢最早的）——作者拒绝的是"这条线不要"，不是"这张卡不要"。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id)
        return {
            "tone": card.volume.tone if card.volume else "",
            "idea": card.idea,
            "people": list(card.people),
            "attached_lines": list(card.attached_lines),
            "questions": list(card.questions),
            "rejected_lines": proposals.union_rejected_lines(s, card.volume_id),
        }


def planning_fingerprint(
    *, body: str, idea: str, questions: list[dict], attached_lines: list[str], people: list[str]
) -> str:
    """规划输入的指纹：卡纲正文、一句话想法、已回答的问题、挂的线、对应的人物，稳定序列化后取哈希。
    "故事介绍"一节不算：重新规划会自己改写它，算进去规划完马上就"对不上"。
    规划落库时记一份（cards.planned_inputs），读规划时和现在的输入再算一份比。"""
    material = {
        "body": " ".join(mdsections.without_section(body, mdsections.STORY_SECTION).split()),
        "idea": idea.strip(),
        "answered": [[q["q"], q["a"].strip()] for q in questions if q["a"].strip()],
        "lines": sorted(attached_lines),
        "people": sorted(people),
    }
    return hashlib.sha1(json.dumps(material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def card_fingerprint(card: dict) -> str:
    """read_card 取出的卡现在的规划输入指纹。"""
    return planning_fingerprint(
        body=card["body"],
        idea=card["idea"],
        questions=card["questions"],
        attached_lines=card["attached_lines"],
        people=card["people"],
    )
