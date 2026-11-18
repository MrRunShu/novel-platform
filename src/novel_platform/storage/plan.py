import logging
import re
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import docs, ids, marks, novels
from novel_platform.storage.files import now, read_text, write_text
from novel_platform.storage.files import stamp as _stamp
from novel_platform.storage.models import Card, Chapter, Doc, Faction, Person, SeenChapter, Volume

# ---- 规划：卷、故事卡、章的记录在 book.db（卷纲、卡纲是字段），只有章的正文是 chapters/<章id>.md ----
# 对外一律是字典，不把 ORM 对象交给上层；顺序号 position 在同一事务里重排，保持 1..n 连续。

log = logging.getLogger(__name__)

POSITIONS = ("开头", "卷中部", "卷末尾")  # 卡的建议位置，库里的字段叫 slot；对外字典里仍叫 position
STATUSES = ("施工中", "已完成")  # 默认是第一个
SOURCES = ("self", "ai", "auto")  # 卡或章是作者自己写的、AI 起草的、还是摆烂时自动生成的；默认第一个
CHAPTER_STATUSES = ("planned", "partial", "done")  # planned：有计划、没有正文文件；partial：流式写到一半存下来的半成品
PLANNED, PARTIAL, DONE = CHAPTER_STATUSES
WRITTEN = (PARTIAL, DONE)  # 有正文文件的章；读章默认只要这些，待写章要显式要
MIN_CHAPTERS, MAX_CHAPTERS = 2, 10  # 一张卡的章数范围
CHAPTER_SUMMARY_MAX = 150
TEXT_MAX = 500  # 本章任务、章末情形、卡的终点各自的字数上限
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


def _squash(text: str) -> str:
    """压成单行空白，超长截断。"""
    text = " ".join(text.split())
    return text[:_PREVIEW_MAX] + "…" if len(text) > _PREVIEW_MAX else text


def core_preview(body: str) -> str:
    """故事卡和卷纲的"核心"一行：先去掉开头的 # 标题行；第一个 ## 之前有文字就用它（没有 ## 时取第一段），
    否则用第一个 ## 小节的正文。卡列表、卡详情、卷纲接口都用它，别处不要再写一份。"""
    lines = body.strip().split("\n")
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    text = "\n".join(lines).strip()
    parts = re.split(r"^## .*$", text, flags=re.MULTILINE)
    if len(parts) == 1:  # 没有 ## 小节：取第一段
        return _squash(text.split("\n\n")[0])
    if parts[0].strip():
        return _squash(parts[0])
    return _squash(parts[1])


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
        "source": c.source,
        "created": c.created,
        "endpoint": c.endpoint,
        "title": card_title(c.body),
        "body": c.body,
        "preview": core_preview(c.body),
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
            created=_today(),
            body=body,
            updated_at=_stamp(),
        )
        s.add(card)
        _place_card(s, volume, card)
        return _card_dict(card)


def write_card(root: Path, novel_id: str, card_id: str, position: str, body: str, *, volume: str) -> None:
    body = _check_card_fields(card_id, position, body)
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        card.body, card.updated_at = body, _stamp()  # 改内容不动状态、来源、创建日期；位置变了才换组
        if card.slot != position:
            card.slot = position
            _place_card(s, volume, card)


def set_card_status(root: Path, novel_id: str, card_id: str, status: str, *, volume: str) -> None:
    if status not in STATUSES:
        raise InvalidInput(f"状态必须是 {' / '.join(STATUSES)}：{status!r}")
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).status = status


def check_text(value, label: str, limit: int) -> str:
    """计划里的文字格：必须是文字，去首尾空白，空串合法（表示还没填）。"""
    if not isinstance(value, str):
        raise InvalidInput(f"{label}必须是文字")
    value = value.strip()
    if len(value) > limit:
        raise InvalidInput(f"{label}最长 {limit} 字")
    return value


def set_card_endpoint(root: Path, novel_id: str, card_id: str, text: str, *, volume: str) -> None:
    """卡的终点；空串表示清除。"""
    text = check_text(text, "终点", TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume).endpoint = text


