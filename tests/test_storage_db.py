"""storage/db.py 与 models.py：每本书一个 book.db、WAL 与外键、版本表、事务、释放连接。"""

import threading

import pytest
from conftest import GUIDE, fake_id
from sqlalchemy import select, text

from novel_platform.errors import NotFound
from novel_platform.service import Service
from novel_platform.storage import (
    changes,
    db,
    docs,
    ids,
    marks,
    novels,
    plan,
    state,
)
from novel_platform.storage.models import (
    AuthorMarks,
    Book,
    Card,
    Chapter,
    Line,
    SeenChapter,
    Shift,
    Volume,
)


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


def test_novels_create_makes_book_db_beside_the_checkpoints_file_name(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    assert (tmp_path / novel_id / "book.db").is_file()
    assert not (tmp_path / novel_id / "chat.db").exists()  # 聊天的库是另一个文件


def test_service_create_novel_comes_with_its_first_volume(tmp_path):
    svc = Service(tmp_path, lambda: None, GUIDE)
    novel_id = svc.create_novel("乙")
    [volume] = plan.list_volumes(tmp_path, novel_id)
    assert volume["position"] == 1 and plan.first_volume(tmp_path, novel_id) == volume["id"]


def test_missing_book_db_means_the_novel_does_not_exist(tmp_path, nid, vol):
    db.dispose(tmp_path, nid)
    for p in (tmp_path / nid).glob("book.db*"):
        p.unlink()
    with pytest.raises(NotFound):
        plan.list_volumes(tmp_path, nid)
    assert not (tmp_path / nid / "book.db").exists()  # 读取不会顺手建出空库


def test_tables_and_schema_version(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        tables = set(s.scalars(text("SELECT name FROM sqlite_master WHERE type='table'")))
        assert {
            "schema_info",
            "books",
            "volumes",
            "cards",
            "chapters",
            "docs",
            "factions",
            "people",
            "author_marks",
            "seen_chapters",
        } <= tables
        assert s.scalar(text("SELECT version FROM schema_info")) == 27 + len(db._UPGRADES)
        assert s.scalar(text("SELECT count(*) FROM schema_info")) == 1


def _table_names(s):
    return set(s.scalars(text("SELECT name FROM sqlite_master WHERE type='table'")))


def test_connections_use_wal_and_foreign_keys(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("PRAGMA journal_mode")) == "wal"
        assert s.scalar(text("PRAGMA foreign_keys")) == 1


def test_foreign_key_cascade_and_integrity(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)
    with db.session(tmp_path, nid) as s:
        s.execute(text("DELETE FROM cards WHERE id = :c"), {"c": fake_id("abc")})
        assert s.scalar(text("SELECT count(*) FROM chapters")) == 0  # ON DELETE CASCADE
        with pytest.raises(Exception, match="FOREIGN KEY"):
            s.execute(
                text(
                    "INSERT INTO cards (id, volume_id, position, slot, status, source, created, body, updated_at) "
                    "VALUES ('zzz', 'nope', 1, '', '', '', '', '', '')"
                )
            )


def test_shifts_cascade_with_the_card_and_lose_only_the_chapter_when_it_is_deleted(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, fake_id("abc"), volume=vol)["id"]
    with db.session(tmp_path, nid) as s:
        s.add(Shift(id="shft0000000a", card_id=fake_id("abc"), chapter_id=chapter, position=1, kind="plot"))
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), chapter)
    with db.session(tmp_path, nid) as s:
        assert s.get(Shift, "shft0000000a").chapter_id is None  # 转折点留着，只是没有对应章
    plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)
    with db.session(tmp_path, nid) as s:
        assert s.get(Shift, "shft0000000a") is None


