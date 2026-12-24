import hashlib
import json
import logging
import re
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.skills.switches import switch_names
from novel_platform.storage import docs, ids, marks, novels, proposals, turns, units
from novel_platform.storage.files import now, read_text, write_text
from novel_platform.storage.files import stamp as _stamp
from novel_platform.storage.models import (
    Card,
    Chapter,
    Doc,
    Faction,
    Line,
    Person,
    SeenChapter,
    Unit,
    Volume,
)

# ---- 规划：卷、故事卡、章的记录在 book.db（卷纲、卡纲是字段），只有章的正文是 chapters/<章id>.md ----
# 对外一律是字典，不把 ORM 对象交给上层；顺序号 position 在同一事务里重排，保持 1..n 连续。

log = logging.getLogger(__name__)

POSITIONS = ("开头", "卷中部", "卷末尾")  # 卡的建议位置，库里的字段叫 slot；对外字典里仍叫 position
STATUSES = ("施工中", "已并入正文")  # 默认是第一个
# 只有 merge_card 能设成已并入；正文一变（_put_chapter、reset_to_planned、delete_chapter）、加待写章就退回施工中
WORKING, MERGED = STATUSES
SOURCES = ("self", "ai")  # 卡或章是作者自己写的、还是 AI 起草的；默认第一个
AUTHOR_SOURCE = SOURCES[0]  # 重新规划时，来源是它的章是作者亲手加的，必须沿用
# 卡上的建议卡状态（库字段 pending）。AI 规划完的结果要摆给作者看一眼再算数，所以一张卡可以"待采纳"；
# 状态放在卡自己身上，列表、总览、聊天里的建议卡都从它现算，不靠聊天记录。
# ""         普通卡（作者建的，或已采纳／开始写／亲手改过）
# "new"      新建的 AI 卡，还没被作者认可
# "replan"   已有的卡被重新规划，规划前的样子存在 snapshot 里，等作者采纳
# "rejected" 被拒绝：软删除，所有列表和计数都不显示，撤销就是改回 "new"
PENDING_STATES = ("", "new", "replan", "rejected")
NO_PENDING, PENDING_NEW, PENDING_REPLAN, PENDING_REJECTED = PENDING_STATES
CHAPTER_STATUSES = ("planned", "partial", "done")  # planned：有计划、没有正文文件；partial：流式写到一半存下来的半成品
PLANNED, PARTIAL, DONE = CHAPTER_STATUSES
WRITTEN = (PARTIAL, DONE)  # 有正文文件的章；读章默认只要这些，待写章要显式要
MIN_CHAPTERS, MAX_CHAPTERS = 2, 20  # 一张卡的章数范围
CHAPTER_SUMMARY_MAX = 150
TEXT_MAX = 500  # 本章任务、章末情形、卡的终点各自的字数上限
IDEA_MAX = 2000  # 作者对一张卡的想法，和聊天里"写这一章"的要求同一个上限
_VOLUME_NAME_MAX = 30
_PREVIEW_MAX = 120
_CHAPTERS_DIR = "chapters"


# ---- id 与对象的存在检查 ----


def check_volume_id(volume) -> None:
    """只查形状；卷在不在用 read_volume 查。"""
    ids.check_id(volume, "卷")


def check_card_id(card_id) -> None:
    ids.check_id(card_id, "故事卡")


def check_chapter_id(chapter_id) -> None:
    ids.check_id(chapter_id, "章")


def _volume(s: Session, volume: str) -> Volume:
    check_volume_id(volume)
    row = s.get(Volume, volume)
    if row is None:
        raise NotFound("找不到这一卷")
    return row


def volume_row(s: Session, volume: str) -> Volume:
    """同 card_row：ORM 对象，只给要在同一个事务里接着改卷的 storage 兄弟模块（outline_plan）用。"""
    return _volume(s, volume)


def card_row(s: Session, card_id: str, volume: str) -> Card:
    """卡必须在这一卷里：卡 id 全书唯一，但接口路径带着卷，对不上就是找不到。
    返回 ORM 对象，只给要在同一个事务里接着改卡的 storage 兄弟模块（cardplan）用，不交给 storage 以外。"""
    check_volume_id(volume)
    check_card_id(card_id)
    row = s.get(Card, card_id)
    if row is None or row.volume_id != volume:
        raise NotFound("找不到这张故事卡")
    return row


def chapter_row(s: Session, card_id: str, chapter_id: str) -> Chapter:
    """同 card_row：章必须属于这张卡。"""
    check_chapter_id(chapter_id)
    row = s.get(Chapter, chapter_id)
    if row is None or row.card_id != card_id:
        raise NotFound("找不到这一章")
    return row


def _renumber(rows: list) -> None:
    for position, row in enumerate(rows, 1):
        if row.position != position:
            row.position = position


def _today() -> str:
    return now()[:10]


# ---- 卷 ----


def _volume_dict(v: Volume) -> dict:
    return {"id": v.id, "name": v.name, "position": v.position}


def list_volumes(root: Path, novel_id: str) -> list[dict]:
    """[{id, name, position}]，position 从 1 起，界面用它算"第几卷"。"""
    with novels.session(root, novel_id) as s:
        return [_volume_dict(v) for v in s.scalars(select(Volume).order_by(Volume.position))]


def read_volume(root: Path, novel_id: str, volume: str) -> dict:
    """查卷在不在（形状不对 InvalidInput，不存在 NotFound），返回 {id, name, position}。"""
    with novels.session(root, novel_id) as s:
        return _volume_dict(_volume(s, volume))


