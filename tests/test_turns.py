"""storage/turns.py：during 里的改动记得下、退得回；还原规则和补充规则一条条查。during 外面的改动代表作者手改。"""

from contextlib import contextmanager
from pathlib import Path

import builders
import pytest
from sqlalchemy import select, text

from novel_platform.errors import InvalidInput
from novel_platform.storage import (
    activity,
    authors,
    cardstore,
    chapterstore,
    db,
    filewrites,
    lines,
    novels,
    seeds,
    shelf,
    turns,
    volumestore,
)
from novel_platform.storage.models import Book, Card, ChangeLog, ChangeRecord, Line, LineRecord, Volume

SKIP = {"change_log", "changes", "file_token", "schema_info", "chat_sessions"}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


@pytest.fixture
def vol(tmp_path, nid):
    return shelf.create_volume(tmp_path, nid)


@contextmanager
def ai(nid, turn="t1", session="s"):
    with activity.working(nid), turns.during(session, turn):
        yield


def snapshot(root, nid):
    """整库（去掉记录表和流水号）加章正文。"""
    out = {}
    with db.session(root, nid) as s:
        for (table,) in s.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).all():
            if table in SKIP:
                continue
            rows = [dict(r) for r in s.execute(text(f'SELECT * FROM "{table}"')).mappings()]
            for row in rows:
                row.pop("line_serial", None)
            out[table] = sorted(rows, key=repr)
    out["files"] = {p.name: p.read_text(encoding="utf-8") for p in (root / nid).glob("chapters/*.md")}
    return out


def change(root, nid, model, key, **values):
    with db.session(root, nid) as s:
        row = s.get(model, key)
        for name, value in values.items():
            setattr(row, name, value)


def value(root, nid, model, key, name):
    with db.session(root, nid) as s:
        row = s.get(model, key)
        return None if row is None else getattr(row, name)


def card(root, nid, body="# 卡\n\n内容", **kwargs):
    cid = cardstore.new_card_id(root, nid)
    shelf.add_card(root, nid, cid, body, **kwargs)
    return cid


def chapter(root, nid, cid, body="原文"):
    return chapterstore.add_card_chapter(root, nid, cid, "章", body)["id"]


def rewrite(root, nid, cid, chid, body):
    chapterstore.finish_chapter(root, nid, cid, chid, "章", body)


def body_of(root, nid, chid):
    return chapterstore.read_chapter(root, nid, chid)["body"]


def places(root, nid, model):
    with db.session(root, nid) as s:
        return [(r.id, r.position) for r in s.scalars(select(model).order_by(model.position))]


def columns_kept(kept):
    return {(k["table"], k["column"]) for k in kept}


# ---- 记 ----


def test_only_changes_inside_during_are_logged(tmp_path, nid, vol):
    change(tmp_path, nid, Volume, vol, name="手改")
    with ai(nid):
        assert activity.busy(nid)
        change(tmp_path, nid, Volume, vol, name="AI 改")
    assert not activity.busy(nid)
    with db.session(tmp_path, nid) as s:
        [made] = s.scalars(select(ChangeRecord))
        assert (made.kind, made.who, made.session_id, made.turn_id) == ("turn", "ai", "s", "t1")
        assert [(e.change_id, e.tbl, e.op) for e in s.scalars(select(ChangeLog))] == [(made.id, "volumes", "u")]


def test_rewind_restores_insert_update_delete_cascade_and_files(tmp_path, nid, vol):
    cid = card(tmp_path, nid)
    chid = chapter(tmp_path, nid, cid)
    doomed = card(tmp_path, nid, body="# 要删的\n\n内容")
    chapter(tmp_path, nid, doomed, body="要删的正文")
    line = lines.create_line(tmp_path, nid, "旧线")["id"]
    seed = builders.do(tmp_path, nid, seeds.new_seed, "墙上的猎枪", line_id=line).id
    before = snapshot(tmp_path, nid)

    with ai(nid, "t1"):
        volumestore.set_volume_name(tmp_path, nid, vol, "新卷名")
        rewrite(tmp_path, nid, cid, chid, "AI 重写")
        new_card = card(tmp_path, nid, source="ai", pending="new")
        chapter(tmp_path, nid, new_card, body="AI 写的章")
        builders.do(tmp_path, nid, seeds.edit, seed, what="墙上的老猎枪")
    with ai(nid, "t2"):
        shelf.delete_card(tmp_path, nid, doomed)  # 级联删章
        builders.do(tmp_path, nid, lines.remove, line)  # 伏笔的 line_id 置空
        rewrite(tmp_path, nid, cid, chid, "AI 又写")

    assert turns.rewind(tmp_path, nid, ["t1", "t2"]) == []
    assert snapshot(tmp_path, nid) == before
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(ChangeLog)).all() == s.scalars(select(ChangeRecord)).all() == []


