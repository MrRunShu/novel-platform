"""章：挂在故事卡下，id 全书唯一。章的记录在 book.db，正文在 chapters/<章id>.md。
章名以记录里的为准，正文文件的第一行跟着它写。position 是章在卡里的顺序，只在这里改；全书"第几章"由 timeline 算。
对外一律是字典，不把 ORM 对象交给上层。
"""

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, checks, ids, marks, mdsections, novels, proposals, reworks
from novel_platform.storage.checks import TEXT_MAX, check_text
from novel_platform.storage.files import today
from novel_platform.storage.filewrites import BookFiles, FileWrites
from novel_platform.storage.models import Chapter

CHAPTER_STATUSES = ("planned", "partial", "done")  # planned：有计划、没有正文文件；partial：流式写到一半存下来的半成品
PLANNED, PARTIAL, DONE = CHAPTER_STATUSES
WRITTEN = (PARTIAL, DONE)  # 有正文文件的章；读章默认只要这些，待写章要显式要
STORY_MAX = 2000
TITLE_MAX = 60
CHAPTER_SUMMARY_MAX = 150
_CHAPTERS_DIR = "chapters"


def check_chapter_id(chapter_id) -> None:
    ids.check_id(chapter_id, "章")


def chapter_row(s: Session, card_id: str, chapter_id: str) -> Chapter:
    """章必须属于这张卡：路由里的卡和章 id 是分开传的，不能让别的卡的章从这条路径读到或改到。
    返回 ORM 对象，只给要在同一个事务里接着改的 storage 兄弟模块用。"""
    check_chapter_id(chapter_id)
    row = s.get(Chapter, chapter_id)
    if row is None or row.card_id != card_id:
        raise NotFound("找不到这一章")
    return row


def renumber(rows: list) -> None:
    """按给的先后把 position 排成 1..n。章在这里用；卷和卡的由 shelf 调（只有它能排它们）。"""
    for position, row in enumerate(rows, 1):
        if row.position != position:
            row.position = position


def _file_name(chapter_id: str) -> str:
    """章正文文件相对书目录的路径。"""
    check_chapter_id(chapter_id)
    return f"{_CHAPTERS_DIR}/{chapter_id}.md"


# 章记录里随章一起读出来的格子；bundle、work 太大，不在内
_FIELDS = (
    "status",
    "title",
    "story",
    "end_state",
    "story_synced",
    "out_of_date",
    "summary",
    "update_error",
)


def _row_dict(c: Chapter) -> dict:
    return {"id": c.id, **{f: getattr(c, f) for f in _FIELDS}}


def _chapter_rows(s: Session, card_id: str) -> list[dict]:
    return [
        _row_dict(c) for c in s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))
    ]


def _present(files: BookFiles, rows: list[dict]) -> list[dict]:
    """算数的章：待写章（没有文件是常态）和正文文件还在的章，"第几章"按它们排。
    写过的章记录有、文件没有（被手动删了、或刚登记还没写出文件）读取时跳过。"""
    return [r for r in rows if r["status"] == PLANNED or files.exists(_file_name(r["id"]))]


def chapter_files(root: Path, novel_id: str) -> list[Path]:
    """这本书全部章的正文文件。"""
    return list((novels.novel_dir(root, novel_id) / _CHAPTERS_DIR).glob("*.md"))


def drop_chapter_files(files: FileWrites, chapter_ids: list[str]) -> None:
    for chapter_id in chapter_ids:
        files.drop(_file_name(chapter_id))