def first_volume(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        row = s.scalars(select(Volume).order_by(Volume.position).limit(1)).first()
        if row is None:
            raise NotFound("找不到卷")
        return row.id


def create_volume(root: Path, novel_id: str) -> str:
    """建下一卷（排在最后）并返回卷 id。"""
    with novels.session(root, novel_id) as s:
        count = s.scalar(select(func.count()).select_from(Volume))
        row = Volume(id=ids.new_id(s), position=count + 1, created=_today())
        s.add(row)
        return row.id


VOLUME_STEPS = ("mainline", "outline")  # 卷页固定流程的步骤 id，按先后


def volume_steps_done(root: Path, novel_id: str, volume: str) -> list[str]:
    """这一卷卷页固定流程里做完或跳过的步骤 id。"""
    with novels.session(root, novel_id) as s:
        return list(_volume(s, volume).steps_done)


def mark_volume_step_done(root: Path, novel_id: str, volume: str, step_id: str) -> None:
    """记这一卷的某一步做完（跳过也算）；已记过不重复加。存下主线时由 beats.add_mainline 在同一事务里记。"""
    if step_id not in VOLUME_STEPS:
        raise InvalidInput(f"卷页没有这一步：{step_id!r}")
    with novels.session(root, novel_id) as s:
        row = _volume(s, volume)
        if step_id not in row.steps_done:
            row.steps_done = [*row.steps_done, step_id]  # JSON 列要整个换掉，原地 append 不会被发现


def read_volume_name(root: Path, novel_id: str, *, volume: str) -> str:
    return read_volume(root, novel_id, volume)["name"]


def set_volume_name(root: Path, novel_id: str, name: str, *, volume: str) -> None:
    """空串表示清除卷名。"""
    check_volume_id(volume)
    if not isinstance(name, str):
        raise InvalidInput("卷名必须是文字")
    name = name.strip()
    if "\n" in name or "\r" in name:
        raise InvalidInput("卷名不能换行")
    if len(name) > _VOLUME_NAME_MAX:
        raise InvalidInput(f"卷名最长 {_VOLUME_NAME_MAX} 字")
    with novels.session(root, novel_id) as s:
        _volume(s, volume).name = name


def read_planning_inputs(root: Path, novel_id: str, volume: str, card_id: str | None = None) -> dict:
    """规划的输入里存在库里、卡纲页上看得到的几格：{tone, idea, people, attached_lines, questions, rejected_lines}。
    tone 是卷的基调；后五项是卡上的（没给 card_id，即新建卡还没落库时，是空的）。questions 是 [{q, a}]，
    rejected_lines 是作者拒绝过的新线 [{name, role}]：取同一卷里所有卡记下的并集（同名只留一条，上限同 REJECTED_LINES_MAX、丢最早的）——
    作者拒绝的是"这条线不要"，不是"这张卡不要"，新建卡（没有 card_id）也该看到。"""
    with novels.session(root, novel_id) as s:
        out = {
            "tone": _volume(s, volume).tone,
            "idea": "",
            "people": [],
            "attached_lines": [],
            "questions": [],
            "rejected_lines": [],
        }
        if card_id is not None:
            card = card_row(s, card_id, volume)
            out.update(
                idea=card.idea,
                people=list(card.people),
                attached_lines=list(card.attached_lines),
                questions=list(card.questions),
            )
        out["rejected_lines"] = proposals.union_rejected_lines(s, volume)
        return out


def planning_fingerprint(
    *, body: str, idea: str, questions: list[dict], attached_lines: list[str], people: list[str]
) -> str:
    """规划输入的指纹：卡纲正文、一句话想法、已回答的问题、挂的线、对应的人物，稳定序列化后取哈希。
    "故事介绍"一节不算：重新规划会自己改写它，算进去规划完马上就"对不上"。
    规划落库时记一份（cards.planned_inputs），读规划时和现在的输入再算一份比。"""
    material = {
        "body": " ".join(without_section(body, STORY_SECTION).split()),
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


def read_outline(root: Path, novel_id: str, *, volume: str) -> str:
    with novels.session(root, novel_id) as s:
        return _volume(s, volume).outline


def write_outline(root: Path, novel_id: str, text: str, *, volume: str) -> None:
    if not isinstance(text, str) or not text.strip():
        raise InvalidInput("卷纲不能为空")
    with novels.session(root, novel_id) as s:
        _volume(s, volume).outline = text


def delete_outline(root: Path, novel_id: str, *, volume: str) -> None:
    """只用来撤销"第一次创建的卷纲"；本来就没有不算错。"""
    with novels.session(root, novel_id) as s:
        _volume(s, volume).outline = ""


# ---- 纯函数：卡正文的解析 ----


def card_title(body: str) -> str:
    """正文第一个非空行去掉行首 # 和空白。标题的约定只在这一处定义，模型提示和前端列表都用它，别处不要各写一份。"""
    for line in body.split("\n"):
        line = line.strip()
        if line:
            return line.lstrip("#").lstrip()
    return ""


def _squash(text: str, limit: int = _PREVIEW_MAX) -> str:
    """压成单行空白，超长截断。"""
    text = " ".join(text.split())
    return text[:limit] + "…" if len(text) > limit else text


def _split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """(第一个 ## 之前的文字, [(## 标题行, 这一节的正文)])。切节只在这一处，预览和取节、去节都用它。"""
    parts = re.split(r"^(## .*)$", text, flags=re.MULTILINE)
    return parts[0], list(zip(parts[1::2], parts[2::2]))


def _without_title(body: str) -> str:
    lines = body.strip().split("\n")
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _core_raw(text: str) -> str:
    """已去掉标题行的正文里"核心"的原文：第一个 ## 之前有文字就用它（没有 ## 时取第一段），
    否则用第一个 ## 小节的正文（所以卡纲的"核心"必须是第一节）。"""
    lead, sections = _split_sections(text)
    if not sections:
        return text.split("\n\n")[0]
    return lead if lead.strip() else sections[0][1]


def core_text(body: str) -> str:
    """ "核心"的完整内容压成单行、不截断（控制台显示和改写用）。"""
    return " ".join(_core_raw(_without_title(body)).split())


def core_preview(body: str) -> str:
    """故事卡和卷纲的"核心"一行（core_text 再截断）。卡列表、卡详情、卷纲接口都用它，别处不要再写一份。"""
    return _squash(_core_raw(_without_title(body)))


def with_core(body: str, new_core: str) -> str:
    """把卡纲"核心"换成 new_core，其余原样；new_core 压成单行，免得里面的空行或 ## 改变分节。"""
    if not (core := " ".join(new_core.split())):
        raise InvalidInput("核心不能为空")
    stripped = body.strip()
    title = stripped.split("\n", 1)[0] if stripped.startswith("# ") else ""
    text = _without_title(body)
    lead, sections = _split_sections(text)
    tail = "".join(h + t for h, t in sections)
    if not sections:
        rest = "\n\n".join([core, *text.split("\n\n")[1:]])
    elif lead.strip():
        rest = f"{core}\n\n{tail}"
    else:
        rest = f"{sections[0][0]}\n\n{core}\n\n" + "".join(h + t for h, t in sections[1:])
    return "\n\n".join(x for x in (title, rest.strip()) if x) + "\n"


STORY_SECTION, WHY_SECTION = "故事介绍", "为什么这样写"  # 卡纲里这两节的标题（提示词 chat_card.md 里写的同名）
_STORY_PREVIEW_MAX = 400  # 预览框最多四行，再长界面也只显示前四行


AI_SUGGESTED = "（✦ AI 建议）"  # 卷纲里 AI 自己补写的节，标题后面带这个后缀；程序按标题找节时先去掉它（前端渲染成小标）


def _heading_name(heading: str) -> str:
    """ "## 标题（✦ AI 建议）" 的标题名：去掉 ## 和 AI 建议的后缀。"""
    return heading[3:].strip().removesuffix(AI_SUGGESTED).strip()


def section_titles(body: str) -> list[str]:
    """卷纲、卡纲里各节的标题（去掉 ## 和"（✦ AI 建议）"），按出现顺序。"""
    return [_heading_name(h) for h, _ in _split_sections(_without_title(body))[1]]


def section_text(body: str, title: str) -> str:
    """卡纲、卷纲里名为 title 的那一节的正文（去首尾空白）；标题后带"（✦ AI 建议）"也算；没有这一节是空串。"""
    for heading, text in _split_sections(_without_title(body))[1]:
        if _heading_name(heading) == title:
            return text.strip()
    return ""


def idea_card_body(title: str, idea: str) -> str:
    """点子卡的卡纲：只有名字和"核心"一节（卡纲第一节），没有章、不要求终点。"""
    return f"# {title}\n\n## 核心\n\n{idea}" if idea else f"# {title}"


def story_preview(body: str) -> str:
    """ "故事介绍"节压成单行的预览；旧卡没有这一节是空串。"""
    return _squash(section_text(body, STORY_SECTION), _STORY_PREVIEW_MAX)


def without_section(body: str, title: str) -> str:
    """卡纲去掉名为 title 的那一节（连标题行）；没有这一节原样返回。展开页另有独立小块显示"为什么这样写"，
    正文里就不再重复它。"""
    lead, sections = _split_sections(body)
    kept = [(h, t) for h, t in sections if h[3:].strip() != title]
    if len(kept) == len(sections):
        return body
    return (lead + "".join(h + t for h, t in kept)).strip()


def with_section(body: str, title: str, text: str) -> str:
    """卡纲里名为 title 的那一节换成 text（与 without_section 对称）；没有这一节就追加在最后。"""
    lead, sections = _split_sections(body)
    text = text.strip()
    if not any(_heading_name(h) == title for h, _ in sections):
        return f"{body.rstrip()}\n\n## {title}\n\n{text}"
    swapped = ((h, f"\n\n{text}\n\n" if _heading_name(h) == title else t) for h, t in sections)
    return (lead + "".join(h + t for h, t in swapped)).strip()


# ---- 故事卡 ----


def _check_card_fields(card_id: str, position: str, body: str) -> str:
    """校验故事卡的各字段，返回去掉首尾空白的正文。"""
    check_card_id(card_id)
    if position != "" and position not in POSITIONS:
        raise InvalidInput(f"非法的位置: {position!r}")
    if not isinstance(body, str) or not body.strip():
        raise InvalidInput("故事卡内容不能为空")
    return body.strip()


def _card_dict(c: Card) -> dict:
    return {
        "id": c.id,
        "position": c.slot,
        "status": c.status,
        "was_merged": c.was_merged,
        "source": c.source,
        "created": c.created,
        "endpoint": c.endpoint,
        "pending": c.pending,
        "entered": c.entered,
        "ai_touched": c.ai_touched,
        "title": card_title(c.body),
        "body": c.body,
        "preview": core_preview(c.body),
        "core": core_text(c.body),
        "story": story_preview(c.body),
        "why": section_text(c.body, WHY_SECTION),
        "idea": c.idea,
        "people": list(c.people),
        "attached_lines": list(c.attached_lines),
        "questions": list(c.questions),  # touched 是后台标记，不出库
        "planned_inputs": c.planned_inputs,
        "planned_at": c.planned_at,
    }


_SLOT_RANK = {slot: n for n, slot in enumerate(POSITIONS)}


def _place_card(s: Session, volume: str, card: Card) -> None:
    """按位置分组插入：新卡（或改了位置的卡）排在同位置组（开头、卷中部、卷末尾、未指定）的末尾，
    列表顺序因此和"先按位置分组"的显示顺序一致；插完整卷重排序号。"""

    def rank(c: Card) -> int:
        return _SLOT_RANK.get(c.slot, len(POSITIONS))

    siblings = list(s.scalars(select(Card).where(Card.volume_id == volume, Card.id != card.id).order_by(Card.position)))
    at = max((i for i, c in enumerate(siblings) if rank(c) <= rank(card)), default=-1) + 1
    siblings.insert(at, card)
    _renumber(siblings)


def move_card_before(root: Path, novel_id: str, card_id: str, before_id: str, *, volume: str) -> None:
    """把卡挪到同卷另一张卡的正前面，建议位置随它，整卷重排序号。"""
    with novels.session(root, novel_id) as s:
        card, target = card_row(s, card_id, volume), card_row(s, before_id, volume)
        siblings = list(
            s.scalars(select(Card).where(Card.volume_id == volume, Card.id != card.id).order_by(Card.position))
        )
        card.slot = target.slot
        siblings.insert(siblings.index(target), card)
        _renumber(siblings)


def new_card_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def card_volume(root: Path, novel_id: str, card_id: str) -> str:
    """这张卡在哪一卷。引用里的卡只带卡 id，卷由库查出来。"""
    check_card_id(card_id)
    with novels.session(root, novel_id) as s:
        row = s.get(Card, card_id)
        if row is None:
            raise NotFound("找不到这张故事卡")
        return row.volume_id


def add_card(
    root: Path,
    novel_id: str,
    card_id: str,
    position: str,
    body: str,
    *,
    source: str = SOURCES[0],
    pending: str = NO_PENDING,
    volume: str,
) -> dict:
    body = _check_card_fields(card_id, position, body)
    if source not in SOURCES:
        raise InvalidInput(f"来源必须是 {' / '.join(SOURCES)}：{source!r}")
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        if s.get(Card, card_id) is not None:
            raise InvalidInput("这张故事卡已存在")
        card = Card(
            id=card_id,
            volume_id=volume,
            position=0,
            slot=position,
            source=source,
            pending=pending,
            created=_today(),
            body=body,
            updated_at=_stamp(),
        )
        s.add(card)
        _place_card(s, volume, card)
        return _card_dict(card)


def write_card(
    root: Path, novel_id: str, card_id: str, position: str, body: str, *, volume: str, by_author: bool = False
) -> None:
    """by_author 为真（作者亲手改）且"故事介绍"这一节确实变了，才记"作者改过"：重新规划不再覆盖它。"""
    body = _check_card_fields(card_id, position, body)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        if by_author and section_text(card.body, STORY_SECTION) != section_text(body, STORY_SECTION):
            touch(card, "story")
        card.body, card.updated_at = body, _stamp()  # 改内容不动状态、来源、创建日期；位置变了才换组
        if card.slot != position:
            card.slot = position
            _place_card(s, volume, card)


def check_mergeable(s: Session, card: Card) -> None:
    """能不能并入正文：卡有章，而且章全写完。并入检查和并入共用这一处。"""
    statuses = list(s.scalars(select(Chapter.status).where(Chapter.card_id == card.id)))
    if not statuses or any(status != DONE for status in statuses):
        raise InvalidInput("这张卡还有没写完的章，写完才能并入正文")


def merge_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> None:
    """把卡设成已并入正文（唯一的入口）。检查提示由 writing/merge.py 先给作者看，这里只挡没写完的卡。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        check_mergeable(s, card)
        card.status = MERGED
        card.was_merged = True


def check_text(value, label: str, limit: int) -> str:
    """计划里的文字格：必须是文字，去首尾空白，空串合法（表示还没填）。"""
    if not isinstance(value, str):
        raise InvalidInput(f"{label}必须是文字")
    value = value.strip()
    if len(value) > limit:
        raise InvalidInput(f"{label}最长 {limit} 字")
    return value


def touch(card: Card, cell: str) -> None:
    """记下作者亲手改过这一格，规划落笔时不再覆盖它（卡上记 idea、endpoint、story 三格）。"""
    if cell not in card.touched:
        card.touched = [*card.touched, cell]


def set_card_endpoint(
    root: Path, novel_id: str, card_id: str, text: str, *, volume: str, by_author: bool = True
) -> None:
    """卡的终点；空串表示清除。by_author 为假（AI 按批注改、撤销）时不记"作者改过"。"""
    text = check_text(text, "终点", TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        card.endpoint = text
        if by_author:
            touch(card, "endpoint")


def _put_idea(row, text, by_author: bool) -> None:
    """卡和卷的"我的想法"共用：空串表示清除；作者亲手改才记"改过"，规划不再覆盖。"""
    row.idea = check_text(text, "想法", IDEA_MAX)
    if by_author:
        touch(row, "idea")


def set_card_idea(root: Path, novel_id: str, card_id: str, text: str, *, volume: str, by_author: bool = True) -> None:
    with novels.session(root, novel_id) as s:
        _put_idea(card_row(s, card_id, volume), text, by_author)


# ---- 控制台：卡纲、卷纲页上作者自己填的几格 ----

QUESTION_ANSWER_MAX = 2000


def _check_line_ids(s: Session, value) -> list[str]:
    if not isinstance(value, list):
        raise InvalidInput("涉及的线必须是列表")
    out = []
    for line_id in value:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到涉及的线")
        if line_id not in out:
            out.append(line_id)
    return out


def _check_people(s: Session, value) -> list[str]:
    if not isinstance(value, list):
        raise InvalidInput("对应的人物必须是列表")
    out = []
    for person_id in value:
        ids.check_id(person_id, "人物")
        if s.get(Person, person_id) is None:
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
        questions[index]["a"] = check_text(item.get("answer"), "答案", QUESTION_ANSWER_MAX)
    return questions


def read_volume_console(root: Path, novel_id: str, volume: str) -> dict:
    """卷控制台里作者填的格子 {idea, tone, line_ids}（touched 是后台标记，不出库）。"""
    with novels.session(root, novel_id) as s:
        row = _volume(s, volume)
        return {"idea": row.idea, "tone": row.tone, "line_ids": list(row.line_ids)}


def set_volume_console(root: Path, novel_id: str, volume: str, fields: dict) -> None:
    """卷的控制台：{idea, tone, line_ids} 里给了哪些就改哪些。一次全成功或全不改。"""
    unknown = set(fields) - {"idea", "tone", "line_ids"}
    if unknown:
        raise InvalidInput(f"卷的控制台没有这些格子：{', '.join(sorted(unknown))}")
    with novels.session(root, novel_id) as s:
        row = _volume(s, volume)
        if "line_ids" in fields:
            row.line_ids = _check_line_ids(s, fields["line_ids"])
        if "tone" in fields:
            row.tone = check_text(fields["tone"], "基调", TEXT_MAX)
        if "idea" in fields:
            _put_idea(row, fields["idea"], True)


def set_card_console(root: Path, novel_id: str, card_id: str, fields: dict, *, volume: str) -> None:
    """卡的控制台：{idea, people, attached_lines, answers} 里给了哪些就改哪些，都是作者亲手填的。一次全成功或全不改。"""
    unknown = set(fields) - {"idea", "people", "attached_lines", "answers"}
    if unknown:
        raise InvalidInput(f"卡的控制台没有这些格子：{', '.join(sorted(unknown))}")
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        if "people" in fields:
            card.people = _check_people(s, fields["people"])
        if "attached_lines" in fields:
            card.attached_lines = _check_line_ids(s, fields["attached_lines"])
        if "answers" in fields:
            card.questions = _answer_questions(card, fields["answers"])
        if "idea" in fields:
            _put_idea(card, fields["idea"], True)


_MIN_NAME_CHARS = 2  # 1 个字的名字（如"休"）在正文里太容易误中（"休息"）


def add_people_named_in(root: Path, novel_id: str, card_id: str, text: str, *, volume: str) -> list[str]:
    """把名字在 text 里出现过的人物并进这张卡的 people，返回这次新加的人物名字。只加不减；
    不碰"作者改过"的标记，因为这是写章后的自动更新，不是作者亲手填的。同名的两个人物都算出场。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        have = set(card.people)
        rows = s.execute(select(Person.id, Person.name).order_by(Person.faction_id, Person.position)).all()
        found = [(pid, name) for pid, name in rows if len(name) >= _MIN_NAME_CHARS and name in text and pid not in have]
        if found:
            card.people = [*card.people, *(pid for pid, _ in found)]  # 重新赋值，JSON 列才会写回
        return [name for _, name in found]


def mark_entered(root: Path, novel_id: str, card_id: str, *, volume: str) -> None:
    """作者进过这张卡的页面。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).entered = True


def clear_ai_touched(root: Path, novel_id: str, card_id: str, *, volume: str) -> None:
    """作者看过了："✦ AI 刚改"的标记（这张卡和它所有章的）一起清掉。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        card.ai_touched = False
        for chapter in card.chapters:
            chapter.ai_touched = False


def mark_ai_touched(
    root: Path, novel_id: str, card_id: str, *, volume: str, chapter_ids: list[str] = (), card: bool = False
) -> None:
    """AI 刚改了这些章的计划格子（和/或这张卡的终点、人物状态格）：打上"✦ AI 刚改"，作者进聚焦页时清掉。"""
    with novels.session(root, novel_id) as s:
        row = card_row(s, card_id, volume)
        if card:
            row.ai_touched = True
        for chapter_id in chapter_ids:
            chapter_row(s, card_id, chapter_id).ai_touched = True


def unmark_ai_touched(
    root: Path, novel_id: str, card_id: str, *, volume: str, chapter_ids: list[str] = (), card: bool = False
) -> None:
    """mark_ai_touched 的反面，只清指定的这几处：撤销一次 AI 改动后，那几格回到改之前的样子，
    "✦ AI 刚改"就不该再挂着；同一张卡上别次改动留下的标记不能连带清掉。"""
    with novels.session(root, novel_id) as s:
        if card:
            card_row(s, card_id, volume).ai_touched = False
        for chapter_id in chapter_ids:
            chapter_row(s, card_id, chapter_id).ai_touched = False


def accept_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    """认可：把"待采纳"清成普通卡，返回最新的卡。已经是普通卡或被拒绝的不动（不报错）。
    清 pending 只有这里（经 Service.mark_accepted）；另外 cardplan.reject_card 还原 replan 卡时也会把 pending 清成
    普通卡，但那是"回到规划前"，不是认可。snapshot 只对 replan 有意义，认可后就没用了，一并清掉。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        if card.pending in (PENDING_NEW, PENDING_REPLAN):
            card.pending = NO_PENDING
            card.snapshot = None
        return _card_dict(card)


def read_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    with novels.session(root, novel_id) as s:
        return _card_dict(card_row(s, card_id, volume))


def _shown_cards(volume: str):
    """这一卷里列表和计数看得到的卡（不含被拒绝的），按顺序。"""
    return select(Card).where(Card.volume_id == volume, Card.pending != PENDING_REJECTED).order_by(Card.position)


def read_cards(root: Path, novel_id: str, *, volume: str) -> list[dict]:
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        return [_card_dict(c) for c in s.scalars(_shown_cards(volume))]


def latest_card(root: Path, novel_id: str, *, volume: str) -> dict | None:
    """正文最后被写的一张；没有卡返回 None。时间相同按 id 取大的，结果才稳定。"""
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        card = s.scalars(
            select(Card)
            .where(Card.volume_id == volume, Card.pending != PENDING_REJECTED)
            .order_by(Card.updated_at.desc(), Card.id.desc())
            .limit(1)
        ).first()
        return _card_dict(card) if card else None


def approved_cards_before(
    root: Path, novel_id: str, volume: str, *, card_id: str | None = None, slot: str = ""
) -> list[dict]:
    """排在某张卡前面的、已认可（pending 为空）的卡，同卷按顺序。card_id 给了就是这张已有的卡；
    卡还没落库（新建卡的规划）时按它"要放的位置"slot 算：落在同位置组末尾，和 _place_card 一致。"""
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        cards = list(s.scalars(_shown_cards(volume)))
        if card_id is not None:
            before = cards[: next((i for i, c in enumerate(cards) if c.id == card_id), len(cards))]
        else:
            rank = _SLOT_RANK.get(slot, len(POSITIONS))
            before = [c for c in cards if _SLOT_RANK.get(c.slot, len(POSITIONS)) <= rank]
        return [_card_dict(c) for c in before if c.pending == NO_PENDING]


def last_approved_card_before_volume(root: Path, novel_id: str, volume: str) -> dict | None:
    """前面各卷里最靠后的一张已认可的卡；规划本卷第一张卡时取它的终点。没有返回 None。"""
    with novels.session(root, novel_id) as s:
        position = _volume(s, volume).position
        card = s.scalars(
            select(Card)
            .join(Volume, Card.volume_id == Volume.id)
            .where(Volume.position < position, Card.pending == NO_PENDING)
            .order_by(Volume.position.desc(), Card.position.desc())
            .limit(1)
        ).first()
        return _card_dict(card) if card else None


def delete_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[str]:
    """连这张卡下的章一起删：章只属于这张卡，留下来没有任何入口能读到。库里的删除（卡、章、看过记录、
    卡和章的作者标记、卡和章上的待确认项和候选线）在一个事务里，提交之后才删章文件；文件删不掉只留孤儿文件，不影响数据。
    返回被删的章 id，给调用方清撤销仓库。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        chapter_ids = [c.id for c in card.chapters]
        marks.drop(s, [ids.make_ref("card", card_id), *(ids.make_ref("chapter", i) for i in chapter_ids)])
        proposals.drop_proposals(s, chapter_ids, card_id)
        proposals.drop_for_chapters(s, chapter_ids)
        proposals.drop_candidates(s, list(card.candidate_lines), owner_card_id=card_id)
        s.delete(card)
        s.flush()
        _renumber(list(s.scalars(select(Card).where(Card.volume_id == volume).order_by(Card.position))))
    _remove_chapter_files(root, novel_id, chapter_ids)
    return chapter_ids


# ---- 章：挂在故事卡下，id 全书唯一；"第几章"是它在卡里的顺序，算出来不存 ----


def _chapter_path(root: Path, novel_id: str, chapter_id: str) -> Path:
    check_chapter_id(chapter_id)
    return novels.novel_dir(root, novel_id) / _CHAPTERS_DIR / f"{chapter_id}.md"


_PLAN_FIELDS = (
    "task",
    "end_state",
    "needs",
    "withheld",
    "summary",
    "check",
    "ai_touched",
    "unit_id",
    "lines",
    "update_error",
    "switches",
    "tension",
)  # 章记录里随计划走的字段；bundle 太大，不在内


def _row_dict(c: Chapter) -> dict:
    return {"id": c.id, "status": c.status, "source": c.source, **{f: getattr(c, f) for f in _PLAN_FIELDS}}


def _chapter_rows(s: Session, card_id: str) -> list[dict]:
    return [
        _row_dict(c) for c in s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))
    ]


