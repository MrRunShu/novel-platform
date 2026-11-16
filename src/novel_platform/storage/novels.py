import json
import re
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage.files import now, read_text, write_text

_ID = re.compile(r"[0-9a-f]{32}")  # uuid4().hex 的形状：斜杠、点、盘符、大写都进不来


# ---- 页面选的模型：root/settings.json（只存提供方和型号，不存密钥）----


def read_model_choice(root: Path):
    """没有文件、读不了、JSON 坏了或字段不对都按"没有选择"返回 None：用户可能手改过。"""
    try:
        data = json.loads(read_text(Path(root) / "settings.json"))
    except (OSError, ValueError, InvalidInput):
        return None
    if not isinstance(data, dict):
        return None
    provider, model = data.get("provider"), data.get("model")
    if not (isinstance(provider, str) and isinstance(model, str) and provider and model):
        return None
    return {"provider": provider, "model": model}


def write_model_choice(root: Path, provider: str, model: str) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    write_text(root / "settings.json", json.dumps({"provider": provider, "model": model}, ensure_ascii=False))


def _dir(root: Path, novel_id: str) -> Path:
    """根目录 + id -> 小说目录。id 必须是 32 位小写十六进制：这是唯一的输入校验，挡住 ../ 之类的路径。"""
    if not isinstance(novel_id, str) or not _ID.fullmatch(novel_id):
        raise InvalidInput(f"非法的 novel_id: {novel_id!r}")
    return root / novel_id


def novel_dir(root: Path, novel_id: str) -> Path:
    """检查这本小说存在，并返回目录"""
    d = _dir(root, novel_id)
    if not (d / "novel.json").is_file():
        raise NotFound(f"小说{novel_id}")
    return d


def get_meta(root: Path, novel_id: str) -> dict:
    d = novel_dir(root, novel_id)
    d = d / "novel.json"
    try:
        meta = json.loads(read_text(d))
    except ValueError as exc:  # JSON 坏了（UnicodeDecodeError 已在 read_text 里转成 InvalidInput）
        raise InvalidInput(f"novel.json 不是合法的 JSON：{exc}") from exc
    if not isinstance(meta, dict):
        raise InvalidInput("novel.json 的内容必须是对象")
    return {"title": meta.get("title", ""), "created_at": meta.get("created_at", "")}


def create(root: Path, title: str) -> str:
    root.mkdir(parents=True, exist_ok=True)
    novel_id = uuid.uuid4().hex
    d = _dir(root, novel_id)
    d.mkdir()
    write_text(d / "novel.json", json.dumps({"title": title, "created_at": now()}, ensure_ascii=False))
    return novel_id


def rename(root: Path, novel_id: str, title: str) -> None:
    """只改书名，保留 created_at 和 novel.json 里的其他字段。"""
    title = title.strip()
    if not title:
        raise InvalidInput("书名不能为空")
    path = novel_dir(root, novel_id) / "novel.json"
    try:
        meta = json.loads(read_text(path))
    except ValueError as exc:
        raise InvalidInput(f"novel.json 不是合法的 JSON：{exc}") from exc
    if not isinstance(meta, dict):
        raise InvalidInput("novel.json 的内容必须是对象")
    meta["title"] = title
    write_text(path, json.dumps(meta, ensure_ascii=False))


def delete(root: Path, novel_id: str) -> None:
    """删掉整本小说（设定、正文、规划、断点库）。删除不可恢复，所以路径只来自校验过的 novel_id
    （32 位十六进制，且目录里有 novel.json），不会误删 root 下别的目录。"""
    shutil.rmtree(novel_dir(root, novel_id))


@contextmanager
def checkpoints(root: Path, novel_id: str):
    """打开这本小说的断点库（checkpoints.db），给 LangGraph 的 SqliteSaver 用。"""
    # check_same_thread=False：LangGraph 可能在别的线程里跑节点；同一时刻只有一个线程在用它。
    conn = sqlite3.connect(novel_dir(root, novel_id) / "checkpoints.db", check_same_thread=False)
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
        out.append({"novel_id": entry.name, "title": meta["title"], "created_at": meta["created_at"]})
    return sorted(out, key=lambda n: n["created_at"])
