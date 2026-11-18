"""流式写章：生成函数的事件顺序、自动存盘、停止、出错、续写、重写，登记表，以及 SSE 路由。"""

import gc
import itertools
import json
import logging
import threading
import time

import pytest
from langchain_core.messages import HumanMessage
from conftest import FakeChat, GUIDE, PLAN_GUIDE, STREAM_CHUNK, UsageChat, fake_id, make_service
from fastapi.testclient import TestClient

from novel_platform.llm import client as llm
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput, LLMError, NotFound
from novel_platform.service import Service
from novel_platform.storage import changes, plan, refs, state
from novel_platform.write_chapter import ChapterWriters, write_chapter

CARD = "# 初见\n\n## 核心\n两人相遇\n\n## 章节安排（建议）\n1. 入席：村长设宴\n2. 夜谈：说出真相"
CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"
LONG_TEXT = "# 一个很长的章节标题\n\n" + "".join(f"这是第{i}句话。" for i in range(60))
MSG = [HumanMessage("写")]
FIRST, OTHER_CARD = "<第一章>", "<别的卡的章>"  # 参数化时章 id 还不存在，用占位


class FlakyChat(FakeChat):
    """流式输出到第 fail_after 块时断线。"""

    fail_after: int = 2

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        for n, chunk in enumerate(super()._stream(messages, stop, run_manager, **kwargs)):
            if n == self.fail_after:
                raise RuntimeError("网断了")
            yield chunk


class StreamOnlyChat(FakeChat):
    """流式正常，非流式调用（概述）失败。"""

    def _generate(self, *args, **kwargs):
        raise RuntimeError("概述接口挂了")


def _setup(tmp_path, model):
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    plan.add_card(svc.root, nid, fake_id("abc"), "", CARD, volume=_vol(svc, nid))
    return svc, nid


def _setup_fake(tmp_path, *responses):
    svc, fake = make_service(tmp_path, responses)
    nid = svc.create_novel("书")
    plan.add_card(svc.root, nid, fake_id("abc"), "", CARD, volume=_vol(svc, nid))
    return svc, fake, nid


def _vol(svc, nid):
    return plan.first_volume(svc.root, nid)


def _key(svc, nid):
    return (nid, _vol(svc, nid), fake_id("abc"))


def _write(svc, nid, **kw):
    return write_chapter(svc, nid, _vol(svc, nid), fake_id("abc"), **{"mode": "new", **kw})


def _run(svc, nid, **kw):
    return list(_write(svc, nid, **kw))


def _names(events):
    return [e["event"] for e in events]


def _text(events, name="token"):
    return "".join(e["data"]["text"] for e in events if e["event"] == name)


def _chapters(svc, nid, **kw):
    return plan.read_card_chapters(svc.root, nid, fake_id("abc"), **kw, volume=_vol(svc, nid))


def _cid(svc, nid, position=1):
    """卡里第 position 章的章 id"""
    return _chapters(svc, nid)[position - 1]["id"]


def _core(chapters):
    """去掉 id 的章列表：id 是随机的，比较内容时不要它"""
    return [{k: v for k, v in c.items() if k != "id"} for c in chapters]


def _changes(svc, nid):
    return changes.read_changes(svc.root, nid)


def _released(svc, nid):
    """登记已释放：同一张卡能立刻再登记（没释放会等到超时报错）。"""
    svc.writers.release(svc.writers.start(_key(svc, nid)))


# ---- 正常写完 ----


def test_new_chapter_events_file_changes_next_and_usage(tmp_path):
    svc, nid = _setup(tmp_path, UsageChat(responses=[CHAPTER, "罗兰入席。"], tokens_in=10, tokens_out=5))
    events = _run(svc, nid, idea="写入席")

    names = _names(events)
    assert names[:3] == ["prepare", "start", "title"]
    assert set(names[3:-2]) == {"token"} and names[-2:] == ["summary", "done"]
    assert events[0]["data"] == {"steps": ["读故事卡", "读设定和人物", "回顾本卡前文"]}
    assert events[1]["data"] == {
        "chapter_id": _cid(svc, nid),
        "position": 1,
        "mode": "new",
        "target_words": 2500,
    }
    assert events[2]["data"] == {"text": "入席"}
    assert _text(events) == "第一段正文。\n\n第二段正文。"  # 标题已经单独发过，正文里没有
    assert events[-2]["data"] == {"text": "罗兰入席。"}
    done = events[-1]["data"]
    assert (done["chapter_id"], done["position"], done["title"], done["chars"]) == (
        _cid(svc, nid),
        1,
        "入席",
        len("第一段正文。\n\n第二段正文。"),
    )
    assert done["next"]["primary"] == {
        "label": "写下一章",
        "action": "write_chapter",
        "target": f"card:{fake_id('abc')}",
    }

    assert _core(_chapters(svc, nid)) == [
        {"position": 1, "title": "入席", "body": "第一段正文。\n\n第二段正文。", "partial": False}
    ]
    records = _changes(svc, nid)
    assert [(r["who"], r["ref"]) for r in records] == [("ai", refs.chapter_ref(_cid(svc, nid)))]
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows] == ["写章", "写章"]  # 正文一次，概述一次
    _released(svc, nid)


