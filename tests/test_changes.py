"""一次改动（storage/changes.py）：开、续记、撤、恢复、清理；章文件和库断电也对得上（storage/filewrites.py）。"""

import json
import shutil
import sqlite3
import threading
import uuid
from contextvars import copy_context
from datetime import datetime, timedelta, timezone

import builders
import pytest
from conftest import GUIDE, fake_id
from fake_models import FakeModels

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import (
    authors,
    cardstore,
    changelog,
    changes,
    chapterstore,
    chat_sessions,
    db,
    docs,
    filewrites,
    kinds,
    lines,
    novels,
    seeds,
    setting_changes,
    setting_edit,
    setting_view,
    shelf,
    timeline,
    transcript,
    turns,
    volumestore,
)
from novel_platform.storage.files import file_lock
from novel_platform.storage.models import Card, ChangeRecord, Entry

CATS = {"总纲": "故事基础"}
DONE = {"done": True, "lost": [], "kept": []}
_BOOKKEEPING = {"change_log", "changes", "file_token"}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


@pytest.fixture
def vol(tmp_path, nid):
    return builders.volume(tmp_path, nid)


@pytest.fixture
def doc(tmp_path, nid):
    return "doc:" + docs.find_by_name(tmp_path, nid, "总纲", CATS)["id"]


def book(root, nid):
    """书里的全部内容（记账的表除外）和章文件。"""
    conn = sqlite3.connect(root / nid / "book.db")
    try:
        names = {n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} - _BOOKKEEPING
        rows = {n: sorted(map(repr, conn.execute(f'SELECT * FROM "{n}"'))) for n in names if n != "books"}
    finally:
        conn.close()
    return rows, {p.name: p.read_text(encoding="utf-8") for p in (root / nid / "chapters").glob("*.md")}


def query(root, nid, sql, *params):
    with novels.session(root, nid) as s:
        return novels.raw_connection(s).execute(sql, params).fetchall()


def outline(root, nid, vol):
    return volumestore.read_outline(root, nid, vol)


def lost(outcome):
    assert not outcome["done"]
    return [(k["table"], k["column"], k["name"]) for k in outcome["lost"]]


# ---- 记 ----


def test_an_edit_can_be_undone_after_closing_and_reopening_the_app(tmp_path):
    svc = Service(tmp_path, FakeModels(lambda: None), GUIDE)
    nid = svc.create_novel("书")
    ref = "doc:" + docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["id"]
    docs.write_doc(tmp_path, nid, ref[4:], "原文")
    change_id = changes.apply_write(tmp_path, nid, ref, "改过", "ai", svc.categories)
    db.dispose(tmp_path, nid)

    again = Service(tmp_path, FakeModels(lambda: None), GUIDE)
    assert again.undo_change(nid, change_id) == DONE
    assert docs.get_doc(tmp_path, nid, ref[4:])["text"] == "原文"
    db.dispose(tmp_path, nid)
    assert again.undo_change(nid, change_id, back=True) == DONE  # 撤销也能撤回来，同样跨重启
    assert docs.get_doc(tmp_path, nid, ref[4:])["text"] == "改过"


def test_who_what_when_and_whether_undone(tmp_path, nid, vol):
    with turns.during("sess", "turn1"), changes.recording(tmp_path, nid, who="ai", kind=changes.WRITE) as change:
        volumestore.write_outline(tmp_path, nid, vol, "甲")
        change.summary, change.target = "写了卷纲", f"outline:{vol}"
    [row] = changes.read_changes(tmp_path, nid)
    assert row["time"] and {k: v for k, v in row.items() if k != "time"} == {
        "change_id": change.id,
        "who": "ai",
        "kind": "write",
        "ref": f"outline:{vol}",
        "summary": "写了卷纲",
        "undone": False,
    }
    assert query(tmp_path, nid, "SELECT session_id, turn_id FROM changes") == [("sess", "turn1")]
    changes.undo(tmp_path, nid, change.id)
    undo, row = changes.read_changes(tmp_path, nid)
    assert row["undone"] and (undo["kind"], undo["who"], undo["summary"]) == ("undo", "user", "撤销：写了卷纲")


def test_a_recording_that_writes_nothing_leaves_no_trace_and_one_inside_another_joins_it(tmp_path, nid, vol, doc):
    with changes.recording(tmp_path, nid, who="user"):
        pass
    assert changes.read_changes(tmp_path, nid) == []
    with changes.recording(tmp_path, nid, who="ai", summary="整件") as outer:
        volumestore.write_outline(tmp_path, nid, vol, "甲")
        assert changes.apply_write(tmp_path, nid, doc, "乙", "ai", CATS) == outer.id
    assert [c["summary"] for c in changes.read_changes(tmp_path, nid)] == ["整件"]
    changes.undo(tmp_path, nid, outer.id)
    assert outline(tmp_path, nid, vol) == "" and docs.get_doc(tmp_path, nid, doc[4:])["text"] == ""


