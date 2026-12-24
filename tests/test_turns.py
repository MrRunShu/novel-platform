"""storage/turns.py：during 里的改动记得下、退得回；还原规则和补充规则一条条查。during 外面的改动代表作者手改。"""

from pathlib import Path

import pytest
from conftest import make_service
from sqlalchemy import select, text

from novel_platform.errors import InvalidInput
from novel_platform.storage import beats, changes, db, lines, novels, plan, turns
from novel_platform.storage.models import Beat, Book, Card, Line, LineRecord, TurnLog, Volume

SKIP = {"turn_log", "schema_info", "chat_sessions"}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


@pytest.fixture
def vol(tmp_path, nid):
    return plan.create_volume(tmp_path, nid)


def ai(nid, turn="t1", session="s"):
    return turns.during(nid, session, turn)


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


def card(root, nid, vol, body="# 卡\n\n内容", **kwargs):
    cid = plan.new_card_id(root, nid)
    plan.add_card(root, nid, cid, "开头", body, volume=vol, **kwargs)
    return cid


def chapter(root, nid, vol, cid, body="原文"):
    return plan.add_card_chapter(root, nid, cid, "章", body, volume=vol)["id"]


def rewrite(root, nid, vol, cid, chid, body):
    plan.finish_chapter(root, nid, cid, chid, "章", body, volume=vol)


def body_of(root, nid, chid):
    return plan.read_chapter(root, nid, chid)["body"]


def places(root, nid, model):
    with db.session(root, nid) as s:
        return [(r.id, r.position) for r in s.scalars(select(model).order_by(model.position))]


def columns_kept(kept):
    return {(k["table"], k["column"]) for k in kept}


# ---- 记 ----


def test_only_changes_inside_during_are_logged(tmp_path, nid, vol):
    assert turns.current() is None
    change(tmp_path, nid, Volume, vol, name="手改")
    with ai(nid):
        assert turns.current() == ("s", "t1")
        assert turns.busy(nid)
        change(tmp_path, nid, Volume, vol, name="AI 改")
    assert not turns.busy(nid)
    with db.session(tmp_path, nid) as s:
        assert [(e.tbl, e.op, e.session_id, e.turn_id) for e in s.scalars(select(TurnLog))] == [
            ("volumes", "u", "s", "t1")
        ]


def test_rewind_restores_insert_update_delete_cascade_and_files(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = chapter(tmp_path, nid, vol, cid)
    doomed = card(tmp_path, nid, vol, body="# 要删的\n\n内容")
    chapter(tmp_path, nid, vol, doomed, body="要删的正文")
    line = lines.create_line(tmp_path, nid, "旧线")["id"]
    beat = beats.add_beat(tmp_path, nid, vol, {"goal": "原目标", "line_id": line})["id"]
    before = snapshot(tmp_path, nid)

    with ai(nid, "t1"):
        plan.set_volume_name(tmp_path, nid, "新卷名", volume=vol)
        rewrite(tmp_path, nid, vol, cid, chid, "AI 重写")
        new_card = card(tmp_path, nid, vol, source="ai", pending="new")
        chapter(tmp_path, nid, vol, new_card, body="AI 写的章")
        beats.claim_beat(tmp_path, nid, beat, new_card)
    with ai(nid, "t2"):
        plan.delete_card(tmp_path, nid, doomed, volume=vol)  # 级联删章
        lines.delete_line(tmp_path, nid, line)  # 节拍的 line_id 置空
        rewrite(tmp_path, nid, vol, cid, chid, "AI 又写")

    assert turns.rewind(tmp_path, nid, ["t1", "t2"]) == []
    assert snapshot(tmp_path, nid) == before
    with db.session(tmp_path, nid) as s:
        assert s.scalars(select(TurnLog)).all() == []


def test_rewind_only_touches_the_given_turns(tmp_path, nid, vol):
    with ai(nid, "t1"):
        plan.set_volume_name(tmp_path, nid, "第一句", volume=vol)
    with ai(nid, "t2"):
        plan.set_volume_name(tmp_path, nid, "第二句", volume=vol)
    assert turns.rewind(tmp_path, nid, ["t2"]) == []
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "第一句"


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
        {"table": "volumes", "key": {"id": vol}, "column": "name", "reason": "后来又改过", "name": "又手改"}
    ]
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "又手改"
    assert value(tmp_path, nid, Volume, vol, "tone") == ""  # 同一行没动过的格子照退


