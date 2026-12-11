"""流式写章：生成函数的事件顺序、自动存盘、停止、出错、续写、重写，登记表，以及 SSE 路由。"""

import gc
import itertools
import json
import logging
import threading
import time

import pytest
from langchain_core.messages import HumanMessage
from conftest import FakeChat, GUIDE, PLAN_GUIDE, STREAM_CHUNK, UsageChat, fake_id, force_card_status, write_skill
from fastapi.testclient import TestClient

from novel_platform.llm import client as llm
from novel_platform.app import create_app
from novel_platform.errors import InvalidInput, LLMError, NotFound
from novel_platform.writing import bundle as bundle_mod
from novel_platform.next_step import NO_PLANNED_CHAPTERS
from novel_platform.service import Service
from novel_platform.storage import cardplan, changes, docs, plan, refs, state
from novel_platform.writing.chapter_check import compress_if_over, han_count
from novel_platform.writing.write_chapter import ChapterWriters, write_chapter

CARD = "# 初见\n\n## 核心\n两人相遇\n\n## 章节安排（建议）\n1. 入席：村长设宴\n2. 夜谈：说出真相"
CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"
UPDATE = '{"线记录": [], "资源变化": [], "新线候选": []}'  # 写完后更新：什么都没提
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


def _add_card(svc, nid, planned):
    """建一张卡；planned 个待写章，各有本章任务和章末情形（最后一章另外还有卡的终点，快照里才有）。"""
    plan.add_card(svc.root, nid, fake_id("abc"), "", CARD, volume=_vol(svc, nid))
    for n in range(1, planned + 1):
        row = plan.add_planned_chapter(svc.root, nid, fake_id("abc"), volume=_vol(svc, nid), task=f"任务{n}")
        fields = {"end_state": f"章末{n}"}
        plan.update_chapter(svc.root, nid, fake_id("abc"), row["id"], fields, volume=_vol(svc, nid))
    if planned:
        plan.set_card_endpoint(svc.root, nid, fake_id("abc"), "终点：罗兰离开村子", volume=_vol(svc, nid))


def _setup(tmp_path, model, planned=0, **service_kw):
    service_kw.setdefault(
        "check_chapter_end", False
    )  # 每章写完都会多一次检查调用：只在专门的测试里打开，免得挤占假模型的回复
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE, **service_kw)
    nid = svc.create_novel("书")
    _add_card(svc, nid, planned)
    return svc, nid


def _setup_fake(tmp_path, *responses, planned=0, **service_kw):
    fake = FakeChat(responses=list(responses))
    svc, nid = _setup(tmp_path, fake, planned, **service_kw)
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
    """只留正文相关的几项：id 是随机的，计划字段这里不关心"""
    return [{k: c[k] for k in ("position", "title", "body", "partial")} for c in chapters]


def _changes(svc, nid):
    return changes.read_changes(svc.root, nid)


def _released(svc, nid):
    """登记已释放：同一张卡能立刻再登记（没释放会等到超时报错）。"""
    svc.writers.release(svc.writers.start(_key(svc, nid)))


# ---- 正常写完 ----


def test_new_chapter_events_file_changes_next_and_usage(tmp_path):
    svc, nid = _setup(tmp_path, UsageChat(responses=[CHAPTER, "罗兰入席。"], tokens_in=10, tokens_out=5), planned=2)
    events = _run(svc, nid, idea="写入席")

    names = _names(events)
    assert names[:3] == ["prepare", "start", "title"]
    assert set(names[3:-2]) == {"token"} and names[-2:] == ["summary", "done"]
    assert events[0]["data"] == {"steps": ["读本章任务", "拼写章组件", "回顾前文摘要"]}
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
    assert done["check"] == {"words": done["chars"], "withheld_hits": [], "reached": None, "note": ""}  # 不是最后一章
    assert "next" not in done  # 写完不再发"要写下一章吗？"：聊天里有建议卡和"交给 AI"
    written = _chapters(svc, nid)[0]
    assert (written["summary"], written["check"], written["task"], written["end_state"]) == (
        "罗兰入席。",
        done["check"],
        "任务1",
        "章末1",
    )
    assert [c["status"] for c in _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)] == ["done", "planned"]
    assert plan.read_bundle(svc.root, nid, fake_id("abc"), _cid(svc, nid), volume=_vol(svc, nid))["is_last"] is False

    assert _core(_chapters(svc, nid)) == [
        {"position": 1, "title": "入席", "body": "第一段正文。\n\n第二段正文。", "partial": False}
    ]
    records = _changes(svc, nid)
    assert [(r["who"], r["ref"]) for r in records] == [("ai", refs.chapter_ref(_cid(svc, nid)))]
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows] == ["写章", "写章"]  # 正文一次，概述一次
    _released(svc, nid)


