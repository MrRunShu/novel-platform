"""找技巧的唯一入口：拿一段任务文字去技巧库里做向量检索，返回最相关的几个文件的全文。

只管「排序、拼文本」；向量怎么来、怎么存见 index。没有「保底」、没有写死的名字：搜得到就用，搜不到就不用。
技巧只是增强：任何环节失败都记警告并返回空，不抛异常，不让技巧拖垮写作。
"""

import logging

import numpy as np

from novel_platform.skills import index, library

_log = logging.getLogger(__name__)

MAX_FOUND = 3  # 每次最多返回几个文件：带多了，写的人会忙着照做
MIN_FOUND = 2  # 至少返回几个：第一名之外分数差太多的会被丢掉，但留够这么多
MARGIN = 0.05  # 比第一名低超过这个分数就丢掉。这三个数没实测过，看效果再调
QUERY_CHARS = 600  # query 字数上限，所有调用点共用；向量接口对输入长度有限制，由 find 统一截断
FIELD_CHARS = 200  # make_query 里每个字段最多留多少字：一两个长字段不能把别的挤出 QUERY_CHARS


def _normalized(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


def make_query(task: str, *, tags: list[str] | None = None, fields: list[tuple[str, str]] = ()) -> str:
    """各调用点拼检索文字的统一写法：任务说明、题材，再加最能代表这次任务的几个字段（名字, 内容），空内容的跳过。
    不直接取任务材料的开头：那里常是固定的写法说明，检索会对这本书不敏感。"""
    lines = [task]
    if named := [x for x in tags or [] if x]:
        lines.append(f"题材：{'、'.join(named)}")
    lines += [f"{label}：{text.strip()[:FIELD_CHARS]}" for label, text in fields if text and text.strip()]
    return "\n".join(lines)[:QUERY_CHARS]


def find_scored(query: str) -> list[tuple[library.Skill, float]]:
    """和 query 最相关的 MIN_FOUND 到 MAX_FOUND 个文件，连同各自的相似度（余弦值），按相似度从高到低。
    库空、query 是空的、没配向量化器、索引还在建、接口调不通或返回了奇怪的东西，都是空列表，不抛异常。"""
    if not query.strip():  # 空 query 去问接口没有意义，万一接口报错还会让全站停 RETRY_AFTER 秒
        return []
    try:
        root = library.skills_dir()
        skills = library.load_library(root)
        if not skills:
            _log.warning("技巧库是空的（%s），这次不加技巧", root)
            return []
        matrix = index.ensure(root, skills)
        vector = index.embed_query(query[:QUERY_CHARS])
        if matrix.shape[1] != vector.shape[0]:  # 缓存是别的维数的：让 ensure 按 query 的维数重建
            matrix = index.ensure(root, skills, dim=vector.shape[0])
    except index.IndexUnavailable as exc:
        _log.warning("找不了技巧，这次不加技巧：%s", exc)
        return []
    except Exception as exc:  # 技巧只是增强：扫目录时文件被删等任何意外，都不该让写作失败
        _log.warning("找技巧时出了意外，这次不加技巧：%r", exc, exc_info=True)
        return []
    scores = _normalized(matrix) @ _normalized(vector)
    top = np.argsort(-scores, kind="stable")[:MAX_FOUND]  # stable：同分时按库里的顺序，同一个 query 结果永远一样
    near = int(np.sum(scores[top] >= scores[top[0]] - MARGIN))
    return [(skills[i], float(scores[i])) for i in top[: max(near, MIN_FOUND)]]


def find(query: str) -> list[library.Skill]:
    """find_scored 的结果只取技巧，不要分数。"""
    return [skill for skill, _ in find_scored(query)]


def skills_text(query: str) -> str:
    """find 的结果拼成给模型看的文本；没找到是空串。"""
    return library.render(find(query))


def with_skills(text: str, *, query: str) -> str:
    """找到了就返回「## 可用的写作技巧」一节加 text，没找到原样返回 text。
    技巧在前、会变的任务文字在后：和之前一致，前面不变的部分模型服务才缓存得上。"""
    found = skills_text(query)
    return f"## 可用的写作技巧\n{found}\n\n{text}" if found else text