def test_ids_treat_a_shift_id_as_taken(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    with db.session(tmp_path, nid) as s:
        s.add(Shift(id="shft0000000a", card_id=fake_id("abc"), position=1, kind="plot"))
        assert not ids.is_free(s, "shft0000000a")
        assert ids.is_free(s, "shft0000000b")


def test_session_commits_on_success_and_rolls_back_on_error(tmp_path, nid, vol):
    with pytest.raises(RuntimeError):
        with db.session(tmp_path, nid) as s:
            s.get(Volume, vol).name = "改了"
            raise RuntimeError("中途出错")
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""
    with db.session(tmp_path, nid) as s:
        s.get(Volume, vol).name = "改了"
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "改了"


def test_delete_card_is_one_transaction_files_go_only_after_commit(tmp_path, nid, vol, monkeypatch):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "甲", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "乙", volume=vol)
    chapter = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]
    file = tmp_path / nid / "chapters" / f"{chapter}.md"

    def boom(rows):
        raise RuntimeError("事务中途出错")

    real_renumber = plan._renumber
    monkeypatch.setattr(plan, "_renumber", boom)
    with pytest.raises(RuntimeError):
        plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)
    monkeypatch.setattr(plan, "_renumber", real_renumber)
    # 整体回滚：卡、章都还在，章文件也没动
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("abc"), fake_id("def")]
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)] == [chapter]
    assert file.is_file()

    seen_at_file_removal = []
    real_remove = plan._remove_chapter_files

    def spy(root, novel_id, ids):
        with db.session(root, novel_id) as s:  # 删文件时库里已经提交
            seen_at_file_removal.append((s.get(Card, fake_id("abc")), s.get(Chapter, chapter), file.is_file()))
        real_remove(root, novel_id, ids)

    monkeypatch.setattr(plan, "_remove_chapter_files", spy)
    plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert seen_at_file_removal == [(None, None, True)]
    assert not file.exists()


def test_delete_chapter_rolls_back_as_a_whole(tmp_path, nid, vol, monkeypatch):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    ids = [plan.add_card_chapter(tmp_path, nid, fake_id("abc"), t, t, volume=vol)["id"] for t in "一二"]
    monkeypatch.setattr(plan, "_renumber", lambda rows: (_ for _ in ()).throw(RuntimeError("出错")))
    with pytest.raises(RuntimeError):
        plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), ids[0])
    monkeypatch.undo()
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)] == ids
    assert (tmp_path / nid / "chapters" / f"{ids[0]}.md").is_file()


def test_file_removal_failure_only_leaves_an_orphan_file(tmp_path, nid, vol, monkeypatch, caplog):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]

    def locked(self, missing_ok=False):
        raise PermissionError("被占用")

    monkeypatch.setattr(type(tmp_path), "unlink", locked)
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), chapter)  # 不抛
    monkeypatch.undo()
    assert "章文件没删掉" in caplog.text
    assert (tmp_path / nid / "chapters" / f"{chapter}.md").is_file()
    assert plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol) == []


def test_concurrent_sessions_serialize_read_modify_write(tmp_path, nid, vol):
    errors = []

    def work():
        try:
            for _ in range(10):
                with db.session(tmp_path, nid) as s:
                    row = s.get(Volume, vol)
                    row.name = str(int(row.name or 0) + 1)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "80"  # 没有丢失的更新


def test_one_engine_per_book_and_books_are_independent(tmp_path, nid):
    other = novels.create(tmp_path, "乙")
    assert db.engine_for(tmp_path, nid) is db.engine_for(tmp_path, nid)
    assert db.engine_for(tmp_path, nid) is not db.engine_for(tmp_path, other)
    assert plan.list_volumes(tmp_path, other) == []


def test_session_on_missing_novel_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        with novels.session(tmp_path, "0" * 32):
            pass
    assert not list(tmp_path.iterdir())


def test_delete_novel_releases_the_database_file(tmp_path):
    svc = Service(tmp_path, lambda: None, GUIDE)
    novel_id = svc.create_novel("乙")
    vol = plan.first_volume(tmp_path, novel_id)
    plan.add_card(tmp_path, novel_id, fake_id("abc"), "", "x", volume=vol)  # 连接池里有开着的连接
    svc.delete_novel(novel_id)
    assert not (tmp_path / novel_id).exists()
    assert str(tmp_path / novel_id / "book.db") not in db._engines


# ---- 删除：库里的行、作者标记、看过记录在同一个事务里 ----


def _boom(*args, **kwargs):
    raise RuntimeError("事务中途出错")


def _seed_card_with_traces(tmp_path, nid, vol):
    """一张带两章的卡，卡和两章都有作者标记，两章都看过；另一张卡 def 也有标记和看过记录。"""
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "甲", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "乙", volume=vol)
    mine = [plan.add_card_chapter(tmp_path, nid, fake_id("abc"), t, "正文", volume=vol)["id"] for t in "一二"]
    other = plan.add_card_chapter(tmp_path, nid, fake_id("def"), "三", "正文", volume=vol)["id"]
    for ref in (f"card:{fake_id('abc')}", f"card:{fake_id('def')}", *(f"chapter:{i}" for i in (*mine, other))):
        changes.mark_authors(tmp_path, nid, ref, "一段", "ai")
    state.set_seen(tmp_path, nid, fake_id("abc"), mine)
    state.set_seen(tmp_path, nid, fake_id("def"), [other])
    return mine, other