def test_input_is_the_chapter_bundle_and_nothing_else(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
    _run(svc, nid, idea="  写入席  ")
    system, user = fake.calls[0]
    assert system == llm.load_prompt("plan_chapter_draft")
    assert "## 作者的要求\n写入席" in user and "目标字数：约 2500 字" in user
    assert "## 本章任务\n任务1" in user and "## 章末情形\n章末1" in user
    # 卡纲全文、终点（不是最后一章）、后面一章的任务都不发；也没有问答
    assert "两人相遇" not in user and "罗兰离开村子" not in user and "任务2" not in user
    assert "必需项" not in user and "本轮问答" not in user and "## 前文" not in user  # 第一章没有前文
    assert fake.calls[1][0] == llm.load_prompt("chapter_summary")


def test_title_line_split_across_chunks(tmp_path):
    assert len("# 一个很") == STREAM_CHUNK  # 标题要跨三块才完整
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
    events = _run(svc, nid)
    titles = [e for e in events if e["event"] == "title"]
    assert [t["data"] for t in titles] == [{"text": "一个很长的章节标题"}]
    first_token = _names(events).index("token")
    assert _names(events).index("title") < first_token  # 标题先于所有正文
    assert _text(events).startswith("这是第0句话。") and "#" not in _text(events)


def test_output_without_title_line_is_all_body(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "模型没写标题，直接是正文。", "补的章名", "概述", planned=2)
    events = _run(svc, nid)
    assert "title" not in _names(events)
    assert _text(events) == "模型没写标题，直接是正文。"
    assert (
        _chapters(svc, nid)[0]["title"] == "补的章名" and _chapters(svc, nid)[0]["body"] == "模型没写标题，直接是正文。"
    )


def test_output_with_only_a_title_still_finishes(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 只有标题", "概述", planned=2)
    events = _run(svc, nid)
    assert [e["data"] for e in events if e["event"] == "title"] == [{"text": "只有标题"}]
    assert events[-1]["event"] == "done" and _chapters(svc, nid)[0]["title"] == "只有标题"


def test_missing_model_key_is_an_error_event_and_leaves_no_chapter(tmp_path):
    def no_key():
        raise LLMError("未配置 DEEPSEEK_API_KEY")

    svc = Service(tmp_path, no_key, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    _add_card(svc, nid, 2)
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
    snaps, final = _snapshots(svc, nid, autosave_every=2)
    body = _chapters(svc, nid)[0]["body"]
    saved = [chapters[0] for chapters, _ in snaps if chapters and chapters[0]["partial"]]
    assert saved and all(body.startswith(chapter["body"]) for chapter in saved)
    assert len({chapter["body"] for chapter in saved}) > 1  # 不止存了一次
    assert all(records == [] for _, records in snaps)  # 写完之前没有改动记录
    assert final["event"] == "done" and not _chapters(svc, nid)[0]["partial"]
    assert len(_changes(svc, nid)) == 1


def test_no_autosave_before_interval_passes(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
    snaps, _ = _snapshots(svc, nid, autosave_every=10_000)
    assert all(chapters == [] for chapters, _ in snaps)  # 没到间隔就没有存过盘


# ---- 停止、出错、中途放弃 ----


def test_stop_saves_partial_and_records_nothing(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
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
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3), planned=2)
    events = _run(svc, nid)
    assert events[-1]["event"] == "error"
    assert "网断了" in events[-1]["data"]["message"] and events[-1]["data"]["position"] == 1
    chapter = _chapters(svc, nid)[0]
    assert chapter["partial"] and chapter["body"] == _text(events)
    assert events[-1]["data"]["chars"] == len(chapter["body"])
    assert _changes(svc, nid) == []
    _released(svc, nid)


def test_dropping_the_consumer_saves_partial_and_releases(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, planned=2)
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
    assert "## 你上一版写到这里\n已写部分。" in fake.calls[0][1]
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)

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
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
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


def test_new_writes_the_next_planned_chapter_and_its_input_has_only_what_it_needs(tmp_path):
    svc, fake, nid = _setup_fake(
        tmp_path, CHAPTER, "第一章摘要", UPDATE, "# 二\n\n第二章正文。", "第二章摘要", UPDATE, planned=3
    )
    first = _run(svc, nid)
    assert first[1]["data"]["position"] == 1 and first[1]["data"]["mode"] == "new"
    second = _run(svc, nid)
    assert second[1]["data"]["position"] == 2 and second[1]["data"]["mode"] == "new"
    user = fake.calls[3][1]  # 每章三次调用：写、概述、写完后更新
    assert "## 本章任务\n任务2" in user and "## 章末情形\n章末2" in user
    # 前文：第一章的摘要和末尾原文；第一章全文不重复给
    assert "第 1 章 入席：第一章摘要" in user and "第一段正文。\n\n第二段正文。" in user
    assert "任务1" not in user and "任务3" not in user and "两人相遇" not in user
    assert "罗兰离开村子" not in user  # 终点只给最后一章
    assert [c["position"] for c in _chapters(svc, nid)] == [1, 2]


def test_new_on_a_half_written_chapter_continues_it(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "接着。", "概述", planned=2)
    first = _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)[0]["id"]
    plan.write_chapter_partial(
        svc.root, nid, fake_id("abc"), "二", "第二章半截文字", chapter_id=first, volume=_vol(svc, nid)
    )
    events = _run(svc, nid)
    assert events[1]["data"]["mode"] == "continue" and events[1]["data"]["chapter_id"] == first
    assert "## 你上一版写到这里\n第二章半截文字" in fake.calls[0][1]
    assert [c["body"] for c in _chapters(svc, nid)] == ["第二章半截文字接着。"]


def test_continue_input_has_earlier_chapters_but_chapter_itself_only_as_partial(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "接上。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "第一章独有文字", volume=_vol(svc, nid))
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "二", "第二章半截文字", volume=_vol(svc, nid))
    _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 2))
    user = fake.calls[0][1]
    assert "第一章独有文字" in user
    assert user.count("第二章半截文字") == 1 and "## 你上一版写到这里\n第二章半截文字" in user


# ---- 入口校验 ----


def test_merged_card_reopens_when_a_chapter_is_added_and_can_be_written(tmp_path):
    """并入正文不锁卡：并入之后又加了待写章，卡退回施工中，照样能写。"""
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述")
    vol = _vol(svc, nid)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "正文", volume=vol)
    plan.merge_card(svc.root, nid, fake_id("abc"), volume=vol)
    plan.add_planned_chapter(svc.root, nid, fake_id("abc"), volume=vol, task="接着写")
    assert plan.read_card(svc.root, nid, fake_id("abc"), volume=vol)["status"] == plan.WORKING
    assert _run(svc, nid)[-1]["event"] == "done"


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


