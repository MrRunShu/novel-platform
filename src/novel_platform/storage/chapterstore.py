"""章：挂在故事卡下，id 全书唯一。章的记录在 book.db，正文在 chapters/<章id>.md。
position 是章在卡里的顺序，只在这里改；全书"第几章"由 timeline 算。
对外一律是字典，不把 ORM 对象交给上层。
"""

import logging
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.skills.switches import switch_names
from novel_platform.storage import cardstore, checks, docs, ids, marks, novels, proposals, turns, units
from novel_platform.storage.checks import TEXT_MAX, check_text
from novel_platform.storage.files import read_text, today, write_text
from novel_platform.storage.models import Chapter, Doc, Faction, Line, Person, SeenChapter, Unit

log = logging.getLogger(__name__)

CHAPTER_STATUSES = ("planned", "partial", "done")  # planned：有计划、没有正文文件；partial：流式写到一半存下来的半成品
PLANNED, PARTIAL, DONE = CHAPTER_STATUSES
WRITTEN = (PARTIAL, DONE)  # 有正文文件的章；读章默认只要这些，待写章要显式要
MIN_CHAPTERS, MAX_CHAPTERS = 2, 20  # 一张卡的章数范围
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


def remove_chapter_files(root: Path, novel_id: str, chapter_ids: list[str]) -> None:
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


def _locate(root: Path, novel_id: str, chapter_id: str) -> tuple[str, list[dict], int]:
    """(卡, 这张卡正文还在的章, 这一章在其中的下标)。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        row = s.get(Chapter, chapter_id)
        if row is None:
            raise NotFound("找不到这一章")
        card_id = row.card_id
        rows = _chapter_rows(s, card_id)
    present = _present(root, novel_id, rows)
    for i, r in enumerate(present):
        if r["id"] == chapter_id:
            return card_id, present, i
    raise NotFound("找不到这一章")


def find_chapter(root: Path, novel_id: str, chapter_id: str) -> tuple[str, int]:
    """(卡, 卡里第几章)。引用里的章只带 id，卡由库查出来。"""
    card_id, _, i = _locate(root, novel_id, chapter_id)
    return card_id, i + 1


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
    """按 id 读一章：read_card_chapters 的一项再加 card_id。"""
    card_id, present, i = _locate(root, novel_id, chapter_id)
    return {**_chapter_dict(root, novel_id, present[i], i + 1), "card_id": card_id}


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


def _put_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, text: str, status: str, source: str) -> int:
    """登记章（没有就加在这张卡末尾，有就只改状态）并写正文文件，返回第几章。待写章第一次落笔时，来源改成写它的人。
    写章、续写、重写、自动存盘、手改、改章名、取消重写时还原旧稿都经过这里。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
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
                    created=today(),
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
    source: str = checks.AUTHOR_SOURCE,
) -> dict:
    """给这张卡新增一章（写完的），内容是 "# 标题"、空行、正文，原样写入。"""
    checks.check_source(source)
    title = _one_line(title)
    chapter_id = new_chapter_id(root, novel_id)
    position = _put_chapter(root, novel_id, card_id, chapter_id, chapter_text(title, body), DONE, source)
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
    _put_chapter(root, novel_id, card_id, chapter_id, chapter_text(title, body), PARTIAL, "ai")
    return chapter_id


def backup_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str) -> Path | None:
    """重写会把原章覆盖成半成品，原文只在内存里：覆盖前先存一份 <章id>.md.bak（章扫描只认 .md，看不到它），进程被杀也不丢原章。
    已经有 .bak 的话它是上次被杀时留下的、里面才是原章，不覆盖，返回 None（也就不归这次清理）。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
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
) -> None:
    """把已有的一章原样恢复成 text（章文件的全文），状态回到 partial 或写完；丢弃写到一半的重写、续写用。
    写章组件快照也一起恢复成 bundle（开写时换了新的）；不给就是清空，所以调用方要把开写前读到的快照交回来。
    update_error 同理：开写时清掉了，原来有失败记录的要交回来，章页才仍能重试。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        row = chapter_row(s, card_id, chapter_id)
        source = row.source
        row.bundle = bundle
        row.update_error = update_error
    _put_chapter(root, novel_id, card_id, chapter_id, text, PARTIAL if partial else DONE, source)


