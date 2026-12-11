"""技巧向量索引 skills/index.py：缓存键（向量化器的 identity、库的 stamp、文件列表）、原子写、失败后不反复重试。"""

import threading

import numpy as np
import pytest
from conftest import write_skill

from novel_platform.skills import index, library


@pytest.fixture
def lib(tmp_path):
    for title in ("甲", "乙", "丙"):
        write_skill(tmp_path, title, purpose=f"{title}讲的是不同的事")
    return tmp_path, library.load_library(tmp_path)


def test_ensure_builds_one_vector_per_file_and_saves_identity_and_stamp(lib, fake_embedder):
    root, skills = lib
    vectors = index.ensure(root, skills)
    assert vectors.shape[0] == 3 and fake_embedder.document_calls == 1 and fake_embedder.texts_embedded == 3
    with np.load(root / index.CACHE_NAME, allow_pickle=False) as saved:
        assert str(saved["identity"]) == "fake"
        assert saved["stamp"].tolist() == list(library.stamp(root))
        assert saved["ids"].tolist() == [s.id for s in skills]
        assert np.allclose(saved["vectors"], vectors)


def test_a_second_ensure_reads_the_cache_and_does_not_call_the_embedder(lib, fake_embedder):
    root, skills = lib
    first = index.ensure(root, skills)
    second = index.ensure(root, skills)
    assert fake_embedder.document_calls == 1
    assert np.allclose(first, second)


def test_a_new_embedder_identity_rebuilds(lib, fake_embedder):
    root, skills = lib
    index.ensure(root, skills)
    index.set_embedder(fake_embedder.embed_documents, fake_embedder.embed_query, "另一个模型")
    index.ensure(root, skills)
    assert fake_embedder.document_calls == 2
    index.ensure(root, skills)
    assert fake_embedder.document_calls == 2  # 新 identity 的缓存又能用了


def test_changing_a_file_rebuilds(lib, fake_embedder):
    root, skills = lib
    index.ensure(root, skills)
    write_skill(root, "甲", purpose="甲改过，讲的是另一件事")
    changed = library.load_library(root)
    index.ensure(root, changed)
    assert fake_embedder.document_calls == 2


def test_adding_a_file_rebuilds_with_the_new_file_included(lib, fake_embedder):
    root, _ = lib
    write_skill(root, "丁")
    skills = library.load_library(root)
    assert index.ensure(root, skills).shape[0] == 4


@pytest.mark.parametrize("damage", ["truncate", "garbage", "empty"])
def test_a_damaged_cache_is_rebuilt_without_raising(lib, fake_embedder, damage):
    root, skills = lib
    index.ensure(root, skills)
    path = root / index.CACHE_NAME
    raw = path.read_bytes()
    path.write_bytes({"truncate": raw[: len(raw) // 2], "garbage": b"not a zip file at all", "empty": b""}[damage])
    assert index.ensure(root, skills).shape[0] == 3
    assert fake_embedder.document_calls == 2
    assert index.ensure(root, skills).shape[0] == 3 and fake_embedder.document_calls == 2  # 重建后的缓存是好的


def test_cache_is_written_atomically_no_temp_files_left(lib):
    root, skills = lib
    index.ensure(root, skills)
    assert sorted(p.name for p in root.iterdir() if p.name.startswith(".index")) == [index.CACHE_NAME]


def test_a_cache_that_cannot_be_written_only_warns_and_the_vectors_are_still_returned(lib, monkeypatch, caplog):
    root, skills = lib

    def refuse(src, dst):
        raise PermissionError("只读")

    monkeypatch.setattr(index.os, "replace", refuse)
    with caplog.at_level("WARNING"):
        assert index.ensure(root, skills).shape[0] == 3
    assert not (root / index.CACHE_NAME).exists()
    assert [p.name for p in root.iterdir() if p.suffix == ".tmp"] == []
    assert any("技巧向量缓存" in r.getMessage() for r in caplog.records)


def test_embedder_failure_raises_unavailable_and_is_not_retried_within_retry_after(lib, fake_embedder):
    root, skills = lib
    fake_embedder.fail = True
    for _ in range(5):
        with pytest.raises(index.IndexUnavailable):
            index.ensure(root, skills)
    assert fake_embedder.document_calls == 1  # 只在第一次真的去调了


def test_after_retry_after_has_passed_the_embedder_is_called_again(lib, fake_embedder, monkeypatch):
    root, skills = lib
    fake_embedder.fail = True
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills)
    monkeypatch.setattr(index, "RETRY_AFTER", 0)
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills)
    assert fake_embedder.document_calls == 2
    fake_embedder.fail = False
    assert index.ensure(root, skills).shape[0] == 3  # 接口好了就能用


def test_query_failure_also_starts_the_waiting_period(lib, fake_embedder):
    fake_embedder.fail = True
    for _ in range(3):
        with pytest.raises(index.IndexUnavailable):
            index.embed_query("随便")
    assert fake_embedder.queries == ["随便"]


def test_no_embedder_raises_unavailable_for_documents_and_queries(lib):
    root, skills = lib
    index.clear_embedder()
    assert index.has_embedder() is False
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills)
    with pytest.raises(index.IndexUnavailable):
        index.embed_query("随便")
    assert not (root / index.CACHE_NAME).exists()


