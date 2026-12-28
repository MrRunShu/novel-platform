"""按原词比：挨着的两个字算一个词，用 BM25 打分。不联网，中文也不用先分词。"""

import re
from collections import Counter

import numpy as np

_K1, _B = 1.5, 0.75  # BM25 通常的取值
_RUN = re.compile(r"[^\W_]+")


def scores(queries: list[str], texts: list[str]) -> np.ndarray:
    """每句话对每一段的分，(句数, 段数)；一个词都对不上是 0。"""
    counts = [Counter(_pairs(x)) for x in texts]
    lengths = np.array([sum(x.values()) for x in counts], dtype=float)
    norm = _K1 * (1 - _B + _B * lengths / max(lengths.mean(), 1))
    out = np.zeros((len(queries), len(texts)))
    for row, query in zip(out, queries, strict=True):
        for word in sorted(set(_pairs(query))):  # 排过序，加起来的零头每次都一样
            seen = np.array([x[word] for x in counts], dtype=float)
            if hits := np.count_nonzero(seen):
                rare = np.log(1 + (len(texts) - hits + 0.5) / (hits + 0.5))
                row += rare * seen * (_K1 + 1) / (seen + norm)
    return out


def _pairs(text: str) -> list[str]:
    """隔着标点的两个字不算挨着。"""
    return [run[i : i + 2] for run in _RUN.findall(text.lower()) for i in range(len(run) - 1)]