def test_authors_idea_beats_chapter_plan(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
    _run(svc, nid, idea="我自己的想法")
    assert "## 作者的要求\n我自己的想法" in fake.calls[0][1]


def test_no_idea_means_no_idea_section(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
    _run(svc, nid)
    assert "作者的要求" not in fake.calls[0][1]


# ---- 概述 ----


def test_summary_failure_does_not_break_done(tmp_path, caplog):
    svc, nid = _setup(tmp_path, StreamOnlyChat(responses=[CHAPTER]), planned=2)
    with caplog.at_level(logging.WARNING):
        events = _run(svc, nid)
    assert _names(events)[-1] == "done" and "summary" not in _names(events)
    assert not _chapters(svc, nid)[0]["partial"]
    assert "概述" in caplog.text


# ---- 模型把章名写成空的 ----

EMPTY_TITLE = "# \n\n" + "夜里下了雪。" * 150


def test_empty_title_is_filled_by_one_more_model_call(tmp_path):
    svc, nid = _setup(tmp_path, UsageChat(responses=[EMPTY_TITLE, "《雪夜来客》。", "概述", UPDATE]), planned=1)
    events = _run(svc, nid)
    done = events[-1]["data"]
    assert done["title"] == "雪夜来客"
    chapter = _chapters(svc, nid)[0]
    assert (chapter["title"], chapter["body"]) == ("雪夜来客", ("夜里下了雪。" * 150).strip())
    assert refs.read_ref(svc.root, nid, refs.chapter_ref(chapter["id"]), svc.categories).startswith("# 雪夜来客\n")
    rows = state.read_usage(tmp_path, nid)
    assert [r["block"] for r in rows[:3]] == ["写章", "写章", "写章"]  # 正文、补章名、概述
    _released(svc, nid)


def test_title_request_gets_only_the_task_and_first_600_chars(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, EMPTY_TITLE, "雪夜来客", "概述", UPDATE, planned=1)
    _run(svc, nid)
    _, user = fake.calls[1]
    assert user == "本章任务：任务1\n\n正文开头：\n" + ("夜里下了雪。" * 150).strip()[:600]


def test_title_reply_is_cleaned_to_one_line(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, EMPTY_TITLE, "# “雪夜来客”。\n因为……", "概述", UPDATE, planned=1)
    assert _run(svc, nid)[-1]["data"]["title"] == "雪夜来客"


def test_failed_title_call_falls_back_to_chapter_number_and_the_chapter_is_still_written(tmp_path, caplog):
    svc, nid = _setup(tmp_path, StreamOnlyChat(responses=[EMPTY_TITLE]), planned=1)  # 非流式调用（补章名）抛错
    with caplog.at_level(logging.WARNING):
        events = _run(svc, nid)
    assert events[-1]["event"] == "done" and events[-1]["data"]["title"] == "第 1 章"
    chapter = _chapters(svc, nid)[0]
    assert chapter["title"] == "第 1 章" and not chapter["partial"] and chapter["body"].startswith("夜里下了雪。")
    assert "补章名失败" in caplog.text


@pytest.mark.parametrize("reply", ["   ", "这一章主要讲的是夜里下雪之后发生的事情"])
def test_empty_or_too_long_title_reply_falls_back_to_chapter_number(tmp_path, reply):
    svc, _, nid = _setup_fake(tmp_path, EMPTY_TITLE, reply, "概述", UPDATE, planned=1)
    assert _run(svc, nid)[-1]["data"]["title"] == "第 1 章"
    assert _chapters(svc, nid)[0]["title"] == "第 1 章"


def test_chapter_number_in_the_fallback_is_the_position_in_the_card(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "一", UPDATE, EMPTY_TITLE, "   ", "二", UPDATE, planned=2)
    _run(svc, nid)
    assert _run(svc, nid)[-1]["data"]["title"] == "第 2 章"


def test_a_written_title_costs_no_extra_model_call(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", UPDATE, planned=1)
    _run(svc, nid)
    assert len(fake.calls) == 3  # 正文、概述、写完后更新；没有补章名


def test_continue_never_fills_a_title(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "接着写的正文。", "概述", UPDATE)
    plan.write_chapter_partial(svc.root, nid, fake_id("abc"), "", "已写部分。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="continue", chapter_id=_cid(svc, nid, 1))
    assert events[-1]["data"]["title"] == ""
    assert len(fake.calls) == 3


def test_long_summary_is_cut_at_last_full_stop(tmp_path):
    long_summary = "  " + "甲" * 100 + "。" + "乙" * 100 + "。  "
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, long_summary, planned=2)
    events = _run(svc, nid)
    assert [e["data"]["text"] for e in events if e["event"] == "summary"] == ["甲" * 100 + "。"]


def test_long_summary_without_stop_is_cut_hard(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "字" * 400, planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "# 第二次\n\n正文。", "概述", planned=2)
    thread, first = _start_background_writer(svc, nid)
    second = _run(svc, nid)  # 要等第一个收手才返回
    thread.join(5)
    assert first[-1]["event"] == "stopped"
    # 第一次停下后章是半成品：第二次的"写下一章"就是接着写它
    assert (
        second[-1]["event"] == "done" and second[1]["data"]["position"] == 1 and second[1]["data"]["mode"] == "continue"
    )
    assert [c["partial"] for c in _chapters(svc, nid)] == [False]


def test_delete_card_stops_writer_first(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
    thread, events = _start_background_writer(svc, nid)
    svc.delete_card(nid, fake_id("abc"), volume=_vol(svc, nid))
    thread.join(5)
    assert events[-1]["event"] == "stopped"
    with pytest.raises(NotFound):
        plan.read_card(svc.root, nid, fake_id("abc"), volume=_vol(svc, nid))
    assert not list((tmp_path / nid / "chapters").glob("*.md"))  # 自动存盘没有把章文件重建出来


def test_delete_novel_stops_writers_first(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "罗兰入席。", planned=2)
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
    assert "next" not in dict(events)["done"]
    assert dict(events)["done"]["check"]["reached"] is None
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
    force_card_status(svc.root, nid, fake_id("abc"), plan.MERGED)  # 卡没有章，merge_card 会拒绝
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
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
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

    svc2, _, nid2 = _setup_fake(tmp_path / "b", LONG_TEXT, planned=2)
    seen = _stop_after(svc2, nid2, 3)
    assert seen[-1]["event"] == "stopped" and "change_id" not in seen[-1]["data"]
    _released(svc2, nid2)


def test_error_event_carries_change_id_only_when_a_change_was_recorded(tmp_path):
    svc, nid = _setup(tmp_path, FlakyChat(responses=[LONG_TEXT], fail_after=3))
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    events = _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert events[-1]["data"]["change_id"] == _changes(svc, nid)[0]["change_id"]
    _released(svc, nid)

    svc2, nid2 = _setup(tmp_path / "b", FlakyChat(responses=[LONG_TEXT], fail_after=3), planned=2)
    events = _run(svc2, nid2)
    assert events[-1]["event"] == "error" and "change_id" not in events[-1]["data"]
    _released(svc2, nid2)


def test_continue_after_stop_marks_the_saved_partial_as_ai(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "\n\n接着写的一段。", "概述", planned=2)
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
    assert _authors(svc, nid) == ["ai", "user", "ai"]  # 第一段、手改的一段、续写的一段（标题行不算）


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
    assert _authors(svc, nid) == ["user"]  # 正文（标题行不算）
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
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


def test_discard_new_chapter_resets_it_to_planned_and_cleans_up(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, "概述", planned=2)
    consumer = _Consumer(svc, nid, autosave_every=0)  # 每个块都自动存盘：正文、作者标记和快照都已建出来
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    ref = refs.chapter_ref(chapter_id)
    assert changes.marks_snapshot(svc.root, nid, ref) is not None
    assert plan.read_bundle(svc.root, nid, fake_id("abc"), chapter_id, volume=_vol(svc, nid)) is not None
    assert _discard(svc, nid, chapter_id) == "deleted"
    consumer.join()
    assert _chapters(svc, nid) == []  # 没有写出来的章了
    (back,) = [c for c in _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES) if c["id"] == chapter_id]
    assert (back["status"], back["task"], back["end_state"], back["summary"]) == ("planned", "任务1", "章末1", "")
    assert plan.read_bundle(svc.root, nid, fake_id("abc"), chapter_id, volume=_vol(svc, nid)) is None
    assert not (svc.root / nid / "chapters" / f"{chapter_id}.md").exists()
    assert changes.marks_snapshot(svc.root, nid, ref) is None
    assert _changes(svc, nid) == []
    assert consumer.events[-1]["event"] == "stopped"
    _released(svc, nid)


def test_discard_before_any_autosave_still_resets(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
    consumer = _Consumer(svc, nid, autosave_every=10_000)
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    assert _chapters(svc, nid) == []
    assert _discard(svc, nid, chapter_id) == "deleted"
    consumer.join()
    assert _chapters(svc, nid) == []
    assert [c["status"] for c in _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)] == ["planned", "planned"]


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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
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
    svc, _, nid = _setup_fake(tmp_path, LONG_TEXT, planned=2)
    client = TestClient(create_app(svc))
    consumer = _Consumer(svc, nid, autosave_every=0)
    chapter_id = consumer.events[1]["data"]["chapter_id"]
    response = client.post(_url(svc, nid, tail="discard"), json={"chapter_id": chapter_id})
    assert response.status_code == 200 and response.json() == {"ok": True, "action": "deleted"}
    consumer.join()
    again = client.post(_url(svc, nid, tail="discard"), json={"chapter_id": chapter_id})
    assert again.status_code == 400 and chapter_id not in again.json()["detail"]


# ---- 写章组件：发给模型的只有该发的，开写时存快照 ----

WORLD_TEXT, HERO_TEXT = "总纲正文：青云山", "主角卡正文：不该出现"
ENDPOINT = "终点：罗兰离开村子"
PLOT_TWISTS = ("转折点甲：账本被调包", "转折点乙：师父现身")  # 分别挂在第 2、3 章，两章的输入里都不该出现


def _rich(tmp_path, *responses, **kw):
    """3 个待写章的卡，另有卷纲、两份设定（第 2 章只点名要总纲）、一个人物、第 3 章的一条人物状态变化、
    第 2 章不发的东西（人物、情节各一条）、第 2 和第 3 章各一条情节转折点。"""
    svc, fake, nid = _setup_fake(tmp_path, *responses, planned=3, **kw)
    vol, card = _vol(svc, nid), fake_id("abc")
    plan.write_outline(svc.root, nid, "卷纲独有的一句话", volume=vol)
    world = docs.find_by_name(svc.root, nid, "总纲", svc.categories)
    hero = docs.find_by_name(svc.root, nid, "主角卡", svc.categories)
    docs.write_doc(svc.root, nid, world["id"], WORLD_TEXT)
    docs.write_doc(svc.root, nid, hero["id"], HERO_TEXT)
    faction = docs.create_faction(svc.root, nid, "商会", svc.categories)
    boss = docs.add_person(svc.root, nid, faction["id"], {"name": "老板", "tags": [], "body": "很有钱"})
    chapter_ids = [c["id"] for c in _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)]
    withheld = [
        {"name": "黑衣人", "type": "人物", "keywords": []},
        {"name": "身世", "type": "情节", "keywords": ["血脉", "遗孤"]},
    ]
    plan.update_chapter(
        svc.root, nid, card, chapter_ids[1], {"needs": [f"doc:{world['id']}"], "withheld": withheld}, volume=vol
    )
    shift = {"kind": "person", "person_id": boss["id"], "chapter_id": chapter_ids[2], "before": "富有", "after": "破产"}
    cardplan.add_shift(svc.root, nid, card, shift, volume=vol)
    for chapter_id, content in zip(chapter_ids[1:], PLOT_TWISTS):
        cardplan.add_shift(
            svc.root, nid, card, {"kind": "plot", "content": content, "chapter_id": chapter_id}, volume=vol
        )
    return svc, fake, nid, chapter_ids


def _bundle(svc, nid, chapter_id):
    return plan.read_bundle(svc.root, nid, fake_id("abc"), chapter_id, volume=_vol(svc, nid))


def test_middle_chapter_input_has_only_what_the_bundle_allows(tmp_path):
    middle = "# 二\n\n黑衣人推门进来，说起血脉。"
    svc, fake, nid, ids = _rich(tmp_path, CHAPTER, "第一章摘要", UPDATE, middle, "第二章摘要", UPDATE)
    _run(svc, nid)
    events = _run(svc, nid)
    user = fake.calls[3][1]
    assert "## 本章任务\n任务2" in user and "## 章末情形\n章末2" in user
    assert WORLD_TEXT in user  # 第 2 章点名要的设定
    assert "第 1 章 入席：第一章摘要" in user and "第二段正文。" in user  # 前文：摘要和上一章末尾
    for absent in (
        "卷纲独有的一句话",  # 卷纲
        "两人相遇",  # 卡纲全文
        ENDPOINT,  # 终点只给最后一章
        "任务1",
        "任务3",  # 别的章的任务
        HERO_TEXT,  # 没列入 needs 的设定
        "黑衣人",
        "血脉",  # 不发的东西
        "老板",
        "破产",  # 第 3 章才有的人物状态变化
        *PLOT_TWISTS,  # 转折点是给作者看的，不发给写章模型
    ):
        assert absent not in user, absent
    # 快照是发出去的分段加不发清单；中间章的快照里没有终点
    snapshot = _bundle(svc, nid, ids[1])
    assert snapshot["is_last"] is False and "endpoint" not in [s["key"] for s in snapshot["sections"]]
    assert [w["name"] for w in snapshot["withheld"]] == ["黑衣人", "身世"]
    assert snapshot["sections"][0]["key"] == "spec"
    # 不发清单靠关键词提示可能越界：人物类默认用名字，情节类用写下的关键词
    assert events[-1]["data"]["check"]["withheld_hits"] == [
        {"name": "黑衣人", "keywords": ["黑衣人"]},
        {"name": "身世", "keywords": ["血脉"]},
    ]
    assert events[-1]["data"]["check"]["reached"] is None


def test_every_chapter_is_checked_against_its_planned_end_and_the_last_one_against_the_endpoint(tmp_path):
    verdicts = [
        '{"reached": true, "note": "停在了门口"}',
        '{"reached": false, "note": "越过了章末，写了后面的事"}',
        '{"reached": true, "note": "罗兰离开了村子，老板破产了"}',
    ]
    svc, fake, nid, ids = _rich(
        tmp_path,
        CHAPTER,
        "摘要一",
        verdicts[0],
        UPDATE,
        CHAPTER,
        "摘要二",
        verdicts[1],
        UPDATE,
        "# 三\n\n罗兰离开了村子。",
        "摘要三",
        verdicts[2],
        UPDATE,
        check_chapter_end=True,
    )
    checks = [_run(svc, nid)[-1]["data"]["check"] for _ in range(3)]
    user = fake.calls[8][1]
    assert f"## 章末情形\n{ENDPOINT}" in user and "## 这张卡的终点" not in user  # 终点只在"章末情形"里出现一次
    assert user.count(ENDPOINT) == 1
    assert "## 全部人物状态变化的结果\n- 老板：破产" in user
    assert "## 本章里发生的人物状态变化\n- 老板：富有 → 破产" in user
    assert "任务3" in user and "任务2" not in user and "卷纲独有的一句话" not in user
    assert not any(twist in user for twist in PLOT_TWISTS)
    assert len(fake.calls) == 12  # 三章各一次写、摘要、章末检查、写完后更新
    for n, expected in ((2, "章末1"), (6, "章末2"), (10, ENDPOINT)):  # 检查对照的是计划章末，最后一章是终点
        system, check_user = fake.calls[n]
        assert system == llm.load_prompt("chapter_check") and f"## 计划章末\n{expected}\n" in check_user
    assert "罗兰离开了村子。" in fake.calls[10][1]
    assert [(c["reached"], c["note"]) for c in checks] == [
        (True, "停在了门口"),
        (False, "越过了章末，写了后面的事"),
        (True, "罗兰离开了村子，老板破产了"),
    ]
    assert checks[2]["words"] == 8 and checks[2]["withheld_hits"] == []
    saved = _chapters(svc, nid)
    assert [c["check"] for c in saved] == checks and saved[2]["summary"] == "摘要三"
    snapshot = _bundle(svc, nid, ids[2])
    assert snapshot["is_last"] is True and "endpoint" not in {s["key"] for s in snapshot["sections"]}
    assert bundle_mod.plan_end(snapshot) == ENDPOINT and bundle_mod.plan_end(_bundle(svc, nid, ids[0])) == "章末1"


def test_check_switch_off_does_not_call_the_model(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", UPDATE, planned=1, check_chapter_end=False)
    events = _run(svc, nid)
    assert len(fake.calls) == 3  # 正文、摘要、写完后更新，没有检查
    assert events[-1]["data"]["check"]["reached"] is None and events[-1]["data"]["check"]["note"] == ""
    assert _bundle(svc, nid, _cid(svc, nid))["is_last"] is True


def test_unusable_check_reply_leaves_reached_empty_and_the_chapter_done(tmp_path, caplog):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述", "这不是 JSON", planned=1, check_chapter_end=True)
    with caplog.at_level(logging.WARNING):
        events = _run(svc, nid)
    assert events[-1]["event"] == "done" and events[-1]["data"]["check"]["reached"] is None
    assert not _chapters(svc, nid)[0]["partial"] and "检查章末失败" in caplog.text


def test_new_needs_a_chapter_with_a_task(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    plan.add_planned_chapter(svc.root, nid, fake_id("abc"), volume=_vol(svc, nid))  # 没填本章任务
    with pytest.raises(InvalidInput, match="还没有本章任务"):
        _write(svc, nid)
    _released(svc, nid)


def test_new_without_a_chapter_to_write_says_what_to_do(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER)
    with pytest.raises(InvalidInput) as exc:
        _write(svc, nid)  # 一章都没有
    assert str(exc.value) == NO_PLANNED_CHAPTERS
    _released(svc, nid)
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "一", "正文", volume=_vol(svc, nid))
    with pytest.raises(InvalidInput) as exc:
        _write(svc, nid)  # 都写完了
    assert str(exc.value) == NO_PLANNED_CHAPTERS
    _released(svc, nid)


def test_new_with_a_chapter_id_must_name_the_next_chapter(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
    first, second = (c["id"] for c in _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES))
    with pytest.raises(InvalidInput, match="不是下一个要写的章"):
        _write(svc, nid, chapter_id=second)
    _released(svc, nid)
    assert _run(svc, nid, chapter_id=first)[1]["data"]["chapter_id"] == first
    _released(svc, nid)


def test_cannot_continue_or_rewrite_a_chapter_that_is_not_written_yet(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, planned=1)
    planned = _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)[0]["id"]
    for mode in ("continue", "rewrite"):
        with pytest.raises(InvalidInput, match="还没写"):
            _write(svc, nid, mode=mode, chapter_id=planned)
    _released(svc, nid)


def test_old_chapter_without_a_plan_falls_back_to_the_card_outline(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, "# 新\n\n新正文。", "概述")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧标题", "旧正文。", volume=_vol(svc, nid))
    _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid))
    user = fake.calls[0][1]
    assert "## 这张卡的卡纲（该章没有计划）" in user and "两人相遇" in user and "## 本章任务" not in user


