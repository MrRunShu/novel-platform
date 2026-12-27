"""把外来的一份东西读成几个还没装的 Skill。只在内存里读，什么都不写进硬盘，附带的程序不打开。

外来的东西一概不信：有几份、多大、路径往哪指，都在这里挡一次，装好以后不再查。
"""

import io
import re
import stat
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import yaml

from novel_platform.errors import InvalidInput

MAIN = "SKILL.md"
NAME_MAX, WHEN_MAX, TEXT_MAX = 40, 120, 20_000
FILES_MAX = 20  # 一个 Skill 最多几份参考文件
SIZE_MAX, COUNT_MAX = 20 * 1024 * 1024, 500  # 一次上传、解开以后，各自最多多大、多少份文件
_PATH_MAX = 150
_HEAD_MAX = 8000
_SHOWN_PATH_MAX = 200
_TEXTS = (".md", ".txt")
_JUNK = re.compile(r"(?:^|/)(?:__MACOSX|\.git|\.DS_Store|Thumbs\.db|desktop\.ini)(?:/|$)", re.IGNORECASE)
_HEAD = re.compile(r"\s*---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", re.DOTALL)
_HEAD_CELL = re.compile(r"[\w-]+[ \t]*:")
_TITLE = re.compile(r"^#[ \t]+(.+)$", re.MULTILINE)
_NEWLINE = re.compile("\r\n|[\r\x0b\x0c\x85\u2028\u2029]")
# 看不见的字：能藏话给模型看，人在页面上却看不到
_HIDDEN = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)
_NOT_IN_NAMES = re.compile(r'[<>:"|?*\x00-\x1f]')  # Windows 不让用；冒号还会写进别的文件的暗处
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.IGNORECASE)


@dataclass(frozen=True)
class Found:
    """一个还没装的 Skill。when 空着是没写，作者补上才能装。files 是参考文件 {相对路径: 文字}，programs 只有名字。
    from_file 是正文取自哪个文件，取自 SKILL.md 时是空的。notes 是要让作者看着改的几句话。"""

    name: str
    when: str
    body: str
    files: dict[str, str] = field(default_factory=dict)
    programs: list[str] = field(default_factory=list)
    from_file: str = ""
    notes: list[str] = field(default_factory=list)


def read(files: list[tuple[str, bytes]], inside: str = "") -> list[Found]:
    """files 是 [(路径, 内容)]：一份 .md，一个压缩包，或一个文件夹里的几份。inside 是只要压缩包里（最外一层之下）的哪个文件夹。
    读不了、超了、一个 Skill 都没有，抛 InvalidInput 说清是哪一条。"""
    if not files:
        raise InvalidInput("没有收到文件")
    if len(files) > COUNT_MAX:
        raise InvalidInput(f"文件太多：一次最多 {COUNT_MAX} 份")
    if sum(len(data) for _, data in files) > SIZE_MAX:
        raise too_big("这些文件")
    name, data = files[0]
    if len(files) == 1 and not _is_text(name):
        if not data.startswith(b"PK"):
            raise InvalidInput(f"「{_file_name(name)}」读不了：只认 .md 文件、.zip 压缩包和文件夹")
        return _skills(_unzipped(data, inside), PurePosixPath(_file_name(name)).stem)
    found = {_inside_only(path): data if _is_text(path) else None for path, data in files}
    return _skills({k: v for k, v in found.items() if not _JUNK.search(k)}, "")


def written(name: str, when: str, body: str) -> Found:
    """作者自己写的。"""
    return _found(name, when, body)


def checked(name: str, when: str, body: str) -> tuple[str, str, str]:
    """要存下的三样，理过的；缺了、长了抛 InvalidInput。"""
    name, when, body = one_line(name), one_line(when), clean(body).strip()
    if not name:
        raise InvalidInput("Skill 要有名字")
    if len(name) > NAME_MAX:
        raise InvalidInput(f"Skill 的名字最多 {NAME_MAX} 字：「{name[:NAME_MAX]}…」")
    if not when:
        raise InvalidInput(f"「{name}」还没写什么时候用。AI 靠这一句决定用不用它，请补上")
    if len(when) > WHEN_MAX:
        raise InvalidInput(f"「什么时候用」最多 {WHEN_MAX} 字，现在有 {len(when)} 字")
    if not body:
        raise InvalidInput(f"「{name}」里没有内容")
    if len(body) > TEXT_MAX:
        raise InvalidInput(f"「{name}」的正文有 {len(body)} 字，最多 {TEXT_MAX} 字")
    return name, when, body