def test_new_row_is_deleted_when_only_status_cells_changed(tmp_path, nid, vol):
    with ai(nid):
        cid = card(tmp_path, nid, vol, source="ai", pending="new")
    change(tmp_path, nid, Card, cid, pending="", entered=True)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert places(tmp_path, nid, Card) == []


def test_new_row_with_edited_content_is_kept(tmp_path, nid, vol):
    with ai(nid):
        cid = card(tmp_path, nid, vol)
    change(tmp_path, nid, Card, cid, body="作者改的")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert kept == [{"table": "cards", "key": {"id": cid}, "column": None, "reason": "后来又改过", "name": "作者改的"}]
    assert value(tmp_path, nid, Card, cid, "body") == "作者改的"


def test_new_card_holding_a_hand_written_chapter_is_kept(tmp_path, nid, vol):
    with ai(nid):
        cid = card(tmp_path, nid, vol)
    chid = chapter(tmp_path, nid, vol, cid, body="手写")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["reason"]) for k in kept] == [("cards", "下面还挂着别的东西")]
    assert body_of(tmp_path, nid, chid) == "手写"


def test_deleted_row_is_not_inserted_over_an_existing_one(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "线")["id"]
    with ai(nid):
        lines.delete_line(tmp_path, nid, line)
    with db.session(tmp_path, nid) as s:
        s.add(Line(id=line, name="别的内容", serial=9))
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["column"], k["reason"]) for k in kept] == [("lines", None, "后来又改过")]
    assert value(tmp_path, nid, Line, line, "name") == "别的内容"


def test_chapter_file_edited_by_author_is_kept(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = chapter(tmp_path, nid, vol, cid)
    with ai(nid):
        rewrite(tmp_path, nid, vol, cid, chid, "AI 写")
    rewrite(tmp_path, nid, vol, cid, chid, "手改")
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert ("chapters", "正文") in columns_kept(kept)
    assert body_of(tmp_path, nid, chid) == "手改"


def test_planned_chapter_written_by_ai_then_edited_by_author_stays_written(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="任务")["id"]
    with ai(nid):
        plan.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid, volume=vol)
    rewrite(tmp_path, nid, vol, cid, chid, "手改")
    turns.rewind(tmp_path, nid, ["t1"])
    assert body_of(tmp_path, nid, chid) == "手改"
    assert plan.read_chapter(tmp_path, nid, chid)["status"] == "done"


def test_planned_chapter_written_by_ai_goes_back_to_planned(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="任务")["id"]
    before = snapshot(tmp_path, nid)
    with ai(nid):
        plan.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid, volume=vol)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert snapshot(tmp_path, nid) == before


def test_new_chapter_that_the_author_retouched_keeps_its_text(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    with ai(nid):
        chid = chapter(tmp_path, nid, vol, cid, body="AI 写")
    plan.update_chapter(tmp_path, nid, cid, chid, {"tension": 3}, volume=vol)
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert {("chapters", None), ("chapters", "正文")} <= columns_kept(kept)
    assert body_of(tmp_path, nid, chid) == "AI 写"


def test_what_was_written_with_a_kept_body_stays(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol, source="ai", pending="new")
    chid = plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="任务")["id"]
    line = lines.create_line(tmp_path, nid, "旧线")["id"]
    with ai(nid):
        plan.accept_card(tmp_path, nid, cid, volume=vol)
        plan.update_chapter(tmp_path, nid, cid, chid, {"bundle": {"sections": []}}, volume=vol)
        # 写章接口的顺序：快照、正文、标记、摘要和检查、写完后的提议
        plan.write_chapter_partial(tmp_path, nid, cid, "开宴", "AI 写", chapter_id=chid, volume=vol)
        changes.mark_authors(tmp_path, nid, f"chapter:{chid}", "AI 写", "ai")
        plan.update_chapter(tmp_path, nid, cid, chid, {"summary": "摘要", "check": {"words": 3}}, volume=vol)
        new_line = lines.create_line(tmp_path, nid, "新线", state=lines.PENDING)["id"]
        record = lines.add_record(tmp_path, nid, new_line, "AI 写", chapter_id=chid, state=lines.PENDING)["id"]
        plan.set_volume_name(tmp_path, nid, "和正文无关", volume=vol)
    rewrite(tmp_path, nid, vol, cid, chid, "手改")

    kept = turns.rewind(tmp_path, nid, ["t1"])

    assert [(k["table"], k["column"], k["name"]) for k in kept] == [("chapters", "正文", "第 1 章 · 章（卡）")]
    assert plan.read_bundle(tmp_path, nid, cid, chid, volume=vol) == {"sections": []}
    chapter_now = plan.read_chapter(tmp_path, nid, chid)
    assert (chapter_now["status"], chapter_now["summary"], chapter_now["check"]) == ("done", "摘要", {"words": 3})
    assert value(tmp_path, nid, Card, cid, "pending") == ""
    assert value(tmp_path, nid, LineRecord, record, "chapter_id") == chid
    assert {line, new_line} == {x["id"] for x in lines.list_lines(tmp_path, nid)}
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""  # 和正文无关的照退