def test_what_was_written_before_an_error_is_still_one_undoable_change(tmp_path, nid, vol):
    with pytest.raises(RuntimeError), changes.recording(tmp_path, nid, who="ai", summary="做到一半") as change:
        volumestore.write_outline(tmp_path, nid, vol, "甲")
        raise RuntimeError
    assert changes.undo(tmp_path, nid, change.id) == DONE
    assert outline(tmp_path, nid, vol) == ""


def test_a_later_background_step_continues_the_same_change(tmp_path, nid, vol):
    """作者调分界，AI 随后在后台线程里重写名称：一起撤。"""
    with changes.recording(tmp_path, nid, who="user", summary="调了分界") as change:
        volumestore.write_outline(tmp_path, nid, vol, "分界")
    db.dispose(tmp_path, nid)  # 中间重启过也接得上

    def rewrite_name():
        with changes.continuing(tmp_path, nid, change.id):
            volumestore.set_volume_name(tmp_path, nid, vol, "AI 起的名")

    worker = threading.Thread(target=rewrite_name)
    worker.start()
    worker.join()
    assert len(changes.read_changes(tmp_path, nid)) == 1
    assert changes.undo(tmp_path, nid, change.id) == DONE
    assert (outline(tmp_path, nid, vol), volumestore.read_volume(tmp_path, nid, vol)["name"]) == ("", "")


def test_an_undone_change_cannot_be_continued_even_when_the_undo_slips_in_between(tmp_path, nid, vol):
    with changes.recording(tmp_path, nid, who="user") as change:
        volumestore.write_outline(tmp_path, nid, vol, "分界")
    changes.undo(tmp_path, nid, change.id)
    with pytest.raises(InvalidInput, match="已经撤销了"), changes.continuing(tmp_path, nid, change.id):
        pytest.fail("不该进来")

    changes.redo(tmp_path, nid, change.id)
    with pytest.raises(InvalidInput, match="已经撤销了"), changes.continuing(tmp_path, nid, change.id):
        with changelog.scope(None):  # 续记开着的时候被撤掉（比如另一个进程）
            query(tmp_path, nid, "UPDATE changes SET undone_by = 'x' WHERE id = ?", change.id)
        volumestore.set_volume_name(tmp_path, nid, vol, "晚到的")
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == ""


def test_an_unfinished_change_is_not_undone(tmp_path, nid, vol):
    with changes.recording(tmp_path, nid, who="ai") as change:
        volumestore.write_outline(tmp_path, nid, vol, "甲")
        with pytest.raises(InvalidInput, match="还没做完"):
            changes.undo(tmp_path, nid, change.id)
    assert changes.undo(tmp_path, nid, change.id) == DONE


# ---- 推演：后台线程里跑，聊天退回不动它。推演还没做，用一类假的改动代替 ----


def _deduce(root, nid, write, session_id=""):
    """在后台线程里跑一段"推演"。线程带着发起它的那句话的上下文，和 langchain 的线程池一样。"""
    out = []

    def run():
        with changes.recording(
            root, nid, who="ai", kind=changes.DEDUCE, summary="推演", detached=True, session_id=session_id
        ) as change:
            write()
        out.append(change.id)

    context = copy_context()
    worker = threading.Thread(target=context.run, args=(run,))
    worker.start()
    worker.join()
    return out[0]


def test_rewinding_the_chat_leaves_a_background_deduction_alone(tmp_path, nid, vol):
    with turns.during("sess", "t1"):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", "聊天改的", "ai", CATS)
        run = _deduce(tmp_path, nid, lambda: volumestore.set_volume_name(tmp_path, nid, vol, "推出来的"), "sess")
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert outline(tmp_path, nid, vol) == ""
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == "推出来的"
    assert changes.undo(tmp_path, nid, run) == DONE  # 整次推演自己能撤
    assert volumestore.read_volume(tmp_path, nid, vol)["name"] == ""


def test_rewinding_does_not_cover_what_a_deduction_changed_on_the_same_cell(tmp_path, nid, vol):
    with turns.during("sess", "t1"):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", "聊天改的", "ai", CATS)
        _deduce(tmp_path, nid, lambda: volumestore.write_outline(tmp_path, nid, vol, "推出来的"))
    kept = turns.rewind(tmp_path, nid, ["t1"])
    assert [(k["table"], k["column"]) for k in kept] == [("volumes", "outline")]
    assert outline(tmp_path, nid, vol) == "推出来的"