def test_rewind_only_touches_the_given_turns(tmp_path, nid, vol):
    with ai(nid, "t1"):
        volumestore.set_volume_name(tmp_path, nid, vol, "第一句")
    with ai(nid, "t2"):
        volumestore.set_volume_name(tmp_path, nid, vol, "第二句")
    assert turns.rewind(tmp_path, nid, ["t2"]) == []
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == "第一句"


# ---- 还原的规则 ----


def test_cell_changed_again_is_kept_and_earlier_turns_do_not_override_it(tmp_path, nid, vol):
    with ai(nid, "t1"):
        change(tmp_path, nid, Volume, vol, name="AI一", tone="AI调")
    change(tmp_path, nid, Volume, vol, name="手改")
    with ai(nid, "t2"):
        change(tmp_path, nid, Volume, vol, name="AI二")
    change(tmp_path, nid, Volume, vol, name="又手改")
    kept = turns.rewind(tmp_path, nid, ["t1", "t2"])
    assert kept == [
        {
            "table": "volumes",
            "key": {"id": vol},
            "column": "name",
            "reason": "后来又改过",
            "label": "卷",
            "name": "又手改",
        }
    ]
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == "又手改"
    assert value(tmp_path, nid, Volume, vol, "tone") == ""  # 同一行没动过的格子照退


def test_new_row_is_deleted_when_only_status_cells_changed(tmp_path, nid):
    with ai(nid):
        cid = card(tmp_path, nid, source="ai", pending="new")
    change(tmp_path, nid, Card, cid, pending="", entered=True)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert places(tmp_path, nid, Card) == []


def test_new_row_with_edited_content_is_kept(tmp_path, nid):
    with ai(nid):
        cid = card(tmp_path, nid)
    change(tmp_path, nid, Card, cid, body="作者改的")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert kept == [
        {
            "table": "cards",
            "key": {"id": cid},
            "column": None,
            "reason": "后来又改过",
            "label": "故事卡",
            "name": "作者改的",
        }
    ]
    assert value(tmp_path, nid, Card, cid, "body") == "作者改的"


def test_new_card_holding_a_hand_written_chapter_is_kept(tmp_path, nid):
    with ai(nid):
        cid = card(tmp_path, nid)
    chid = chapter(tmp_path, nid, cid, body="手写")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["reason"]) for k in kept] == [("cards", "下面还挂着别的东西")]
    assert body_of(tmp_path, nid, chid) == "手写"


def test_deleted_row_is_not_inserted_over_an_existing_one(tmp_path, nid):
    line = lines.create_line(tmp_path, nid, "线")["id"]
    with ai(nid):
        builders.do(tmp_path, nid, lines.remove, line)
    with db.session(tmp_path, nid) as s:
        s.add(Line(id=line, name="别的内容", serial=9))
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["column"], k["reason"]) for k in kept] == [("lines", None, "后来又改过")]
    assert value(tmp_path, nid, Line, line, "name") == "别的内容"


def test_chapter_file_edited_by_author_is_kept(tmp_path, nid):
    cid = card(tmp_path, nid)
    chid = chapter(tmp_path, nid, cid)
    with ai(nid):
        rewrite(tmp_path, nid, cid, chid, "AI 写")
    rewrite(tmp_path, nid, cid, chid, "手改")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert ("chapters", "正文") in columns_kept(kept)
    assert body_of(tmp_path, nid, chid) == "手改"


def test_planned_chapter_written_by_ai_then_edited_by_author_stays_written(tmp_path, nid):
    cid = card(tmp_path, nid)
    chid = builders.planned_chapter(tmp_path, nid, cid, story="任务")
    with ai(nid):
        chapterstore.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid)
    rewrite(tmp_path, nid, cid, chid, "手改")
    turns.rewind(tmp_path, nid, ["t1"])
    assert body_of(tmp_path, nid, chid) == "手改"
    assert chapterstore.read_chapter(tmp_path, nid, chid)["status"] == "done"