def test_continue_keeps_the_first_snapshot(tmp_path):
    svc, _fake, nid, ids = _rich(tmp_path, LONG_TEXT, "接着写。", "概述")
    _stop_after(svc, nid, 6, idea="第一次的要求")
    _released(svc, nid)
    first = _bundle(svc, nid, ids[0])
    assert first is not None and "第一次的要求" in str(first)
    _run(svc, nid, mode="continue", chapter_id=ids[0])
    assert _bundle(svc, nid, ids[0]) == first  # 没给新要求：续写沿用原快照


def test_continue_with_a_new_idea_replaces_only_the_idea_in_the_snapshot(tmp_path):
    svc, fake, nid, ids = _rich(tmp_path, LONG_TEXT, "接着写。", "概述")
    _stop_after(svc, nid, 6, idea="第一次的要求")
    _released(svc, nid)
    first = _bundle(svc, nid, ids[0])
    _run(svc, nid, mode="continue", chapter_id=ids[0], idea="续写时的新要求")
    after = _bundle(svc, nid, ids[0])
    assert "续写时的新要求" in fake.calls[1][1] and "第一次的要求" not in fake.calls[1][1]
    assert "续写时的新要求" in str(after) and "第一次的要求" not in str(after)
    assert [s for s in after["sections"] if s["key"] != "idea"] == [s for s in first["sections"] if s["key"] != "idea"]
    assert after["withheld"] == first["withheld"]


