"""所有文件访问都在这里：一本小说一个目录，别的模块不接触文件路径。

  novel.json      书名、创建时间
  设定/           每份设定一个 md（份数和文件名以 prompts/worldbuild_guide.json 的 docs 为准）
  正文/           每章一个 md，第一行是 "# 标题"
  规划/卷01/      卷纲.md 是卷纲（自由文本）
  规划/卷01/故事卡/  每张故事卡一个 <编号>.md，位置写在 front matter
  checkpoints.db  LangGraph 的断点（流程运行时的暂存，不是作品内容）

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
断点放在小说目录里，删一本小说 = 删一个目录。
"""

import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import string
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import frontmatter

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

# ---- 页面选的模型：root/settings.json（只存提供方和型号，不存密钥）----

def read_model_choice(root: Path):
    """没有文件、读不了、JSON 坏了或字段不对都按"没有选择"返回 None：用户可能手改过。"""
    try:
        data = json.loads(_read_text(Path(root) / 'settings.json'))
    except (OSError, ValueError, InvalidInput):
        return None
    if not isinstance(data, dict):
        return None
    provider, model = data.get('provider'), data.get('model')
    if not (isinstance(provider, str) and isinstance(model, str) and provider and model):
        return None
    return {'provider': provider, 'model': model}

def write_model_choice(root: Path, provider: str, model: str) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    _write_text(root / 'settings.json', json.dumps({'provider': provider, 'model': model}, ensure_ascii=False))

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


def rename(root: Path, novel_id: str, title: str) -> None:
    """只改书名，保留 created_at 和 novel.json 里的其他字段。"""
    title = title.strip()
    if not title:
        raise InvalidInput('书名不能为空')
    path = _novel_dir(root, novel_id) / 'novel.json'
    try:
        meta = json.loads(_read_text(path))
    except ValueError as exc:
        raise InvalidInput(f'novel.json 不是合法的 JSON：{exc}') from exc
    if not isinstance(meta, dict):
        raise InvalidInput('novel.json 的内容必须是对象')
    meta['title'] = title
    _write_text(path, json.dumps(meta, ensure_ascii=False))

def delete(root: Path, novel_id: str) -> None:
    """删掉整本小说（设定、正文、规划、断点库）。删除不可恢复，所以路径只来自校验过的 novel_id
    （32 位十六进制，且目录里有 novel.json），不会误删 root 下别的目录。"""
    shutil.rmtree(_novel_dir(root, novel_id))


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


# ---- 规划：规划/卷01/ 下一份卷纲 + 每张故事卡一个 md ----

POSITIONS = ('开头', '卷中部', '卷末尾')
_VOLUME = '卷01'  # 现在只有第一卷，但路径里先留这一层，以后加卷不用搬文件
_CARD_ID = re.compile(r'[0-9a-z]{3,8}')  # 挡住 ../ 之类路径；编号只是名字，不代表顺序
_CARD_ID_CHARS = string.ascii_lowercase + string.digits

def _plan_dir(root: Path, novel_id: str) -> Path:
    return _novel_dir(root, novel_id) / '规划' / _VOLUME

def _cards_dir(root: Path, novel_id: str) -> Path:
    return _plan_dir(root, novel_id) / '故事卡'

def _check_card_id(card_id) -> None:
    if not isinstance(card_id, str) or not _CARD_ID.fullmatch(card_id):
        raise InvalidInput(f'非法的 card_id: {card_id!r}')

def _card_path(root: Path, novel_id: str, card_id: str) -> Path:
    _check_card_id(card_id)
    return _cards_dir(root, novel_id) / f'{card_id}.md'

def _check_card_fields(card_id: str, position: str, body: str) -> str:
    """校验故事卡的各字段，返回去掉首尾空白的正文。"""
    _check_card_id(card_id)
    if position != '' and position not in POSITIONS:
        raise InvalidInput(f'非法的位置: {position!r}')
    if not isinstance(body, str) or not body.strip():
        raise InvalidInput('故事卡内容不能为空')
    return body.strip()