def finish_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, title: str, body: str) -> None:
    """把已有的一章整章覆盖成写完的章（去掉 partial）。写完一章和手改一章是同一个动作，所以只此一个函数。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        source = chapter_row(s, card_id, chapter_id).source
    if not _chapter_path(root, novel_id, chapter_id).is_file():
        raise NotFound("找不到这一章")
    _put_chapter(root, novel_id, card_id, chapter_id, chapter_text(title, body), DONE, source)


def delete_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str) -> None:
    """删库里的这一章（后面的章自动前移，它们的 id 不变；看过记录由外键级联清，作者标记、这一章的待确认项在同一事务里清），
    提交后删正文文件（连 .bak）。撤销仓库归调用方清。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        row = chapter_row(s, card_id, chapter_id)
        # timeline 依赖本模块，顶部导入会成环
        from novel_platform.storage import timeline

        timeline.remember_chapter_numbers(s, [chapter_id])
        proposals.drop_proposals(s, [chapter_id])  # 先清：章一删外键就把记录的归属置空，按章就找不到了
        proposals.drop_for_chapters(s, [chapter_id])
        s.delete(row)
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.flush()
        renumber(list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))))
        units.drop_empty_units(s, card_id)  # 同一事务：章没了、空单元也没了，不会留下半截
    remove_chapter_files(root, novel_id, [chapter_id])


def check_chapter_count(count: int, *, floor: int = MIN_CHAPTERS) -> None:
    """章数范围的唯一检查：规划落笔、解析模型的规划、加一章都调它（加一章只管上限，floor 传 1）。"""
    if count > MAX_CHAPTERS:
        raise InvalidInput(f"一张卡最多 {MAX_CHAPTERS} 章")
    if count < floor:
        raise InvalidInput(f"一张卡至少 {MIN_CHAPTERS} 章")