def read_chapter(root: Path, novel_id: str, chapter_id: str) -> dict:
    """按 id 读一章：read_card_chapters 的一项再加 card_id。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        row = s.get(Chapter, chapter_id)
        if row is None:
            raise NotFound("找不到这一章")
        card_id = row.card_id
        rows = _chapter_rows(s, card_id)
    files = novels.files(root, novel_id)
    for position, r in enumerate(_present(files, rows), 1):
        if r["id"] == chapter_id:
            return {**_chapter_dict(files, r, position), "card_id": card_id}
    raise NotFound("找不到这一章")


def _chapter_dict(files: BookFiles, row: dict, position: int) -> dict:
    body = ""
    if row["status"] != PLANNED:
        _, body = mdsections.parse_chapter_text(files.read(_file_name(row["id"])) or "")
    return {**row, "position": position, "body": body}


def read_card_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict:
    """read_chapter，另外保证这一章属于 card_id：路由里的卡和章 id 是分开传的，不能让别的卡的章从这条路径读到或改到。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)  # 卡不存在、卡 id 不合法先于章报错
    try:
        chapter = read_chapter(root, novel_id, chapter_id)
    except ids.BadId:  # 路径里手敲一个旧章号（"1"）是"没有这一章"，不算请求格式错
        raise NotFound("找不到这一章") from None
    if chapter["card_id"] != card_id:
        raise NotFound("找不到这一章")
    return chapter


def _put_chapter(
    root: Path, novel_id: str, card_id: str, chapter_id: str, title: str, body: str, status: str, source: str
) -> int:
    """登记章（没有就加在这张卡末尾，有就只改状态）并写正文文件，返回第几章。待写章第一次落笔时，来源改成写它的人。
    title 空着就留着原来的章名。写章、续写、重写、自动存盘、手改都经过这里。"""
    check_chapter_id(chapter_id)
    with novels.session_with_files(root, novel_id) as (s, files):
        cardstore.card_row(s, card_id)
        row = s.get(Chapter, chapter_id)
        if row is None:
            row = _add_row(s, card_id, chapter_id, status=status, source=source)
        elif row.card_id != card_id:
            raise InvalidInput("这一章属于别的故事卡")
        elif row.status == PLANNED:
            row.source = source
        row.status, row.title = status, mdsections.one_line(title) or row.title
        s.flush()
        rows = _chapter_rows(s, card_id)
        files.put(_file_name(chapter_id), mdsections.chapter_text(row.title, body))
    return [r["id"] for r in _present(novels.files(root, novel_id), rows)].index(chapter_id) + 1


def _add_row(s: Session, card_id: str, chapter_id: str, **cells) -> Chapter:
    """在这张卡末尾加一章的记录。"""
    count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
    row = Chapter(id=chapter_id, card_id=card_id, position=count + 1, created=today(), title="", touched=[], **cells)
    s.add(row)
    s.flush()
    return row


def write_chapter_partial(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    chapter_id: str,
) -> None:
    """把写到一半的章存成 partial（流式写作时反复存同一章）；id 是新的就登记成新章，加在这张卡末尾。"""
    _put_chapter(root, novel_id, card_id, chapter_id, title, body, PARTIAL, "ai")


