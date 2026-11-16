import re
import secrets
import shutil
import string
from datetime import date
from pathlib import Path

import frontmatter

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage.files import file_lock, now, read_text, write_text
from novel_platform.storage.novels import novel_dir

# ---- 规划：规划/卷NN/ 下一份卷纲 + 每张故事卡一个 md，卡下的章放在同名文件夹 ----

POSITIONS = ("开头", "卷中部", "卷末尾")
STATUSES = ("施工中", "已完成")  # 默认是第一个，只有第二个才写进文件
SOURCES = ("self", "ai", "auto")  # 卡是作者自己写的、AI 起草的、还是摆烂时自动生成的；默认第一个
PARTIAL = "未写完"  # 章文件头 status 的取值：流式写到一半存下来的半成品
DEFAULT_VOLUME = "01"  # 新书默认有这一卷，目录在第一次写入时才建
_VOLUME_ID = r"0[1-9]|[1-9][0-9]"  # 01~99；不用 \d：它会放过全角数字
_VOLUME_ID_RE = re.compile(_VOLUME_ID)
_VOLUME_DIR = re.compile(f"卷({_VOLUME_ID})")
_VOLUME_NAME_MAX = 30
_PREVIEW_MAX = 120
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CARD_ID = re.compile(r"[0-9a-z]{3,8}")  # 挡住 ../ 之类路径；编号只是名字，不代表顺序
_CARD_ID_CHARS = string.ascii_lowercase + string.digits


def check_volume(volume) -> None:
    if not isinstance(volume, str) or not _VOLUME_ID_RE.fullmatch(volume):
        raise InvalidInput(f"非法的卷号: {volume!r}")


def _volume_path(root: Path, novel_id: str, volume: str) -> Path:
    """卷号到目录名"卷NN"的转换只在这里做；不要求目录存在。"""
    check_volume(volume)
    return novel_dir(root, novel_id) / "规划" / f"卷{volume}"


def plan_dir(root: Path, novel_id: str, volume: str = DEFAULT_VOLUME) -> Path:
    """卷目录。只认已存在的卷（create_volume 建出来的）和默认卷：卷号随便写不能凭空长出目录。"""
    d = _volume_path(root, novel_id, volume)
    if volume != DEFAULT_VOLUME and not d.is_dir():
        raise NotFound(f"卷{volume}")
    return d