def _traces(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return (
            set(s.scalars(select(Card.id))),
            set(s.scalars(select(Chapter.id))),
            set(s.scalars(select(AuthorMarks.ref))),
            set(s.execute(select(SeenChapter.card_id, SeenChapter.chapter_id)).all()),
        )


def test_delete_card_clears_rows_marks_and_seen_in_one_go(tmp_path, nid, vol):
    mine, other = _seed_card_with_traces(tmp_path, nid, vol)
    assert plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol) == mine
    cards, chapters, marks, seen = _traces(tmp_path, nid)
    assert (cards, chapters) == ({fake_id("def")}, {other})
    assert marks == {f"card:{fake_id('def')}", f"chapter:{other}"}
    assert seen == {(fake_id("def"), other)}


def test_delete_card_rolls_back_marks_and_seen_with_everything_else(tmp_path, nid, vol, monkeypatch):
    mine, other = _seed_card_with_traces(tmp_path, nid, vol)
    before = _traces(tmp_path, nid)
    monkeypatch.setattr(plan, "_renumber", _boom)  # 提交之前的最后一步
    with pytest.raises(RuntimeError):
        plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert _traces(tmp_path, nid) == before
    assert all((tmp_path / nid / "chapters" / f"{i}.md").is_file() for i in mine)


def test_delete_chapter_clears_its_marks_and_seen_only(tmp_path, nid, vol):
    mine, other = _seed_card_with_traces(tmp_path, nid, vol)
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), mine[0])
    cards, chapters, marks, seen = _traces(tmp_path, nid)
    assert chapters == {mine[1], other}
    assert f"chapter:{mine[0]}" not in marks and f"card:{fake_id('abc')}" in marks and f"chapter:{mine[1]}" in marks
    assert seen == {(fake_id("abc"), mine[1]), (fake_id("def"), other)}


def test_delete_chapter_rolls_back_marks_and_seen_too(tmp_path, nid, vol, monkeypatch):
    mine, _ = _seed_card_with_traces(tmp_path, nid, vol)
    before = _traces(tmp_path, nid)
    monkeypatch.setattr(plan, "_renumber", _boom)
    with pytest.raises(RuntimeError):
        plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), mine[0])
    assert _traces(tmp_path, nid) == before


def _seed_objects(tmp_path, nid):
    faction = docs.create_faction(tmp_path, nid, "宗门", {})
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "林风"})
    doc = docs.create_doc(tmp_path, nid, "世界", "总纲", "x", {})
    keep = docs.create_doc(tmp_path, nid, "世界", "地理", "y", {})
    refs_ = [f"faction:{faction['id']}", f"person:{person['id']}", f"doc:{doc['id']}", f"doc:{keep['id']}"]
    for ref in refs_:
        changes.mark_authors(tmp_path, nid, ref, "一段", "ai")
    return faction, person, doc, keep, refs_