def finish_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, title: str, body: str) -> None:
    """把已有的一章整章覆盖成写完的章（去掉 partial）。写完一章和手改一章是同一个动作，所以只此一个函数。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        source = chapter_row(s, card_id, chapter_id).source
    if not novels.files(root, novel_id).exists(_file_name(chapter_id)):
        raise NotFound("找不到这一章")
    _put_chapter(root, novel_id, card_id, chapter_id, title, body, DONE, source)


def delete_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str) -> None:
    """删这一章（后面的章自动前移，它们的 id 不变），正文文件跟着一起删。它对应的步空出来，等下次分章。"""
    with novels.session_with_files(root, novel_id) as (s, files):
        cardstore.card_row(s, card_id)
        chapter_row(s, card_id, chapter_id)
        drop_chapters(s, files, card_id, [chapter_id])


def drop_chapters(s: Session, files: FileWrites, card_id: str, chapter_ids: list[str]) -> None:
    """在调用方的事务里删这张卡的几章，剩下的重新排号。看过记录由外键级联清，作者标记、这几章的待确认项在这里清。"""
    # timeline 依赖本模块，顶部导入会成环
    from novel_platform.storage import timeline

    timeline.let_go(s, chapter_ids)
    proposals.drop_proposals(s, chapter_ids)  # 先清：章一删外键就把记录的归属置空，按章就找不到了
    proposals.drop_for_chapters(s, chapter_ids)
    reworks.drop_for_chapters(s, chapter_ids)
    marks.drop(s, [ids.make_ref("chapter", x) for x in chapter_ids])
    for chapter_id in chapter_ids:
        s.delete(chapter_row(s, card_id, chapter_id))
    s.flush()
    renumber(list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))))
    drop_chapter_files(files, chapter_ids)


# ---- 章名和章纲 ----


def add_planned_chapter(root: Path, novel_id: str, card_id: str, *, title: str = "", story: str = "") -> dict:
    """作者在这张卡末尾加一个待写章（没有正文文件）。"""
    with novels.session(root, novel_id) as s:
        row = chapter_row(s, card_id, plan_chapter(s, card_id, source=checks.AUTHOR_SOURCE))
        _put_outline(row, title, story)
        return _chapter_dict(novels.files(root, novel_id), _row_dict(row), row.position)


def plan_chapter(
    s: Session, card_id: str, *, source: str, ends_stage: bool = False, after_id: str = "", story: str = ""
) -> str:
    """在调用方的事务里加一个待写章，返回它的 id。source 是谁加的，ends_stage 是写完它这个阶段就完了；
    after_id 是排在哪一章后面，不给就在这张卡末尾。"""
    cardstore.card_row(s, card_id)
    row = _add_row(s, card_id, ids.new_id(s), status=PLANNED, source=source, ends_stage=ends_stage, story=story)
    if after_id:
        rows = [x for x in s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))]
        rows.remove(row)
        rows.insert(rows.index(chapter_row(s, card_id, after_id)) + 1, row)
        renumber(rows)
        s.flush()
    return row.id


def edit_outline(
    root: Path, novel_id: str, card_id: str, chapter_id: str, *, title: str | None = None, story: str | None = None
) -> None:
    """作者改章名、那段话；没给的不动。写好的章也能改，正文不跟着变，只有章名那一行跟着改。"""
    with novels.session_with_files(root, novel_id) as (s, files):
        cardstore.card_row(s, card_id)
        row = chapter_row(s, card_id, chapter_id)
        renamed = _put_outline(row, title, story)
        path = _file_name(chapter_id)
        if renamed and (text := files.read(path)) is not None:
            files.put(path, mdsections.chapter_text(row.title, mdsections.parse_chapter_text(text)[1]))


def _put_outline(row: Chapter, title: str | None, story: str | None) -> bool:
    """写进作者给的章名、那段话，返回章名变了没有。那段话变了，停在哪要重对。
    待写的章作者照着新的步改过，就不算跟不上了；写过正文的章，正文还是旧的，重写了才算。"""
    old_title, old_story = row.title, row.story
    if title is not None:
        row.title = checks.check_name(title, "章名", TITLE_MAX)
    if story is not None:
        row.story = check_text(story, "章纲", STORY_MAX)
    if row.story != old_story:
        row.story_synced = False
        row.out_of_date = row.out_of_date and row.status != PLANNED
        checks.touch(row, "story")
    if row.title != old_title:
        checks.touch(row, "title")
    return row.title != old_title


def outline_of(s: Session, chapter_id: str) -> dict:
    """一章讲什么、停在哪，给 AI 看：{id, title, story, end_state, synced}。没有章纲的用摘要。synced 为假时 end_state 是改之前的。"""
    row = s.get(Chapter, chapter_id)
    if row is None:
        raise NotFound("找不到这一章")
    said = {"title": row.title, "story": row.story or row.summary, "end_state": row.end_state}
    return {"id": row.id, **said, "synced": row.story_synced}


def set_synced(s: Session, chapter_id: str, end_state: str) -> None:
    """停在哪已经照作者改过的那段话重对了。"""
    row = s.get(Chapter, chapter_id)
    row.end_state, row.story_synced = check_text(end_state, "停在哪", TEXT_MAX), True


def set_story(s: Session, chapter_id: str, story: str, end_state: str) -> None:
    """AI 照现在的步写了那段话。还没写的章就不算跟不上了；写过正文的，正文还是旧的，重写了才算。"""
    row = s.get(Chapter, chapter_id)
    row.story = check_text(story, "章纲", STORY_MAX)
    row.out_of_date = row.out_of_date and row.status != PLANNED
    row.touched = [x for x in row.touched if x != "story"]  # 作者清空过它，现在这一段不是他写的
    set_synced(s, chapter_id, end_state)


def agree_story(
    s: Session, chapter_id: str, story: str, stop: str, *, synced: bool, names: list[dict], left: str
) -> None:
    """作者点过头的那段话，一字不动地存下；算他定的，AI 不再另写。synced 为假是他改过那段话，停在哪动笔前重对。names、left 见 NEW_WORK。"""
    row = s.get_one(Chapter, chapter_id)
    row.story, row.out_of_date = check_text(story, "章纲", STORY_MAX), False
    row.end_state, row.story_synced = check_text(stop, "停在哪", TEXT_MAX), synced
    row.work = {**NEW_WORK, "names": names, "left": left}
    checks.touch(row, "story")


# ---- 程序写的格子 ----


UPDATE_ERROR_MAX = 200


def _check_dict(value, label: str) -> dict | None:
    if value is not None and not isinstance(value, dict):
        raise InvalidInput(f"{label}必须是字典或 None")
    return value


# 写章、写完以后程序要存的格子 -> 校验并规整的函数
_CHAPTER_FIELDS = {
    "summary": lambda value: check_text(value, "章摘要", CHAPTER_SUMMARY_MAX),
    "work": lambda value: _check_dict(value, "写章过程"),
    "bundle": lambda value: _check_dict(value, "写章组件快照"),
    "update_error": lambda value: check_text(value, "更新失败原因", UPDATE_ERROR_MAX),
    "out_of_date": bool,
}


def update_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, fields: dict) -> None:
    """改摘要、快照、写章过程、没做完的原因、跟没跟上剧情，一次全成功或全不改。"""
    if unknown := set(fields) - set(_CHAPTER_FIELDS):
        raise InvalidInput(f"章没有这些字段可改：{', '.join(sorted(unknown))}")
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        row = chapter_row(s, card_id, chapter_id)
        for name, value in fields.items():
            setattr(row, name, _CHAPTER_FIELDS[name](value))


def read_bundle(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict | None:
    """开写时存下的写章组件快照；没有（待写章、旧章）是 None。快照整份很大，所以不在 read_card_chapters 里。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        return chapter_row(s, card_id, chapter_id).bundle


