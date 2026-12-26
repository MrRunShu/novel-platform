"""章：挂在故事卡下，id 全书唯一。章的记录在 book.db，正文在 chapters/<章id>.md。
章名以记录里的为准，正文文件的第一行跟着它写。position 是章在卡里的顺序，只在这里改；全书"第几章"由 timeline 算。
对外一律是字典，不把 ORM 对象交给上层。
"""

from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardstore, checks, ids, marks, mdsections, novels, proposals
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
    "ai_touched",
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


def drop_chapter_files(files: FileWrites, chapter_ids: list[str]) -> None:
    for chapter_id in chapter_ids:
        files.drop(_file_name(chapter_id))


def new_chapter_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def _locate(root: Path, novel_id: str, chapter_id: str) -> tuple[str, list[dict], int]:
    """(卡, 这张卡正文还在的章, 这一章在其中的下标)。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        row = s.get(Chapter, chapter_id)
        if row is None:
            raise NotFound("找不到这一章")
        card_id = row.card_id
        rows = _chapter_rows(s, card_id)
    present = _present(novels.files(root, novel_id), rows)
    for i, r in enumerate(present):
        if r["id"] == chapter_id:
            return card_id, present, i
    raise NotFound("找不到这一章")


def find_chapter(root: Path, novel_id: str, chapter_id: str) -> tuple[str, int]:
    """(卡, 卡里第几章)。引用里的章只带 id，卡由库查出来。"""
    card_id, _, i = _locate(root, novel_id, chapter_id)
    return card_id, i + 1


def _chapter_dict(files: BookFiles, row: dict, position: int) -> dict:
    """partial 是前端和写章现在还在用的旧写法，等价于 status == PARTIAL。"""
    body = ""
    if row["status"] != PLANNED:
        _, body = mdsections.parse_chapter_text(files.read(_file_name(row["id"])) or "")
    return {**row, "position": position, "body": body, "partial": row["status"] == PARTIAL}


def read_chapter(root: Path, novel_id: str, chapter_id: str) -> dict:
    """按 id 读一章：read_card_chapters 的一项再加 card_id。"""
    card_id, present, i = _locate(root, novel_id, chapter_id)
    return {**_chapter_dict(novels.files(root, novel_id), present[i], i + 1), "card_id": card_id}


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


def add_card_chapter(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    source: str = checks.AUTHOR_SOURCE,
) -> dict:
    """给这张卡新增一章（写完的），内容是 "# 标题"、空行、正文，原样写入。"""
    checks.check_source(source)
    title = mdsections.one_line(title)
    chapter_id = new_chapter_id(root, novel_id)
    position = _put_chapter(root, novel_id, card_id, chapter_id, title, body, DONE, source)
    return {"id": chapter_id, "position": position, "title": title, "body": body}


def write_chapter_partial(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    chapter_id: str | None = None,
) -> str:
    """把写到一半的章存成 partial，返回章 id。chapter_id 为 None 就新开一章（加在这张卡末尾），
    否则覆盖那一章（流式写作时反复存同一章；id 是新的就登记成新章）。"""
    if chapter_id is None:
        chapter_id = new_chapter_id(root, novel_id)
    _put_chapter(root, novel_id, card_id, chapter_id, title, body, PARTIAL, "ai")
    return chapter_id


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
        cardstore.card_row(s, card_id)
        row = _add_row(s, card_id, ids.new_id(s), status=PLANNED, source=checks.AUTHOR_SOURCE)
        _put_outline(row, title, story)
        return _chapter_dict(novels.files(root, novel_id), _row_dict(row), row.position)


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
    """AI 照现在的步重写了那段话。"""
    row = s.get(Chapter, chapter_id)
    row.story = check_text(story, "章纲", STORY_MAX)
    set_synced(s, chapter_id, end_state)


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


# 写章过程。looked 是动笔前查过全文的设定 [{ref, name}]；checked 是这一章自己的检查和修改做完了没有。rounds 每改一轮加一项
# {scope: chapter 这一章 | stage 连读阶段 | card 整张卡, thought 怎么想的, skills 用到的技巧名,
#  problems: [{kind, wrong, quote, text, against}], edits: [{index, before, after, why}], stuck: [{quote, why}]}
NEW_WORK = {"idea": "", "thought": "", "looked": [], "checked": False, "rounds": []}


def read_work(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict:
    """这一章是怎么写出来的；作者手写的章是空的一份。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        return {**NEW_WORK, **(chapter_row(s, card_id, chapter_id).work or {})}


def next_to_write(chapters: list[dict]) -> dict | None:
    """下一个要写的章：第一个还没写完（待写或写到一半）的章。chapters 要含待写章、按先后，每项有 status；
    写章入口和"有没有章可写"的提示共用这一处定义。"""
    return next((c for c in chapters if c["status"] != DONE), None)


def chapter_index(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡下算数的章 [{id, status}]（含待写章），顺序和 read_card_chapters 一致，但不读正文：总览和书架对每张卡都要数章，不该为此读全部正文。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    return [{"id": r["id"], "status": r["status"]} for r in _present(novels.files(root, novel_id), rows)]


def done_summaries(root: Path, novel_id: str, card_id: str) -> list[str]:
    """这张卡里写完的章的摘要，按先后，空摘要的章跳过；只读库里的记录，不读章正文文件（各卡"前面概要"对每张卡都要取）。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    return [
        r["summary"]
        for r in _present(novels.files(root, novel_id), rows)
        if r["status"] == DONE and r["summary"].strip()
    ]


def read_card_chapters(
    root: Path,
    novel_id: str,
    card_id: str,
    *,
    statuses: tuple[str, ...] = WRITTEN,
    before_id: str | None = None,
) -> list[dict]:
    """这张卡下的章，按先后；每项 {id, position(1 起), title, body, partial, _FIELDS 的几格}，position 是真实位置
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


# ---- "✦ AI 刚改"的标记：卡上一个，每章一个 ----


def clear_ai_touched(root: Path, novel_id: str, card_id: str) -> None:
    """作者看过了："✦ AI 刚改"的标记（这张卡和它所有章的）一起清掉。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        card.ai_touched = False
        for chapter in card.chapters:
            chapter.ai_touched = False