def _present(root: Path, novel_id: str, rows: list[dict]) -> list[dict]:
    """算数的章：待写章（没有文件是常态）和正文文件还在的章，"第几章"按它们排。
    写过的章记录有、文件没有（被手动删了、或刚登记还没写出文件）读取时跳过。"""
    return [r for r in rows if r["status"] == PLANNED or _chapter_path(root, novel_id, r["id"]).is_file()]


def _remove_chapter_files(root: Path, novel_id: str, chapter_ids: list[str]) -> None:
    for chapter_id in chapter_ids:
        path = _chapter_path(root, novel_id, chapter_id)
        for p in (path, path.with_name(path.name + ".bak")):
            if p == path:
                turns.record_file(root, novel_id, p, None)
            try:
                p.unlink(missing_ok=True)
            except OSError:
                log.warning("章文件没删掉，留作孤儿文件：%s", p, exc_info=True)


def new_chapter_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def _locate(root: Path, novel_id: str, chapter_id: str) -> tuple[str, str, list[dict], int]:
    """(卷, 卡, 这张卡正文还在的章, 这一章在其中的下标)。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        row = s.get(Chapter, chapter_id)
        if row is None:
            raise NotFound("找不到这一章")
        card_id, volume = row.card_id, row.card.volume_id
        rows = _chapter_rows(s, card_id)
    present = _present(root, novel_id, rows)
    for i, r in enumerate(present):
        if r["id"] == chapter_id:
            return volume, card_id, present, i
    raise NotFound("找不到这一章")


def find_chapter(root: Path, novel_id: str, chapter_id: str) -> tuple[str, str, int]:
    """(卷, 卡, 第几章)。引用里的章只带 id，卷和卡由库查出来。"""
    volume, card_id, _, i = _locate(root, novel_id, chapter_id)
    return volume, card_id, i + 1


def _one_line(title: str) -> str:
    return title.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")  # 标题只占一行


def chapter_text(title: str, body: str) -> str:
    """章文件（和 ref 里章的文本）的格式："# 标题"、空行、正文。状态在库里，不在文本里。"""
    return f"# {_one_line(title)}\n\n{body}"


def parse_chapter_text(text: str) -> tuple[str, str]:
    """chapter_text 的逆：(标题, 正文)。没有标题行就整篇当正文；开头的 --- 也只是正文。"""
    if not text.startswith("# "):  # 用户手改过，没有标题行：整个文件当正文
        return "", text
    first, _, rest = text.partition("\n")
    if rest.startswith("\n"):  # 标题后紧跟的那个空行不算正文
        rest = rest[1:]
    return first[2:], rest


def _chapter_dict(root: Path, novel_id: str, row: dict, position: int) -> dict:
    """partial 是前端和写章现在还在用的旧写法，等价于 status == PARTIAL。"""
    if row["status"] == PLANNED:
        title, body = "", ""
    else:
        title, body = parse_chapter_text(read_text(_chapter_path(root, novel_id, row["id"])))
    return {
        "id": row["id"],
        "position": position,
        "title": title,
        "body": body,
        "partial": row["status"] == PARTIAL,
        **{f: row[f] for f in ("status", *_PLAN_FIELDS)},
    }


def read_chapter(root: Path, novel_id: str, chapter_id: str) -> dict:
    """按 id 读一章：read_card_chapters 的一项再加 volume、card_id。"""
    volume, card_id, present, i = _locate(root, novel_id, chapter_id)
    return {**_chapter_dict(root, novel_id, present[i], i + 1), "volume": volume, "card_id": card_id}


def read_card_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> dict:
    """read_chapter，另外保证这一章属于 volume 下的 card_id：路由里的卡和章 id 是分开传的，不能让别的卡的章从这条路径读到或改到。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)  # 卡不存在、卡 id 不合法先于章报错
    try:
        chapter = read_chapter(root, novel_id, chapter_id)
    except ids.BadId:  # 路径里手敲一个旧章号（"1"）是"没有这一章"，不算请求格式错
        raise NotFound("找不到这一章") from None
    if (chapter["card_id"], chapter["volume"]) != (card_id, volume):
        raise NotFound("找不到这一章")
    return chapter