def _card_text(position: str, body: str) -> str:
    if not position:  # 没有位置就不写 front matter，文件就是正文
        return body + '\n'
    return frontmatter.dumps(frontmatter.Post(body, position=position)) + '\n'

def card_title(body: str) -> str:
    """正文第一个非空行去掉行首 # 和空白。标题的约定只在这一处定义，模型提示和前端列表都用它，别处不要各写一份。"""
    for line in body.split('\n'):
        line = line.strip()
        if line:
            return line.lstrip('#').lstrip()
    return ''

def _parse_card(card_id: str, text: str) -> dict:
    """用户可能手改过文件：front matter 坏了就整个文件当正文，位置缺失或不认识当未指定。"""
    try:
        post = frontmatter.loads(text)
        body, meta = post.content, post.metadata
        if not isinstance(meta, dict):
            raise ValueError
    except Exception:
        body, meta = text, {}
    position = meta.get('position')
    if position not in POSITIONS:
        position = ''
    body = body.strip()
    return {'id': card_id, 'position': position, 'title': card_title(body), 'body': body}

def read_outline(root: Path, novel_id: str) -> str:
    path = _plan_dir(root, novel_id) / '卷纲.md'
    return _read_text(path) if path.is_file() else ''

def write_outline(root: Path, novel_id: str, text: str) -> None:
    d = _plan_dir(root, novel_id)
    if not isinstance(text, str) or not text.strip():
        raise InvalidInput('卷纲不能为空')
    d.mkdir(parents=True, exist_ok=True)
    _write_text(d / '卷纲.md', text)

def new_card_id(root: Path, novel_id: str) -> str:
    d = _cards_dir(root, novel_id)
    while True:
        card_id = ''.join(secrets.choice(_CARD_ID_CHARS) for _ in range(3))
        if not (d / f'{card_id}.md').exists():
            return card_id

def add_card(root: Path, novel_id: str, card_id: str, position: str, body: str) -> dict:
    body = _check_card_fields(card_id, position, body)
    path = _card_path(root, novel_id, card_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_text(path, _card_text(position, body), exclusive=True)
    except FileExistsError as exc:
        raise InvalidInput(f'故事卡 {card_id} 已存在') from exc
    return {'id': card_id, 'position': position, 'title': card_title(body), 'body': body}

def write_card(root: Path, novel_id: str, card_id: str, position: str, body: str) -> None:
    body = _check_card_fields(card_id, position, body)
    path = _card_path(root, novel_id, card_id)
    if not path.is_file():
        raise NotFound(f'故事卡 {card_id}')
    _write_text(path, _card_text(position, body))

def delete_card(root: Path, novel_id: str, card_id: str) -> None:
    path = _card_path(root, novel_id, card_id)
    if not path.is_file():
        raise NotFound(f'故事卡 {card_id}')
    path.unlink()

def read_card(root: Path, novel_id: str, card_id: str) -> dict:
    path = _card_path(root, novel_id, card_id)
    if not path.is_file():
        raise NotFound(f'故事卡 {card_id}')
    return _parse_card(card_id, _read_text(path))

def read_cards(root: Path, novel_id: str) -> list[dict]:
    """按位置分组（开头、卷中部、卷末尾、未指定），同组内按编号排：组内先后没有含义，只为顺序稳定。"""
    d = _cards_dir(root, novel_id)
    if not d.is_dir():
        return []
    # 只认 ASCII 且形状合格的文件名：isascii 先挡住非 ASCII，再用正则
    ids = [p.stem for p in d.glob('*.md') if p.is_file() and p.stem.isascii() and _CARD_ID.fullmatch(p.stem)]
    cards = [read_card(root, novel_id, i) for i in ids]
    rank = {pos: n for n, pos in enumerate(POSITIONS)}
    return sorted(cards, key=lambda c: (rank.get(c['position'], len(POSITIONS)), c['id']))
