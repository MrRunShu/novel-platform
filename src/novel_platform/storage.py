"""所有文件访问都在这里：一本小说一个目录，别的模块不接触文件路径。

  novel.json      书名、创建时间
  设定/           每份设定一个 md（份数和文件名以 prompts/worldbuild_guide.json 的 docs 为准）
  正文/           每章一个 md，第一行是 "# 标题"
  checkpoints.db  LangGraph 的断点（流程运行时的暂存，不是作品内容）

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
断点放在小说目录里，删一本小说 = 删一个目录。
"""

import json
import os
import re
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from novel_platform.errors import InvalidInput, NotFound

_ID = re.compile(r'[0-9a-f]{32}')  # uuid4().hex 的形状：斜杠、点、盘符、大写都进不来


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as exc:
        raise InvalidInput(f'文件不是 UTF-8 编码：{path.name}，请另存为 UTF-8') from exc

def _write_text(path: Path, text: str, exclusive: bool = False) -> None:
    if exclusive:  # 排他创建：目标已存在就抛 FileExistsError，不覆盖
        with open(path, 'x', encoding='utf-8', newline='\n') as f:
            f.write(text)
        return
    fmd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fmd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def write_docs(root: Path, novel_id: str, docs: dict, names) -> None:
    for name in docs:
        if name not in names:
            raise InvalidInput(f'不认识的设定文件名{name!r}')
    d = _docs_dir(root, novel_id)
    d.mkdir(exist_ok=True)
    for name in docs:
        _write_text(d / f'{name}.md', docs[name])

def read_docs(root: Path, novel_id: str, names) -> dict[str, str]:
    d = _docs_dir(root, novel_id)
    docs_dict = {}
    for name in names:
        file_path = d / f'{name}.md'
        if file_path.is_file():
            docs_dict[name] = _read_text(file_path)
        else:
            docs_dict[name] = ''

    return docs_dict

def _docs_dir(root: Path, novel_id: str) -> Path:
    return _novel_dir(root, novel_id) / '设定'

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _dir(root: Path, novel_id: str) -> Path:
    """根目录 + id -> 小说目录。id 必须是 32 位小写十六进制：这是唯一的输入校验，挡住 ../ 之类的路径。"""
    if not isinstance(novel_id, str) or not _ID.fullmatch(novel_id):
        raise InvalidInput(f'非法的 novel_id: {novel_id!r}')
    return root / novel_id

def _novel_dir(root: Path, novel_id: str) -> Path:
    """检查这本小说存在，并返回目录"""
    d = _dir(root, novel_id)
    if not (d / 'novel.json').is_file():
        raise NotFound(f'小说{novel_id}')
    return d

def get_meta(root: Path, novel_id: str) -> dict:
    d = _novel_dir(root, novel_id)
    d = d / 'novel.json'
    try:
        meta = json.loads(_read_text(d))
    except ValueError as exc:  # JSON 坏了（UnicodeDecodeError 已在 _read_text 里转成 InvalidInput）
        raise InvalidInput(f'novel.json 不是合法的 JSON：{exc}') from exc
    if not isinstance(meta, dict):
        raise InvalidInput('novel.json 的内容必须是对象')
    return {'title': meta.get('title', ''), 'created_at': meta.get('created_at', '')}

def create(root: Path, title: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    novel_id = uuid.uuid4().hex
    d = _dir(root, novel_id)
    d.mkdir()
    _write_text(d / 'novel.json', json.dumps({'title': title, 'created_at': _now()}, ensure_ascii=False))
    return novel_id


@contextmanager
def checkpoints(root: Path, novel_id: str):
    """打开这本小说的断点库（checkpoints.db），给 LangGraph 的 SqliteSaver 用。"""
    # check_same_thread=False：LangGraph 可能在别的线程里跑节点；同一时刻只有一个线程在用它。
    conn = sqlite3.connect(_novel_dir(root, novel_id) / 'checkpoints.db', check_same_thread=False)
    try:
        yield conn
    finally:
        conn.close()


def list_all(root: Path) -> list[dict]:
    out = []
    for entry in root.iterdir() if root.is_dir() else []:
        if not _ID.fullmatch(entry.name):
            continue
        try:
            meta = get_meta(root, entry.name)
        except (NotFound, InvalidInput, OSError):  # 缺文件、读不了、JSON 坏了或编码错：跳过，不让一个坏目录拖垮整个列表
            continue
        out.append({'novel_id': entry.name, 'title': meta['title'], 'created_at': meta['created_at']})
    return sorted(out, key=lambda n: n['created_at'])


# ---- 章节：正文/ 下每章一个 md ----

def _chapters_dir(root: Path, novel_id: str) -> Path:
    return _novel_dir(root, novel_id) / '正文'

def _chapter_path(root: Path, novel_id, no) -> Path:
    return _chapters_dir(root, novel_id) / f'{no:04d}.md'

def _chapter_nos(root: Path, novel_id: str) -> list[int]:
    """正文/ 里所有 NNNN.md 的章号，升序；目录不存在返回空列表。"""
    d = _chapters_dir(root, novel_id)
    if not d.is_dir():
        return []
    # 只认 ASCII 数字：str.isdigit() 对 "²" 这类字符也是 True，int() 会抛错
    return sorted(int(p.stem) for p in d.glob('*.md') if p.stem.isascii() and p.stem.isdigit())


def next_chapter_no(root, novel_id) -> int:
    return max(_chapter_nos(root, novel_id), default=0) + 1


def add_chapter(root: Path, novel_id: str, title: str, body: str) -> dict:
    """新增一章，内容是 "# 标题"、空行、正文，原样写入。"""
    title = title.replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ')  # 标题只占一行
    _chapters_dir(root, novel_id).mkdir(exist_ok=True)
    no = next_chapter_no(root, novel_id)
    _write_text(_chapter_path(root, novel_id, no), f'# {title}\n\n{body}', exclusive=True)
    return {'no': no, 'title': title, 'body': body}


def get_chapter(root: Path, novel_id: str, no: int) -> dict:
    path = _chapter_path(root, novel_id, no)
    if not path.is_file():
        raise NotFound(f'章节 {no}')
    text = _read_text(path)
    if not text.startswith('# '):  # 用户手改过，没有标题行：整个文件当正文
        return {'no': no, 'title': '', 'body': text}
    first, _, rest = text.partition('\n')
    if rest.startswith('\n'):  # 标题后紧跟的那个空行不算正文
        rest = rest[1:]
    return {'no': no, 'title': first[2:], 'body': rest}


def last_chapter(root: Path, novel_id: str):
    nos = _chapter_nos(root, novel_id)
    return get_chapter(root, novel_id, nos[-1]) if nos else None


def list_chapters(root: Path, novel_id: str) -> list[dict]:
    chapters = (get_chapter(root, novel_id, no) for no in _chapter_nos(root, novel_id))
    return [{'no': c['no'], 'title': c['title']} for c in chapters]