def test_input_has_card_idea_target_words_and_no_questions(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    _run(svc, nid, idea="  写入席  ")
    system, user = fake.calls[0]
    assert system == llm.load_prompt("plan_chapter_draft")
    assert "### 这一章的要求\n写入席" in user and "目标字数：约 2500 字" in user
    assert "两人相遇" in user and "必需项" not in user and "本轮问答" not in user
    assert fake.calls[1][0] == llm.load_prompt("chapter_summary")


def test_title_line_split_across_chunks(tmp_path):
    assert len("# 一个很") == STREAM_CHUNK  # 标题要跨三块才完整
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    events = _run(svc, nid)
    titles = [e for e in events if e["event"] == "title"]
    assert [t["data"] for t in titles] == [{"text": "一个很长的章节标题"}]
    first_token = _names(events).index("token")
    assert _names(events).index("title") < first_token  # 标题先于所有正文
    assert _text(events).startswith("这是第0句话。") and "#" not in _text(events)


def test_output_without_title_line_is_all_body(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "模型没写标题，直接是正文。", "概述")
    events = _run(svc, nid)
    assert "title" not in _names(events)
    assert _text(events) == "模型没写标题，直接是正文。"
    assert _chapters(svc, nid)[0]["title"] == "" and _chapters(svc, nid)[0]["body"] == "模型没写标题，直接是正文。"


def test_output_with_only_a_title_still_finishes(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 只有标题", "概述")
    events = _run(svc, nid)
    assert [e["data"] for e in events if e["event"] == "title"] == [{"text": "只有标题"}]
    assert events[-1]["event"] == "done" and _chapters(svc, nid)[0]["title"] == "只有标题"


def test_missing_model_key_is_an_error_event_and_leaves_no_chapter(tmp_path):
    def no_key():
        raise LLMError("未配置 DEEPSEEK_API_KEY")

    svc = Service(tmp_path, no_key, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    plan.add_card(svc.root, nid, fake_id("abc"), "", CARD, volume=_vol(svc, nid))
    events = _run(svc, nid)
    assert _names(events) == ["prepare", "error"]
    assert events[-1]["data"] == {
        "message": "未配置 DEEPSEEK_API_KEY",
        "chapter_id": None,
        "position": None,
        "chars": 0,
    }
    assert _chapters(svc, nid) == []
    _released(svc, nid)


# ---- 自动存盘 ----


def _snapshots(svc, nid, **kw):
    """每收到一个 token 事件就看一眼磁盘上的章和改动记录。"""
    ticks = itertools.count()
    snaps, final = [], None
    for event in _write(svc, nid, clock=lambda: next(ticks), **kw):
        if event["event"] == "token":
            snaps.append((_chapters(svc, nid), _changes(svc, nid)))
        final = event
    return snaps, final


def test_autosave_writes_partial_prefix_without_change_records(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    snaps, final = _snapshots(svc, nid, autosave_every=2)
    body = _chapters(svc, nid)[0]["body"]
    saved = [chapters[0] for chapters, _ in snaps if chapters and chapters[0]["partial"]]
    assert saved and all(body.startswith(chapter["body"]) for chapter in saved)
    assert len({chapter["body"] for chapter in saved}) > 1  # 不止存了一次
    assert all(records == [] for _, records in snaps)  # 写完之前没有改动记录
    assert final["event"] == "done" and not _chapters(svc, nid)[0]["partial"]
    assert len(_changes(svc, nid)) == 1


def test_no_autosave_before_interval_passes(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    snaps, _ = _snapshots(svc, nid, autosave_every=10_000)
    assert all(chapters == [] for chapters, _ in snaps)  # 没到间隔就没有存过盘


# ---- 停止、出错、中途放弃 ----


def test_stop_saves_partial_and_records_nothing(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    events = []
    for event in _write(svc, nid):
        events.append(event)
        if _names(events).count("token") == 3:
            svc.writers.stop(_key(svc, nid))
    assert events[-1]["event"] == "stopped"
    chapter = _chapters(svc, nid)[0]
    assert chapter["partial"] and chapter["body"] == _text(events)
    assert events[-1]["data"] == {"chapter_id": chapter["id"], "position": 1, "chars": len(chapter["body"])}
    assert _changes(svc, nid) == []
    assert len(fake.calls) == 1  # 没有去生成概述
    _released(svc, nid)


def test_stop_without_a_task_is_harmless(tmp_path):
    ChapterWriters().stop(("n", fake_id("vola"), fake_id("abc")))


def test_model_error_saves_partial_and_yields_error(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    events = _run(svc, nid)
    assert events[-1]["event"] == "error"
    assert "网断了" in events[-1]["data"]["message"] and events[-1]["data"]["position"] == 1
    chapter = _chapters(svc, nid)[0]
    assert chapter["partial"] and chapter["body"] == _text(events)
    assert events[-1]["data"]["chars"] == len(chapter["body"])
    assert _changes(svc, nid) == []
    _released(svc, nid)


def test_dropping_the_consumer_saves_partial_and_releases(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    gen = _write(svc, nid, autosave_every=10_000)
    seen = []
    for event in gen:
        seen.append(event)
        if _names(seen).count("token") == 3:
            break
    gen.close()
    chapter = _chapters(svc, nid)[0]
    assert chapter["partial"] and chapter["body"] == _text(seen)
    _released(svc, nid)


def test_generator_never_iterated_still_releases(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    svc.writers = ChapterWriters(wait=0.2)
    _write(svc, nid)  # 丢掉返回值：生成器没跑过，它自己的 finally 不会执行
    gc.collect()
    _released(svc, nid)


# ---- 续写、重写 ----


def test_continue_appends_to_partial_and_keeps_title(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "接着写的正文。", "概述")
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "旧标题", "已写部分。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1))
    assert events[1]["data"] == {
        "chapter_id": _cid(svc, nid),
        "position": 1,
        "mode": "continue",
        "target_words": 2500,
    }
    assert "title" not in _names(events) and _text(events) == "接着写的正文。"
    assert "### 你上一版写到这里\n已写部分。" in fake.calls[0][1]
    assert _core(_chapters(svc, nid)) == [
        {"position": 1, "title": "旧标题", "body": "已写部分。接着写的正文。", "partial": False}
    ]
    assert events[-1]["data"]["title"] == "旧标题"
    assert [r["ref"] for r in _changes(svc, nid)] == [refs.chapter_ref(_cid(svc, nid))]


def test_continue_stopped_keeps_old_part_plus_new_part(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "接着" * 20)
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "旧标题", "已写部分。", volume=_vol(svc, nid))
    seen = []
    for event in _write(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1)):
        seen.append(event)
        if _names(seen).count("token") == 2:
            svc.writers.stop(_key(svc, nid))
    assert seen[-1]["event"] == "stopped"
    chapter = _chapters(svc, nid)[0]
    assert chapter["partial"] and chapter["title"] == "旧标题" and chapter["body"] == "已写部分。" + _text(seen)


def test_rewrite_replaces_chapter_and_undo_restores_it(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新标题\n\n新正文。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert events[1]["data"]["mode"] == "rewrite" and events[-1]["event"] == "done"
    assert _chapters(svc, nid)[0]["title"] == "新标题" and _chapters(svc, nid)[0]["body"] == "新正文。"
    (record,) = _changes(svc, nid)
    changes.undo_change(svc.root, nid, record["change_id"], svc.categories)
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "旧正文。", "partial": False}]


def _undo_last(svc, nid):
    changes.undo_change(svc.root, nid, _changes(svc, nid)[0]["change_id"], svc.categories)


def test_continue_undo_returns_to_the_partial_before_continuing(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "接着写的正文。", "概述")
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "旧标题", "已写部分。", volume=_vol(svc, nid))
    _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1))
    assert not _chapters(svc, nid)[0]["partial"]
    _undo_last(svc, nid)
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "已写部分。", "partial": True}]


def test_rewrite_stopped_midway_records_once_and_undo_restores_original(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    ticks, seen = itertools.count(), []
    for event in _write(
        svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1), autosave_every=2, clock=lambda: next(ticks)
    ):
        seen.append(event)
        if _names(seen).count("token") == 6:  # 之前已自动存过几次盘
            svc.writers.stop(_key(svc, nid))
    assert seen[-1]["event"] == "stopped"
    assert _chapters(svc, nid)[0]["partial"]
    assert len(_changes(svc, nid)) == 1  # 多次自动存盘不重复记
    _undo_last(svc, nid)
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "旧正文。", "partial": False}]