def test_rewrite_with_an_idea_puts_it_in_the_input(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", planned=2)
    _run(svc, nid)
    _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid), idea="这次要更紧张")
    written = [c[1] for c in fake.calls if "## 本次要生成" in c[1]]
    assert "作者的要求" not in written[0] and "## 作者的要求" + chr(10) + "这次要更紧张" in written[1]


def test_discarding_a_rewrite_brings_back_text_summary_check_and_snapshot(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, CHAPTER, "原来的摘要", LONG_TEXT, planned=2)
    _run(svc, nid, idea="第一次的要求")
    chapter_id = _cid(svc, nid)
    before = _chapters(svc, nid)[0]
    old_bundle = _bundle(svc, nid, chapter_id)
    consumer = _Consumer(svc, nid, mode="rewrite", chapter_id=chapter_id, idea="换个写法", autosave_every=0)
    assert _bundle(svc, nid, chapter_id) != old_bundle  # 写的过程中已经换了新快照
    assert _discard(svc, nid, chapter_id) == "restored"
    consumer.join()
    after = _chapters(svc, nid)[0]
    assert (after["body"], after["summary"], after["check"], after["status"]) == (
        before["body"],
        "原来的摘要",
        before["check"],
        "done",
    )
    assert _bundle(svc, nid, chapter_id) == old_bundle
    _released(svc, nid)