def clean(text: str) -> str:
    """换行统一成一种，去掉看不见的字。"""
    return _HIDDEN.sub("", _NEWLINE.sub("\n", text))


def one_line(text: str) -> str:
    return " ".join(clean(text).split())


def split_head(text: str) -> tuple[dict, str, bool]:
    """(开头 --- 之间写的, 后面的正文, 开头那几行读不读得懂)。没有那几行是空的，算读得懂。"""
    head = _HEAD.match(text)
    if head is None:
        return {}, text, True
    try:
        cells = _head_cells(head[1])
    except (yaml.YAMLError, ValueError, RecursionError):
        return ({}, text[head.end() :], False) if _HEAD_CELL.match(head[1].lstrip()) else ({}, text, True)
    return (cells, text[head.end() :], True) if isinstance(cells, dict) else ({}, text, True)


def _head_cells(text: str):
    # 引用套引用，几行字就能展开成几个 G
    if len(text) > _HEAD_MAX or any(isinstance(x, yaml.AliasToken) for x in yaml.scan(text)):
        raise ValueError("开头那几行不正常")
    return yaml.safe_load(text)


def too_big(what: str) -> InvalidInput:
    return InvalidInput(f"{what}太大：最多 {SIZE_MAX // 1024 // 1024} MB")


# ---- 路径和压缩包 ----


def _is_text(path: str) -> bool:
    return path.lower().endswith(_TEXTS)