def _put_chapter(
    root: Path, novel_id: str, card_id: str, volume: str, chapter_id: str, text: str, status: str, source: str
) -> int:
    """登记章（没有就加在这张卡末尾，有就只改状态）并写正文文件，返回第几章。待写章第一次落笔时，来源改成写它的人。
    写章、续写、重写、自动存盘、手改、改章名、取消重写时还原旧稿都经过这里，所以卡在这里退回施工中。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).status = WORKING  # 正文变了，已并入的卡要再并一次
        row = s.get(Chapter, chapter_id)
        if row is None:
            count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
            s.add(
                Chapter(
                    id=chapter_id,
                    card_id=card_id,
                    position=count + 1,
                    status=status,
                    source=source,
                    created=_today(),
                    unit_id=units.unit_for_new_chapter(s, card_id),  # 没有计划直接写出来的章，和加一章同一条规则
                )
            )
        elif row.card_id != card_id:
            raise InvalidInput("这一章属于别的故事卡")
        else:
            if row.status == PLANNED:
                row.source = source
            row.status = status
        s.flush()
        rows = _chapter_rows(s, card_id)
    path = _chapter_path(root, novel_id, chapter_id)
    path.parent.mkdir(exist_ok=True)
    turns.record_file(root, novel_id, path, text)
    write_text(path, text)  # 先登记再写文件：登记后文件还没出现的那一瞬，读取方会跳过它
    return [r["id"] for r in _present(root, novel_id, rows)].index(chapter_id) + 1


def add_card_chapter(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    source: str = SOURCES[0],
    volume: str,
) -> dict:
    """给这张卡新增一章（写完的），内容是 "# 标题"、空行、正文，原样写入。"""
    if source not in SOURCES:
        raise InvalidInput(f"来源必须是 {' / '.join(SOURCES)}：{source!r}")
    title = _one_line(title)
    chapter_id = new_chapter_id(root, novel_id)
    position = _put_chapter(root, novel_id, card_id, volume, chapter_id, chapter_text(title, body), DONE, source)
    return {"id": chapter_id, "position": position, "title": title, "body": body}


def write_chapter_partial(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    chapter_id: str | None = None,
    volume: str,
) -> str:
    """把写到一半的章存成 partial，返回章 id。chapter_id 为 None 就新开一章（加在这张卡末尾），
    否则覆盖那一章（流式写作时反复存同一章；id 是新的就登记成新章）。"""
    if chapter_id is None:
        chapter_id = new_chapter_id(root, novel_id)
    _put_chapter(root, novel_id, card_id, volume, chapter_id, chapter_text(title, body), PARTIAL, "ai")
    return chapter_id


def backup_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> Path | None:
    """重写会把原章覆盖成半成品，原文只在内存里：覆盖前先存一份 <章id>.md.bak（章扫描只认 .md，看不到它），进程被杀也不丢原章。
    已经有 .bak 的话它是上次被杀时留下的、里面才是原章，不覆盖，返回 None（也就不归这次清理）。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        chapter_row(s, card_id, chapter_id)
    source = _chapter_path(root, novel_id, chapter_id)
    backup = source.with_name(source.name + ".bak")
    if backup.exists():
        return None
    write_text(backup, read_text(source))
    return backup