# ---- 调用失败的人话 ----


class _ApiError(Exception):
    def __init__(self, text, status_code):
        super().__init__(text)
        self.status_code = status_code


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class RaisingChat(FakeChat):
    error: object = None

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        raise self.error
        yield  # 让它是生成器


FAILURES = [
    (_ApiError("Error code: 401", 401), "API key 无效"),
    (_ApiError("Error code: 429", 429), "限流"),
    (APITimeoutError("Request timed out."), "超时"),
    (APIConnectionError("Connection error."), "连不上"),
    (_ApiError("Error code: 402", 402), "余额不足"),
    (_ApiError("Error code: 503", 503), "服务商"),
]


@pytest.mark.parametrize("error, hint", FAILURES)
def test_write_error_event_tells_the_author_what_went_wrong(tmp_path, error, hint):
    svc, nid = _setup(tmp_path, RaisingChat(responses=[], error=error), planned=2)
    events = _run(svc, nid)
    message = events[-1]["data"]["message"]
    assert events[-1]["event"] == "error" and hint in message
    assert message.endswith(f"（{error}）")  # 原文放在中文提示后面的括号里
    _released(svc, nid)


# ---- 写完后自动更新这张卡的"对应的人物" ----


def _people(svc, nid, *names, faction="商会"):
    """建派系并加人物，返回 {名字: id}（同名时后建的覆盖前面的）。"""
    f = docs.create_faction(svc.root, nid, faction, svc.categories)
    return {n: docs.add_person(svc.root, nid, f["id"], {"name": n, "tags": [], "body": ""})["id"] for n in names}


def _card_people(svc, nid):
    return plan.read_card(svc.root, nid, fake_id("abc"), volume=_vol(svc, nid))["people"]


def _people_logs(svc, nid):
    return [r["summary"] for r in _changes(svc, nid) if r["summary"].startswith("出场人物更新")]