def test_rewrite_error_midway_undo_restores_original(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert events[-1]["event"] == "error" and _chapters(svc, nid)[0]["partial"]
    assert len(_changes(svc, nid)) == 1
    _undo_last(svc, nid)
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "旧正文。", "partial": False}]
    _released(svc, nid)


def _backup_path(svc, nid):
    return svc.root / nid / "chapters" / f"{_cid(svc, nid)}.md.bak"


def _watch_backup(svc, nid, **kw):
    """每个 token 事件时看一眼备份：返回 (备份内容或 None) 的列表，和最后一个事件。"""
    ticks, seen, final = itertools.count(), [], None
    for event in _write(
        svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1), autosave_every=2, clock=lambda: next(ticks), **kw
    ):
        if event["event"] == "token":
            path = _backup_path(svc, nid)
            seen.append(path.read_text(encoding="utf-8") if path.exists() else None)
        final = event
    return seen, final


def test_rewrite_keeps_the_original_in_a_backup_until_it_is_recorded(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    original = plan.chapter_text("旧标题", "旧正文。")
    seen, final = _watch_backup(svc, nid)
    assert final["event"] == "done"
    assert any(text == original for text in seen)  # 自动存盘覆盖原章之后，备份里还是原章
    assert set(seen) <= {None, original}
    assert not _backup_path(svc, nid).exists()  # 写完后清掉
    assert [c["position"] for c in _chapters(svc, nid)] == [1]  # 备份不会被当成章


def test_rewrite_backup_is_dropped_after_error_and_stop_are_recorded(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    _, final = _watch_backup(svc, nid)
    assert final["event"] == "error" and not _backup_path(svc, nid).exists()
    assert len(_changes(svc, nid)) == 1
    _released(svc, nid)


def test_a_leftover_backup_from_a_killed_process_is_not_overwritten(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "半截的覆盖品", volume=_vol(svc, nid))
    leftover = _backup_path(svc, nid)
    leftover.write_text("真正的原章", encoding="utf-8")
    _, final = _watch_backup(svc, nid)
    assert final["event"] == "done" and leftover.read_text(encoding="utf-8") == "真正的原章"
    assert [c["position"] for c in _chapters(svc, nid)] == [1]


def test_non_llm_errors_become_an_error_event_and_keep_the_partial(tmp_path, monkeypatch):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    real, calls = plan.write_chapter_partial, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("磁盘满了")  # 自动存盘失败；之后的补存能成功
        return real(*args, **kwargs)

    monkeypatch.setattr(plan, "write_chapter_partial", flaky)
    ticks = itertools.count()
    events = list(_write(svc, nid, autosave_every=2, clock=lambda: next(ticks)))
    last = events[-1]
    assert last["event"] == "error" and "磁盘满了" in last["data"]["message"]
    saved = _chapters(svc, nid)[0]
    assert saved["partial"] and saved["title"]
    assert (
        last["data"]["position"] == 1
        and last["data"]["chapter_id"] == saved["id"]
        and last["data"]["chars"] == len(saved["body"])
    )
    _released(svc, nid)


def test_failing_cleanup_save_does_not_mask_the_original_error(tmp_path, monkeypatch, caplog):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")

    def broken(*args, **kwargs):
        raise OSError("磁盘满了")

    monkeypatch.setattr(plan, "write_chapter_partial", broken)
    ticks = itertools.count()
    with caplog.at_level(logging.WARNING):
        events = list(_write(svc, nid, autosave_every=2, clock=lambda: next(ticks)))
    assert events[-1]["event"] == "error" and "磁盘满了" in events[-1]["data"]["message"]
    assert "补存写到一半的章失败" in caplog.text
    _released(svc, nid)


def test_rewrite_stopped_before_any_text_leaves_original_and_no_record(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    gen = _write(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    svc.writers.stop(_key(svc, nid))
    assert _names(list(gen))[-1] == "stopped"
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "旧正文。", "partial": False}]
    assert _changes(svc, nid) == []


def test_undo_of_a_new_chapter_removes_it(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    _run(svc, nid)
    changes.undo_change(svc.root, nid, _changes(svc, nid)[0]["change_id"], svc.categories)
    assert _chapters(svc, nid) == []


def test_input_excludes_target_later_and_unfinished_chapters(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章独有文字", volume=_vol(svc, nid))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "二", "第二章独有文字", volume=_vol(svc, nid))
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "三", "第三章半截文字", volume=_vol(svc, nid))
    _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 2))
    user = fake.calls[0][1]
    assert "第一章独有文字" in user
    assert "第二章独有文字" not in user and "第三章半截文字" not in user


def test_new_chapter_skips_unfinished_chapter_and_gets_next_number(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章独有文字", volume=_vol(svc, nid))
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "二", "第二章半截文字", volume=_vol(svc, nid))
    events = _run(svc, nid)
    assert events[1]["data"]["position"] == 3
    assert "第一章独有文字" in fake.calls[0][1] and "第二章半截文字" not in fake.calls[0][1]
    assert [c["position"] for c in _chapters(svc, nid)] == [1, 2, 3]


def test_continue_input_has_earlier_chapters_but_chapter_itself_only_as_partial(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "接上。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章独有文字", volume=_vol(svc, nid))
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "二", "第二章半截文字", volume=_vol(svc, nid))
    _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 2))
    user = fake.calls[0][1]
    assert "第一章独有文字" in user
    assert user.count("第二章半截文字") == 1 and "### 你上一版写到这里\n第二章半截文字" in user