def restore_chapter(
    root: Path,
    novel_id: str,
    card_id: str,
    chapter_id: str,
    text: str,
    *,
    partial: bool,
    bundle: dict | None = None,
    update_error: str = "",
    volume: str,
) -> None:
    """把已有的一章原样恢复成 text（章文件的全文），状态回到 partial 或写完；丢弃写到一半的重写、续写用。
    写章组件快照也一起恢复成 bundle（开写时换了新的）；不给就是清空，所以调用方要把开写前读到的快照交回来。
    update_error 同理：开写时清掉了，原来有失败记录的要交回来，章页才仍能重试。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        row = chapter_row(s, card_id, chapter_id)
        source = row.source
        row.bundle = bundle
        row.update_error = update_error
    _put_chapter(root, novel_id, card_id, volume, chapter_id, text, PARTIAL if partial else DONE, source)


def finish_chapter(
    root: Path, novel_id: str, card_id: str, chapter_id: str, title: str, body: str, *, volume: str
) -> None:
    """把已有的一章整章覆盖成写完的章（去掉 partial）。写完一章和手改一章是同一个动作，所以只此一个函数。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        source = chapter_row(s, card_id, chapter_id).source
    if not _chapter_path(root, novel_id, chapter_id).is_file():
        raise NotFound("找不到这一章")
    _put_chapter(root, novel_id, card_id, volume, chapter_id, chapter_text(title, body), DONE, source)