def test_deleted_chapter_comes_back_with_its_text(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    first = chapter(tmp_path, nid, vol, cid, body="一")
    second = chapter(tmp_path, nid, vol, cid, body="二")
    before = snapshot(tmp_path, nid)
    with ai(nid):
        plan.delete_chapter(tmp_path, nid, vol, cid, first)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert snapshot(tmp_path, nid) == before
    assert (body_of(tmp_path, nid, first), body_of(tmp_path, nid, second)) == ("一", "二")


# ---- 补充规则 ----


def test_value_already_back_to_old_is_not_reported(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = chapter(tmp_path, nid, vol, cid)
    with ai(nid):
        plan.set_volume_name(tmp_path, nid, "AI", volume=vol)
        rewrite(tmp_path, nid, vol, cid, chid, "AI 写")
    plan.set_volume_name(tmp_path, nid, "", volume=vol)  # 旧「撤销」按钮撤回原值
    rewrite(tmp_path, nid, vol, cid, chid, "原文")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []


def test_positions_are_renumbered_after_removing_an_ai_row(tmp_path, nid, vol):
    first = card(tmp_path, nid, vol)
    with ai(nid):
        card(tmp_path, nid, vol)
    last = card(tmp_path, nid, vol)
    turns.rewind(tmp_path, nid, ["t1"])
    assert places(tmp_path, nid, Card) == [(first, 1), (last, 2)]


def test_restored_row_takes_its_old_place_among_new_ones(tmp_path, nid, vol):
    a, b = (beats.add_beat(tmp_path, nid, vol, {"goal": g})["id"] for g in "ab")
    with ai(nid):
        beats.delete_beat(tmp_path, nid, a)
    c = beats.add_beat(tmp_path, nid, vol, {"goal": "c"})["id"]
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert places(tmp_path, nid, Beat) == [(a, 1), (b, 2), (c, 3)]


def test_unique_conflict_is_skipped_and_reported(tmp_path, nid, vol):
    line = lines.create_line(tmp_path, nid, "同名")["id"]
    with ai(nid):
        lines.delete_line(tmp_path, nid, line)
    other = lines.create_line(tmp_path, nid, "同名")["id"]
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["key"]) for k in kept] == [("lines", {"id": line})]
    assert [x["id"] for x in lines.list_lines(tmp_path, nid)] == [other]


def test_missing_parent_is_skipped_and_reported(tmp_path, nid, vol):
    cid = card(tmp_path, nid, vol)
    chid = chapter(tmp_path, nid, vol, cid)
    with ai(nid):
        plan.delete_chapter(tmp_path, nid, vol, cid, chid)
    plan.delete_card(tmp_path, nid, cid, volume=vol)
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert {("chapters", None), ("chapters", "正文")} <= columns_kept(kept)
    assert not list((tmp_path / nid / "chapters").glob("*.md"))


@pytest.mark.parametrize("as_ref", [False, True])
def test_row_still_referenced_inside_json_is_kept(tmp_path, nid, vol, as_ref):
    with ai(nid):
        line = lines.create_line(tmp_path, nid, "AI 的线")["id"]
    change(tmp_path, nid, Volume, vol, line_ids=[f"line:{line}" if as_ref else line])
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["reason"]) for k in kept] == [("lines", "下面还挂着别的东西")]
    assert value(tmp_path, nid, Line, line, "name") == "AI 的线"


def test_serial_numbers_do_not_go_back(tmp_path, nid, vol):
    with ai(nid):
        lines.create_line(tmp_path, nid, "线")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert lines.list_lines(tmp_path, nid) == []
    assert value(tmp_path, nid, Book, nid, "line_serial") == 1