def test_written_chapter_adds_people_named_in_the_text(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 入席\n\n莎伦和艾辛格·斯坦顿进了门，只想休息。", "概述", UPDATE, planned=1)
    ids = _people(svc, nid, "莎伦", "艾辛格·斯坦顿", "休", "路人甲")
    _run(svc, nid)
    assert _card_people(svc, nid) == [ids["莎伦"], ids["艾辛格·斯坦顿"]]  # "休" 只有 1 个字，不参与
    assert _people_logs(svc, nid) == ["出场人物更新：加了莎伦、艾辛格·斯坦顿"]
    _released(svc, nid)


def test_author_added_people_are_kept_and_nothing_is_duplicated(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 入席\n\n莎伦来了。", "概述", UPDATE, planned=1)
    ids = _people(svc, nid, "莎伦", "路人甲")
    plan.set_card_console(
        svc.root, nid, fake_id("abc"), {"people": [ids["路人甲"], ids["莎伦"]]}, volume=_vol(svc, nid)
    )
    _run(svc, nid)
    assert _card_people(svc, nid) == [ids["路人甲"], ids["莎伦"]]  # 手动加的不动，已有的不重复
    assert _people_logs(svc, nid) == []
    _released(svc, nid)


def test_no_name_in_text_changes_nothing(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 入席\n\n没有人出场。", "概述", UPDATE, planned=1)
    _people(svc, nid, "莎伦")
    _run(svc, nid)
    assert _card_people(svc, nid) == [] and _people_logs(svc, nid) == []
    _released(svc, nid)


def test_rewrite_adds_people_who_appear_only_in_the_new_text(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 新\n\n莎伦来了。", "概述", UPDATE)
    ids = _people(svc, nid, "莎伦")
    plan.add_card_chapter(svc.root, nid, fake_id("abc"), "旧", "旧正文。", volume=_vol(svc, nid))
    _run(svc, nid, mode="rewrite", chapter_id=_cid(svc, nid, 1))
    assert _card_people(svc, nid) == [ids["莎伦"]]


def test_same_name_people_in_two_factions_are_both_added(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, "# 入席\n\n莎伦来了。", "概述", UPDATE, planned=1)
    a = _people(svc, nid, "莎伦", faction="甲")
    b = _people(svc, nid, "莎伦", faction="乙")
    _run(svc, nid)
    assert sorted(_card_people(svc, nid)) == sorted([a["莎伦"], b["莎伦"]])
    _released(svc, nid)


def test_people_update_failure_does_not_fail_the_chapter(tmp_path, monkeypatch, caplog):
    svc, _, nid = _setup_fake(tmp_path, "# 入席\n\n莎伦来了。", "概述", UPDATE, planned=1)
    _people(svc, nid, "莎伦")

    def boom(*args, **kwargs):
        raise RuntimeError("人物表读不到")

    monkeypatch.setattr(plan, "add_people_named_in", boom)
    with caplog.at_level(logging.WARNING):
        events = _run(svc, nid)
    assert _names(events)[-1] == "done"
    assert _chapters(svc, nid)[0]["body"] == "莎伦来了。" and not _chapters(svc, nid)[0]["partial"]
    assert "出场人物" in caplog.text
    _released(svc, nid)


# ---- 字数硬上限：超过 3000 汉字压缩一次 ----


def _chapter_of(han: int) -> str:
    return "# 入席\n\n" + "字" * han


def _done(events):
    return events[-1]["data"]


def test_han_count_counts_only_chinese_characters():
    assert han_count("你好，world 123。") == 2
    assert han_count("") == 0


def test_an_overlong_chapter_is_compressed_once_and_the_compressed_text_is_stored(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, _chapter_of(3500), _chapter_of(2500), "压缩后的概述", UPDATE, planned=2)
    events = _run(svc, nid)
    names = _names(events)
    assert names[-4:] == ["compressing", "compressed", "summary", "done"]
    assert [e["data"] for e in events if e["event"] == "compressed"][0]["before"] == 3500
    assert _core(_chapters(svc, nid)) == [{"position": 1, "title": "入席", "body": "字" * 2500, "partial": False}]
    assert _done(events)["over_limit"] is False and _done(events)["chars"] == 2500
    assert fake.calls[1][0] == llm.load_prompt("chapter_compress")
    assert "字" * 3500 in fake.calls[1][1]
    assert "字" * 2500 in fake.calls[2][1]  # 概述看到的是压缩后的正文
    _released(svc, nid)


def test_a_chapter_still_over_the_limit_after_compression_is_not_compressed_again(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, _chapter_of(3500), _chapter_of(3200), "概述", UPDATE, planned=2)
    events = _run(svc, nid)
    assert _names(events).count("compressing") == 1
    assert _done(events)["over_limit"] is True
    assert _chapters(svc, nid)[0]["body"] == "字" * 3200
    assert [c[0] for c in fake.calls].count(llm.load_prompt("chapter_compress")) == 1
    _released(svc, nid)


def test_a_failed_compression_keeps_the_first_version_and_sends_no_error(tmp_path):
    svc, nid = _setup(tmp_path, FakeChat(responses=[_chapter_of(3500)]), planned=2)  # 压缩、概述调用都因回复用完而失败
    events = _run(svc, nid)
    assert "error" not in _names(events)
    assert "compressing" in _names(events) and "compressed" not in _names(events)
    assert _done(events)["over_limit"] is True
    assert _chapters(svc, nid)[0]["body"] == "字" * 3500
    _released(svc, nid)


def test_a_compression_that_comes_back_longer_is_discarded(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, _chapter_of(3500), _chapter_of(3600), "概述", UPDATE, planned=2)
    events = _run(svc, nid)
    assert "compressed" not in _names(events)
    assert _chapters(svc, nid)[0]["body"] == "字" * 3500
    _released(svc, nid)


def test_a_chapter_within_the_limit_is_not_compressed(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, _chapter_of(3000), "概述", UPDATE, planned=2)
    events = _run(svc, nid)
    assert "compressing" not in _names(events) and _done(events)["over_limit"] is False
    assert all(c[0] != llm.load_prompt("chapter_compress") for c in fake.calls)
    _released(svc, nid)


def test_a_stopped_writer_does_not_compress(tmp_path):
    svc, fake, nid = _setup_fake(tmp_path, _chapter_of(3500), "概述", UPDATE, planned=2)
    events = []
    for event in _write(svc, nid):
        events.append(event)
        if len(_text(events)) == 3500:  # 最后一块正文刚发出：流已经结束，作者此刻点了停止
            svc.writers.stop(_key(svc, nid))
    assert "compressing" not in _names(events) and _names(events)[-1] == "done"  # 流已写完，只是跳过压缩
    assert _done(events)["over_limit"] is True
    assert all(c[0] != llm.load_prompt("chapter_compress") for c in fake.calls)
    _released(svc, nid)


def test_compress_if_over_keeps_the_title_when_the_reply_has_none():
    fake = FakeChat(responses=["字" * 2500])
    assert compress_if_over(fake, "原标题", "字" * 3500, block="写章") == ("原标题", "字" * 2500, False)


# ---- 写章：开关名进检索 query ----


@pytest.fixture
def skill_lib(tmp_path_factory, monkeypatch):
    """小技巧库：每条的主旨里带一个标志词，检索文字里有这个词时它就排在前面。"""
    lib = tmp_path_factory.mktemp("lib")
    monkeypatch.setenv("SKILLS_DIR", str(lib))
    for title, purpose in [
        ("打戏先想局面怎么翻", "打斗标志文字"),
        ("开头套路加钩子", "全书第一章标志文字"),
        ("回忆怎么插进剧情", "回忆标志文字"),
        ("别的技巧", "别的标志文字"),
    ]:
        write_skill(lib, title, purpose=purpose)
    return lib


def _preview_user(svc, nid, position):
    chapter = _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)[position - 1]["id"]
    got = bundle_mod.assemble_bundle(
        svc.root,
        nid,
        _vol(svc, nid),
        fake_id("abc"),
        chapter,
        guide=svc.chapter_task,
        categories=svc.categories,
    )
    return got, "\n".join(s["text"] for s in got["sections"])


def test_a_ticked_switch_name_and_the_derived_position_go_into_the_query_and_the_found_skills_into_the_prompt(
    tmp_path, skill_lib, fake_embedder
):
    svc, fake, nid = _setup_fake(tmp_path, CHAPTER, "概述", UPDATE, planned=2)
    first = _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)[0]["id"]
    plan.update_chapter(svc.root, nid, fake_id("abc"), first, {"switches": ["回忆"]}, volume=_vol(svc, nid))
    _run(svc, nid)
    query = fake_embedder.queries[0]
    assert "回忆" in query and "一张卡的第一章" in query  # B13：勾选的和程序判断出的开关名都在 query 里
    user = fake.calls[0][1]  # 没有挑技巧的调用了：第 0 次调用就是写章
    assert "## 写作技巧" in user and "### 回忆怎么插进剧情" in user and "回忆标志文字" in user
    snapshot = plan.read_bundle(svc.root, nid, fake_id("abc"), first, volume=_vol(svc, nid))
    assert isinstance(snapshot["skill_names"], list) and "回忆怎么插进剧情" in snapshot["skill_names"]
    assert all(isinstance(name, str) for name in snapshot["skill_names"])
    assert 3 <= len(snapshot["skill_names"]) <= 5
    _released(svc, nid)


def test_the_query_has_the_chapter_task_the_end_state_and_the_genres(tmp_path, skill_lib, fake_embedder):
    svc, _, nid = _setup_fake(tmp_path, planned=2)
    chapter = _chapters(svc, nid, statuses=plan.CHAPTER_STATUSES)[0]
    plan.update_chapter(svc.root, nid, fake_id("abc"), chapter["id"], {"end_state": "停在门口"}, volume=_vol(svc, nid))
    _preview_user(svc, nid, 1)
    query = fake_embedder.queries[-1]
    assert query.startswith("写章") and chapter["task"] in query and "停在门口" in query
    assert "一张卡的第一章" in query and "全书第一章" in query  # 开关名是程序按位置判断出来的


def test_the_second_chapter_is_not_the_first_chapter_of_the_card(tmp_path, skill_lib, fake_embedder):
    svc, _, nid = _setup_fake(tmp_path, planned=2)
    _preview_user(svc, nid, 1)
    _preview_user(svc, nid, 2)
    assert "一张卡的第一章" in fake_embedder.queries[0] and "一张卡的第一章" not in fake_embedder.queries[1]


def test_a_suggested_card_ahead_does_not_take_the_first_card_number(tmp_path, skill_lib, fake_embedder):
    svc, _, nid = _setup_fake(tmp_path, planned=2)
    plan.add_card(svc.root, nid, fake_id("def"), "开头", CARD, pending=plan.PENDING_NEW, volume=_vol(svc, nid))
    ids = [c["id"] for c in plan.read_cards(svc.root, nid, volume=_vol(svc, nid))]
    assert ids.index(fake_id("abc")) == 1  # 建议卡确实排在前面
    _preview_user(svc, nid, 1)
    assert "全书第一章" in fake_embedder.queries[-1]


def test_the_preview_does_not_call_the_model_and_finds_the_same_skills_as_the_real_write(tmp_path, skill_lib):
    svc, fake, nid = _setup_fake(tmp_path, planned=2)
    got, text = _preview_user(svc, nid, 1)
    assert fake.calls == [] and "### 开头套路加钩子" in text
    assert isinstance(got["skill_names"], list) and 3 <= len(got["skill_names"]) <= 5


def test_an_empty_library_gives_no_skill_section_and_an_empty_name_list(tmp_path):
    svc, _, nid = _setup_fake(tmp_path, planned=2)
    got, text = _preview_user(svc, nid, 1)
    assert got["skill_names"] == [] and "#### 主旨" not in text