# ---- 撤 ----


def test_a_later_edit_is_named_first_then_covered_and_comes_back_with_redo(tmp_path, nid, vol):
    ref = f"outline:{vol}"
    volumestore.set_volume_name(tmp_path, nid, vol, "北境")
    first = changes.apply_write(tmp_path, nid, ref, "AI 写的", "ai", CATS)
    changes.apply_write(tmp_path, nid, ref, "作者后来改的", "user", CATS)
    before = book(tmp_path, nid)
    assert lost(changes.undo(tmp_path, nid, first)) == [("volumes", "outline", "北境")]
    assert book(tmp_path, nid) == before and not changes.read_changes(tmp_path, nid)[1]["undone"]
    assert changes.undo(tmp_path, nid, first, confirm=True) == DONE
    assert outline(tmp_path, nid, vol) == ""
    assert changes.redo(tmp_path, nid, first) == DONE
    assert book(tmp_path, nid) == before  # 盖掉的作者那一版也回来了，连段落作者


def test_redo_also_says_what_it_would_cover(tmp_path, nid, vol):
    change = changes.apply_write(tmp_path, nid, f"outline:{vol}", "AI 写的", "ai", CATS)
    changes.undo(tmp_path, nid, change)
    volumestore.write_outline(tmp_path, nid, vol, "撤完又写的")
    assert lost(changes.redo(tmp_path, nid, change)) == [("volumes", "outline", "未命名的卷")]
    assert outline(tmp_path, nid, vol) == "撤完又写的"
    assert changes.redo(tmp_path, nid, change, confirm=True) == DONE
    assert outline(tmp_path, nid, vol) == "AI 写的"
    with pytest.raises(InvalidInput, match="没有撤销过"):
        changes.redo(tmp_path, nid, change)


def test_a_change_over_many_tables_and_files_goes_back_and_forth_exactly(tmp_path, nid, vol):
    cards = [cardstore.new_card_id(tmp_path, nid) for _ in range(3)]
    for card in cards:
        shelf.add_card(tmp_path, nid, card, "# 卡\n\n内容")
    old = chapterstore.add_card_chapter(tmp_path, nid, cards[0], "旧章", "旧正文")["id"]
    line = lines.create_line(tmp_path, nid, "线")["id"]
    seeds.add_seed(tmp_path, nid, "猎枪", line_id=line)
    before = book(tmp_path, nid)
    with changes.recording(tmp_path, nid, who="ai", summary="一大件") as change:
        chapterstore.finish_chapter(tmp_path, nid, cards[0], old, "旧章", "新正文")
        chapterstore.add_card_chapter(tmp_path, nid, cards[1], "新章", "正文")
        shelf.delete_card(tmp_path, nid, cards[2])
        lines.delete_line(tmp_path, nid, line)  # 伏笔的 line_id 由外键置空
        shelf.promote(tmp_path, nid, cards[1], "升成卷")
        shelf.add_card(tmp_path, nid, cardstore.new_card_id(tmp_path, nid), "# 新卡", before_id=cards[0])
    after = book(tmp_path, nid)
    for _ in range(2):
        assert changes.undo(tmp_path, nid, change.id) == DONE
        assert book(tmp_path, nid) == before
        assert changes.redo(tmp_path, nid, change.id) == DONE
        assert book(tmp_path, nid) == after
    assert query(tmp_path, nid, "SELECT count(*) FROM changes") == [(1,)]  # 来回多少次都不越积越多


def test_things_used_elsewhere_stay_and_are_listed_before_anything_moves(tmp_path, nid):
    faction = docs.create_doc(tmp_path, nid, "角色设计", "山门", "", CATS)["id"]
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 夜奔")
    with changes.recording(tmp_path, nid, who="ai", kind=changes.DEDUCE, target=f"card:{card}") as change:
        cardstore.write_card(tmp_path, nid, card, "# 夜奔\n\n推演后")
        used = docs.add_person(tmp_path, nid, faction, {"name": "被用到的"})["id"]
        docs.add_person(tmp_path, nid, faction, {"name": "没人用的"})
    other = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, other, "# 别的卡")
    cardstore.set_card_console(tmp_path, nid, other, {"people": [used]})

    asked = changes.undo(tmp_path, nid, change.id)
    assert not asked["done"] and asked["lost"] == []
    [kept] = asked["kept"]
    assert (kept["name"], kept["reason"], kept["by"]) == ("被用到的", "还在别处用着", "故事卡「别的卡」")
    assert cardstore.read_card(tmp_path, nid, card)["body"].endswith("推演后")
    assert changes.undo(tmp_path, nid, change.id, confirm=True)["kept"] == [kept]
    assert [p["name"] for p in docs.get_faction(tmp_path, nid, faction)["people"]] == ["被用到的"]
    assert cardstore.read_card(tmp_path, nid, card)["body"] == "# 夜奔"


