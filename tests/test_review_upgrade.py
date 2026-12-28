"""B13：第 32 版的书（没有审核的表）打开、接着写、撤升级前的改动。32 版的库就是现在的库去掉后来加的三张表。"""

import sqlite3

import builders
from conftest import raised, reviewed
from review_kit import Book
from test_outline import ideas_reply, stage_reply

from novel_platform import outline
from novel_platform.storage import db, novels, reviews
from novel_platform.storage.models import Base, Review, Stage
from novel_platform.writing import ending, reviewing


def _back_to_32(b) -> None:
    """关掉软件，把库变回第 32 版的样子。"""
    db.dispose(b.root, b.nid)
    conn = sqlite3.connect(b.root / b.nid / "book.db")
    conn.execute("DROP TABLE page_edits")
    conn.execute("DROP TABLE reviews")
    conn.execute("DROP TABLE newcomers")
    conn.execute("DROP TABLE book_skills")
    conn.execute("UPDATE schema_info SET version = 32")
    conn.commit()
    conn.close()
    b.open()


def _version(b) -> int:
    conn = sqlite3.connect(b.root / b.nid / "book.db")
    try:
        return conn.execute("SELECT version FROM schema_info").fetchone()[0]
    finally:
        conn.close()


def _settled(b) -> dict:
    """定过一次阶段卡、一章的书：settled_drafts 指着 changes，改动记录一清它就悬空。"""
    b.model.sides |= {"stage_card": stage_reply(), "chapter_ideas": ideas_reply("甲", "乙", "丙")}
    b.do(lambda s: s.delete(s.get_one(Stage, b.stage)))
    outline.draft(b.svc, b.nid, b.card, "stage")
    b.wait()
    b.act(b.items("idea:")[0], "yes")
    outline.draft(b.svc, b.nid, b.card, "chapter")
    b.wait()
    b.act(b.items("idea:")[0], "yes", body={"picked": [{"n": 1}]})
    b.wait()
    return b.act(b.items("idea:")[0], "yes")


def test_a_book_from_before_opens_and_its_old_changes_can_still_be_undone(tmp_path):
    b = Book(tmp_path)
    chapter = _settled(b)
    _back_to_32(b)
    assert b.chapter(chapter["chapter_id"])["status"] == "done" and _version(b) == 36
    with novels.session(tmp_path, b.nid) as s:
        assert s.connection().exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
    assert (tmp_path / b.nid / "book.v32.db").is_file()
    assert b.svc.undo_change(b.nid, b.last_change("AI 写了第 1 章"))["done"]
    assert b.svc.undo_change(b.nid, chapter["change_id"])["done"]
    assert b.shape()["chapters"] == [] and b.items("idea:")  # 定下的那份建议照样摆回来


def test_forty_old_chapters_are_not_reviewed_when_one_more_is_written(tmp_path):
    b = Book(tmp_path)
    old = b.done(40)
    _back_to_32(b)
    assert reviewing.start_due(b.svc, b.nid, b.card) is None and [x["why"] for x in b.reviews()] == ["old"]
    new = b.write("第四十一件事", ends_stage=True)
    assert b.spans() == [("stage", [new])]
    asked = b.model.asked("stage_review")[0]
    assert "第41章" not in asked and "第1章的正文" not in asked and "## 第 41 章" in asked
    b.done(1)
    assert set(old).isdisjoint(b.spans()[0][1])


def test_a_stage_he_ends_later_is_reviewed_only_from_the_upgrade_on(tmp_path):
    b = Book(tmp_path)
    b.done(3)
    _back_to_32(b)
    assert ending.end_stage(b.svc, b.nid, b.stage)["job"] is None
    assert ending.end_card(b.svc, b.nid, b.card)["job"]  # 说整张卡写完了，还是整张看一遍，和以前一样
    b.wait()
    assert [x for x, _ in b.spans()] == ["card"]


def test_a_card_finished_before_the_upgrade_is_left_alone(tmp_path):
    b = Book(tmp_path)
    b.done(12)
    b.finish_card()
    _back_to_32(b)
    assert reviewing.start_due(b.svc, b.nid, b.card) is None and [x["why"] for x in b.reviews()] == ["old"]


def test_the_upgraded_table_is_the_same_as_a_new_one(tmp_path):
    b = Book(tmp_path)

    def shape(nid):
        conn = sqlite3.connect(tmp_path / nid / "book.db")
        try:
            cells = conn.execute("PRAGMA table_info(reviews)").fetchall()
            keys = [x[2:] for x in conn.execute("PRAGMA foreign_key_list(reviews)")]
            index = conn.execute("SELECT name, sql FROM sqlite_master WHERE tbl_name = 'reviews' AND type = 'index'")
            return cells, keys, sorted(index.fetchall(), key=str)
        finally:
            conn.close()

    _back_to_32(b)
    b.do(lambda s: None)
    fresh = builders.book(tmp_path)
    assert shape(b.nid) == shape(fresh) and "reviews" in Base.metadata.tables


def test_a_review_after_the_upgrade_works_as_usual(tmp_path):
    b = Book(tmp_path, stage_review=reviewed(big=[raised(4, "没有变化")]))
    b.done(3)
    _back_to_32(b)
    b.write("四", turning=True, choice="走")
    assert b.spans() == [("turn", [b.reviews()[1]["chapters"][0]["id"]])] and len(b.issues()) == 1
    assert b.do(reviews.listing) == b.do(reviews.listing, b.card)


def test_an_old_chapter_written_again_after_the_upgrade_is_reviewed(tmp_path):
    b = Book(tmp_path)
    b.write("一")
    old = b.write("二")
    _back_to_32(b)
    assert [x["id"] for x in b.reviews()[0]["chapters"]][-1] == old
    b.svc.undo_change(b.nid, b.last_change("AI 写了第 2 章"))
    builders.write(b.svc, b.nid, b.card)
    new = b.write("三", ends_stage=True)
    assert b.spans() == [("stage", [old, new])]


def test_an_old_stage_can_be_chosen_and_then_is_not_old_any_more(tmp_path):
    b = Book(tmp_path)
    chapters = b.done(3)
    _back_to_32(b)
    [old] = b.call("GET", f"/cards/{b.card}/reviews")
    assert ([x["id"] for x in old["chapters"]], old["state"], old["fixes"]) == (chapters, "done", [])
    b.call("POST", f"/cards/{b.card}/reviews", {"stage_id": b.stage})
    b.wait()
    assert [x["why"] for x in b.reviews()] == ["asked"]


def test_a_book_opened_by_the_trial_version_still_opens(tmp_path):
    """试用的那一版已经升到 33 的书：那一格是一串意见，不是现在的样子。"""
    b = Book(tmp_path, stage_review=reviewed(big=[raised(1, "没有变化")]))
    b.write("一", ends_stage=True)
    b.do(lambda s: [setattr(x, "opinions", x.opinions["items"]) for x in s.query(Review)])
    assert (b.reviews()[0]["state"], len(b.items("issue:"))) == ("done", 1)
    assert reviewing.start_due(b.svc, b.nid, b.card) is None