def delete_chapter(root: Path, novel_id: str, volume: str, card_id: str, chapter_id: str) -> None:
    """删库里的这一章（后面的章自动前移，它们的 id 不变；看过记录由外键级联清，作者标记、这一章的待确认项在同一事务里清），
    提交后删正文文件（连 .bak）。撤销仓库归调用方清。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).status = WORKING  # 正文少了一章，已并入的卡要再并一次
        row = chapter_row(s, card_id, chapter_id)
        proposals.drop_proposals(s, [chapter_id])  # 先清：章一删外键就把记录的归属置空，按章就找不到了
        proposals.drop_for_chapters(s, [chapter_id])
        s.delete(row)
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.flush()
        _renumber(list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))))
        units.drop_empty_units(s, card_id)  # 同一事务：章没了、空单元也没了，不会留下半截
    _remove_chapter_files(root, novel_id, [chapter_id])


def check_chapter_count(count: int, *, floor: int = MIN_CHAPTERS) -> None:
    """章数范围的唯一检查：规划落笔、解析模型的规划、加一章都调它（加一章只管上限，floor 传 1）。"""
    if count > MAX_CHAPTERS:
        raise InvalidInput(f"一张卡最多 {MAX_CHAPTERS} 章")
    if count < floor:
        raise InvalidInput(f"一张卡至少 {MIN_CHAPTERS} 章")


def add_planned_chapter(root: Path, novel_id: str, card_id: str, *, volume: str, task: str = "") -> dict:
    """在这张卡末尾加一个待写章（没有正文文件）。章数数的是卡里全部章记录。
    终点只存在卡上，最后一章的章末就是它；所以原来的最后一章不再是最后一章时，把此刻的终点留成它自己的章末情形（终点空着就不动它），
    新章成为最后一章、沿用终点。卡有了没写的章，已并入正文的卡自动回到施工中。"""
    task = check_text(task, "本章任务", TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
        check_chapter_count(count + 1, floor=1)
        if count and card.endpoint:  # 终点还空着时，原最后一章自己的章末情形不动，免得盖掉
            s.execute(
                update(Chapter)
                .where(Chapter.card_id == card_id, Chapter.position == count)
                .values(end_state=card.endpoint)
            )
        card.status = WORKING
        row = Chapter(
            id=ids.new_id(s),
            card_id=card_id,
            position=count + 1,
            status=PLANNED,
            created=_today(),
            task=task,
            unit_id=units.unit_for_new_chapter(s, card_id),
        )
        s.add(row)
        s.flush()
        return _chapter_dict(root, novel_id, _row_dict(row), row.position)


NEED_MODELS = {docs.DOC: Doc, docs.FACTION: Faction, docs.PERSON: Person}  # 章可以点名要的设定种类


def _check_needs(s: Session, value) -> list[str]:
    """需要的设定：ref 形状对、库里存在（设定里的一项还在设定正文里）、种类限设定/派系/人物；重复的去掉。"""
    if not isinstance(value, list):
        raise InvalidInput("需要的设定必须是列表")
    out = []
    for ref in value:
        kind, obj_id, item = docs.parse_need(ref)
        ids.check_id(obj_id, docs.LABELS[kind])
        row = s.get(NEED_MODELS[kind], obj_id)
        if row is None:
            raise NotFound(f"找不到需要的{docs.LABELS[kind]}")
        if item is not None and not docs.item_exists(row.content, item):
            raise NotFound(f"找不到需要的设定项：{item}")
        if ref not in out:
            out.append(ref)
    return out


def _check_withheld(_s: Session, value) -> list[dict]:
    if not isinstance(value, list):
        raise InvalidInput("不发的东西必须是列表")
    out = []
    for item in value:
        ok = isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()
        ok = ok and isinstance(item.get("type"), str) and isinstance(item.get("keywords"), list)
        if not ok or not all(isinstance(k, str) for k in item["keywords"]):
            raise InvalidInput("不发的东西每一项要有 name、type 和 keywords（文字列表）")
        keywords = [k.strip() for k in item["keywords"]]
        out.append({"name": item["name"].strip(), "type": item["type"], "keywords": keywords})
    return out


def _check_unit(s: Session, value) -> str | None:
    """所属单元：必须是库里已有的单元（规划落笔时先建单元再建章），或 None。"""
    if value is None:
        return None
    ids.check_id(value, "单元")
    if s.get(Unit, value) is None:
        raise NotFound("找不到这个单元")
    return value


def _check_lines(s: Session, value) -> list[dict]:
    """这一章涉及的线 [{line_id, note, closes_line}]：线要存在，一条线只出现一次；closes_line（这一章计划收了这条线）
    可以不给，不给是假，给了必须是布尔。存的时候总写出 closes_line。"""
    if not isinstance(value, list):
        raise InvalidInput("涉及的线必须是列表")
    out = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("line_id"), str):
            raise InvalidInput("涉及的线每一项要有 line_id 和说明 note")
        ids.check_id(item["line_id"], "线")
        if s.get(Line, item["line_id"]) is None:
            raise NotFound("找不到涉及的线")
        if any(o["line_id"] == item["line_id"] for o in out):
            raise InvalidInput("同一条线在一章里只能写一次")
        closes_line = item.get("closes_line", False)
        if not isinstance(closes_line, bool):
            raise InvalidInput(f"涉及的线的 closes_line 只能是 true 或 false：{closes_line!r}")
        out.append(
            {
                "line_id": item["line_id"],
                "note": check_text(item.get("note", ""), "线的说明", TEXT_MAX),
                "closes_line": closes_line,
            }
        )
    return out


def _check_json(label: str):
    def check(_s: Session, value) -> dict | None:
        if value is not None and not isinstance(value, dict):
            raise InvalidInput(f"{label}必须是字典或 None")
        return value

    return check


def _check_text(label: str, limit: int):
    return lambda _s, value: check_text(value, label, limit)


UPDATE_ERROR_MAX = 200
SWITCHES_MAX = 8


def _check_switches(_s: Session, value) -> list[str]:
    """这一章的"有什么戏"：名字必须在开关名单里；重复的去掉，最多 8 个。"""
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise InvalidInput("这一章有什么戏必须是名字列表")
    allowed = switch_names()
    unknown = [v for v in value if v not in allowed]
    if unknown:
        raise InvalidInput(f"不在开关名单里的戏：{'、'.join(unknown)}")
    unique = list(dict.fromkeys(value))
    if len(unique) > SWITCHES_MAX:
        raise InvalidInput(f"一章最多勾选 {SWITCHES_MAX} 种戏")
    return unique


TENSION_MAX = 5


def _check_tension(_s: Session, value) -> int:
    """张力分：0（没填）到 5 的整数。bool 是 int 的子类，要单独排除，否则 True 会被存成 1。"""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= TENSION_MAX:
        raise InvalidInput(f"张力分必须是 0 到 {TENSION_MAX} 的整数（0 表示没填）：{value!r}")
    return value


# 章记录里能改的字段 -> 校验并规整的函数（边界校验只在这里做一次）；改字段名单只动这张表
_CHAPTER_FIELDS = {
    "task": _check_text("本章任务", TEXT_MAX),
    "end_state": _check_text("章末情形", TEXT_MAX),
    "needs": _check_needs,
    "withheld": _check_withheld,
    "summary": _check_text("章摘要", CHAPTER_SUMMARY_MAX),
    "check": _check_json("检测结果"),
    "bundle": _check_json("写章组件快照"),
    "unit_id": _check_unit,
    "lines": _check_lines,
    "update_error": _check_text("更新失败原因", UPDATE_ERROR_MAX),
    "switches": _check_switches,
    "tension": _check_tension,
}
# 写完的章不能再改这些：改了也不会重写，容易误导；摘要、检测结果、快照是写完之后才产生的，仍要能存
_LOCKED_WHEN_DONE = ("task", "end_state", "needs", "withheld")


def checked_chapter_fields(s: Session, fields: dict) -> dict:
    """章字段的入口校验：键必须在 _CHAPTER_FIELDS 里，返回规整后的值。改已有的章（update_chapter）和
    规划落笔建章（cardplan.replace_plan）共用，校验只此一份。"""
    unknown = set(fields) - set(_CHAPTER_FIELDS)
    if unknown:
        raise InvalidInput(f"章没有这些字段可改：{', '.join(sorted(unknown))}")
    return {name: _CHAPTER_FIELDS[name](s, value) for name, value in fields.items()}


def apply_chapter_fields(s: Session, card_id: str, chapter_id: str, fields: dict, *, volume: str) -> Chapter:
    """update_chapter 在调用方事务里的版本：伏笔和章字段要在同一个事务里改（seeds.update_chapter_plan）。"""
    card_row(s, card_id, volume)
    row = chapter_row(s, card_id, chapter_id)
    if row.status == DONE and any(f in _LOCKED_WHEN_DONE for f in fields):
        raise InvalidInput("这一章已经写完，本章任务、章末情形、需要的设定和不发的东西不能再改，只能改摘要")
    for name, value in checked_chapter_fields(s, fields).items():
        setattr(row, name, value)
    return row


def update_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, fields: dict, *, volume: str) -> None:
    """改章记录的计划、摘要、检测结果、快照字段，一次全成功或全不改。"""
    with novels.session(root, novel_id) as s:
        apply_chapter_fields(s, card_id, chapter_id, fields, volume=volume)


def read_bundle(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> dict | None:
    """开写时存下的写章组件快照；没有（待写章、旧章）是 None。快照整份很大，所以不在 read_card_chapters 里。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        return chapter_row(s, card_id, chapter_id).bundle