# ---- 入口校验 ----


def test_finished_card_refuses_to_write(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    plan.set_card_status(svc.root, nid, fake_id("abc"), "已完成", volume=_vol(svc, nid))
    with pytest.raises(InvalidInput, match="已完成"):
        _write(svc, nid)
    _released(svc, nid)


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"mode": "oops"}, InvalidInput),
        ({"mode": "continue"}, InvalidInput),  # 没给 chapter_id
        ({"mode": "rewrite"}, InvalidInput),
        ({"mode": "rewrite", "chapter_id": fake_id("zzzz")}, NotFound),
        ({"mode": "continue", "chapter_id": fake_id("zzzz")}, NotFound),
        ({"mode": "rewrite", "chapter_id": "../x"}, InvalidInput),  # 形状不对
        ({"mode": "continue", "chapter_id": FIRST}, InvalidInput),  # 这一章已经写完
        ({"mode": "new", "chapter_id": FIRST}, InvalidInput),  # new 不给 chapter_id
        ({"mode": "rewrite", "chapter_id": OTHER_CARD}, NotFound),  # 别的卡的章不能在这张卡里写
    ],
)
def test_bad_requests_fail_before_any_event(tmp_path, kwargs, error):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "正文", volume=_vol(svc, nid))
    plan.add_card(svc.root, nid, fake_id("def"), "", CARD, volume=_vol(svc, nid))
    other = plan.add_card_chapter(svc.root, nid, fake_id("def"), "别卡的章", "正文", volume=_vol(svc, nid))["id"]
    kwargs = {k: {FIRST: _cid(svc, nid), OTHER_CARD: other}.get(v, v) for k, v in kwargs.items()}
    with pytest.raises(error):
        _write(svc, nid, **kwargs)
    _released(svc, nid)