def _mark_refs(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        return set(s.scalars(select(AuthorMarks.ref)))


def test_delete_object_clears_marks_of_the_object_and_what_hangs_under_it(tmp_path, nid):
    faction, person, doc, keep, refs_ = _seed_objects(tmp_path, nid)
    docs.delete_object(tmp_path, nid, "doc", doc["id"])
    assert _mark_refs(tmp_path, nid) == set(refs_) - {f"doc:{doc['id']}"}
    docs.delete_object(tmp_path, nid, "person", person["id"])
    assert _mark_refs(tmp_path, nid) == {f"faction:{faction['id']}", f"doc:{keep['id']}"}
    docs.delete_object(tmp_path, nid, "faction", faction["id"])
    assert _mark_refs(tmp_path, nid) == {f"doc:{keep['id']}"}


def test_deleting_a_faction_clears_its_people_marks_too(tmp_path, nid):
    faction, person, doc, keep, refs_ = _seed_objects(tmp_path, nid)
    docs.delete_object(tmp_path, nid, "faction", faction["id"])
    assert _mark_refs(tmp_path, nid) == {f"doc:{doc['id']}", f"doc:{keep['id']}"}


def test_delete_object_rolls_back_marks_when_the_transaction_fails(tmp_path, nid, monkeypatch):
    faction, person, doc, keep, refs_ = _seed_objects(tmp_path, nid)
    real_drop = marks.drop

    def drop_then_fail(s, refs):
        real_drop(s, refs)
        s.flush()
        raise RuntimeError("事务中途出错")

    monkeypatch.setattr(docs.marks, "drop", drop_then_fail)
    with pytest.raises(RuntimeError):
        docs.delete_object(tmp_path, nid, "faction", faction["id"])
    assert _mark_refs(tmp_path, nid) == set(refs_)
    assert docs.get_faction(tmp_path, nid, faction["id"])["people"][0]["id"] == person["id"]


def test_seen_rows_follow_cards_and_chapters_through_foreign_key_cascade(tmp_path, nid, vol):
    mine, _ = _seed_card_with_traces(tmp_path, nid, vol)
    with db.session(tmp_path, nid) as s:
        s.execute(text("DELETE FROM chapters WHERE id = :i"), {"i": mine[0]})
        assert s.scalar(text("SELECT count(*) FROM seen_chapters WHERE chapter_id = :i"), {"i": mine[0]}) == 0
        s.execute(text("DELETE FROM cards WHERE id = :c"), {"c": fake_id("abc")})
        assert s.scalar(text("SELECT count(*) FROM seen_chapters WHERE card_id = :c"), {"c": fake_id("abc")}) == 0
        assert s.scalar(text("SELECT count(*) FROM seen_chapters")) == 1  # 另一张卡的不受影响


def test_models_have_the_documented_columns():
    assert [c.name for c in Volume.__table__.columns] == [
        "id",
        "position",
        "name",
        "outline",
        "created",
        "idea",
        "tone",
        "line_ids",
        "touched",
        "outline_directions",
        "outline_proposal",
        "steps_done",
    ]
    assert [c.name for c in Card.__table__.columns] == [
        "id",
        "volume_id",
        "position",
        "slot",
        "status",
        "was_merged",
        "source",
        "created",
        "body",
        "updated_at",
        "endpoint",
        "pending",
        "entered",
        "snapshot",
        "ai_touched",
        "planned_resources",
        "idea",
        "people",
        "attached_lines",
        "questions",
        "touched",
        "candidate_lines",
        "directions",
        "planned_at",
        "rejected_lines",
        "planned_inputs",
        "released_beats",
    ]
    assert [c.name for c in Book.__table__.columns] == [
        "id",
        "title",
        "created",
        "world_done",
        "last_position",
        "last_opened",
        "abilities",
        "abilities_proposal",
        "line_serial",
        "genres",
        "pitch_step",
        "review_on",
    ]
    assert [c.name for c in AuthorMarks.__table__.columns] == ["ref", "marks"]
    assert [c.name for c in SeenChapter.__table__.columns] == ["card_id", "chapter_id"]
    assert [c.name for c in Chapter.__table__.columns] == [
        "id",
        "card_id",
        "position",
        "status",
        "source",
        "created",
        "task",
        "end_state",
        "needs",
        "withheld",
        "summary",
        "check",
        "update_error",
        "bundle",
        "ai_touched",
        "unit_id",
        "lines",
        "switches",
        "tension",
    ]
    assert [c.name for c in Shift.__table__.columns] == [
        "id",
        "card_id",
        "chapter_id",
        "position",
        "kind",
        "content",
        "person_id",
        "before",
        "after",
        "tag",
    ]


# ---- 线、资源、单元的表 ----

_NEW_TABLES = {"units", "lines", "line_records", "line_entries", "person_states", "resources", "resource_changes"}


def test_new_book_db_has_every_new_table_and_ids_treat_them_as_taken(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        assert _NEW_TABLES <= _table_names(s)
        s.add(Line(id="line0000000a", name="线", serial=1))
        assert not ids.is_free(s, "line0000000a")


def test_ledger_tables_are_registered_for_ids_and_have_the_expected_columns(tmp_path, nid):
    from novel_platform.storage.models import Fact, Knowing

    assert Fact in ids._MODELS and Knowing in ids._MODELS
    assert [c.name for c in Fact.__table__.columns] == ["id", "text", "created"]
    assert [c.name for c in Knowing.__table__.columns] == ["id", "fact_id", "who", "chapter_id", "done"]
