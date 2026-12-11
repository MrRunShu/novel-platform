"""测试用的假向量化器：不联网，同样的文字永远得到同一个向量。

做法：把文字里每相邻两个字（字符二元组）用 crc32 散列到固定维度的向量里，计数。两段文字共用的二元组越多，
余弦相似度越高，所以「灯塔」「悬疑」这类词在 query 和技巧文字里重合时，那条技巧会排在前面，测试能预料结果。
不用 Python 自带的 hash()：它每次启动结果不同，会让「同一个 query 两次结果一样」的断言偶尔失败。

用法：conftest 里的 autouse fixture `fake_embedder` 已经把它注入 skills.index，测试直接要这个 fixture 就能拿到实例：
    embedder.queries          这次测试里收到的所有 query，按顺序
    embedder.document_calls   embed_documents 被调用了几次（建一次索引算一次）
    embedder.texts_embedded   一共有几段文档文字被变成了向量
    embedder.fail             设成 True，之后每次调用都抛 RuntimeError（模拟接口调不通）
"""

import zlib

import numpy as np

DIM = 256


def vector_of(text: str) -> list[float]:
    """一段文字的向量：长度 DIM，没有任何二元组（不足两个字）时第 0 维放 1，免得出现零向量。"""
    vec = np.zeros(DIM, dtype=np.float32)
    for i in range(len(text) - 1):
        vec[zlib.crc32(text[i : i + 2].encode("utf-8")) % DIM] += 1
    if not vec.any():
        vec[0] = 1
    return vec.tolist()


class FakeEmbedder:
    identity = "fake"

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.document_calls = 0
        self.texts_embedded = 0
        self.fail = False

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_calls += 1
        if self.fail:
            raise RuntimeError("假向量化器：接口调不通")
        self.texts_embedded += len(texts)
        return [vector_of(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        if self.fail:
            raise RuntimeError("假向量化器：接口调不通")
        return vector_of(text)

    def install(self) -> "FakeEmbedder":
        """注入 skills.index（import 放在函数里：这个文件被 fake_app 在命令行单独用时也不依赖 pytest）。"""
        from novel_platform.skills import index

        index.set_embedder(self.embed_documents, self.embed_query, self.identity)
        return self
