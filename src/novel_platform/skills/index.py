"""技巧库的向量索引：把每个文件的 search_text 变成一串数字（向量），存在库目录下，下次直接读。

只管「变成向量、存起来」；怎么比远近、挑哪几个由 retrieve 管。
向量化函数由外面注入（app.py 用 Gemini 的向量接口；测试用假的）：这个模块不 import 任何模型库，
没注入就等于检索不可用，调用方（retrieve.find）会退回「不加技巧」，不影响写作。

缓存文件 <技巧库目录>/.index.npz，里面存向量化器的 identity、库的 stamp、每个文件的 id 和向量，
任何一个变了就重建。394 个向量只有一两兆，所以用 numpy 文件，不装向量数据库。
"""

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import numpy as np

from novel_platform.skills import library
from novel_platform.stopping import Stopped

_log = logging.getLogger(__name__)

RETRY_AFTER = 60  # 向量接口失败后，这么多秒内不再重试：离线时每次写章预览、每轮聊天都去联网会卡
CACHE_NAME = ".index.npz"


class IndexUnavailable(Exception):
    """向量没法用（没配向量化器、刚失败过还在等待期、接口调不通）。调用方应退回不加技巧。"""


_embed_documents: Callable[[list[str]], list[list[float]]] | None = None
_embed_query: Callable[[str], list[float]] | None = None
_identity = ""  # 向量模型的名字：换了模型，旧向量和新向量不能放在一起比
_installed = 0  # 装上、卸下过几回
_lock = threading.Lock()  # 多个请求线程同时进来，只建一次索引


def set_embedder(
    embed_documents: Callable[[list[str]], list[list[float]]], embed_query: Callable[[str], list[float]], identity: str
) -> None:
    global _embed_documents, _embed_query, _identity, _installed
    _embed_documents, _embed_query, _identity, _installed = embed_documents, embed_query, identity, _installed + 1


def clear_embedder() -> None:
    global _embed_documents, _embed_query, _identity, _installed
    _embed_documents, _embed_query, _identity, _installed = None, None, "", _installed + 1


def has_embedder() -> bool:
    return _embed_documents is not None


def identity() -> str:
    """现在用的向量模型的名字；存下来的向量要记着它，换了模型就不能用了。"""
    return _identity


class Access:
    """用向量接口的一处。失败后的等待期各处记各处的：前文没变成向量，不该让技巧也跟着找不了。换了接口就不用再等。"""

    def __init__(self) -> None:
        self._failed: tuple[int, float] | None = None  # 装的是第几个接口时失败的，什么时候

    def documents(self, texts: list[str], dim: int | None = None) -> np.ndarray:
        """一批资料的向量，一行一个；dim 是每行该有几个数，不给就不管。用不了抛 IndexUnavailable，embed_query 也是。"""
        raw = self._guarded(_embed_documents, texts)
        try:
            matrix = np.asarray(raw, dtype=np.float32)
        except (ValueError, TypeError) as exc:  # 各条向量长度不一样时 numpy 会抛 ValueError
            raise self._unusable(f"向量接口返回的文档向量形状不规整：{exc}") from exc
        if matrix.ndim != 2 or matrix.shape[0] != len(texts) or matrix.shape[1] == 0:
            raise self._unusable(f"向量接口返回的文档向量形状是 {matrix.shape}，应是 ({len(texts)}, 维数)")
        if not np.isfinite(matrix).all():
            raise self._unusable("向量接口返回的文档向量里有的不是数")
        if dim is not None and matrix.shape[1] != dim:
            raise self._unusable(f"文档向量是 {matrix.shape[1]} 维，query 向量是 {dim} 维")
        return matrix

    def query(self, text: str) -> np.ndarray:
        """拿去搜的一句话的向量。"""
        raw = self._guarded(_embed_query, text)
        try:
            vector = np.asarray(raw, dtype=np.float32)
        except (ValueError, TypeError) as exc:
            raise self._unusable(f"向量接口返回的 query 向量形状不规整：{exc}") from exc
        if vector.ndim != 1 or vector.size == 0:
            raise self._unusable(f"向量接口返回的 query 向量形状是 {vector.shape}，应是一维")
        return vector

    def _guarded(self, call: Callable | None, given):
        """调一次向量接口。没配、或刚失败过（还在 RETRY_AFTER 内）直接抛 IndexUnavailable；调失败了记下时间再抛。"""
        if call is None:
            raise IndexUnavailable("没有配置向量化器（要连接 Google Gemini）")
        if self._failed and self._failed[0] == _installed and time.monotonic() - self._failed[1] < RETRY_AFTER:
            raise IndexUnavailable("向量接口刚失败过，稍后再试")
        try:
            return call(given)
        except Stopped:
            raise
        except Exception as exc:  # 接口会抛什么取决于背后的库和网络，这里统一当作「不可用」
            raise self._unusable(f"向量接口调用失败：{exc}") from exc

    def _unusable(self, message: str) -> IndexUnavailable:
        """返回的东西不对（形状不规整、个数不对、维数对不上），和接口调不通一样记下时间，等 RETRY_AFTER 再试，
        不然每次检索都重新花钱建一遍同样会失败的索引。"""
        self._failed = _installed, time.monotonic()
        return IndexUnavailable(message)