def test_missing_card_novel_or_volume(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    with pytest.raises(NotFound):
        write_chapter(svc, nid, _vol(svc, nid), fake_id("zzz"), mode="new")
    with pytest.raises(NotFound):
        write_chapter(svc, "0" * 32, fake_id("vola"), fake_id("abc"), mode="new")
    with pytest.raises(NotFound):
        write_chapter(svc, nid, fake_id("zzzz"), fake_id("abc"), mode="new")
    with pytest.raises(InvalidInput):
        write_chapter(svc, nid, "1", fake_id("abc"), mode="new")


def test_empty_idea_defaults_to_chapter_plan_line(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "# 一\n\n正文。", "概述", "# 二\n\n正文。", "概述")
    _run(svc, nid)
    assert "### 这一章的要求\n按故事卡里的章节安排写：入席：村长设宴" in fake.calls[0][1]
    _run(svc, nid)
    assert "按故事卡里的章节安排写：夜谈：说出真相" in fake.calls[2][1]


def test_authors_idea_beats_chapter_plan(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    _run(svc, nid, idea="我自己的想法")
    assert "### 这一章的要求\n我自己的想法" in fake.calls[0][1] and "章节安排写" not in fake.calls[0][1]


def test_no_plan_and_no_idea_means_no_idea_section(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    plan.write_card(svc.root, nid, fake_id("abc"), "", "# 初见\n没有章节安排", volume=_vol(svc, nid))
    _run(svc, nid)
    assert "这一章的要求" not in fake.calls[0][1]


# ---- 概述 ----


def test_summary_failure_does_not_break_done(tmp_path, caplog):
    svc, nid = _setup(tmp_path, StreamOnlyChat(responses=[CHAPTER]))
    with caplog.at_level(logging.WARNING):
        events = _run(svc, nid)
    assert _names(events)[-1] == "done" and "summary" not in _names(events)
    assert not _chapters(svc, nid)[0]["partial"]
    assert "概述" in caplog.text


def test_long_summary_is_cut_at_last_full_stop(tmp_path):
    long_summary = "  " + "甲" * 100 + "。" + "乙" * 100 + "。  "
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, long_summary)
    events = _run(svc, nid)
    assert [e["data"]["text"] for e in events if e["event"] == "summary"] == ["甲" * 100 + "。"]


def test_long_summary_without_stop_is_cut_hard(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "字" * 400)
    events = _run(svc, nid)
    assert [e["data"]["text"] for e in events if e["event"] == "summary"] == ["字" * 150]


# ---- 登记表 ----


def _consume_slowly(gen, events, started):
    for event in gen:
        events.append(event)
        if event["event"] == "token":
            started.set()
        time.sleep(0.01)


def _start_background_writer(svc, nid):
    events, started = [], threading.Event()
    thread = threading.Thread(target=_consume_slowly, args=(_write(svc, nid), events, started))
    thread.start()
    assert started.wait(5)
    return thread, events


def test_second_start_for_same_card_stops_the_first(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "# 第二次\n\n正文。", "概述")
    thread, first = _start_background_writer(svc, nid)
    second = _run(svc, nid)  # 要等第一个收手才返回
    thread.join(5)
    assert first[-1]["event"] == "stopped"
    assert second[-1]["event"] == "done" and second[1]["data"]["position"] == 2  # 第一次的半成品留着，新的写成下一章
    assert [c["partial"] for c in _chapters(svc, nid)] == [True, False]


def test_delete_card_stops_writer_first(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    thread, events = _start_background_writer(svc, nid)
    svc.delete_card(nid, fake_id("abc"), volume=_vol(svc, nid))
    thread.join(5)
    assert events[-1]["event"] == "stopped"
    with pytest.raises(NotFound):
        plan.read_card(svc.root, nid, fake_id("abc"), volume=_vol(svc, nid))
    assert not list((tmp_path / nid / "chapters").glob("*.md"))  # 自动存盘没有把章文件重建出来


def test_delete_novel_stops_writers_first(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    thread, events = _start_background_writer(svc, nid)
    svc.delete_novel(nid)
    thread.join(5)
    assert events[-1]["event"] == "stopped"
    assert not (tmp_path / nid).exists()


def test_start_gives_up_when_old_task_does_not_exit():
    writers = ChapterWriters(wait=0.05)
    key = ("n", fake_id("vola"), fake_id("abc"))
    old = writers.start(key)
    with pytest.raises(InvalidInput, match="还在写"):
        writers.start(key)
    assert old.stop.is_set()
    with pytest.raises(InvalidInput):
        writers.stop_and_wait(key)
    writers.release(old)
    writers.release(old)  # 重复释放无妨
    writers.release(writers.start(key))


def test_other_cards_do_not_block_each_other():
    writers = ChapterWriters(wait=0.05)
    a, b = writers.start(("n", fake_id("vola"), fake_id("aaa"))), writers.start(("n", fake_id("vola"), fake_id("bbb")))
    writers.stop(("n", fake_id("vola"), fake_id("aaa")))
    assert a.stop.is_set() and not b.stop.is_set()


# ---- stream_text ----


def test_stream_text_yields_chunks_and_wraps_errors():
    assert "".join(llm.stream_text(FakeChat(responses=["一二三四五六七八"]), MSG, tags=[])) == "一二三四五六七八"
    with pytest.raises(LLMError, match="调用模型失败"):
        list(llm.stream_text(FakeChat(responses=[]), MSG, tags=[]))
    with pytest.raises(LLMError):  # 一块文本都没有
        list(llm.stream_text(FakeChat(responses=[""]), MSG, tags=[]))


# ---- 路由 ----


def _url(svc, nid, volume=None, card=fake_id("abc"), tail="write"):
    volume = volume or _vol(svc, nid)
    return f"/api/novels/{nid}/volumes/{volume}/cards/{card}/chapters/{tail}"


def _sse(response):
    """把 SSE 响应读成 [(事件名, data 的 JSON)]。"""
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line[len("event: ") :]
        elif line.startswith("data: "):
            events.append((name, json.loads(line[len("data: ") :])))
    return events


def test_write_route_streams_sse_events(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "罗兰入席。")
    client = TestClient(create_app(svc))
    with client.stream("POST", _url(svc, nid), json={"mode": "new", "idea": "写入席"}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = _sse(response)
    names = [n for n, _ in events]
    assert names[:3] == ["prepare", "start", "title"] and names[-2:] == ["summary", "done"]
    assert dict(events)["start"] == {
        "chapter_id": _cid(svc, nid),
        "position": 1,
        "mode": "new",
        "target_words": 2500,
    }
    assert dict(events)["done"]["chapter_id"] == _cid(svc, nid)
    assert "".join(d["text"] for n, d in events if n == "token") == "第一段正文。\n\n第二段正文。"
    assert dict(events)["done"]["next"]["primary"]["action"] == "write_chapter"
    assert _chapters(svc, nid)[0]["title"] == "入席"


@pytest.mark.parametrize(
    "path_args, body, status, error",
    [
        ({"card": fake_id("zzz")}, {"mode": "new"}, 404, "NotFound"),
        ({"volume": fake_id("zzzz")}, {"mode": "new"}, 404, "NotFound"),
        ({"volume": "1"}, {"mode": "new"}, 400, "InvalidInput"),
        ({}, {"mode": "rewrite", "chapter_id": fake_id("zzzz")}, 404, "NotFound"),
        ({}, {"mode": "continue"}, 400, "InvalidInput"),
        ({}, {"mode": "continue", "chapter_id": "BAD!"}, 400, "InvalidInput"),
        ({}, {"mode": "continue", "chapter_id": FIRST}, 400, "InvalidInput"),
        ({}, {"mode": "new", "chapter_id": FIRST}, 400, "InvalidInput"),
    ],
)
def test_write_route_rejects_bad_requests_with_plain_json(tmp_path, path_args, body, status, error):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "正文", volume=_vol(svc, nid))
    body = {k: _cid(svc, nid) if v == FIRST else v for k, v in body.items()}
    response = TestClient(create_app(svc)).post(_url(svc, nid, **path_args), json=body)
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"] == error


def test_write_route_unknown_novel_and_finished_card(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    client = TestClient(create_app(svc))
    assert client.post(_url(svc, "0" * 32, volume=fake_id("vola")), json={"mode": "new"}).status_code == 404
    plan.set_card_status(svc.root, nid, fake_id("abc"), "已完成", volume=_vol(svc, nid))
    response = client.post(_url(svc, nid), json={"mode": "new"})
    assert response.status_code == 400 and response.json()["error"] == "InvalidInput"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"mode": "oops"},
        {"mode": "new", "idea": "字" * 2001},
        {"mode": "continue", "chapter_id": 5},
        {"mode": "new", "idea": 3},
    ],
)
def test_write_route_validates_body(tmp_path, body):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    assert TestClient(create_app(svc)).post(_url(svc, nid), json=body).status_code == 422


def test_write_route_accepts_idea_up_to_limit(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    client = TestClient(create_app(svc))
    with client.stream("POST", _url(svc, nid), json={"mode": "new", "idea": "字" * 2000}) as response:
        assert _sse(response)[-1][0] == "done"


def test_stop_route_stops_the_running_task(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    client = TestClient(create_app(svc))
    assert client.post(_url(svc, nid, tail="stop")).json() == {"ok": True}  # 没有任务也不报错
    handle = svc.writers.start(_key(svc, nid))
    assert client.post(_url(svc, nid, tail="stop")).json() == {"ok": True}
    assert handle.stop.is_set()


# ---- change_id 和作者标记 ----


def _authors(svc, nid, no=1):
    ref = refs.chapter_ref(_cid(svc, nid, no))
    text = refs.read_ref(svc.root, nid, ref, svc.categories)
    return [p["author"] for p in changes.paragraph_authors(svc.root, nid, ref, text)]


def _stop_after(svc, nid, tokens, **kw):
    seen = []
    ticks = itertools.count()
    for event in _write(svc, nid, autosave_every=2, clock=lambda: next(ticks), **kw):
        seen.append(event)
        if _names(seen).count("token") == tokens:
            svc.writers.stop(_key(svc, nid))
    return seen


def test_done_carries_the_change_id_of_a_new_chapter(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    events = _run(svc, nid)
    assert events[-1]["data"]["change_id"] == _changes(svc, nid)[0]["change_id"]


def test_done_carries_the_change_id_of_a_rewrite(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新标题\n\n新正文。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert events[-1]["data"]["change_id"] == _changes(svc, nid)[0]["change_id"]


def test_stopped_rewrite_carries_change_id_but_stopped_new_does_not(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, LONG_TEXT)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    seen = _stop_after(svc, nid, 6, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert seen[-1]["event"] == "stopped"
    assert seen[-1]["data"]["change_id"] == _changes(svc, nid)[0]["change_id"]
    _released(svc, nid)

    svc2, _, nid2 = _setup_fake(tmp_path / "b", LONG_TEXT)
    seen = _stop_after(svc2, nid2, 3)
    assert seen[-1]["event"] == "stopped" and "change_id" not in seen[-1]["data"]
    _released(svc2, nid2)


def test_error_event_carries_change_id_only_when_a_change_was_recorded(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert events[-1]["data"]["change_id"] == _changes(svc, nid)[0]["change_id"]
    _released(svc, nid)

    svc2, nid2 = _setup(tmp_path / "b", FlakyChat(responses=[LONG_TEXT], fail_after=3))
    events = _run(svc2, nid2)
    assert events[-1]["event"] == "error" and "change_id" not in events[-1]["data"]
    _released(svc2, nid2)


def test_continue_after_stop_marks_the_saved_partial_as_ai(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "\n\n接着写的一段。", "概述")
    seen = _stop_after(svc, nid, 6)
    assert seen[-1]["event"] == "stopped" and _chapters(svc, nid)[0]["partial"]
    _released(svc, nid)
    _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1))
    assert _authors(svc, nid) and set(_authors(svc, nid)) == {"ai"}


def test_user_edit_after_stop_only_turns_that_paragraph_user(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "\n\n接着写的一段。", "概述")
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "入席", "第一段。\n\n第二段。", volume=_vol(svc, nid))
    ref = refs.chapter_ref(_cid(svc, nid))
    changes.mark_authors(svc.root, nid, ref, plan.chapter_text("入席", "第一段。\n\n第二段。"), "ai")
    old = refs.read_ref(svc.root, nid, ref, svc.categories)
    plan.write_chapter_partial(
        svc.root,
        nid,
        fake_id("abc"),
        "入席",
        "第一段。\n\n我改的第二段。",
        chapter_id=_cid(svc, nid, 1),
        volume=_vol(svc, nid),
    )
    new = refs.read_ref(svc.root, nid, ref, svc.categories)
    changes.record_change(svc.root, nid, ref, "user", "手改", old, new)
    _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1))
    assert _authors(svc, nid) == ["ai", "ai", "user", "ai"]  # 标题段、第一段、手改的一段、续写的一段


def test_rewrite_midway_stop_marks_new_text_ai_and_undo_restores_original_marks(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    ref = refs.chapter_ref(_cid(svc, nid))
    before = changes.marks_snapshot(svc.root, nid, ref)
    seen = _stop_after(svc, nid, 6, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert seen[-1]["event"] == "stopped"
    assert set(_authors(svc, nid)) == {"ai"}
    _undo_last(svc, nid)
    assert changes.marks_snapshot(svc.root, nid, ref) == before
    assert _authors(svc, nid) == ["user", "user"]  # 标题行和正文
    _released(svc, nid)


# ---- 章 id 在请求和事件里 ----


def test_rewrite_and_continue_events_name_the_chapter_by_id_and_position(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述", "接。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章", volume=_vol(svc, nid))
    second = plan.add_card_chapter(svc.root, nid, fake_id("abc"), "二", "第二章", volume=_vol(svc, nid))["id"]
    events = _run(svc, nid, mode="rewrite", chapter_id=second)
    for event in (events[1], events[-1]):  # start、done
        assert (event["data"]["chapter_id"], event["data"]["position"]) == (second, 2)
    third = plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "三", "半截", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="continue", chapter_id=third)
    assert [(e["data"]["chapter_id"], e["data"]["position"]) for e in (events[1], events[-1])] == [(third, 3)] * 2


def test_chapter_id_stays_when_an_earlier_chapter_is_deleted_between_runs(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述")
    first = plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章", volume=_vol(svc, nid))["id"]
    second = plan.add_card_chapter(svc.root, nid, fake_id("abc"), "二", "第二章", volume=_vol(svc, nid))["id"]
    svc.delete_chapter(nid, _vol(svc, nid), fake_id("abc"), first)
    events = _run(svc, nid, mode="rewrite", chapter_id=second)
    assert events[-1]["data"]["chapter_id"] == second and events[-1]["data"]["position"] == 1  # 位置前移，id 不变
    assert [c["id"] for c in _chapters(svc, nid)] == [second]


def test_new_chapter_is_registered_as_partial_with_its_event_id_while_being_written(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    ticks = itertools.count()
    start_id, seen_partial = None, []
    for event in _write(svc, nid, autosave_every=2, clock=lambda: next(ticks)):
        if event["event"] == "start":
            start_id = event["data"]["chapter_id"]
        if event["event"] == "token":
            seen_partial += [c["id"] for c in _chapters(svc, nid) if c["partial"]]
    assert seen_partial and set(seen_partial) == {start_id}
    assert [c["id"] for c in _chapters(svc, nid)] == [start_id]


def test_undoing_a_rewrite_of_a_partial_chapter_brings_back_the_partial_state(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述")
    partial = plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "旧标题", "半截", volume=_vol(svc, nid))
    _run(svc, nid, mode="rewrite", chapter_id=partial)
    assert not _chapters(svc, nid)[0]["partial"]
    _undo_last(svc, nid)
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "半截", "partial": True}]


def test_undoing_an_interrupted_rewrite_of_a_finished_chapter_makes_it_finished_again(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid))
    assert _chapters(svc, nid)[0]["partial"]
    _undo_last(svc, nid)
    assert _chapters(svc, nid)[0]["partial"] is False
    _released(svc, nid)


# ---- 丢弃：停止并让这一章回到开写之前 ----


class _Consumer:
    """在另一个线程里慢慢消费写章事件（同线程里 discard 会等自己）；凑够 tokens 个 token 后 ready 置位。"""

    def __init__(self, svc, nid, tokens=3, **kw):
        self.events, self.ready = [], threading.Event()
        self._gen = _write(svc, nid, **kw)

        def consume():
            for event in self._gen:
                self.events.append(event)
                if _names(self.events).count("token") >= tokens:
                    self.ready.set()
                time.sleep(0.02)

        self.thread = threading.Thread(target=consume)
        self.thread.start()
        assert self.ready.wait(5)

    def join(self):
        self.thread.join(5)
        assert not self.thread.is_alive()


def _discard(svc, nid, chapter_id):
    return svc.discard_chapter(nid, _vol(svc, nid), fake_id("abc"), chapter_id)


def test_discard_new_chapter_deletes_it_and_cleans_up(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "第一章", "已写完。", volume=_vol(svc, nid))
    consumer = _Consumer(svc, nid, autosave_every=0)  # 每个块都自动存盘：章和作者标记都已建出来
    chapter_id = _cid(svc, nid, 2)
    ref = refs.chapter_ref(chapter_id)
    assert changes.marks_snapshot(svc.root, nid, ref) is not None
    assert _discard(svc, nid, chapter_id) == "deleted"
    consumer.join()
    assert [c["position"] for c in _chapters(svc, nid)] == [1]
    assert changes.marks_snapshot(svc.root, nid, ref) is None
    assert _changes(svc, nid) == []
    assert consumer.events[-1]["event"] == "stopped"
    _released(svc, nid)


def test_discard_before_any_autosave_still_deletes(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    consumer = _Consumer(svc, nid, autosave_every=10_000)
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    assert _chapters(svc, nid) == []
    assert _discard(svc, nid, chapter_id) == "deleted"
    consumer.join()
    assert _chapters(svc, nid) == []


def test_discard_rewrite_restores_original_text_and_marks(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    chapter_id = _cid(svc, nid)
    ref = refs.chapter_ref(chapter_id)
    before = changes.marks_snapshot(svc.root, nid, ref)
    consumer = _Consumer(svc, nid, mode="rewrite", chapter_id=chapter_id, autosave_every=0)
    assert _chapters(svc, nid)[0]["partial"]  # 已经被半成品覆盖
    assert _discard(svc, nid, chapter_id) == "restored"
    consumer.join()
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "旧正文。", "partial": False}]
    assert changes.marks_snapshot(svc.root, nid, ref) == before
    assert _changes(svc, nid) == []
    assert not (svc.root / "novels" / nid / "chapters" / f"{chapter_id}.md.bak").exists()
    _released(svc, nid)


def test_discard_continue_restores_the_earlier_partial(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "接着" * 20)
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "旧标题", "已写部分。", volume=_vol(svc, nid))
    chapter_id = _cid(svc, nid)
    consumer = _Consumer(svc, nid, mode="continue", chapter_id=chapter_id, autosave_every=0)
    assert _chapters(svc, nid)[0]["body"] != "已写部分。"
    assert _discard(svc, nid, chapter_id) == "restored"
    consumer.join()
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "旧标题", "body": "已写部分。", "partial": True}]


def test_discard_partial_that_is_no_longer_writing_keeps_it(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "x")
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "标题", "写到一半。", volume=_vol(svc, nid))
    assert _discard(svc, nid, _cid(svc, nid)) == "kept"
    assert _chapters(svc, nid)[0]["body"] == "写到一半。"


