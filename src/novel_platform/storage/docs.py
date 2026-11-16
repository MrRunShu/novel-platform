import re
from pathlib import Path

from pathvalidate import ValidationError, validate_filename

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage.files import file_lock, read_text, write_text
from novel_platform.storage.novels import novel_dir


def _docs_dir(root: Path, novel_id: str) -> Path:
    return novel_dir(root, novel_id) / "设定"


# ---- 按类别文件夹存设定：设定/<类别>/<名字>.md（文件夹=类别，文件=一份设定，派系也是一份设定）----
# storage 不读指导文件：哪些设定属于哪个类别由调用方以 categories={名字: 类别} 传入（保持指导文件顺序）。

FACTION_CATEGORY = "角色设计"  # 派系文件所在的类别；流程里"允许新增派系"也认这个类别
_NAME_MAX = 30
_TAG_LINE = re.compile(r"标签[：:]")
_TAG_SPLIT = re.compile(r"[、,，]")
_H2 = re.compile(r"^## ", re.MULTILINE)


def has_content(text: str) -> bool:
    """去掉标题行（以 # 开头）和空白后还有文字。"""
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())


def check_name(name: str) -> str:
    """设定名和类别名共用：它们都会成为文件名/文件夹名，所以按 Windows 文件名规则校验，返回原名。
    "."、".." 和点开头的名字也拒绝：它们指向当前目录、上级目录或隐藏文件。"""
    if not isinstance(name, str) or not name.strip():
        raise InvalidInput("名字不能为空")
    if name.startswith("."):
        raise InvalidInput(f"名字不能以 . 开头：{name!r}")
    if "/" in name or "\\" in name:
        raise InvalidInput(f"名字不能含 / 或 \\：{name!r}")
    if len(name) > _NAME_MAX:
        raise InvalidInput(f"名字不能超过 {_NAME_MAX} 字：{name!r}")
    try:
        validate_filename(name, platform="windows")
    except ValidationError as exc:
        raise InvalidInput(f"名字不能作文件名：{name!r}（{exc.reason.description}）") from exc
    return name


def _is_valid_name(name: str) -> bool:
    try:
        check_name(name)
    except InvalidInput:
        return False
    return True


def _doc_file(root: Path, novel_id: str, category: str, name: str) -> Path:
    return _docs_dir(root, novel_id) / check_name(category) / f"{check_name(name)}.md"


def _category_dirs(root: Path, novel_id: str, categories: dict[str, str]) -> list[Path]:
    """已登记的类别在前（指导文件里首次出现的顺序），作者新建的类别在后（按文件夹创建时间、名字）。"""
    d = _docs_dir(root, novel_id)
    on_disk = {p.name: p for p in d.iterdir() if p.is_dir() and _is_valid_name(p.name)} if d.is_dir() else {}
    registered = list(dict.fromkeys(categories.values()))
    extra = sorted((p for n, p in on_disk.items() if n not in registered), key=lambda p: (p.stat().st_ctime, p.name))
    return [d / c for c in registered] + extra


def list_docs(root: Path, novel_id: str, categories: dict[str, str]) -> list[dict]:
    """[{name, category, text}]：每个类别里先是指导文件登记的（文件不存在则 text 为空），再是作者新增的（按文件名）。"""
    out, seen = [], set()
    for cat_dir in _category_dirs(root, novel_id, categories):
        cat = cat_dir.name
        names = [n for n, c in categories.items() if c == cat]
        if cat_dir.is_dir():
            names += sorted(
                p.stem
                for p in cat_dir.glob("*.md")
                if p.is_file() and _is_valid_name(p.stem) and p.stem not in categories
            )
        for name in names:
            if name in seen:  # 全局唯一：手工复制出的同名文件只认先出现的
                continue
            seen.add(name)
            path = cat_dir / f"{name}.md"
            out.append({"name": name, "category": cat, "text": read_text(path) if path.is_file() else ""})
    return out


def doc_path(root: Path, novel_id: str, name: str, categories: dict[str, str]) -> Path:
    """已登记的设定按 categories 定位（文件可以还不存在）；其余的到各类别文件夹里找，找不到 NotFound。"""
    if name in categories:
        return _doc_file(root, novel_id, categories[name], name)
    for cat_dir in _category_dirs(root, novel_id, categories):
        path = cat_dir / f"{check_name(name)}.md"
        if path.is_file():
            return path
    raise NotFound(f"设定{name}")


def read_doc(root: Path, novel_id: str, name: str, categories: dict[str, str]) -> str:
    path = doc_path(root, novel_id, name, categories)
    return read_text(path) if path.is_file() else ""


def write_doc(root: Path, novel_id: str, name: str, text: str, categories: dict[str, str]) -> None:
    path = doc_path(root, novel_id, name, categories)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, text)


def doc_exists(root: Path, novel_id: str, name: str, categories: dict[str, str]) -> bool:
    try:
        return doc_path(root, novel_id, name, categories).is_file()
    except NotFound:
        return False