def reset_to_planned(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> None:
    """让一章回到"待写"：删正文文件和 .bak、作者标记、看过记录，清摘要、检测结果、快照，保留计划字段。
    丢弃新写的章、撤销 AI 写章用；这样不会把作者填好的计划一起删掉。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).status = WORKING  # 这一章的正文没了，已并入的卡要再并一次
        row = chapter_row(s, card_id, chapter_id)
        row.status, row.summary, row.check, row.bundle, row.update_error = PLANNED, "", None, None, ""
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.execute(delete(SeenChapter).where(SeenChapter.chapter_id == chapter_id))
    _remove_chapter_files(root, novel_id, [chapter_id])


def next_to_write(chapters: list[dict]) -> dict | None:
    """下一个要写的章：第一个还没写完（待写或写到一半）的章。chapters 要含待写章、按先后，每项有 status；
    写章入口和"有没有章可写"的提示共用这一处定义。"""
    return next((c for c in chapters if c["status"] != DONE), None)


def chapter_sources(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict[str, str]:
    """这张卡下各章的来源 {章 id: self / ai}。来源不在 read_card_chapters 的结果里（那份是接口的返回值，多一项会被前端当成新字段）。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        return dict(s.execute(select(Chapter.id, Chapter.source).where(Chapter.card_id == card_id)).all())


def chapter_index(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[dict]:
    """这张卡下算数的章 [{id, status}]（含待写章），顺序和 read_card_chapters 一致，但不读正文：总览和书架对每张卡都要数章，不该为此读全部正文。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        rows = _chapter_rows(s, card_id)
    return [{"id": r["id"], "status": r["status"]} for r in _present(root, novel_id, rows)]


def done_summaries(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[str]:
    """这张卡里写完的章的摘要，按先后，空摘要的章跳过；只读库里的记录，不读章正文文件（各卡"前面概要"对每张卡都要取）。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        rows = _chapter_rows(s, card_id)
    return [r["summary"] for r in _present(root, novel_id, rows) if r["status"] == DONE and r["summary"].strip()]


def read_card_chapters(
    root: Path,
    novel_id: str,
    card_id: str,
    *,
    statuses: tuple[str, ...] = WRITTEN,
    before_id: str | None = None,
    volume: str,
) -> list[dict]:
    """这张卡下的章，按先后；每项 {id, position(1 起), title, body, partial, status, 计划字段}，position 是真实位置
    （过滤掉别的状态也不变）。statuses 默认只要有正文的章：写章取前文、看过记录这些调用方不会误拿到空的待写章；
    章列表要显示待写章就把 PLANNED 也传进来。
    before_id 只要在这一章之前的章（重写某章只带前文）。卡不存在要报错，免得和"还没有章"分不清。"""
    if before_id is not None:
        check_chapter_id(before_id)
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        rows = _chapter_rows(s, card_id)
    present = _present(root, novel_id, rows)
    end = len(present)
    if before_id is not None:
        end = next((i for i, r in enumerate(present) if r["id"] == before_id), None)
        if end is None:
            raise NotFound("找不到这一章")
    return [_chapter_dict(root, novel_id, r, i + 1) for i, r in enumerate(present[:end]) if r["status"] in statuses]