def _file_name(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name


def _inside_only(raw: str) -> str:
    """理过的相对路径；想跑到外面去的抛 InvalidInput。"""
    path = clean(raw).replace("\\", "/")
    parts = path.split("/")
    if path.startswith("/") or re.match(r"[A-Za-z]:", path) or ".." in parts:
        raise InvalidInput(f"里面有一份文件的路径指到了外面，没有读：{one_line(raw)[:_SHOWN_PATH_MAX]}")
    return "/".join(x for x in parts if x not in ("", "."))


def _unzipped(data: bytes, inside: str) -> dict[str, bytes | None]:
    """{路径: 内容}，不是文字的内容是 None，没有解开。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            return dict(_entries(box, inside.strip("/")))
    except InvalidInput:
        raise
    except Exception as exc:  # 外来的包坏法太多，抛什么的都有
        raise InvalidInput("这个压缩包打不开：坏了，或加了密码") from exc


def _entries(box: zipfile.ZipFile, inside: str) -> Iterator[tuple[str, bytes | None]]:
    count = declared = unpacked = 0
    for info in box.infolist():
        path = _inside_only(_zip_name(info))
        if inside:
            _, _, path = path.partition("/")  # 最外一层是「仓库名-分支名」
            if not path.startswith(f"{inside}/"):
                continue
        if info.is_dir() or not path or _JUNK.search(path):
            continue
        count, declared = count + 1, declared + info.file_size
        if count > COUNT_MAX:
            raise InvalidInput(f"压缩包里的文件太多：最多 {COUNT_MAX} 份")
        if declared > SIZE_MAX:
            raise too_big("压缩包解开以后")
        if stat.S_ISLNK(info.external_attr >> 16) or not _is_text(path):  # 快捷方式指到哪里不知道，不跟过去
            yield path, None
            continue
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):  # 别的压法，一开始就能要走几个 G 内存
            raise InvalidInput("这个压缩包的压缩方式不认识，请用普通的 .zip 重新压一遍")
        with box.open(info) as f:
            text = f.read(SIZE_MAX - unpacked + 1)  # 包里写的大小可以是假的，边解边数
        unpacked += len(text)
        if unpacked > SIZE_MAX:
            raise too_big("压缩包解开以后")
        yield path, text


def _zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:  # 写明了是 UTF-8
        return info.filename
    raw = info.filename.encode("cp437", "replace")  # 没写明的，zipfile 一律当 cp437 读，中文就乱了
    return _decoded(raw) or info.filename


# ---- 分成一个个 Skill ----


def _skills(entries: dict[str, bytes | None], outer: str) -> list[Found]:
    """outer 是压缩包的名字：SKILL.md 就在最外面、又没写名字时用。"""
    mains = [x for x in entries if PurePosixPath(x).name.lower() == MAIN.lower()]
    lone = not mains
    if lone:
        mains = [x for x in entries if x.lower().endswith(".md")]
        if not mains:
            raise InvalidInput(f"里面没有 {MAIN}，也没有别的 .md 文件")
        if len(mains) > 1:
            raise InvalidInput(f"里面没有 {MAIN}，有 {len(mains)} 份 .md，分不清哪一份是。请只选那一份")
    homes = {PurePosixPath(x).parent: x for x in mains}
    owned: dict[str, dict[str, bytes | None]] = {x: {} for x in mains}
    for path, data in entries.items():
        home = next((p for p in PurePosixPath(path).parents if p in homes), None)  # 套着放的，归最近的那一个
        if path not in owned and home is not None:
            owned[homes[home]][str(PurePosixPath(path).relative_to(home))] = data
    return [_one(x, entries[x], beside, outer, lone) for x, beside in owned.items()]


def _one(path: str, data: bytes | None, beside: dict[str, bytes | None], outer: str, lone: bool) -> Found:
    if data is None:
        raise InvalidInput(f"「{path}」是个快捷方式，不跟过去读。请选它指着的那一份")
    cells, body, clear = split_head(_text(path, data))
    title = _TITLE.search(body)
    place = PurePosixPath(path)
    fallback = place.stem if lone else place.parent.name or outer
    name = _said(cells.get("name")) or one_line(title[1] if title else "") or one_line(fallback)
    files = {x: _reference(x, text) for x, text in beside.items() if text is not None}
    if len(files) > FILES_MAX:
        raise InvalidInput(f"「{name}」带了 {len(files)} 份参考文件，最多 {FILES_MAX} 份")
    if len({x.casefold() for x in files}) < len(files):
        raise InvalidInput(f"「{name}」里有两份参考文件只差大小写，存不下来")
    programs = [one_line(x)[:_SHOWN_PATH_MAX] for x, text in beside.items() if text is None]
    notes = [] if clear else ["文件开头那几行读不懂，名字和「什么时候用」请对一下、补上"]
    return _found(name, _said(cells.get("description")), body, files, programs, path if lone else "", notes)


def _found(name: str, when: str, body: str, files=None, programs=None, from_file: str = "", notes=()) -> Found:
    notes, when = list(notes), one_line(when)
    if len(when) > WHEN_MAX:
        notes.append(f"「什么时候用」原来有 {len(when)} 字，只留了前 {WHEN_MAX} 字，请看着改")
        when = when[:WHEN_MAX]
    name, _, body = checked(name, when or "没写", body)  # 没写的先收下，装的时候才非有不可
    return Found(name, when, body, files or {}, programs or [], from_file, notes)


def _said(value) -> str:
    return one_line(str(value)) if isinstance(value, (str, int, float)) else ""


def _reference(path: str, data: bytes) -> str:
    parts = path.split("/")
    if len(path) > _PATH_MAX:
        raise InvalidInput(f"参考文件的路径太长：{path[:_PATH_MAX]}…")
    if any(_NOT_IN_NAMES.search(x) or _DEVICE.fullmatch(x) or x != x.rstrip(". ") for x in parts):
        raise InvalidInput(f"参考文件的名字在这台电脑上用不了：{one_line(path)}")
    text = _text(path, data)
    if len(text) > TEXT_MAX:
        raise InvalidInput(f"参考文件「{path}」有 {len(text)} 字，最多 {TEXT_MAX} 字")
    return text


def _text(path: str, data: bytes) -> str:
    text = _decoded(data)
    if text is None:
        raise InvalidInput(f"「{path}」不是 UTF-8 或 GBK 编码的文字，请另存为 UTF-8")
    return clean(text)


def _decoded(data: bytes) -> str | None:
    for encoding in ("utf-8-sig", "gb18030"):  # 后一个包着 GBK
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None