def test_rewind_is_refused_while_ai_is_working(tmp_path, nid, vol):
    with ai(nid):
        plan.set_volume_name(tmp_path, nid, "AI", volume=vol)
    with ai(nid, "t2"), pytest.raises(InvalidInput):
        turns.rewind(tmp_path, nid, ["t1"])
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "AI"


def test_log_survives_a_restart(tmp_path, nid, vol):
    with ai(nid):
        plan.set_volume_name(tmp_path, nid, "AI", volume=vol)
    db.dispose(tmp_path, nid)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""


def test_old_book_gets_the_log_table_and_triggers_on_upgrade(tmp_path, nid, vol):
    with db.session(tmp_path, nid) as s:
        s.execute(text("DROP TABLE turn_log"))
        version = db._UPGRADES.index(db._add_turn_log) + 1
        s.execute(text("UPDATE schema_info SET version = :v"), {"v": version})
    db.dispose(tmp_path, nid)
    with ai(nid):
        plan.set_volume_name(tmp_path, nid, "AI", volume=vol)
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""


# ---- flow.db ----


def flow(root, nid, *statements):
    with novels.checkpoints(root, nid, novels.FLOW_DB) as conn:
        out = [conn.execute(s).fetchall() for s in statements]
        conn.commit()
    return out


def put(thread, checkpoint, blob="01"):
    return (
        "INSERT OR REPLACE INTO writes (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value) "
        f"VALUES ('{thread}', '', '{checkpoint}', 'k', 0, 'c', 'bytes', X'{blob}')"
    )


def writes(root, nid):
    return flow(root, nid, "SELECT thread_id, checkpoint_id, value FROM writes ORDER BY 1, 2")[0]


def test_flow_changes_are_rewound_including_replaced_rows(tmp_path, nid):
    flow(tmp_path, nid, put("w", "1"), put("v", "1"))
    before = writes(tmp_path, nid)
    with ai(nid):
        flow(tmp_path, nid, put("w", "1", "02"), put("w", "2"))  # 第一条是 REPLACE
        flow(tmp_path, nid, "DELETE FROM writes WHERE thread_id = 'v'")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert writes(tmp_path, nid) == before


@pytest.mark.parametrize("later", ["另一个会话", "没记下来"])
def test_flow_pushed_further_is_kept_whole(tmp_path, nid, later):
    with ai(nid):
        flow(tmp_path, nid, put("w", "1"), put("v", "1"))
    if later == "另一个会话":
        with ai(nid, "t9", "other"):
            flow(tmp_path, nid, put("w", "2"))
    else:
        flow(tmp_path, nid, put("w", "1", "09"))
    before = [r for r in writes(tmp_path, nid) if r[0] == "w"]
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["key"], k["reason"]) for k in kept] == [
        ("flow", {"thread_id": "w"}, "这条固定步骤后来又往下走过，整条保留")
    ]
    assert writes(tmp_path, nid) == before  # v 那条照退


def test_a_real_flow_start_is_rewound(tmp_path):
    svc, _ = make_service(tmp_path, [])
    book = svc.create_novel("书")
    assert svc.pending_flow(book, "world") == {"pending": False}
    with ai(book):
        svc.start_flow(book, "world", ["s1"])
    assert turns.rewind(tmp_path, book, ["t1"]) == []
    assert svc.pending_flow(book, "world") == {"pending": False}


@pytest.mark.parametrize("kind", ["rewrite", "remove"])
def test_a_failed_chapter_file_leaves_everything_for_a_retry(tmp_path, nid, vol, monkeypatch, kind):
    cid = card(tmp_path, nid, vol)
    if kind == "rewrite":
        ids = [chapter(tmp_path, nid, vol, cid), chapter(tmp_path, nid, vol, cid)]
    else:
        ids = [plan.add_planned_chapter(tmp_path, nid, cid, volume=vol, task="任务")["id"] for _ in range(2)]
    before = snapshot(tmp_path, nid)
    with ai(nid):
        for chid in ids:
            if kind == "rewrite":
                rewrite(tmp_path, nid, vol, cid, chid, "AI 写")
            else:
                plan.write_chapter_partial(tmp_path, nid, cid, "章", "AI 写", chapter_id=chid, volume=vol)
    written = snapshot(tmp_path, nid)
    owner, name = (turns, "write_text") if kind == "rewrite" else (Path, "unlink")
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