def test_a_change_whose_object_is_gone_is_refused_with_the_reason(tmp_path, nid):
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 夜奔")
    change = changes.apply_write(tmp_path, nid, f"card:{card}", "# 夜奔\n\n改", "ai", CATS)
    shelf.delete_card(tmp_path, nid, card)
    with pytest.raises(InvalidInput, match="不能撤销：故事卡「夜奔」后来已经删掉了"):
        changes.undo(tmp_path, nid, change, confirm=True)


def test_leftovers_and_undos_themselves_have_no_undo_of_their_own(tmp_path, nid, vol):
    with turns.during("sess", "t1"):
        volumestore.set_volume_name(tmp_path, nid, vol, "没单独开改动")
    change = changes.apply_write(tmp_path, nid, f"outline:{vol}", "甲", "ai", CATS)
    changes.undo(tmp_path, nid, change)
    for (other,) in query(tmp_path, nid, "SELECT id FROM changes WHERE id <> ?", change):
        with pytest.raises(NotFound):
            changes.undo(tmp_path, nid, other)


def test_rewinding_after_one_of_its_changes_was_undone_alone(tmp_path, nid, vol, doc):
    with turns.during("sess", "t1"):
        changes.apply_write(tmp_path, nid, f"outline:{vol}", "一", "ai", CATS)
        second = changes.apply_write(tmp_path, nid, f"outline:{vol}", "二", "ai", CATS)
        changes.apply_write(tmp_path, nid, doc, "总纲", "ai", CATS)
    changes.undo(tmp_path, nid, second)
    assert outline(tmp_path, nid, vol) == "一"
    assert turns.rewind(tmp_path, nid, ["t1"]) == []
    assert outline(tmp_path, nid, vol) == "" and docs.get_doc(tmp_path, nid, doc[4:])["text"] == ""
    assert query(tmp_path, nid, "SELECT (SELECT count(*) FROM changes), (SELECT count(*) FROM change_log)") == [(0, 0)]


# ---- 记得省、找得快、清得掉 ----


@pytest.fixture
def chapter(tmp_path, nid):
    card = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, card, "# 卡")
    return card, chapterstore.add_card_chapter(tmp_path, nid, card, "章", "原文")["id"]


def test_autosaving_one_file_many_times_is_logged_once_unless_someone_else_wrote_in_between(tmp_path, nid, chapter):
    card, chid = chapter

    def write(body):
        chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", body)

    with changes.recording(tmp_path, nid, who="ai") as change:
        for n in range(20):
            write(f"第{n}次")
        with changelog.scope(None):
            write("作者插进来改的")
        write("最后")
    logged = [json.loads(v) for (v,) in query(tmp_path, nid, "SELECT old FROM change_log WHERE op = 'f' ORDER BY seq")]
    assert logged == ["# 章\n\n原文", "# 章\n\n作者插进来改的"]
    assert lost(changes.undo(tmp_path, nid, change.id)) == [("chapters", "正文", "第 1 章 · 章（卡）")]
    changes.undo(tmp_path, nid, change.id, confirm=True)
    assert chapterstore.read_chapter(tmp_path, nid, chid)["body"] == "原文"


def test_a_big_json_cell_is_not_copied_when_another_cell_changes(tmp_path, nid, chapter):
    card, chid = chapter
    chapterstore.update_chapter(tmp_path, nid, card, chid, {"bundle": {"sections": "长" * 50_000}})
    with changes.recording(tmp_path, nid, who="ai") as change:
        chapterstore.update_chapter(tmp_path, nid, card, chid, {"summary": "摘要"})
    assert query(tmp_path, nid, "SELECT max(length(old) + length(new)) FROM change_log")[0][0] < 3000
    assert changes.undo(tmp_path, nid, change.id) == DONE
    assert chapterstore.read_chapter(tmp_path, nid, chid)["summary"] == ""
    assert chapterstore.read_bundle(tmp_path, nid, card, chid) == {"sections": "长" * 50_000}


def test_reading_one_change_or_one_sentence_uses_an_index(tmp_path, nid):
    for sql in (
        "SELECT * FROM change_log WHERE change_id IN ('a', 'b')",
        "SELECT id FROM changes WHERE turn_id = 'a'",
        "SELECT id FROM changes WHERE id = 'a'",
    ):
        plan = " ".join(row[3] for row in query(tmp_path, nid, "EXPLAIN QUERY PLAN " + sql))
        assert "USING" in plan and "INDEX" in plan and "SCAN" not in plan, plan


