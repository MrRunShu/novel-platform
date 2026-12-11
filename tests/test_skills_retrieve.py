"""技巧检索 skills/retrieve.py：个数、稳定、失败不拖垮写作、query 的拼法和截断。"""

import logging
import threading

import numpy as np
import pytest
from conftest import write_skill

from novel_platform.skills import index, library, retrieve

TOPICS = {
    "灯塔守夜": "守灯塔的人在暴风雨夜里看见远处的船",
    "悬疑埋线索": "悬疑小说把线索藏在日常对话里",
    "打斗写反馈": "打斗戏写对手的反应和代价",
    "开头钩子": "第一章开头先抛一个问题抓住读者",
    "章末悬念": "每章最后一段留一个没答的问题",
    "人物出场": "重要人物第一次出场要有一个动作",
    "伏笔回收": "前面埋下的伏笔要在后面收回来",
    "对话节奏": "对话里夹一点动作，节奏才不会平",
}


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """8 个主题各不相同的小库，SKILLS_DIR 指向它（绝不是真库）。"""
    for title, purpose in TOPICS.items():
        write_skill(tmp_path, title, purpose=purpose, tips=[(f"{title}的小标题", "做法", purpose)])
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    return tmp_path


def ids_of(found):
    return [s.id for s in found]


def test_find_returns_three_to_five_distinct_files_for_many_different_queries(lib):
    queries = [f"第{n}个 query：{topic}" for n, topic in enumerate(list(TOPICS.values()) * 3)][:20]
    assert len(queries) == 20
    for query in queries:
        found = retrieve.find(query)
        assert retrieve.MIN_FOUND <= len(found) <= retrieve.MAX_FOUND, query
        assert len(set(ids_of(found))) == len(found)


def test_the_most_relevant_file_comes_first(lib):
    found = retrieve.find("守灯塔的人在暴风雨夜里看见远处的船")
    assert found[0].name == "灯塔守夜"


def test_the_same_query_twice_gives_the_same_ids_in_the_same_order(lib):
    first = retrieve.find("我想写一个关于灯塔的悬疑故事")
    second = retrieve.find("我想写一个关于灯塔的悬疑故事")
    assert ids_of(first) == ids_of(second) and first


def test_the_second_find_reads_the_cache_instead_of_rebuilding(lib, fake_embedder):
    retrieve.find("灯塔")
    retrieve.find("伏笔")
    assert fake_embedder.document_calls == 1
    assert fake_embedder.queries == ["灯塔", "伏笔"]


def test_margin_drops_files_far_below_the_first_but_never_below_the_minimum(lib, monkeypatch):
    query = "守灯塔的人在暴风雨夜里看见远处的船"
    monkeypatch.setattr(retrieve, "MARGIN", 1000)
    assert len(retrieve.find(query)) == retrieve.MAX_FOUND
    monkeypatch.setattr(retrieve, "MARGIN", -1)  # 没有任何文件够得上：只留最少的个数
    assert len(retrieve.find(query)) == retrieve.MIN_FOUND


def test_a_library_smaller_than_the_minimum_returns_what_it_has(tmp_path, monkeypatch):
    write_skill(tmp_path, "甲")
    write_skill(tmp_path, "乙")
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    assert len(retrieve.find("甲")) == 2


def test_find_cuts_a_long_query_to_query_chars(lib, fake_embedder):
    retrieve.find("灯" * (retrieve.QUERY_CHARS * 3))
    assert len(fake_embedder.queries[-1]) == retrieve.QUERY_CHARS


# ---- 失败不拖垮写作 ----


def test_empty_library_returns_nothing_and_with_skills_leaves_the_text_alone(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path))
    with caplog.at_level(logging.WARNING):
        assert retrieve.find("灯塔") == []
    assert retrieve.with_skills("任务文字", query="灯塔") == "任务文字"
    assert retrieve.skills_text("灯塔") == ""


def test_a_missing_library_directory_returns_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLS_DIR", str(tmp_path / "不存在"))
    assert retrieve.find("灯塔") == []
    assert retrieve.with_skills("任务文字", query="灯塔") == "任务文字"


def test_no_embedder_returns_nothing_with_a_warning(lib, caplog):
    index.clear_embedder()
    with caplog.at_level(logging.WARNING):
        assert retrieve.find("灯塔") == []
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "不加技巧" in r.getMessage()]
    assert retrieve.with_skills("任务文字", query="灯塔") == "任务文字"


def test_an_embedder_that_raises_returns_nothing_with_a_warning(lib, fake_embedder, caplog):
    fake_embedder.fail = True
    with caplog.at_level(logging.WARNING):
        assert retrieve.find("灯塔") == []
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "不加技巧" in r.getMessage()]
    assert retrieve.with_skills("任务文字", query="灯塔") == "任务文字"


def test_after_a_failure_five_finds_call_the_embedder_once_and_after_the_wait_it_calls_again(
    lib, fake_embedder, monkeypatch
):
    fake_embedder.fail = True
    for _ in range(5):
        assert retrieve.find("灯塔") == []
    assert fake_embedder.document_calls == 1
    monkeypatch.setattr(index, "RETRY_AFTER", 0)
    assert retrieve.find("灯塔") == []
    assert fake_embedder.document_calls == 2