def test_planned_chapter_written_by_ai_goes_back_to_planned(tmp_path, nid):
    cid = card(tmp_path, nid)
    chid = builders.planned_chapter(tmp_path, nid, cid, story="任务")
    before = snapshot(tmp_path, nid)
    with ai(nid):
        chapterstore.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert snapshot(tmp_path, nid) == before


def test_new_chapter_that_the_author_retouched_keeps_its_text(tmp_path, nid):
    cid = card(tmp_path, nid)
    with ai(nid):
        chid = chapter(tmp_path, nid, cid, body="AI 写")
    chapterstore.update_chapter(tmp_path, nid, cid, chid, {"summary": "作者写的摘要"})
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert {("chapters", None), ("chapters", "正文")} <= columns_kept(kept)
    assert body_of(tmp_path, nid, chid) == "AI 写"


def test_what_was_written_with_a_kept_body_stays(tmp_path, nid, vol):
    cid = card(tmp_path, nid, source="ai", pending="new")
    chid = builders.planned_chapter(tmp_path, nid, cid, story="任务")
    line = lines.create_line(tmp_path, nid, "旧线")["id"]
    with ai(nid):
        cardstore.accept_card(tmp_path, nid, cid)
        chapterstore.update_chapter(tmp_path, nid, cid, chid, {"bundle": {"sections": []}})
        # 写章接口的顺序：快照、正文、标记、摘要和检查、写完后的提议
        chapterstore.write_chapter_partial(tmp_path, nid, cid, "开宴", "AI 写", chapter_id=chid)
        authors.mark(tmp_path, nid, f"chapter:{chid}", "AI 写", "ai")
        chapterstore.update_chapter(tmp_path, nid, cid, chid, {"summary": "摘要", "check": {"words": 3}})
        new_line = lines.create_line(tmp_path, nid, "新线", state=lines.PENDING)["id"]
        record = lines.add_record(tmp_path, nid, new_line, "AI 写", chapter_id=chid, state=lines.PENDING)["id"]
        volumestore.set_volume_name(tmp_path, nid, vol, "和正文无关")
    rewrite(tmp_path, nid, cid, chid, "手改")

    kept = turns.rewind(tmp_path, nid, ["t1"])

    assert [(k["table"], k["column"], k["name"]) for k in kept] == [("chapters", "正文", "第 1 章 · 章（卡）")]
    assert chapterstore.read_bundle(tmp_path, nid, cid, chid) == {"sections": []}
    chapter_now = chapterstore.read_chapter(tmp_path, nid, chid)
    assert (chapter_now["status"], chapter_now["summary"], chapter_now["check"]) == ("done", "摘要", {"words": 3})
    assert value(tmp_path, nid, Card, cid, "pending") == ""
    assert value(tmp_path, nid, LineRecord, record, "chapter_id") == chid
    assert {line, new_line} == {x["id"] for x in lines.list_lines(tmp_path, nid)}
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == ""  # 和正文无关的照退


def test_deleted_chapter_comes_back_with_its_text(tmp_path, nid):
    cid = card(tmp_path, nid)
    first = chapter(tmp_path, nid, cid, body="一")
    second = chapter(tmp_path, nid, cid, body="二")
    before = snapshot(tmp_path, nid)
    with ai(nid):
        chapterstore.delete_chapter(tmp_path, nid, cid, first)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert snapshot(tmp_path, nid) == before
    assert (body_of(tmp_path, nid, first), body_of(tmp_path, nid, second)) == ("一", "二")


# ---- 补充规则 ----


def test_value_already_back_to_old_is_not_reported(tmp_path, nid, vol):
    cid = card(tmp_path, nid)
    chid = chapter(tmp_path, nid, cid)
    with ai(nid):
        volumestore.set_volume_name(tmp_path, nid, vol, "AI")
        rewrite(tmp_path, nid, cid, chid, "AI 写")
    volumestore.set_volume_name(tmp_path, nid, vol, "")  # 旧「撤销」按钮撤回原值
    rewrite(tmp_path, nid, cid, chid, "原文")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []


