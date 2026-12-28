"""按意思比：用技巧检索的那个向量接口。前文的向量存在这本书的文件夹里，只补没有的；整个文件随时可以删，用到时重建。"""

import logging
from collections.abc import Callable, Iterable
from hashlib import sha1
from io import BytesIO
from pathlib import Path

import numpy as np

from novel_platform import stopping
from novel_platform.skills import index
from novel_platform.storage.files import file_lock, write_bytes

CACHE_NAME = ".recall.npz"
_BATCH = 100  # 一次送多少块去变向量：长书头一回要送上千块，中途断了，送过的那几批不用重来
_access = index.Access()
_log = logging.getLogger(__name__)


def scores(book: Path, queries: list[str], texts: list[str], every: Callable[[], Iterable[str]]) -> np.ndarray:
    """每句话和每一段有多近，(句数, 段数)。book 是书的文件夹；every 给出这本书现在的全部的块，存的时候不在里面的清掉：
    texts 只是其中一部分，照它清，回头重写旧章就会把后面的全丢了。接口用不了抛 IndexUnavailable。"""
    model, path = index.identity(), book / CACHE_NAME  # 半路上接口会被卸下，那时再问就没有名字了
    asked = np.stack([_query(x) for x in queries])
    width = asked.shape[1]
    known = _read(path, model, width)
    missing = {key: x for x in texts if (key := _key(x)) not in known}
    todo, added = list(missing), False
    try:
        for start in range(0, len(todo), _BATCH):
            stopping.check()
            batch = todo[start : start + _BATCH]
            known |= zip(batch, _access.documents([missing[x] for x in batch], width))
            added = True
    finally:
        if added:
            _write(path, model, known, every)
    return _unit(asked) @ _unit(np.stack([known[_key(x)] for x in texts])).T


def _query(text: str) -> np.ndarray:
    stopping.check()
    return _access.query(text)


def _key(text: str) -> str:
    return sha1(text.encode()).hexdigest()


def _unit(rows: np.ndarray) -> np.ndarray:
    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-12)


def _read(path: Path, model: str, width: int) -> dict[str, np.ndarray]:
    """{块的指纹: 向量}。没有、坏了、是别的向量模型的，都当作一个也没有。"""
    try:
        with file_lock:
            data = path.read_bytes()
        with np.load(BytesIO(data), allow_pickle=False) as saved:
            keys, rows, same = saved["keys"].tolist(), saved["vectors"], str(saved["identity"]) == model
    except Exception:  # 半个文件会抛 BadZipFile、EOFError、ValueError 等
        return {}
    fits = same and rows.ndim == 2 and rows.shape == (len(keys), width) and np.isfinite(rows).all()
    return dict(zip(keys, rows)) if fits else {}


def _write(path: Path, model: str, known: dict[str, np.ndarray], every: Callable[[], Iterable[str]]) -> None:
    try:
        kept = [x for x in dict.fromkeys(map(_key, every())) if x in known]
        out = BytesIO()
        vectors = np.stack([known[x] for x in kept])
        np.savez(out, identity=np.array(model), keys=np.array(kept), vectors=vectors)
        write_bytes(path, out.getvalue(), durable=False)
    except Exception:  # 存不下只是下次重新花钱建，这一次照样能用
        _log.warning("前文的向量没有存下来：%s", path, exc_info=True)