def test_after_the_embedder_recovers_find_works_again(lib, fake_embedder, monkeypatch):
    fake_embedder.fail = True
    assert retrieve.find("灯塔") == []
    fake_embedder.fail = False
    monkeypatch.setattr(index, "RETRY_AFTER", 0)
    assert len(retrieve.find("灯塔")) >= retrieve.MIN_FOUND


def test_an_empty_query_returns_nothing_without_calling_the_embedder_or_starting_the_wait(lib, fake_embedder):
    for query in ("", "   ", "\n\t"):
        assert retrieve.find(query) == []
    assert fake_embedder.document_calls == 0 and fake_embedder.queries == []
    assert len(retrieve.find("灯塔")) >= retrieve.MIN_FOUND  # 没有触发冷却


@pytest.mark.parametrize(
    "documents, query_vector",
    [
        (lambda texts: [[1.0, 0.0], [1.0], [0.5, 0.5]] * 3, lambda text: [1.0, 0.0]),  # 长短不齐
        (lambda texts: [[1.0, 0.0, 0.0]] * len(texts), lambda text: [1.0, 0.0]),  # 文档和 query 维数不同
        (lambda texts: [1.0] * len(texts), lambda text: [1.0, 0.0]),  # 扁平列表，条数对得上
        (lambda texts: [[1.0, 0.0]] * len(texts), lambda text: [[1.0, 0.0]]),  # query 不是一维
    ],
    ids=["ragged", "different-width", "flat", "query-not-flat"],
)
def test_malformed_vectors_from_the_embedder_return_nothing_and_no_bad_matrix_is_cached(
    lib, caplog, documents, query_vector
):
    index.set_embedder(documents, query_vector, "坏的")
    with caplog.at_level(logging.WARNING):
        assert retrieve.find("灯塔") == []
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "不加技巧" in r.getMessage()]
    assert retrieve.with_skills("任务文字", query="灯塔") == "任务文字"
    if (lib / index.CACHE_NAME).exists():  # 只有「文档向量自己没问题」的才会被缓存
        with np.load(lib / index.CACHE_NAME, allow_pickle=False) as saved:
            assert saved["vectors"].ndim == 2 and saved["vectors"].shape[0] == len(TOPICS)


def test_find_returns_nothing_while_another_thread_is_still_building_the_index(lib):
    started, release = threading.Event(), threading.Event()

    def slow_documents(texts):
        started.set()
        assert release.wait(timeout=30)
        return [[1.0, 0.0]] * len(texts)

    index.set_embedder(slow_documents, lambda text: [1.0, 0.0], "慢的")
    root, skills = lib, library.load_library(lib)
    builder = threading.Thread(target=lambda: index.ensure(root, skills))
    builder.start()
    try:
        assert started.wait(timeout=30)
        assert retrieve.find("灯塔") == []  # 立刻返回，不等 builder
    finally:
        release.set()
        builder.join(timeout=30)
    assert len(retrieve.find("灯塔")) >= retrieve.MIN_FOUND


def test_a_file_deleted_in_the_middle_of_the_scan_returns_nothing_without_raising(lib, monkeypatch, caplog):
    def vanished(root):
        raise FileNotFoundError("扫描时文件被删了")

    monkeypatch.setattr(library, "stamp", vanished)
    with caplog.at_level(logging.WARNING):
        assert retrieve.find("灯塔") == []
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "不加技巧" in r.getMessage()]


# ---- 拼文本 ----


def test_skills_text_is_the_rendered_full_text_of_the_found_files(lib):
    found = retrieve.find("守灯塔的人")
    text = retrieve.skills_text("守灯塔的人")
    assert text == library.render(found)
    assert text.startswith("### ") and "#### 主旨" in text


def test_with_skills_puts_the_skills_before_the_task_text(lib):
    got = retrieve.with_skills("任务文字在最后", query="守灯塔的人")
    assert got.startswith("## 可用的写作技巧\n### ")
    assert got.endswith("\n\n任务文字在最后")


# ---- make_query ----


def test_make_query_joins_task_genres_and_fields_and_skips_empty_fields():
    query = retrieve.make_query(
        "提节拍", genres=["悬疑", "都市"], fields=[("作者的话", "写灯塔"), ("卷纲", "  "), ("想法", "")]
    )
    assert query == "提节拍\n题材：悬疑、都市\n作者的话：写灯塔"


def test_make_query_without_genres_has_no_genre_line():
    assert retrieve.make_query("起草卷纲") == "起草卷纲"


def test_make_query_cuts_each_field_and_the_total():
    long = "字" * 1000
    query = retrieve.make_query("任务", fields=[("甲", long), ("乙", long)])
    assert f"甲：{'字' * retrieve.FIELD_CHARS}\n" in query and "字" * (retrieve.FIELD_CHARS + 1) not in query
    many = retrieve.make_query("任务", genres=["悬疑"], fields=[(f"字段{n}", long) for n in range(10)])
    assert len(many) <= retrieve.QUERY_CHARS