def create_doc(root: Path, novel_id: str, category: str, name: str, text: str, categories: dict[str, str]) -> None:
    """新建一份设定。名字在整本书内唯一，不论类别；指导文件登记的名字也算占用。"""
    path = _doc_file(root, novel_id, category, name)
    if name in categories or doc_exists(root, novel_id, name, categories):
        raise InvalidInput(f"已有同名设定：{name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_text(path, text, exclusive=True)
    except FileExistsError as exc:
        raise InvalidInput(f"已有同名设定：{name}") from exc


def create_faction(root: Path, novel_id: str, name: str, categories: dict[str, str]) -> None:
    # 零字节而不是只写标题行：这样 has_content 为 False，页面不会误判成"已有内容"
    create_doc(root, novel_id, FACTION_CATEGORY, name, "", categories)


def ensure_default_factions(root: Path, novel_id: str, categories: dict[str, str]) -> None:
    """新书创建后调用：把指导文件里属于角色设计的设定建成零字节文件，已有的不动。"""
    for name, cat in categories.items():
        if cat != FACTION_CATEGORY:
            continue
        path = _doc_file(root, novel_id, cat, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_text(path, "", exclusive=True)
        except FileExistsError:
            pass


# ---- 派系文件的内部结构：前言（派系介绍）+ 若干 "## 人名" 小节 ----


def _trim_blank_lines(lines: list[str]) -> str:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def parse_person(name: str, lines: list[str]) -> dict:
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    tags: list[str] = []
    if first is not None and (m := _TAG_LINE.match(lines[first].strip())):
        tags = [t.strip() for t in _TAG_SPLIT.split(lines[first].strip()[m.end() :]) if t.strip()]
        lines = lines[first + 1 :]
    return {"name": name, "tags": tags, "body": _trim_blank_lines(lines)}


def split_doc(text: str) -> tuple[str, list[dict]]:
    """切成 (前言, 人物列表)。只认以 "## " 开头的行；"### " 不切。
    不处理代码块里的 "## "（YAGNI：设定文本里不会有代码块，写入时也拒绝正文里的 "## "）。"""
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        else:
            (sections[-1][1] if sections else intro).append(line)
    return _trim_blank_lines(intro), [parse_person(n, ls) for n, ls in sections]


def join_doc(intro: str, people: list[dict]) -> str:
    """split_doc 的逆。"""
    blocks = [intro.strip("\n")] if intro.strip() else []
    for p in people:
        head = f"## {p['name']}"
        if p["tags"]:
            head += "\n标签：" + "、".join(p["tags"])
        blocks.append(head + (f"\n\n{p['body']}" if p["body"] else ""))
    return "\n\n".join(blocks) + "\n" if blocks else ""


def _check_no_h2(text: str, what: str) -> None:
    if _H2.search(text):
        raise InvalidInput(f'{what}里不能有以 "## " 开头的行（会被当成新的人物）')


def check_person(person: dict) -> dict:
    name = person.get("name")
    if not isinstance(name, str) or not name.strip():
        raise InvalidInput("人物名字不能为空")
    if "\n" in name or "\r" in name or "#" in name or len(name) > _NAME_MAX:
        raise InvalidInput(f"人物名字要单行、不含 #、不超过 {_NAME_MAX} 字：{name!r}")
    tags = [t.strip() for t in person.get("tags", [])]
    if any(not t or _TAG_SPLIT.search(t) or "\n" in t for t in tags):
        raise InvalidInput("标签不能为空，也不能含顿号、逗号或换行")
    body = person.get("body", "")
    _check_no_h2(body, "人物描述")
    return {"name": name.strip(), "tags": tags, "body": body.strip("\n")}


def edit_faction(root: Path, novel_id: str, faction: str, categories: dict[str, str], edit) -> None:
    """读—改—写一个派系文件。同一文件的多个编辑会并发（流程、聊天、手改），所以整个过程持锁。"""
    with file_lock:
        intro, people = split_doc(read_doc(root, novel_id, faction, categories))
        intro, people = edit(intro, people)
        write_doc(root, novel_id, faction, join_doc(intro, people), categories)


def add_person(root: Path, novel_id: str, faction: str, person: dict, categories: dict[str, str]) -> None:
    person = check_person(person)

    def edit(intro, people):
        if any(p["name"] == person["name"] for p in people):
            raise InvalidInput(f"这个派系里已有人物：{person['name']}")
        return intro, [*people, person]

    edit_faction(root, novel_id, faction, categories, edit)


def set_person(root: Path, novel_id: str, faction: str, name: str, person: dict, categories: dict[str, str]) -> None:
    person = check_person(person)

    def edit(intro, people):
        idx = next((i for i, p in enumerate(people) if p["name"] == name), None)
        if idx is None:
            raise NotFound(f"人物{name}")
        if any(p["name"] == person["name"] for i, p in enumerate(people) if i != idx):
            raise InvalidInput(f"这个派系里已有人物：{person['name']}")
        people[idx] = person
        return intro, people

    edit_faction(root, novel_id, faction, categories, edit)


def set_faction_intro(root: Path, novel_id: str, faction: str, intro: str, categories: dict[str, str]) -> None:
    _check_no_h2(intro, "派系介绍")
    edit_faction(root, novel_id, faction, categories, lambda _old, people: (intro, people))