# 写章过程。looked 是动笔前查过全文的设定 [{ref, name}]；recalled 是那时搜到的前文 [recall.Passage]；checked 是这一章自己的检查和修改做完了没有。
# skills 是想和写时用上了作者装的哪几个 Skill，skills_taken 是接着写时要的 [{id, name, files}]，见 Offer.taken；check_skills 是检查时用上的 {scope: [名字]}，没用上的 scope 没有这一项。
# checks 是写完查过哪几样 [{what, found 查出几处, left 留下几处, failed 没查成}]，见 writing/check.py 的 tally。
# names 是开写前他点过头的新名字 [{name, what}]；left 是那段话装得太满、拆开以后留给后面几章的话。这两格重写也留着，见 kept_work。
# rounds 每改一轮加一项
# {scope: chapter 这一章 | stage 审一段 | card 整张卡, review_id 是哪一次审核（查这一章的没有）, thought 怎么想的, skills 用到的技巧名,
#  user_skills 用上了作者装的哪几个 Skill,
#  problems: [{kind, wrong, quote, text, against}], edits: [{index, before, after, why}], stuck: [{quote, why}]}
NEW_WORK = {
    "idea": "",
    "thought": "",
    "looked": [],
    "recalled": [],
    "checked": False,
    "checks": [],
    "rounds": [],
    "skills": [],
    "skills_taken": [],
    "check_skills": {},
    "names": [],
    "left": "",
}
_KEPT = ("names", "left")