_skills = Access()


def embed_query(text: str) -> np.ndarray:
    """拿去搜技巧的一句话的向量。"""
    return _skills.query(text)


def _read_cache(path: Path, stamp: tuple, ids: list[str], dim: int | None) -> np.ndarray | None:
    """缓存和现在的向量化器、库、文件列表都对得上才返回向量矩阵；读不了（不存在、写了一半、被截断）返回 None。
    dim 不是 None 时，矩阵的维数也必须等于 dim（query 向量的维数）。"""
    try:
        # with：读完立刻关文件，Windows 上没关的文件会让之后的 os.replace 报 PermissionError
        with np.load(path, allow_pickle=False) as saved:
            same = (
                str(saved["identity"]) == _identity
                and saved["stamp"].tolist() == list(stamp)
                and saved["ids"].tolist() == ids
            )
            vectors = saved["vectors"] if same else None
    except Exception:  # 半个文件会抛 BadZipFile、EOFError、ValueError 等，统一当作没有缓存
        return None
    if vectors is None or vectors.ndim != 2 or vectors.shape[0] != len(ids) or vectors.shape[1] == 0:
        return None
    return vectors if dim is None or vectors.shape[1] == dim else None


def _write_cache(path: Path, stamp: tuple, ids: list[str], vectors: np.ndarray) -> None:
    """先写临时文件再 os.replace：中途失败不会留下半个缓存。临时文件名带进程号和随机数，多个进程不会写同一个文件。
    写不了（只读目录等）只记警告：下次重建就是了。"""
    tmp = path.with_name(f".index.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as f:
            np.savez(f, identity=np.array(_identity), stamp=np.array(stamp), ids=np.array(ids), vectors=vectors)
        os.replace(tmp, path)
    except OSError as exc:
        _log.warning("写不了技巧向量缓存 %s：%s", path, exc)
        tmp.unlink(missing_ok=True)


def ensure(root: Path, skills: list[library.Skill], *, dim: int | None = None, wait: bool = False) -> np.ndarray:
    """skills（load_library(root) 的结果）每一个文件的向量，一行一个，顺序同 skills。
    缓存对得上就直接读；否则调向量接口建，并写缓存。没法用时抛 IndexUnavailable。
    dim：query 向量的维数；给了的话，缓存或新建的矩阵维数不等于它就当作不可用（新建的不写缓存）。
    wait：缓存没法用、而另一个线程正在建索引时，False（默认）立刻抛 IndexUnavailable，免得用户的请求干等几十秒；
    True 就等它建完再用（后台预热用）。"""
    root = Path(root)
    path = root / CACHE_NAME
    ids = [s.id for s in skills]
    stamp = library.stamp(root)
    cached = _read_cache(path, stamp, ids, dim)
    if cached is not None:
        return cached
    if not _lock.acquire(blocking=wait):
        raise IndexUnavailable("索引还在建")
    try:
        cached = _read_cache(path, stamp, ids, dim)  # 等锁期间别的线程可能已经建好了
        if cached is not None:
            return cached
        vectors = _skills.documents([s.search_text for s in skills], dim)
        _write_cache(path, stamp, ids, vectors)
        return vectors
    finally:
        _lock.release()