def test_embedder_returning_the_wrong_number_of_vectors_is_unavailable_and_nothing_is_cached(lib):
    root, skills = lib
    index.set_embedder(lambda texts: [[1.0, 0.0]], lambda text: [1.0, 0.0], "坏的")
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills)
    assert not (root / index.CACHE_NAME).exists()


def test_many_threads_that_wait_build_the_index_only_once(lib, fake_embedder):
    root, skills = lib
    results = []
    threads = [threading.Thread(target=lambda: results.append(index.ensure(root, skills, wait=True))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == 8 and fake_embedder.document_calls == 1


def _block_while_embedding(started, release):
    """向量化器：embed_documents 一进来就通知 started，等 release 才返回；用事件控制先后，不靠 sleep。"""

    def embed_documents(texts):
        started.set()
        assert release.wait(timeout=30)
        return [[1.0, 0.0]] * len(texts)

    index.set_embedder(embed_documents, lambda text: [1.0, 0.0], "慢的")


def test_a_caller_does_not_wait_while_another_thread_is_building_the_index(lib):
    root, skills = lib
    started, release = threading.Event(), threading.Event()
    _block_while_embedding(started, release)
    builder = threading.Thread(target=lambda: index.ensure(root, skills))
    builder.start()
    try:
        assert started.wait(timeout=30)
        with pytest.raises(index.IndexUnavailable, match="还在建"):
            index.ensure(root, skills)
    finally:
        release.set()
        builder.join(timeout=30)
    assert index.ensure(root, skills).shape == (3, 2)  # 建完之后读缓存，不再调接口


def test_the_warm_up_caller_waits_for_the_other_builder_and_then_reads_its_cache(lib):
    root, skills = lib
    started, release = threading.Event(), threading.Event()
    _block_while_embedding(started, release)
    results = []
    builder = threading.Thread(target=lambda: index.ensure(root, skills))
    builder.start()
    assert started.wait(timeout=30)
    waiter = threading.Thread(target=lambda: results.append(index.ensure(root, skills, wait=True)))
    waiter.start()
    release.set()
    builder.join(timeout=30)
    waiter.join(timeout=30)
    assert len(results) == 1 and results[0].shape == (3, 2)


@pytest.mark.parametrize(
    "documents",
    [
        lambda texts: [[1.0, 0.0], [1.0], [0.5, 0.5]],  # 长短不齐
        lambda texts: [1.0, 0.0, 0.5],  # 扁平列表
        lambda texts: [[[1.0], [0.0]]] * 3,  # 三维
        lambda texts: [[], [], []],  # 没有维数
        lambda texts: [[1.0, 0.0]] * 2,  # 个数不对
    ],
    ids=["ragged", "flat", "three-dimensional", "zero-width", "wrong-count"],
)
def test_malformed_document_vectors_are_unavailable_and_nothing_is_cached(lib, documents):
    root, skills = lib
    index.set_embedder(documents, lambda text: [1.0, 0.0], "坏的")
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills)
    assert not (root / index.CACHE_NAME).exists()


@pytest.mark.parametrize("query_vector", [[[1.0, 0.0]], [], 3.0], ids=["two-dimensional", "empty", "scalar"])
def test_a_malformed_query_vector_is_unavailable(query_vector):
    index.set_embedder(lambda texts: [[1.0, 0.0]] * len(texts), lambda text: query_vector, "坏的")
    with pytest.raises(index.IndexUnavailable):
        index.embed_query("随便")


def test_a_cache_with_a_flat_matrix_is_ignored_and_rebuilt(lib, fake_embedder):
    root, skills = lib
    index.ensure(root, skills)
    with np.load(root / index.CACHE_NAME, allow_pickle=False) as saved:
        content = {key: saved[key] for key in saved.files}
    content["vectors"] = np.zeros(3, dtype=np.float32)
    np.savez(root / index.CACHE_NAME, **content)
    assert index.ensure(root, skills).shape[0] == 3 and fake_embedder.document_calls == 2


def test_a_cache_with_another_width_than_the_query_is_rebuilt_and_a_mismatching_build_is_not_cached(lib):
    root, skills = lib
    index.set_embedder(lambda texts: [[1.0, 0.0]] * len(texts), lambda text: [1.0, 0.0, 0.0], "宽度对不上")
    assert index.ensure(root, skills).shape == (3, 2)  # 没给 dim：照常建、照常缓存
    index.set_embedder(lambda texts: [[1.0, 0.0, 0.0]] * len(texts), lambda text: [1.0, 0.0, 0.0], "宽度对不上")
    assert index.ensure(root, skills, dim=3).shape == (3, 3)  # identity 一样，但缓存是 2 维：重建
    with np.load(root / index.CACHE_NAME, allow_pickle=False) as saved:
        assert saved["vectors"].shape == (3, 3)


def test_a_build_whose_width_differs_from_the_query_is_unavailable_and_not_cached(lib):
    root, skills = lib
    index.set_embedder(lambda texts: [[1.0, 0.0]] * len(texts), lambda text: [1.0, 0.0, 0.0], "宽度对不上")
    with pytest.raises(index.IndexUnavailable):
        index.ensure(root, skills, dim=3)
    assert not (root / index.CACHE_NAME).exists()


def test_embed_query_returns_a_float_vector(fake_embedder):
    vector = index.embed_query("灯塔")
    assert isinstance(vector, np.ndarray) and vector.dtype == np.float32 and vector.ndim == 1