def test_old_changes_are_cleaned_up_but_not_the_ones_a_conversation_still_shows(tmp_path, nid, vol, monkeypatch):
    monkeypatch.setattr(changes, "KEEP_LATEST", 2)
    ref = f"outline:{vol}"
    turns_by_name = {name: str(uuid.uuid4()) for name in ("t1", "t2", "t3")}
    alive, forked, deleted = (chat_sessions.create(tmp_path, nid, started_on="world")["id"] for _ in range(3))

    def write(text, session="", turn=""):
        if not session:
            return changes.apply_write(tmp_path, nid, ref, text, "user", CATS)
        with turns.during(session, turns_by_name[turn]):
            return changes.apply_write(tmp_path, nid, ref, text, "ai", CATS)

    mine, shown, copied, dropped = (
        write("甲"),
        write("乙", alive, "t1"),
        write("丙", deleted, "t2"),
        write("丁", deleted, "t3"),
    )
    transcript.action(tmp_path, nid, forked, turns_by_name["t2"], "POST", "/x")  # 分叉时抄过去的那一句
    chat_sessions.delete(tmp_path, nid, deleted)
    undone = write("戊")
    changes.undo(tmp_path, nid, undone)
    latest = [write("己"), write("庚")]

    def left():
        return {i for (i,) in query(tmp_path, nid, "SELECT id FROM changes WHERE kind <> 'undo'")}

    assert changes.prune(tmp_path, nid) == 0  # 都在 30 天以内
    later = datetime.now(timezone.utc) + timedelta(days=changes.KEEP_DAYS + 1)
    assert changes.prune(tmp_path, nid, now=later) == 3
    assert left() == {shown, copied, *latest}
    assert query(tmp_path, nid, "SELECT count(*) FROM changes WHERE kind = 'undo'") == [(0,)]
    owned = {i for (i,) in query(tmp_path, nid, "SELECT DISTINCT change_id FROM change_log")}
    assert owned == left()
    assert outline(tmp_path, nid, vol) == "庚"  # 书的内容不动
    for gone in (mine, dropped, undone):
        with pytest.raises(NotFound, match="清理掉了"):
            changes.undo(tmp_path, nid, gone)
    assert changes.undone_among(tmp_path, nid, [mine, shown]) == {shown: False}


# ---- 章文件和库 ----


class _PowerCut(BaseException):
    pass


def _cut(monkeypatch, root, nid, elsewhere, moment, act):
    """act 写到 moment 时把整个书目录照原样抄走（等于那一刻断电），返回抄出来的那份的根目录。"""

    def snap(*_args, **_kwargs):
        shutil.copytree(root / nid, elsewhere / nid, ignore=shutil.ignore_patterns("*-shm"))
        raise _PowerCut

    if moment == "before_commit":
        real = filewrites.FileWrites.apply

        def apply(self):
            real(self)
            snap()

        monkeypatch.setattr(filewrites.FileWrites, "apply", apply)
    elif moment == "after_commit":
        monkeypatch.setattr(filewrites, "finish", snap)
    else:  # 第 moment 个章文件写完那一刻
        real_write, count = filewrites.write_text, []

        def write_text(*args, **kwargs):
            real_write(*args, **kwargs)
            count.append(1)
            if len(count) == moment:
                snap()

        monkeypatch.setattr(filewrites, "write_text", write_text)
    with pytest.raises(_PowerCut):
        act()
    monkeypatch.undo()
    return elsewhere


@pytest.mark.parametrize("moment", [1, 2, "before_commit", "after_commit"])
@pytest.mark.parametrize("kind", ["undo", "rewind"])
def test_a_power_cut_while_undoing_leaves_the_book_all_old_or_all_new(
    tmp_path, nid, chapter, monkeypatch, moment, kind
):
    card, first = chapter
    second = chapterstore.add_card_chapter(tmp_path, nid, card, "章二", "原文二")["id"]
    new = chapterstore.add_planned_chapter(tmp_path, nid, card, task="任务")["id"]
    before = book(tmp_path, nid)
    with turns.during("s", "t1"), changes.recording(tmp_path, nid, who="ai") as change:
        for chid in (first, second):
            chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", "AI 写的")
        chapterstore.write_chapter_partial(tmp_path, nid, card, "章三", "AI 写的", chapter_id=new)
    written = book(tmp_path, nid)

    def act():
        if kind == "undo":
            changes.undo(tmp_path, nid, change.id)
        else:
            turns.rewind(tmp_path, nid, ["t1"])

    copy = _cut(monkeypatch, tmp_path, nid, tmp_path / "断电", moment, act)
    chapterstore.read_card_chapters(copy, nid, card)  # 重新打开这本书
    assert book(copy, nid) == (before if moment == "after_commit" else written)
    assert not (copy / nid / ".writing.json").exists()
    if moment != "after_commit":  # 没撤成的，重开以后还能撤
        assert changes.undo(copy, nid, change.id) == DONE
        assert book(copy, nid) == before