def read_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> dict:
    with novels.session(root, novel_id) as s:
        return _card_dict(card_row(s, card_id, volume))


def read_cards(root: Path, novel_id: str, *, volume: str) -> list[dict]:
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        return [_card_dict(c) for c in s.scalars(select(Card).where(Card.volume_id == volume).order_by(Card.position))]


def latest_card(root: Path, novel_id: str, *, volume: str) -> dict | None:
    """正文最后被写的一张；没有卡返回 None。时间相同按 id 取大的，结果才稳定。"""
    with novels.session(root, novel_id) as s:
        _volume(s, volume)
        card = s.scalars(
            select(Card).where(Card.volume_id == volume).order_by(Card.updated_at.desc(), Card.id.desc()).limit(1)
        ).first()
        return _card_dict(card) if card else None


def delete_card(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[str]:
    """连这张卡下的章一起删：章只属于这张卡，留下来没有任何入口能读到。库里的删除（卡、章、看过记录、
    卡和章的作者标记）在一个事务里，提交之后才删章文件；文件删不掉只留孤儿文件，不影响数据。
    返回被删的章 id，给调用方清撤销仓库。"""
    with novels.session(root, novel_id) as s:
        card = card_row(s, card_id, volume)
        chapter_ids = [c.id for c in card.chapters]
        marks.drop(s, [ids.make_ref("card", card_id), *(ids.make_ref("chapter", i) for i in chapter_ids)])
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
    """登记章（没有就加在这张卡末尾，有就只改状态）并写正文文件，返回第几章。待写章第一次落笔时，来源改成写它的人。"""
    check_chapter_id(chapter_id)
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        row = s.get(Chapter, chapter_id)
        if row is None:
            count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
            s.add(
                Chapter(
                    id=chapter_id, card_id=card_id, position=count + 1, status=status, source=source, created=_today()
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
    volume: str,
) -> None:
    """把已有的一章原样恢复成 text（章文件的全文），状态回到 partial 或写完；丢弃写到一半的重写、续写用。
    写章组件快照也一起恢复成 bundle（开写时换了新的）；不给就是清空，所以调用方要把开写前读到的快照交回来。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        row = chapter_row(s, card_id, chapter_id)
        source = row.source
        row.bundle = bundle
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
    """删库里的这一章（后面的章自动前移，它们的 id 不变；看过记录由外键级联清，作者标记在同一事务里清），
    提交后删正文文件（连 .bak）。撤销仓库归调用方清。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        s.delete(chapter_row(s, card_id, chapter_id))
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.flush()
        _renumber(list(s.scalars(select(Chapter).where(Chapter.card_id == card_id).order_by(Chapter.position))))
    _remove_chapter_files(root, novel_id, [chapter_id])


def check_chapter_count(count: int, *, floor: int = MIN_CHAPTERS) -> None:
    """章数范围的唯一检查：规划落笔、解析模型的规划、加一章都调它（加一章只管上限，floor 传 1）。"""
    if count > MAX_CHAPTERS:
        raise InvalidInput(f"一张卡最多 {MAX_CHAPTERS} 章")
    if count < floor:
        raise InvalidInput(f"一张卡至少 {MIN_CHAPTERS} 章")


def add_planned_chapter(root: Path, novel_id: str, card_id: str, *, volume: str, task: str = "") -> dict:
    """在这张卡末尾加一个待写章（没有正文文件）。章数数的是卡里全部章记录。"""
    task = check_text(task, "本章任务", TEXT_MAX)
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        count = s.scalar(select(func.count()).select_from(Chapter).where(Chapter.card_id == card_id))
        check_chapter_count(count + 1, floor=1)
        row = Chapter(
            id=ids.new_id(s), card_id=card_id, position=count + 1, status=PLANNED, created=_today(), task=task
        )
        s.add(row)
        s.flush()
        return _chapter_dict(root, novel_id, _row_dict(row), row.position)


NEED_MODELS = {docs.DOC: Doc, docs.FACTION: Faction, docs.PERSON: Person}  # 章可以点名要的设定种类


def _check_needs(s: Session, value) -> list[str]:
    """需要的设定：ref 形状对、库里存在、种类限设定/派系/人物；重复的去掉。"""
    if not isinstance(value, list):
        raise InvalidInput("需要的设定必须是列表")
    out = []
    for ref in value:
        kind, _, obj_id = ref.partition(":") if isinstance(ref, str) else ("", "", "")
        if kind not in NEED_MODELS:
            raise InvalidInput(f"需要的设定只能是设定、派系或人物的引用：{ref!r}")
        ids.check_id(obj_id, docs.LABELS[kind])
        if s.get(NEED_MODELS[kind], obj_id) is None:
            raise NotFound(f"找不到需要的{docs.LABELS[kind]}")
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


def _check_json(label: str):
    def check(_s: Session, value) -> dict | None:
        if value is not None and not isinstance(value, dict):
            raise InvalidInput(f"{label}必须是字典或 None")
        return value

    return check


def _check_text(label: str, limit: int):
    return lambda _s, value: check_text(value, label, limit)


# 章记录里能改的字段 -> 校验并规整的函数（边界校验只在这里做一次）；改字段名单只动这张表
_CHAPTER_FIELDS = {
    "task": _check_text("本章任务", TEXT_MAX),
    "end_state": _check_text("章末情形", TEXT_MAX),
    "needs": _check_needs,
    "withheld": _check_withheld,
    "summary": _check_text("章摘要", CHAPTER_SUMMARY_MAX),
    "check": _check_json("检测结果"),
    "bundle": _check_json("写章组件快照"),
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


def update_chapter(root: Path, novel_id: str, card_id: str, chapter_id: str, fields: dict, *, volume: str) -> None:
    """改章记录的计划、摘要、检测结果、快照字段，一次全成功或全不改。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        row = chapter_row(s, card_id, chapter_id)
        if row.status == DONE and any(f in _LOCKED_WHEN_DONE for f in fields):
            raise InvalidInput("这一章已经写完，本章任务、章末情形、需要的设定和不发的东西不能再改，只能改摘要")
        for name, value in checked_chapter_fields(s, fields).items():
            setattr(row, name, value)


def read_bundle(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> dict | None:
    """开写时存下的写章组件快照；没有（待写章、旧章）是 None。快照整份很大，所以不在 read_card_chapters 里。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        return chapter_row(s, card_id, chapter_id).bundle


def reset_to_planned(root: Path, novel_id: str, card_id: str, chapter_id: str, *, volume: str) -> None:
    """让一章回到"待写"：删正文文件和 .bak、作者标记、看过记录，清摘要、检测结果、快照，保留计划字段。
    丢弃新写的章、撤销 AI 写章用；这样不会把作者填好的计划一起删掉。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        row = chapter_row(s, card_id, chapter_id)
        row.status, row.summary, row.check, row.bundle = PLANNED, "", None, None
        marks.drop(s, [ids.make_ref("chapter", chapter_id)])
        s.execute(delete(SeenChapter).where(SeenChapter.chapter_id == chapter_id))
    _remove_chapter_files(root, novel_id, [chapter_id])


def next_to_write(chapters: list[dict]) -> dict | None:
    """下一个要写的章：第一个还没写完（待写或写到一半）的章。chapters 要含待写章、按先后，每项有 status；
    写章入口和"有没有章可写"的提示共用这一处定义。"""
    return next((c for c in chapters if c["status"] != DONE), None)


def chapter_index(root: Path, novel_id: str, card_id: str, *, volume: str) -> list[dict]:
    """这张卡下算数的章 [{id, status}]（含待写章），顺序和 read_card_chapters 一致，但不读正文：总览和书架对每张卡都要数章，不该为此读全部正文。"""
    with novels.session(root, novel_id) as s:
        card_row(s, card_id, volume)
        rows = _chapter_rows(s, card_id)
    return [{"id": r["id"], "status": r["status"]} for r in _present(root, novel_id, rows)]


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