def test_positions_are_renumbered_after_removing_an_ai_row(tmp_path, nid):
    first = card(tmp_path, nid)
    with ai(nid):
        card(tmp_path, nid)
    last = card(tmp_path, nid)
    turns.rewind(tmp_path, nid, ["t1"])
    assert places(tmp_path, nid, Card) == [(first, 1), (last, 2)]


def test_restored_row_takes_its_old_place_among_new_ones(tmp_path, nid):
    a, b = (card(tmp_path, nid) for _ in "ab")
    with ai(nid):
        shelf.delete_card(tmp_path, nid, a)
    c = card(tmp_path, nid)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert places(tmp_path, nid, Card) == [(a, 1), (b, 2), (c, 3)]


def test_unique_conflict_is_skipped_and_reported(tmp_path, nid):
    line = lines.create_line(tmp_path, nid, "同名")["id"]
    with ai(nid):
        builders.do(tmp_path, nid, lines.remove, line)
    other = lines.create_line(tmp_path, nid, "同名")["id"]
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["key"]) for k in kept] == [("lines", {"id": line})]
    assert [x["id"] for x in lines.list_lines(tmp_path, nid)] == [other]


def test_missing_parent_is_skipped_and_reported(tmp_path, nid):
    cid = card(tmp_path, nid)
    chid = chapter(tmp_path, nid, cid)
    with ai(nid):
        chapterstore.delete_chapter(tmp_path, nid, cid, chid)
    shelf.delete_card(tmp_path, nid, cid)
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert {("chapters", None), ("chapters", "正文")} <= columns_kept(kept)
    assert not list((tmp_path / nid / "chapters").glob("*.md"))


@pytest.mark.parametrize("as_ref", [False, True])
def test_row_still_referenced_inside_json_is_kept(tmp_path, nid, vol, as_ref):
    with ai(nid):
        line = lines.create_line(tmp_path, nid, "AI 的线")["id"]
    change(tmp_path, nid, Volume, vol, line_ids=[f"line:{line}" if as_ref else line])
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["reason"]) for k in kept] == [("lines", "还在别处用着")]
    assert value(tmp_path, nid, Line, line, "name") == "AI 的线"


def test_serial_numbers_do_not_go_back(tmp_path, nid):
    with ai(nid):
        lines.create_line(tmp_path, nid, "线")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert lines.list_lines(tmp_path, nid) == []
    assert value(tmp_path, nid, Book, nid, "line_serial") == 1


def test_rewind_is_refused_while_ai_is_working(tmp_path, nid, vol):
    with ai(nid):
        volumestore.set_volume_name(tmp_path, nid, vol, "AI")
    with ai(nid, "t2"), pytest.raises(InvalidInput):
        turns.rewind(tmp_path, nid, ["t1"])
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == "AI"


def test_log_survives_a_restart(tmp_path, nid, vol):
    with ai(nid):
        volumestore.set_volume_name(tmp_path, nid, vol, "AI")
    db.dispose(tmp_path, nid)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == ""


@pytest.mark.parametrize("kind", ["rewrite", "remove"])
def test_a_failed_chapter_file_leaves_everything_for_a_retry(tmp_path, nid, monkeypatch, kind):
    cid = card(tmp_path, nid)
    if kind == "rewrite":
        ids = [chapter(tmp_path, nid, cid), chapter(tmp_path, nid, cid)]
    else:
        ids = [builders.planned_chapter(tmp_path, nid, cid, story="任务") for _ in range(2)]
    before = snapshot(tmp_path, nid)
    with ai(nid):
        for chid in ids:
            if kind == "rewrite":
                rewrite(tmp_path, nid, cid, chid, "AI 写")
            else:
                chapterstore.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid)
    written = snapshot(tmp_path, nid)
    owner, name = (filewrites, "write_text") if kind == "rewrite" else (Path, "unlink")
    real, calls = getattr(owner, name), []

    def second_fails(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise PermissionError("占用中")
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, second_fails)
    with pytest.raises(PermissionError):
        turns.rewind(tmp_path, nid, ["t1"])
    assert snapshot(tmp_path, nid) == written
    monkeypatch.setattr(owner, name, real)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert snapshot(tmp_path, nid) == before