@pytest.mark.parametrize("moment", ["before_commit", "after_commit"])
@pytest.mark.parametrize("kind", ["save", "delete"])
def test_a_power_cut_while_saving_or_deleting_a_chapter(tmp_path, nid, chapter, monkeypatch, moment, kind):
    card, chid = chapter

    def act():
        if kind == "save":
            chapterstore.write_chapter_partial(tmp_path, nid, card, "新", "新章", chapter_id=fake_id("new"))
        else:
            chapterstore.delete_chapter(tmp_path, nid, card, chid)

    before = book(tmp_path, nid)
    copy = _cut(monkeypatch, tmp_path, nid, tmp_path / "断电", moment, act)
    chapterstore.read_card_chapters(copy, nid, card)
    rows, files = book(copy, nid)
    assert len(rows["chapters"]) == len(files)  # 库里登记的章和文件一一对应
    assert ((rows, files) == before) == (moment == "before_commit")


def test_a_write_that_fails_halfway_changes_nothing(tmp_path, nid, chapter, monkeypatch):
    card, chid = chapter
    before = book(tmp_path, nid)
    monkeypatch.setattr(filewrites, "write_text", lambda *a, **k: (_ for _ in ()).throw(PermissionError("占用中")))
    with pytest.raises(PermissionError):
        chapterstore.write_chapter_partial(tmp_path, nid, card, "章", "半截", chapter_id=chid)
    monkeypatch.undo()
    assert book(tmp_path, nid) == before


def test_only_the_author_marks_of_an_undone_paragraph_go_back(tmp_path, nid, doc):
    changes.apply_write(tmp_path, nid, doc, "甲\n\n乙", "user", CATS)
    change = changes.apply_write(tmp_path, nid, doc, "甲\n\nAI 的乙", "ai", CATS)
    changes.undo(tmp_path, nid, change)
    assert [p["author"] for p in authors.paragraph_authors(tmp_path, nid, doc, "甲\n\n乙")] == ["user", "user"]


def test_changes_model_and_scope_carry_the_same_fields():
    """触发器按 Change 的字段写 changes 那一行：两边对不上时每次写入都会失败。"""
    assert set(changelog.Change.__dataclass_fields__) | {"undone_by"} == set(ChangeRecord.__table__.columns.keys())


# ---- 审阅补的 ----