def test_discard_rejects_finished_and_unknown_chapters(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "x")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "标题", "写完了。", volume=_vol(svc, nid))
    chapter_id = _cid(svc, nid)
    with pytest.raises(InvalidInput) as finished:
        _discard(svc, nid, chapter_id)
    assert chapter_id not in str(finished.value)
    with pytest.raises(InvalidInput):
        _discard(svc, nid, "BAD!")
    with pytest.raises(InvalidInput):
        _discard(svc, nid, fake_id("zzzz"))
    assert _chapters(svc, nid)[0]["body"] == "写完了。"


def test_concurrent_discards_both_succeed(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    consumer = _Consumer(svc, nid, autosave_every=0)
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    results = []
    threads = [threading.Thread(target=lambda: results.append(_discard(svc, nid, chapter_id))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    consumer.join()
    assert results == ["deleted", "deleted"]
    assert _chapters(svc, nid) == []
    _released(svc, nid)


def test_discard_route(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT)
    client = TestClient(create_app(svc))
    consumer = _Consumer(svc, nid, autosave_every=0)
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    response = client.post(_url(svc, nid, tail="discard"), json={"chapter_id": chapter_id})
    assert response.status_code == 200 and response.json() == {"ok": True, "action": "deleted"}
    consumer.join()
    again = client.post(_url(svc, nid, tail="discard"), json={"chapter_id": chapter_id})
    assert again.status_code == 400 and chapter_id not in again.json()["detail"]