def read_work(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict:
    """这一章是怎么写出来的；作者手写的章是空的一份。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        return {**NEW_WORK, **(chapter_row(s, card_id, chapter_id).work or {})}


def kept_work(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict:
    """重新写这一章时还算数的几格：定这一章时说好的。"""
    work = read_work(root, novel_id, card_id, chapter_id)
    return {k: work[k] for k in _KEPT}


def left_over(s: Session, card_id: str) -> str:
    """最后一章写完了、当时拆开留下的那几份话；没有、后面已经又定了一章是空串。"""
    rows = list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position)))
    while rows and rows[-1].status == PLANNED and not rows[-1].story:
        rows.pop()
    return (rows[-1].work or {}).get("left", "") if rows and rows[-1].status == DONE else ""


def next_to_write(chapters: list[dict]) -> dict | None:
    """下一个要写的章：第一个还没写完（待写或写到一半）的章。chapters 要含待写章、按先后，每项有 status；
    写章入口和"有没有章可写"的提示共用这一处定义。"""
    return next((c for c in chapters if c["status"] != DONE), None)


def blank(chapters: list[dict]) -> dict | None:
    """下一个要写的章，要是还没定写什么（没有点，也没有章纲），就是它；定这一章时先用它，不另加。chapters 见 route.Route。"""
    found = next_to_write(chapters)
    return found if found and found["status"] == PLANNED and not (found["step_ids"] or found["story"]) else None


def chapter_index(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡下算数的章 [{id, status}]（含待写章），顺序和 read_card_chapters 一致，但不读正文：总览和书架对每张卡都要数章，不该为此读全部正文。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    return [{"id": r["id"], "status": r["status"]} for r in _present(novels.files(root, novel_id), rows)]


def statuses_by_card(root: Path, novel_id: str) -> dict[str, list[str]]:
    """{卡 id: 各章的状态，按先后}，算哪些章同 chapter_index。一次读全书：侧栏每次都要数每张卡的章，不该一张卡读一回。"""
    there = {file.stem for file in chapter_files(root, novel_id)}
    out: dict[str, list[str]] = {}
    with novels.session(root, novel_id) as s:
        cells = select(Chapter.card_id, Chapter.id, Chapter.status).order_by(Chapter.position)
        for card_id, chapter_id, status in s.execute(cells):
            if status == PLANNED or chapter_id in there:
                out.setdefault(card_id, []).append(status)
    return out


def read_card_chapters(
    root: Path,
    novel_id: str,
    card_id: str,
    *,
    statuses: tuple[str, ...] = WRITTEN,
    before_id: str | None = None,
) -> list[dict]:
    """这张卡下的章，按先后；每项 {id, position(1 起), title, body, _FIELDS 的几格}，position 是真实位置
    （过滤掉别的状态也不变）。statuses 默认只要有正文的章：写章取前文、看过记录这些调用方不会误拿到空的待写章；
    章列表要显示待写章就把 PLANNED 也传进来。
    before_id 只要在这一章之前的章（重写某章只带前文）。卡不存在要报错，免得和"还没有章"分不清。"""
    if before_id is not None:
        check_chapter_id(before_id)
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    files = novels.files(root, novel_id)
    present = _present(files, rows)
    end = len(present)
    if before_id is not None:
        end = next((i for i, r in enumerate(present) if r["id"] == before_id), None)
        if end is None:
            raise NotFound("找不到这一章")
    return [_chapter_dict(files, r, i + 1) for i, r in enumerate(present[:end]) if r["status"] in statuses]