def test_opening_a_book_left_half_written_does_not_deadlock_with_a_thread_holding_the_file_lock(
    tmp_path, nid, chapter, monkeypatch
):
    card, chid = chapter
    copy = _cut(
        monkeypatch,
        tmp_path,
        nid,
        tmp_path / "断电",
        "before_commit",
        lambda: chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", "新"),
    )
    settling, holding, done = threading.Event(), threading.Event(), []
    real = filewrites.settle

    def slow(*args):
        settling.set()
        holding.wait(0.5)
        real(*args)

    monkeypatch.setattr(filewrites, "settle", slow)

    def opener():
        shelf.story_order(copy, nid)
        done.append("打开")

    def writer():
        settling.wait(5)
        with file_lock:
            holding.set()
            shelf.story_order(copy, nid)
        done.append("写")

    workers = [threading.Thread(target=f, daemon=True) for f in (opener, writer)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(10)
    assert sorted(done) == ["写", "打开"]


def test_going_back_to_a_value_the_same_change_passed_through_still_counts_as_an_edit(tmp_path, nid, vol, chapter):
    card, chid = chapter
    volumestore.write_outline(tmp_path, nid, vol, "一")
    with changes.recording(tmp_path, nid, who="ai") as change:
        for text in ("二", "三"):
            volumestore.write_outline(tmp_path, nid, vol, text)
            chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", text)
            with changelog.scope(None):  # 中间隔着别人的一笔，正文才会记成两笔
                chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", text + "插")
    volumestore.write_outline(tmp_path, nid, vol, "二")
    chapterstore.finish_chapter(tmp_path, nid, card, chid, "章", "二插")
    asked = changes.undo(tmp_path, nid, change.id)
    assert {(table, column) for table, column, _ in lost(asked)} == {("volumes", "outline"), ("chapters", "正文")}
    assert outline(tmp_path, nid, vol) == "二"


def test_refusals_name_the_chapter_by_its_recorded_title_and_say_who_still_uses_a_person(tmp_path, nid, chapter):
    card, chid = chapter
    change = changes.apply_write(tmp_path, nid, f"chapter:{chid}", "# 雪夜\n\n新", "user", CATS)
    chapterstore.delete_chapter(tmp_path, nid, card, chid)
    with pytest.raises(InvalidInput, match="不能撤销：章「雪夜」后来已经删掉了"):
        changes.undo(tmp_path, nid, change)
    with changes.recording(tmp_path, nid, who="ai") as made:
        person = builders.person(tmp_path, nid, "阿甲")
        made.target = f"person:{person}"
    cardstore.set_card_console(tmp_path, nid, card, {"people": [person]})
    with pytest.raises(InvalidInput, match="不能撤销：人物「阿甲」还在别处用着（故事卡「卡」）"):
        changes.undo(tmp_path, nid, made.id, confirm=True)


def test_a_mention_in_an_old_snapshot_is_not_a_use(tmp_path, nid, chapter):
    card, chid = chapter
    with changes.recording(tmp_path, nid, who="ai") as made:
        person = builders.person(tmp_path, nid, "阿甲")
        made.target = f"person:{person}"
    chapterstore.update_chapter(tmp_path, nid, card, chid, {"bundle": {"sections": [f"person:{person}", person]}})
    with novels.session(tmp_path, nid) as s:
        s.get(Card, card).snapshot = {"people": [person]}
    assert changes.undo(tmp_path, nid, made.id) == DONE


def test_undoing_the_plan_of_a_chapter_written_since_takes_its_text_along_and_redo_brings_it_back(tmp_path, nid):
    card = builders.card(tmp_path, nid)
    with changes.recording(tmp_path, nid, who="ai", kind=changes.PLAN) as plan:
        chid = builders.planned_chapter(tmp_path, nid, card, "任务")
    chapterstore.write_chapter_partial(tmp_path, nid, card, "章", "写了很多", chapter_id=chid)
    before = book(tmp_path, nid)
    assert not changes.undo(tmp_path, nid, plan.id)["done"]
    assert changes.undo(tmp_path, nid, plan.id, confirm=True) == DONE
    assert book(tmp_path, nid)[1] == {}
    assert changes.redo(tmp_path, nid, plan.id) == DONE
    assert book(tmp_path, nid) == before


def test_redoing_the_removal_of_a_person_a_card_still_mentions(tmp_path, nid):
    faction = docs.create_faction(tmp_path, nid, "山门", CATS)["id"]
    person = builders.person(tmp_path, nid, "阿甲", "山门")
    card = builders.card(tmp_path, nid)
    cardstore.set_card_console(tmp_path, nid, card, {"people": [person]})
    change = changes.apply_write(tmp_path, nid, f"faction:{faction}", "介绍\n\n## 阿乙\n新人", "ai", CATS)
    after = book(tmp_path, nid)
    assert changes.undo(tmp_path, nid, change) == DONE
    assert changes.redo(tmp_path, nid, change) == DONE
    assert book(tmp_path, nid) == after


def test_what_an_inner_recording_says_about_itself_does_not_replace_the_outer_one(tmp_path, nid, vol):
    with changes.recording(tmp_path, nid, who="ai", summary="外层") as outer:
        volumestore.set_volume_name(tmp_path, nid, vol, "外层写的")
        with changes.recording(tmp_path, nid, who="ai") as inner:
            inner.summary = "里面的说明"
    assert inner.id == outer.id and changes.read_changes(tmp_path, nid)[0]["summary"] == "外层"


def test_half_written_temporary_files_are_cleared_when_the_book_opens(tmp_path, nid, chapter):
    leftovers = [tmp_path / nid / "chapters" / "chap00000001.md.x1y2.tmp", tmp_path / nid / ".writing.json.ab.tmp"]
    for file in leftovers:
        file.write_text("半截", encoding="utf-8")
    db.dispose(tmp_path, nid)
    shelf.story_order(tmp_path, nid)
    assert not any(file.exists() for file in leftovers)


# ---- 设定的新存法 ----


def _setting(root, nid, *refs):
    with novels.session(root, nid) as s:
        return setting_view.read(s, setting_view.AUTHOR, timeline.LATEST).full(refs)


def test_a_change_of_a_person_and_an_edit_of_an_entry_are_undone_redone_and_rewound(tmp_path, nid):
    chapter = builders.chapter(tmp_path, nid, builders.card(tmp_path, nid), "正文。")
    hero = builders.character(tmp_path, nid, "岑野", tier="次要人物")
    town, inn = (builders.entry(tmp_path, nid, kinds.PLACE, name, intro="原来的样子") for name in ("灰河镇", "客栈"))
    before, rows = _setting(tmp_path, nid, hero, town, inn), book(tmp_path, nid)
    with (
        turns.during("s" * 12, "t1"),
        changes.recording(tmp_path, nid, who="ai", target=town) as change,
        novels.session(tmp_path, nid) as s,
    ):
        setting_changes.add(s, hero, "tier", chapter, value="主要人物")
        setting_edit.edit(s, town, {"intro": "烧掉了一半"})
        s.delete(s.get(Entry, inn[6:]))
    after = _setting(tmp_path, nid, hero, town, inn)
    assert after != before and book(tmp_path, nid) != rows
    assert changes.undo(tmp_path, nid, change.id) == DONE
    assert _setting(tmp_path, nid, hero, town, inn) == before and book(tmp_path, nid) == rows
    assert changes.redo(tmp_path, nid, change.id) == DONE
    assert _setting(tmp_path, nid, hero, town, inn) == after
    assert turns.rewind(tmp_path, nid, ["t1"]) == [] and book(tmp_path, nid) == rows


def test_the_list_of_what_would_be_lost_names_the_setting(tmp_path, nid):
    town = builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇", intro="原来的样子")
    with changes.recording(tmp_path, nid, who="ai", target=town) as change, novels.session(tmp_path, nid) as s:
        setting_edit.edit(s, town, {"intro": "AI 改的"})
    with novels.session(tmp_path, nid) as s:
        setting_edit.edit(s, town, {"intro": "作者又改的"})
    [item] = changes.undo(tmp_path, nid, change.id)["lost"]
    assert (item["label"], item["name"], item["column"]) == ("设定", "灰河镇", "intro")


# ---- 几次写入并成一个事务 ----


def test_writes_inside_session_with_files_land_together_and_read_their_own_chapter_text(tmp_path, nid):
    card = builders.card(tmp_path, nid)
    chapter = builders.chapter(tmp_path, nid, card, "旧正文。", "旧")
    file, was = tmp_path / nid / "chapters" / f"{chapter}.md", book(tmp_path, nid)

    def write(body):
        chapterstore.finish_chapter(tmp_path, nid, card, chapter, "新", body)
        return chapterstore.read_chapter(tmp_path, nid, chapter)["body"]

    with pytest.raises(RuntimeError), novels.session_with_files(tmp_path, nid):
        assert write("第一稿。") == "第一稿。"  # 还没落盘，自己读得到
        assert "旧正文。" in file.read_text(encoding="utf-8")
        raise RuntimeError("后面出错")
    assert book(tmp_path, nid) == was  # 全不算
    with novels.session_with_files(tmp_path, nid):
        write("第一稿。")
        with pytest.raises(RuntimeError), novels.session_with_files(tmp_path, nid) as (_, files):
            files.put(f"chapters/{chapter}.md", "这一步不算")
            raise RuntimeError("只有这一步出错，被接住了")
        cardstore.set_card_endpoint(tmp_path, nid, card, "终点")
    assert chapterstore.read_chapter(tmp_path, nid, chapter)["body"] == "第一稿。"
    assert cardstore.read_card(tmp_path, nid, card)["endpoint"] == "终点"


def test_redoing_a_chapter_removal_after_its_neighbour_went_too(tmp_path, nid):
    """恢复“删掉第 3 章”时，它上面的记录要接的第 2 章已经删了：改接在第 1 章后面，位置读得出，撤回去还在第 3 章。"""
    card = builders.card(tmp_path, nid)
    one, two, three, _four = (builders.chapter(tmp_path, nid, card) for _ in range(4))
    line = builders.line(tmp_path, nid)
    lines.add_record(tmp_path, nid, line, "第三章的事", chapter_id=three)
    with changes.recording(tmp_path, nid, who="user") as gone:
        chapterstore.delete_chapter(tmp_path, nid, card, three)
    changes.undo(tmp_path, nid, gone.id)
    chapterstore.delete_chapter(tmp_path, nid, card, two)

    assert changes.redo(tmp_path, nid, gone.id) == DONE

    [record] = lines.read_line(tmp_path, nid, line)["records"]
    assert (record["chapter_no"], record["chapter_gone"]) == (1, True)
    assert changes.undo(tmp_path, nid, gone.id) == DONE
    [record] = lines.read_line(tmp_path, nid, line)["records"]
    assert (record["chapter_id"], record["chapter_gone"]) == (three, False) and one