def outline_path(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> Path:
    return plan_dir(root, novel_id, volume) / "卷纲.md"


def _cards_dir(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> Path:
    return plan_dir(root, novel_id, volume) / "故事卡"


# ---- 卷：规划/卷NN/ 一个目录一卷，卷名放在卷名.txt ----


def read_volume_name(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> str:
    path = plan_dir(root, novel_id, volume) / "卷名.txt"
    return read_text(path).strip() if path.is_file() else ""


def list_volumes(root: Path, novel_id: str) -> list[dict]:
    """按卷号升序。至少有卷 01：新书默认有一卷，只是目录要等第一次写入才建。"""
    d = novel_dir(root, novel_id) / "规划"
    ids = {DEFAULT_VOLUME}
    if d.is_dir():
        ids |= {m.group(1) for p in d.iterdir() if p.is_dir() and (m := _VOLUME_DIR.fullmatch(p.name))}
    return [{"id": i, "name": read_volume_name(root, novel_id, volume=i)} for i in sorted(ids)]


def create_volume(root: Path, novel_id: str) -> str:
    """建下一卷并返回卷号。持锁取号；目录已被别处抢先建出来（FileExistsError）就重新取下一个号。"""
    with file_lock:
        while True:
            n = int(list_volumes(root, novel_id)[-1]["id"]) + 1
            if n > 99:
                raise InvalidInput("卷数已达上限 99")
            volume = f"{n:02d}"
            try:
                _volume_path(root, novel_id, volume).mkdir(parents=True)
            except FileExistsError:
                continue
            return volume


def set_volume_name(root: Path, novel_id: str, name: str, *, volume: str = DEFAULT_VOLUME) -> None:
    """空串表示清除卷名。"""
    d = plan_dir(root, novel_id, volume)
    if not isinstance(name, str):
        raise InvalidInput("卷名必须是文字")
    name = name.strip()
    if "\n" in name or "\r" in name:
        raise InvalidInput("卷名不能换行")
    if len(name) > _VOLUME_NAME_MAX:
        raise InvalidInput(f"卷名最长 {_VOLUME_NAME_MAX} 字")
    path = d / "卷名.txt"
    if not name:
        path.unlink(missing_ok=True)
        return
    d.mkdir(parents=True, exist_ok=True)
    write_text(path, name + "\n")


# ---- 故事卡 ----


def check_card_id(card_id) -> None:
    if not isinstance(card_id, str) or not _CARD_ID.fullmatch(card_id):
        raise InvalidInput(f"非法的 card_id: {card_id!r}")


def _card_path(root: Path, novel_id: str, card_id: str, volume: str = DEFAULT_VOLUME) -> Path:
    check_card_id(card_id)
    return _cards_dir(root, novel_id, volume=volume) / f"{card_id}.md"


def _check_card_fields(card_id: str, position: str, body: str) -> str:
    """校验故事卡的各字段，返回去掉首尾空白的正文。"""
    check_card_id(card_id)
    if position != "" and position not in POSITIONS:
        raise InvalidInput(f"非法的位置: {position!r}")
    if not isinstance(body, str) or not body.strip():
        raise InvalidInput("故事卡内容不能为空")
    return body.strip()


def _card_text(position: str, body: str, status: str = STATUSES[0], source: str = SOURCES[0], created: str = "") -> str:
    meta = {}
    if position:
        meta["position"] = position
    if status != STATUSES[0]:  # 默认状态不落盘，卡文件保持简洁
        meta["status"] = status
    meta["source"] = source
    if created:
        meta["created"] = created
    return frontmatter.dumps(frontmatter.Post(body, **meta)) + "\n"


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


def chapter_plan(body: str) -> list[str]:
    """故事卡正文里"## 章节安排…"一节的每一行（一行一章），去掉行首的序号或项目符号。"""
    out, inside = [], False
    for line in body.split("\n"):
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].lstrip().startswith("章节安排")
        elif inside and (line := line.strip()) and not line.startswith("#"):
            out.append(re.sub(r"^(?:[0-9]+[.、．)）]|[-*•](?=\s))\s*", "", line).strip())
    return out


def _is_date(text: str) -> bool:
    if not _DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _card_dict(card_id: str, position: str, body: str, status: str, source: str, created: str) -> dict:
    return {
        "id": card_id,
        "position": position,
        "title": card_title(body),
        "body": body,
        "status": status,
        "source": source,
        "created": created,
        "preview": core_preview(body),
    }


def _parse_card(card_id: str, text: str) -> dict:
    """用户可能手改过文件：front matter 坏了就整个文件当正文，位置缺失或不认识当未指定，状态缺失或不认识当施工中，
    来源缺失或不认识当 self，创建日期缺失或不是 YYYY-MM-DD 当空。"""
    try:
        post = frontmatter.loads(text)
        body, meta = post.content, post.metadata
        if not isinstance(meta, dict):
            raise ValueError
    except Exception:
        body, meta = text, {}
    position = meta.get("position")
    if position not in POSITIONS:
        position = ""
    status = meta.get("status")
    if status not in STATUSES:
        status = STATUSES[0]
    source = meta.get("source")
    if source not in SOURCES:
        source = SOURCES[0]
    created = meta.get("created")
    if isinstance(created, date):  # YAML 会把未加引号的日期读成 date
        created = created.isoformat()
    if not isinstance(created, str) or not _is_date(created):
        created = ""
    return _card_dict(card_id, position, body.strip(), status, source, created)


def read_outline(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> str:
    path = outline_path(root, novel_id, volume=volume)
    return read_text(path) if path.is_file() else ""


def write_outline(root: Path, novel_id: str, text: str, *, volume: str = DEFAULT_VOLUME) -> None:
    path = outline_path(root, novel_id, volume=volume)
    if not isinstance(text, str) or not text.strip():
        raise InvalidInput("卷纲不能为空")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, text)


def delete_outline(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> None:
    """只用来撤销"第一次创建的卷纲"；没有这份文件不算错。"""
    outline_path(root, novel_id, volume=volume).unlink(missing_ok=True)


def new_card_id(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> str:
    d = _cards_dir(root, novel_id, volume=volume)
    while True:
        card_id = "".join(secrets.choice(_CARD_ID_CHARS) for _ in range(3))
        if not (d / f"{card_id}.md").exists():
            return card_id


def add_card(
    root: Path,
    novel_id: str,
    card_id: str,
    position: str,
    body: str,
    *,
    source: str = SOURCES[0],
    volume: str = DEFAULT_VOLUME,
) -> dict:
    body = _check_card_fields(card_id, position, body)
    if source not in SOURCES:
        raise InvalidInput(f"来源必须是 {' / '.join(SOURCES)}：{source!r}")
    path = _card_path(root, novel_id, card_id, volume)
    path.parent.mkdir(parents=True, exist_ok=True)
    created = now()[:10]
    try:
        write_text(path, _card_text(position, body, STATUSES[0], source, created), exclusive=True)
    except FileExistsError as exc:
        raise InvalidInput(f"故事卡 {card_id} 已存在") from exc
    return _card_dict(card_id, position, body, STATUSES[0], source, created)


def write_card(
    root: Path, novel_id: str, card_id: str, position: str, body: str, *, volume: str = DEFAULT_VOLUME
) -> None:
    body = _check_card_fields(card_id, position, body)
    path = _card_path(root, novel_id, card_id, volume)
    if not path.is_file():
        raise NotFound(f"故事卡 {card_id}")
    old = _parse_card(card_id, read_text(path))  # 改内容不能把状态、来源、创建日期冲掉
    write_text(path, _card_text(position, body, old["status"], old["source"], old["created"]))


def set_card_status(root: Path, novel_id: str, card_id: str, status: str, *, volume: str = DEFAULT_VOLUME) -> None:
    if status not in STATUSES:
        raise InvalidInput(f"状态必须是 {' / '.join(STATUSES)}：{status!r}")
    card = read_card(root, novel_id, card_id, volume=volume)
    text = _card_text(card["position"], card["body"], status, card["source"], card["created"])
    write_text(_card_path(root, novel_id, card_id, volume), text)


def delete_card(root: Path, novel_id: str, card_id: str, *, volume: str = DEFAULT_VOLUME) -> None:
    """连这张卡下的章一起删：章只属于这张卡，留下来没有任何入口能读到。"""
    path = _card_path(root, novel_id, card_id, volume)
    if not path.is_file():
        raise NotFound(f"故事卡 {card_id}")
    # 先删章再删卡：Windows 上章文件被占用时删除会报错、卡还在，不会留下读不到的孤儿章
    chapters = card_chapters_dir(root, novel_id, card_id, volume)
    if chapters.is_dir():
        shutil.rmtree(chapters)
    path.unlink()


def read_card(root: Path, novel_id: str, card_id: str, *, volume: str = DEFAULT_VOLUME) -> dict:
    path = _card_path(root, novel_id, card_id, volume)
    if not path.is_file():
        raise NotFound(f"故事卡 {card_id}")
    return _parse_card(card_id, read_text(path))


def read_cards(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> list[dict]:
    """按位置分组（开头、卷中部、卷末尾、未指定），同组内按编号排：组内先后没有含义，只为顺序稳定。"""
    d = _cards_dir(root, novel_id, volume=volume)
    if not d.is_dir():
        return []
    # 只认 ASCII 且形状合格的文件名：isascii 先挡住非 ASCII，再用正则
    ids = [p.stem for p in d.glob("*.md") if p.is_file() and p.stem.isascii() and _CARD_ID.fullmatch(p.stem)]
    cards = [read_card(root, novel_id, i, volume=volume) for i in ids]
    rank = {pos: n for n, pos in enumerate(POSITIONS)}
    return sorted(cards, key=lambda c: (rank.get(c["position"], len(POSITIONS)), c["id"]))


def latest_card(root: Path, novel_id: str, *, volume: str = DEFAULT_VOLUME) -> dict | None:
    """卡文件修改时间最晚的一张；没有卡返回 None。时间相同按编号取大的，结果才稳定。"""
    cards = read_cards(root, novel_id, volume=volume)
    return max(
        cards,
        key=lambda c: (_card_path(root, novel_id, c["id"], volume).stat().st_mtime_ns, c["id"]),
        default=None,
    )


# ---- 章：挂在故事卡下，没有全书章号，只有本卡第几章 ----


def card_chapters_dir(root: Path, novel_id: str, card_id: str, volume: str = DEFAULT_VOLUME) -> Path:
    check_card_id(card_id)
    return _cards_dir(root, novel_id, volume=volume) / card_id


def _chapter_nos(d: Path) -> list[int]:
    """章文件夹里所有 NNNN.md 的章号，升序；文件夹不存在返回空列表。"""
    if not d.is_dir():
        return []
    # 只认 ASCII 数字：str.isdigit() 对 "²" 这类字符也是 True，int() 会抛错
    return sorted(int(p.stem) for p in d.glob("*.md") if p.stem.isascii() and p.stem.isdigit())


def _one_line(title: str) -> str:
    return title.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")  # 标题只占一行


def chapter_text(title: str, body: str, partial: bool = False) -> str:
    """章文件（和 ref 里章的文本）的格式：可选的"未写完"文件头、"# 标题"、空行、正文。"""
    head = f"---\nstatus: {PARTIAL}\n---\n" if partial else ""
    return f"{head}# {_one_line(title)}\n\n{body}"


def parse_chapter_text(text: str) -> tuple[str, str, bool]:
    """chapter_text 的逆：(标题, 正文, 是否未写完)。没有标题行就整篇当正文。"""
    partial = False
    if text.startswith("---"):  # 只有以 --- 开头才可能有文件头；其余原样保留正文的首尾空白
        try:
            post = frontmatter.loads(text)
            if not isinstance(post.metadata, dict):
                raise ValueError
            text, partial = post.content, post.metadata.get("status") == PARTIAL
        except Exception:  # 用户手改坏了：整篇当正文
            pass
        if text == "#":  # 标题和正文都空的"# "，文件头解析时被去掉了尾部空格
            text = "# "
    if not text.startswith("# "):  # 用户手改过，没有标题行：整个文件当正文
        return "", text, partial
    first, _, rest = text.partition("\n")
    if rest.startswith("\n"):  # 标题后紧跟的那个空行不算正文
        rest = rest[1:]
    return first[2:], rest, partial


def _read_chapter(d: Path, no: int) -> dict:
    title, body, partial = parse_chapter_text(read_text(d / f"{no:04d}.md"))
    return {"no": no, "title": title, "body": body, "partial": partial}


def _require_card(root: Path, novel_id: str, card_id: str, volume: str) -> None:
    if not _card_path(root, novel_id, card_id, volume).is_file():
        raise NotFound(f"故事卡 {card_id}")


def add_card_chapter(
    root: Path, novel_id: str, card_id: str, title: str, body: str, *, volume: str = DEFAULT_VOLUME
) -> dict:
    """给这张卡新增一章，内容是 "# 标题"、空行、正文，原样写入。"""
    _require_card(root, novel_id, card_id, volume)
    title = _one_line(title)
    d = card_chapters_dir(root, novel_id, card_id, volume)
    d.mkdir(exist_ok=True)
    no = max(_chapter_nos(d), default=0) + 1
    try:
        write_text(d / f"{no:04d}.md", chapter_text(title, body), exclusive=True)
    except FileExistsError as exc:
        raise InvalidInput(f"故事卡 {card_id} 的第 {no} 章已存在") from exc
    return {"no": no, "title": title, "body": body}


def write_chapter_partial(
    root: Path,
    novel_id: str,
    card_id: str,
    title: str,
    body: str,
    *,
    no: int | None = None,
    volume: str = DEFAULT_VOLUME,
) -> int:
    """把写到一半的章存成"未写完"，返回章号。no 为 None 就分配下一个章号，否则覆盖那一章（流式写作时反复存同一章）。"""
    _require_card(root, novel_id, card_id, volume)
    d = card_chapters_dir(root, novel_id, card_id, volume)
    if no is None:
        no = max(_chapter_nos(d), default=0) + 1
    elif not isinstance(no, int) or isinstance(no, bool) or not 1 <= no <= 9999:
        raise InvalidInput(f"非法的章号: {no!r}")
    d.mkdir(exist_ok=True)
    write_text(d / f"{no:04d}.md", chapter_text(title, body, partial=True))
    return no


def backup_chapter(root: Path, novel_id: str, card_id: str, no: int, *, volume: str = DEFAULT_VOLUME) -> Path | None:
    """重写会把原章覆盖成半成品，原文只在内存里：覆盖前先存一份 NNNN.md.bak（章扫描只认 .md，看不到它），进程被杀也不丢原章。
    已经有 .bak 的话它是上次被杀时留下的、里面才是原章，不覆盖，返回 None（也就不归这次清理）。"""
    d = card_chapters_dir(root, novel_id, card_id, volume)
    source, backup = d / f"{no:04d}.md", d / f"{no:04d}.md.bak"
    if backup.exists():
        return None
    write_text(backup, read_text(source))
    return backup


def finish_chapter(
    root: Path, novel_id: str, card_id: str, no: int, title: str, body: str, *, volume: str = DEFAULT_VOLUME
) -> None:
    """把已有的一章整章覆盖成普通章（去掉"未写完"）。写完一章和手改一章是同一个动作，所以只此一个函数。"""
    _require_card(root, novel_id, card_id, volume)
    d = card_chapters_dir(root, novel_id, card_id, volume)
    if no not in _chapter_nos(d):
        raise NotFound(f"故事卡 {card_id} 的第 {no} 章")
    write_text(d / f"{no:04d}.md", chapter_text(title, body))


def read_card_chapters(
    root: Path,
    novel_id: str,
    card_id: str,
    *,
    include_partial: bool = True,
    before: int | None = None,
    volume: str = DEFAULT_VOLUME,
) -> list[dict]:
    """这张卡下的章，按章号升序；before=N 只要章号小于 N 的（重写第 N 章只带前文）。卡不存在要报错，免得和"还没有章"分不清。"""
    _require_card(root, novel_id, card_id, volume)
    d = card_chapters_dir(root, novel_id, card_id, volume)
    nos = [no for no in _chapter_nos(d) if before is None or no < before]
    chapters = [_read_chapter(d, no) for no in nos]
    return chapters if include_partial else [c for c in chapters if not c["partial"]]