def add_planned_chapter(root: Path, novel_id: str, card_id: str, *, task: str = "") -> dict:
    """在这张卡末尾加一个待写章（没有正文文件）。章数数的是卡里全部章记录。
    终点只存在卡上，最后一章的章末就是它；所以原来的最后一章不再是最后一章时，把此刻的终点留成它自己的章末情形（终点空着就不动它），
    新章成为最后一章、沿用终点。"""
    task = check_text(task, "本章任务", TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
        check_chapter_count(count + 1, floor=1)
        if count and card.endpoint:  # 终点还空着时，原最后一章自己的章末情形不动，免得盖掉
            s.execute(
                update(Chapter)
                .where(Chapter.card_id == card_id, Chapter.position == count)
                .values(end_state=card.endpoint)
            )
        row = Chapter(
            id=ids.new_id(s),
            card_id=card_id,
            position=count + 1,
            status=PLANNED,
            created=today(),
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


def apply_chapter_fields(s: Session, card_id: str, chapter_id: str, fields: dict) -> Chapter:
    """update_chapter 在调用方事务里的版本：伏笔和章字段要在同一个事务里改（seeds.update_chapter_plan）。"""
    cardstore.card_row(s, card_id)
    row = chapter_row(s, card_id, chapter_id)
    if row.status == DONE and any(f in _LOCKED_WHEN_DONE for f in fields):
        raise InvalidInput("这一章已经写完，本章任务、章末情形、需要的设定和不发的东西不能再改，只能改摘要")
    for name, value in checked_chapter_fields(s, fields).items():
        setattr(row, name, value)
    return row


def update_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, fields: dict) -> None:
    """改章记录的计划、摘要、检测结果、快照字段，一次全成功或全不改。"""
    with novels.session(root, novel_id) as s:
        apply_chapter_fields(s, card_id, chapter_id, fields)


def read_bundle(root: Path, novel_id: str, card_id: str, chapter_id: str) -> dict | None:
    """开写时存下的写章组件快照；没有（待写章、旧章）是 None。快照整份很大，所以不在 read_card_chapters 里。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        return chapter_row(s, card_id, chapter_id).bundle


def reset_to_planned(root: Path, novel_id: str, card_id: str, chapter_id: str) -> None:
    """让一章回到"待写"：删正文文件和 .bak、作者标记、看过记录，清摘要、检测结果、快照，保留计划字段。
    丢弃新写的章、撤销 AI 写章用；这样不会把作者填好的计划一起删掉。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        row = chapter_row(s, card_id, chapter_id)
        row.status, row.summary, row.check, row.bundle, row.update_error = PLANNED, "", None, None, ""
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.execute(delete(SeenChapter).where(SeenChapter.chapter_id == chapter_id))
    remove_chapter_files(root, novel_id, [chapter_id])


def next_to_write(chapters: list[dict]) -> dict | None:
    """下一个要写的章：第一个还没写完（待写或写到一半）的章。chapters 要含待写章、按先后，每项有 status；
    写章入口和"有没有章可写"的提示共用这一处定义。"""
    return next((c for c in chapters if c["status"] != DONE), None)


def chapter_sources(root: Path, novel_id: str, card_id: str) -> dict[str, str]:
    """这张卡下各章的来源 {章 id: self / ai}。来源不在 read_card_chapters 的结果里（那份是接口的返回值，多一项会被前端当成新字段）。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        return dict(s.execute(select(Chapter.id, Chapter.source).where(Chapter.card_id == card_id)).all())


def chapter_index(root: Path, novel_id: str, card_id: str) -> list[dict]:
    """这张卡下算数的章 [{id, status}]（含待写章），顺序和 read_card_chapters 一致，但不读正文：总览和书架对每张卡都要数章，不该为此读全部正文。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    return [{"id": r["id"], "status": r["status"]} for r in _present(root, novel_id, rows)]


def done_summaries(root: Path, novel_id: str, card_id: str) -> list[str]:
    """这张卡里写完的章的摘要，按先后，空摘要的章跳过；只读库里的记录，不读章正文文件（各卡"前面概要"对每张卡都要取）。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    return [r["summary"] for r in _present(root, novel_id, rows) if r["status"] == DONE and r["summary"].strip()]


def read_card_chapters(
    root: Path,
    novel_id: str,
    card_id: str,
    *,
    statuses: tuple[str, ...] = WRITTEN,
    before_id: str | None = None,
) -> list[dict]:
    """这张卡下的章，按先后；每项 {id, position(1 起), title, body, partial, status, 计划字段}，position 是真实位置
    （过滤掉别的状态也不变）。statuses 默认只要有正文的章：写章取前文、看过记录这些调用方不会误拿到空的待写章；
    章列表要显示待写章就把 PLANNED 也传进来。
    before_id 只要在这一章之前的章（重写某章只带前文）。卡不存在要报错，免得和"还没有章"分不清。"""
    if before_id is not None:
        check_chapter_id(before_id)
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id)
        rows = _chapter_rows(s, card_id)
    present = _present(root, novel_id, rows)
    end = len(present)
    if before_id is not None:
        end = next((i for i, r in enumerate(present) if r["id"] == before_id), None)
        if end is None:
            raise NotFound("找不到这一章")
    return [_chapter_dict(root, novel_id, r, i + 1) for i, r in enumerate(present[:end]) if r["status"] in statuses]


# ---- "✦ AI 刚改"的标记：卡上一个，每章一个 ----


def clear_ai_touched(root: Path, novel_id: str, card_id: str) -> None:
    """作者看过了："✦ AI 刚改"的标记（这张卡和它所有章的）一起清掉。"""
    with novels.session(root, novel_id) as s:
        card = cardstore.card_row(s, card_id)
        card.ai_touched = False
        for chapter in card.chapters:
            chapter.ai_touched = False


def mark_ai_touched(
    root: Path, novel_id: str, card_id: str, *, chapter_ids: list[str] = (), card: bool = False
) -> None:
    """AI 刚改了这些章的计划格子（和/或这张卡的终点、人物状态格）：打上"✦ AI 刚改"，作者进聚焦页时清掉。"""
    with novels.session(root, novel_id) as s:
        row = cardstore.card_row(s, card_id)
        if card:
            row.ai_touched = True
        for chapter_id in chapter_ids:
            chapter_row(s, card_id, chapter_id).ai_touched = True


def unmark_ai_touched(
    root: Path, novel_id: str, card_id: str, *, chapter_ids: list[str] = (), card: bool = False
) -> None:
    """mark_ai_touched 的反面，只清指定的这几处：撤销一次 AI 改动后，那几格回到改之前的样子，
    "✦ AI 刚改"就不该再挂着；同一张卡上别次改动留下的标记不能连带清掉。"""
    with novels.session(root, novel_id) as s:
        if card:
            cardstore.card_row(s, card_id).ai_touched = False
        for chapter_id in chapter_ids:
            chapter_row(s, card_id, chapter_id).ai_touched = False
