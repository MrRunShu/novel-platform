"""storage/db.py 与 models.py：每本书一个 book.db、WAL 与外键、版本表、事务、释放连接。"""

import threading

import pytest
from conftest import GUIDE, fake_id, unarmed_engine
from sqlalchemy import create_engine, inspect, select, text

from novel_platform.errors import NotFound
from novel_platform.service import Service
from novel_platform.storage import (
    beats,
    cardplan,
    changes,
    chat_sessions,
    db,
    docs,
    ids,
    lines,
    marks,
    novels,
    plan,
    state,
)
from novel_platform.storage.models import (
    AuthorMarks,
    Base,
    Beat,
    Book,
    Card,
    Chapter,
    Doc,
    Faction,
    Line,
    Person,
    Resource,
    ResourceChange,
    SchemaInfo,
    SeenChapter,
    Shift,
    Unit,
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
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert s.scalar(text("SELECT count(*) FROM schema_info")) == 1


def test_ensure_schema_runs_pending_upgrades_in_order_and_is_idempotent(tmp_path, nid, monkeypatch):
    seen = []
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("UPDATE schema_info SET version = 1"))
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: seen.append(2), lambda conn: seen.append(3)])
    db.ensure_schema(engine)  # 库是版本 1：依次升到 3
    assert seen == [2, 3]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version FROM schema_info")) == 3
    db.ensure_schema(engine)
    assert seen == [2, 3]


def _old_book_db(tmp_path, nid, version, tables):
    """把这本书的库换成只有 tables 的旧版本库，里面放一卷旧数据；返回旧库里的卷 id。"""
    db.dispose(tmp_path, nid)
    path = tmp_path / nid / "book.db"
    path.unlink()
    for extra in path.parent.glob("book.db-*"):
        extra.unlink()
    old = create_engine(f"sqlite:///{path.as_posix()}")
    with old.begin() as conn:
        Base.metadata.create_all(conn, tables=[SchemaInfo.__table__, *tables])
        conn.execute(SchemaInfo.__table__.insert().values(version=version))
        conn.execute(Volume.__table__.insert().values(id="v001", position=1, name="旧卷", outline="", created=""))
    old.dispose()


def _table_names(s):
    return set(s.scalars(text("SELECT name FROM sqlite_master WHERE type='table'")))


def test_v2_book_db_is_upgraded_in_place_with_the_book_tables(tmp_path, nid, vol):
    """版本 2 的库：补上书、作者标记、看过的章三张表，原有数据不动；书对象那一行要靠迁移另补，升级不造。"""
    tables = [Volume, Card, Chapter, Doc, Faction, Person]
    _old_book_db(tmp_path, nid, 2, [t.__table__ for t in tables])
    with db.session(tmp_path, nid) as s:
        assert {"books", "author_marks", "seen_chapters"} <= _table_names(s)
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert s.scalar(text("SELECT name FROM volumes")) == "旧卷"
        assert s.scalar(text("SELECT count(*) FROM books")) == 0
        s.add(Book(id=nid, title="补上", created="t"))
    assert novels.get_meta(tmp_path, nid) == {"title": "补上", "created_at": "t", "genres": []}


def _v3_books(tmp_path, nid, rows):
    """版本 3 的库：books 表还没有 last_opened 列；rows 是 (id, created, last_position 的 JSON 文本或 None)。"""
    _old_book_db(tmp_path, nid, 3, [m.__table__ for m in (Volume, Card, Chapter, Doc, Faction, Person)])
    old = create_engine(f"sqlite:///{(tmp_path / nid / 'book.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE books (id TEXT PRIMARY KEY, title TEXT, created TEXT, world_done JSON, last_position JSON)"
            )
        )
        for row in rows:
            conn.execute(
                text("INSERT INTO books VALUES (:id, '', :created, '[]', :pos)"),
                {"id": row[0], "created": row[1], "pos": row[2]},
            )
    old.dispose()


def test_v3_book_db_gets_last_opened_backfilled_from_last_position_or_created(tmp_path, nid):
    pos = '{"route": "#/n/x", "label": "总览", "time": "2026-11-10T08:00:00+00:00"}'
    _v3_books(tmp_path, nid, [(nid, "2026-11-01T00:00:00+00:00", pos)])
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert s.scalar(text("SELECT last_opened FROM books")) == "2026-11-10T08:00:00+00:00"  # 有记过的位置用它
        assert s.scalar(text("SELECT name FROM volumes")) == "旧卷"


def test_v3_book_db_without_position_backfills_created_and_empty_created_stays_null(tmp_path, nid):
    _v3_books(tmp_path, nid, [(nid, "2026-11-01T00:00:00+00:00", None), ("b" * 32, "", "null")])
    with db.session(tmp_path, nid) as s:
        got = dict(s.execute(text("SELECT id, last_opened FROM books")).all())
    assert got == {nid: "2026-11-01T00:00:00+00:00", "b" * 32: None}


def test_last_opened_upgrade_is_skipped_when_the_column_already_exists(tmp_path, nid):
    """2 -> 3 用当前模型建 books 表，列已经在了；3 -> 4 不能再加一次。"""
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        db._add_last_opened(conn)
        db._add_last_opened(conn)
        assert conn.scalar(text("SELECT count(*) FROM pragma_table_info('books') WHERE name = 'last_opened'")) == 1


def test_v1_book_db_is_upgraded_in_place_through_every_version(tmp_path, nid, vol):
    """旧库：只有版本 1 的三张表，一路升到最新，原有数据不动。"""
    _old_book_db(tmp_path, nid, 1, [Volume.__table__, Card.__table__, Chapter.__table__])
    with db.session(tmp_path, nid) as s:
        assert {"docs", "factions", "people", "books", "author_marks", "seen_chapters"} <= _table_names(s)
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert s.scalar(text("SELECT name FROM volumes")) == "旧卷"
        s.execute(
            text(
                "INSERT INTO factions (id, position, name, intro, created, updated_at) VALUES ('f001',1,'甲','','','')"
            )
        )


_V4_CARDS = (
    "CREATE TABLE cards (id TEXT PRIMARY KEY, volume_id TEXT REFERENCES volumes(id) ON DELETE CASCADE, position INTEGER,"
    " slot TEXT, status TEXT, source TEXT, created TEXT, body TEXT, updated_at TEXT)"
)
_V4_CHAPTERS = (
    "CREATE TABLE chapters (id TEXT PRIMARY KEY, card_id TEXT REFERENCES cards(id) ON DELETE CASCADE, position INTEGER,"
    " status TEXT, source TEXT, created TEXT)"
)


def test_v4_book_db_gets_chapter_plan_columns_with_defaults_not_none(tmp_path, nid):
    """版本 4 的库里卡和章没有计划列：升级用 ALTER 补上，旧行读出来是 ''／[]，不是 None。"""
    _old_book_db(
        tmp_path, nid, 4, [Volume.__table__, Book.__table__, Doc.__table__, Faction.__table__, Person.__table__]
    )
    old = create_engine(f"sqlite:///{(tmp_path / nid / 'book.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(text(_V4_CARDS))
        conn.execute(text(_V4_CHAPTERS))
        conn.execute(text("INSERT INTO cards VALUES ('card0000000a', 'v001', 1, '', '施工中', 'self', '', '卡', '')"))
        conn.execute(text("INSERT INTO chapters VALUES ('chap0000000a', 'card0000000a', 1, 'done', 'self', '')"))
    old.dispose()
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert "shifts" in _table_names(s)
        card, chapter = s.get(Card, "card0000000a"), s.get(Chapter, "chap0000000a")
        assert card.endpoint == ""
        assert (chapter.task, chapter.end_state, chapter.summary) == ("", "", "")
        assert (chapter.needs, chapter.withheld) == ([], [])
        assert chapter.check is None and chapter.bundle is None
        s.add(Chapter(id="chap0000000b", card_id="card0000000a", position=2, status="planned"))  # 新模型写入也成立


_V5_CARDS = _V4_CARDS[:-1] + ", endpoint TEXT NOT NULL DEFAULT '')"
_V5_CHAPTERS = _V4_CHAPTERS[:-1] + (
    ", task TEXT NOT NULL DEFAULT '', end_state TEXT NOT NULL DEFAULT '', needs JSON NOT NULL DEFAULT '[]',"
    " withheld JSON NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '', \"check\" JSON, bundle JSON)"
)


def test_v5_book_db_gets_suggestion_columns_and_auto_becomes_ai(tmp_path, nid):
    """版本 5 的库升到 6：新列取默认值；存量卡是普通卡（pending 空）且算进过；两张表里的 auto 都改成 ai。"""
    _old_book_db(
        tmp_path, nid, 5, [Volume.__table__, Book.__table__, Doc.__table__, Faction.__table__, Person.__table__]
    )
    old = create_engine(f"sqlite:///{(tmp_path / nid / 'book.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(text(_V5_CARDS))
        conn.execute(text(_V5_CHAPTERS))
        for card_id, source in (("card0000000a", "auto"), ("card0000000b", "self"), ("card0000000c", "ai")):
            conn.execute(
                text(f"INSERT INTO cards VALUES ('{card_id}', 'v001', 1, '', '施工中', '{source}', '', '卡', '', '')")
            )
        conn.execute(
            text(
                "INSERT INTO chapters (id, card_id, position, status, source, created)"
                " VALUES ('chap0000000a', 'card0000000a', 1, 'done', 'auto', '')"
            )
        )
    old.dispose()
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        cards = {c.id: c for c in s.scalars(select(Card))}
        assert {i: c.source for i, c in cards.items()} == {
            "card0000000a": "ai",
            "card0000000b": "self",
            "card0000000c": "ai",
        }
        assert all((c.pending, c.entered, c.snapshot, c.ai_touched) == ("", True, None, False) for c in cards.values())
        chapter = s.get(Chapter, "chap0000000a")
        assert (chapter.source, chapter.ai_touched) == ("ai", False)
        s.add(Card(id="card0000000d", volume_id="v001", position=2, slot=""))  # 新模型写入：新卡默认没进过
        s.flush()
        assert s.get(Card, "card0000000d").entered is False


def test_suggestion_upgrade_is_skipped_when_the_columns_already_exist(tmp_path, nid):
    """表是按当前模型建的（列都在）：升级不重复 ALTER，也不把已有卡的 entered 改成真。"""
    with db.session(tmp_path, nid) as s:
        s.execute(text("UPDATE schema_info SET version = 5"))
    plan.add_card(tmp_path, nid, fake_id("abc"), "开头", "卡", source="ai", volume=plan.first_volume(tmp_path, nid))
    db.dispose(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert s.get(Card, fake_id("abc")).entered is False


def test_new_book_db_gets_the_latest_version_without_running_upgrades(tmp_path, nid, monkeypatch):
    ran = []
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: ran.append(1)])
    fresh = create_engine(f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    db.ensure_schema(fresh)
    with fresh.connect() as conn:
        assert conn.scalar(text("SELECT version FROM schema_info")) == 2
    assert ran == []
    fresh.dispose()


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


# ---- 6 -> 7：线、资源、单元的表和列 ----

_V6_DDL = (
    "CREATE TABLE volumes (id TEXT PRIMARY KEY, position INTEGER, name TEXT, outline TEXT, created TEXT)",
    (
        "CREATE TABLE books (id TEXT PRIMARY KEY, title TEXT, created TEXT, world_done JSON, last_position JSON,"
        " last_opened TEXT)"
    ),
    (
        "CREATE TABLE cards (id TEXT PRIMARY KEY, volume_id TEXT REFERENCES volumes(id) ON DELETE CASCADE,"
        " position INTEGER, slot TEXT, status TEXT, source TEXT, created TEXT, body TEXT, updated_at TEXT,"
        " endpoint TEXT NOT NULL DEFAULT '', pending TEXT NOT NULL DEFAULT '', entered BOOLEAN NOT NULL DEFAULT 0,"
        " snapshot JSON, ai_touched BOOLEAN NOT NULL DEFAULT 0)"
    ),
    (
        "CREATE TABLE chapters (id TEXT PRIMARY KEY, card_id TEXT REFERENCES cards(id) ON DELETE CASCADE,"
        " position INTEGER, status TEXT, source TEXT, created TEXT, task TEXT NOT NULL DEFAULT '',"
        " end_state TEXT NOT NULL DEFAULT '', needs JSON NOT NULL DEFAULT '[]', withheld JSON NOT NULL DEFAULT '[]',"
        " summary TEXT NOT NULL DEFAULT '', \"check\" JSON, bundle JSON, ai_touched BOOLEAN NOT NULL DEFAULT 0)"
    ),
    "INSERT INTO volumes VALUES ('v001', 1, '旧卷', '卷纲', '')",
    "INSERT INTO books VALUES ('b001', '旧书', '2026-01-01', '[]', NULL, NULL)",
    (
        "INSERT INTO cards (id, volume_id, position, slot, status, source, created, body, updated_at)"
        " VALUES ('card0000000a', 'v001', 1, '', '施工中', 'self', '', '# 卡', '')"
    ),
    (
        "INSERT INTO chapters (id, card_id, position, status, source, created, task, needs)"
        " VALUES ('chap0000000a', 'card0000000a', 1, 'planned', 'ai', '', '旧任务', '[\"person:x\"]')"
    ),
)
_NEW_TABLES = {"units", "lines", "line_records", "line_entries", "person_states", "resources", "resource_changes"}


def _v6_db(tmp_path, nid):
    """把这本书的库换成版本 6 的样子（卷、书、卡、章是没有新列的老结构，各有一行数据）。"""
    _old_book_db(
        tmp_path, nid, 6, [Volume.__table__, Doc.__table__, Faction.__table__, Person.__table__, Shift.__table__]
    )
    old = create_engine(f"sqlite:///{(tmp_path / nid / 'book.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(text("DROP TABLE volumes"))  # _old_book_db 按当前模型建的，换成老结构
        for statement in _V6_DDL:
            conn.execute(text(statement))
    old.dispose()


def test_v6_book_db_gets_new_tables_and_columns_and_keeps_its_data(tmp_path, nid):
    _v6_db(tmp_path, nid)
    with db.session(tmp_path, nid) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert _NEW_TABLES <= _table_names(s)
        volume, book = s.get(Volume, "v001"), s.get(Book, "b001")
        assert (volume.name, volume.outline) == ("旧卷", "卷纲")  # 旧数据不变
        assert (volume.idea, volume.tone, volume.line_ids, volume.touched) == ("", "", [], [])
        assert (book.title, book.abilities, book.line_serial) == ("旧书", None, 0)
        card = s.get(Card, "card0000000a")
        assert (card.idea, card.people, card.attached_lines, card.questions) == ("", [], [], [])
        assert (card.touched, card.candidate_lines, card.planned_resources, card.body) == ([], [], [], "# 卡")
        chapter = s.get(Chapter, "chap0000000a")
        assert (chapter.task, chapter.needs, chapter.lines, chapter.unit_id) == ("旧任务", ["person:x"], [], None)


def test_v6_upgrade_is_idempotent_and_the_new_foreign_key_works(tmp_path, nid):
    _v6_db(tmp_path, nid)
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        db._add_lines_and_resources(conn)  # 表和列都已在：再跑一遍什么都不变
        db._add_lines_and_resources(conn)
    db.ensure_schema(engine)
    with db.session(tmp_path, nid) as s:
        s.add(Unit(id="unit0000000a", card_id="card0000000a", position=1))
        s.get(Chapter, "chap0000000a").unit_id = "unit0000000a"
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Unit, "unit0000000a"))
    with db.session(tmp_path, nid) as s:
        assert s.get(Chapter, "chap0000000a").unit_id is None  # 删单元只让章失去单元，ALTER 加的外键也生效


def test_new_book_db_has_every_new_table_and_ids_treat_them_as_taken(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        assert _NEW_TABLES <= _table_names(s)
        s.add(Line(id="line0000000a", name="线", serial=1))
        assert not ids.is_free(s, "line0000000a")


def test_person_state_state_column_is_added_to_old_databases_and_the_upgrade_is_idempotent(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE person_states DROP COLUMN state"))
        conn.execute(text("UPDATE schema_info SET version = 9"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "state" in {c["name"] for c in inspect(conn).get_columns("person_states")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_planned_at_column_is_added_to_old_databases_with_empty_values_and_the_upgrade_is_idempotent(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE cards DROP COLUMN planned_at"))
        conn.execute(text("UPDATE schema_info SET version = 10"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "planned_at" in {c["name"] for c in inspect(conn).get_columns("cards")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_replan_memory_columns_are_added_to_old_databases_with_defaults_and_the_upgrade_is_idempotent(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE cards DROP COLUMN rejected_lines"))
        conn.execute(text("ALTER TABLE cards DROP COLUMN planned_inputs"))
        conn.execute(text("UPDATE schema_info SET version = 11"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        columns = {c["name"] for c in inspect(conn).get_columns("cards")}
        assert {"rejected_lines", "planned_inputs"} <= columns
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_update_error_column_is_added_to_old_databases_with_an_empty_default_and_the_upgrade_is_idempotent(
    tmp_path, nid
):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE chapters DROP COLUMN update_error"))
        conn.execute(text("UPDATE schema_info SET version = 12"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "update_error" in {c["name"] for c in inspect(conn).get_columns("chapters")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_resource_amount_columns_are_added_to_version_13_databases_and_keep_the_data(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        for row in (
            Faction(id="fac0000000a", position=1, name="队"),
            Person(id="per0000000a", faction_id="fac0000000a", position=1, name="甲"),
            Resource(id="res0000000a", person_id="per0000000a", name="怀表"),
            ResourceChange(id="chg0000000a", resource_id="res0000000a", kind="获得"),
        ):
            s.add(row)
            s.flush()  # 没有 relationship，不手动 flush 的话插入顺序不定，外键会挂
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE resources DROP COLUMN unit"))
        conn.execute(text("ALTER TABLE resource_changes DROP COLUMN delta"))
        conn.execute(text("UPDATE schema_info SET version = 13"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "unit" in {c["name"] for c in inspect(conn).get_columns("resources")}
        assert "delta" in {c["name"] for c in inspect(conn).get_columns("resource_changes")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert tuple(conn.execute(text("SELECT name, unit FROM resources")).one()) == ("怀表", "")
        assert tuple(conn.execute(text("SELECT kind, delta FROM resource_changes")).one()) == ("获得", None)


def _downgrade_to_version_14(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE books DROP COLUMN genres"))
        conn.execute(text("ALTER TABLE chapters DROP COLUMN switches"))
        conn.execute(text("UPDATE schema_info SET version = 14"))


def test_opening_fields_add_book_genres_and_chapter_switches_with_empty_defaults_and_are_idempotent(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    _downgrade_to_version_14(engine)
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "genres" in {c["name"] for c in inspect(conn).get_columns("books")}
        assert "switches" in {c["name"] for c in inspect(conn).get_columns("chapters")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert conn.scalar(text("SELECT genres FROM books")) == "[]"


def test_outline_doc_is_renamed_from_zonggang_and_left_alone_when_an_outline_already_exists(tmp_path, nid):
    other = novels.create(tmp_path, "乙")
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id="doc0000000a", name="总纲", category="故事基础", content="旧内容"))
    with db.session(tmp_path, other) as s:
        s.add(Doc(id="doc0000000b", name="总纲", category="故事基础", content="自己写的"))
        s.add(Doc(id="doc0000000c", name="大纲", category="故事基础", content="已有"))
    for novel_id in (nid, other):
        engine = unarmed_engine(tmp_path, novel_id)
        _downgrade_to_version_14(engine)
        db.ensure_schema(engine)
        db.ensure_schema(engine)
    with db.session(tmp_path, nid) as s:
        assert [(d.name, d.content) for d in s.scalars(select(Doc))] == [("大纲", "旧内容")]
    with db.session(tmp_path, other) as s:
        assert sorted(d.name for d in s.scalars(select(Doc))) == ["大纲", "总纲"]


def test_twist_is_removed_from_world_done_by_the_upgrade(tmp_path, nid):
    state.mark_world_done(tmp_path, nid, "core")
    state.mark_world_done(tmp_path, nid, "twist")
    state.mark_world_done(tmp_path, nid, "cast")
    engine = unarmed_engine(tmp_path, nid)
    _downgrade_to_version_14(engine)
    db.ensure_schema(engine)
    assert state.world_done(tmp_path, nid) == ["core", "cast"]


def test_outline_rename_is_skipped_when_a_faction_is_already_named_outline(tmp_path, nid):
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id="doc0000000a", name="总纲", category="故事基础", content="自己写的"))
        s.add(Faction(id="fac0000000a", position=0, name="大纲"))
    engine = unarmed_engine(tmp_path, nid)
    _downgrade_to_version_14(engine)
    db.ensure_schema(engine)
    with db.session(tmp_path, nid) as s:
        assert [d.name for d in s.scalars(select(Doc))] == ["总纲"]


def test_a_null_world_done_does_not_break_the_upgrade(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    _downgrade_to_version_14(engine)
    with engine.begin() as conn:
        conn.execute(text("UPDATE books SET world_done = 'null'"))
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_lines_and_seeds_columns_are_added_to_old_databases_and_keep_the_data(tmp_path, nid):
    line = lines.create_line(tmp_path, nid, "线甲", "作用")
    record = lines.add_record(tmp_path, nid, line["id"], "原文")
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        for column in ("is_main", "is_long", "is_reference", "main_impact", "planned_clash", "people_note"):
            conn.execute(text(f"ALTER TABLE lines DROP COLUMN {column}"))
        conn.execute(text("DROP TABLE line_entries"))  # 带外键的列 SQLite 删不掉，整张表按旧样子重建
        conn.execute(text("DROP TABLE seeds"))
        conn.execute(
            text(
                "CREATE TABLE line_entries (record_id TEXT NOT NULL REFERENCES line_records(id) ON DELETE CASCADE, "
                "line_id TEXT NOT NULL REFERENCES lines(id) ON DELETE CASCADE, kind TEXT NOT NULL, "
                "PRIMARY KEY (record_id, line_id))"
            )
        )
        conn.execute(text("INSERT INTO line_entries VALUES (:r, :l, '伏笔')"), {"r": record["id"], "l": line["id"]})
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_lines_seeds) + 1}"))  # 15
    db.ensure_schema(engine)
    db.ensure_schema(engine)  # 跑两遍一样
    with engine.connect() as conn:
        inspector = inspect(conn)
        line_columns = {c["name"] for c in inspector.get_columns("lines")}
        assert {"is_main", "is_long", "is_reference", "main_impact", "planned_clash", "people_note"} <= line_columns
        assert {"relation", "closes_seed_id"} <= {c["name"] for c in inspector.get_columns("line_entries")}
        assert inspector.has_table("seeds")
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        old = conn.execute(
            text(
                "SELECT l.is_main, l.main_impact, e.closes_line, e.relation, e.closes_seed_id FROM lines l, line_entries e"
            )
        ).one()
        assert tuple(old) == (0, "", 0, "", None)
        assert "kind" not in {c["name"] for c in inspector.get_columns("line_entries")}
    got = lines.read_line(tmp_path, nid, line["id"])
    assert (got["is_main"], got["records"][0]["text"], got["records"][0]["entries"][0]["relation"]) == (
        False,
        "原文",
        "",
    )


def test_beats_table_is_added_to_old_databases_and_keeps_the_data(tmp_path, nid, vol):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE beats"))
        conn.execute(
            text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_beats) + 1}")
        )  # 加节拍表前的版本
    db.ensure_schema(engine)
    db.ensure_schema(engine)  # 跑两遍一样
    with engine.connect() as conn:
        assert inspect(conn).has_table("beats")
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert conn.scalar(text("SELECT name FROM volumes")) is not None  # 旧数据还在
    assert beats.add_beat(tmp_path, nid, vol, {"goal": "升级后能用"})["position"] == 1


def test_beats_table_upgrade_is_skipped_when_the_table_already_exists(tmp_path, nid):
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        db._add_beats(conn)
        db._add_beats(conn)
        assert conn.scalar(text("SELECT count(*) FROM sqlite_master WHERE name = 'beats'")) == 1


def test_chat_sessions_table_is_added_to_old_databases_and_keeps_the_data(tmp_path, nid, vol):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE chat_sessions"))
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_chat_sessions) + 1}"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)  # 跑两遍一样
    with engine.connect() as conn:
        assert {c["name"] for c in inspect(conn).get_columns("chat_sessions")} == {
            "id",
            "title",
            "deduce",
            "started_on",
            "created",
            "last_used",
        }
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert conn.scalar(text("SELECT name FROM volumes")) is not None  # 旧数据还在
    assert chat_sessions.create(tmp_path, nid, deduce=False, started_on="world")["title"] == ""


def test_chat_sessions_upgrade_is_skipped_when_the_table_already_exists(tmp_path, nid):
    engine = db.engine_for(tmp_path, nid)
    with engine.begin() as conn:
        db._add_chat_sessions(conn)
        db._add_chat_sessions(conn)
        assert conn.scalar(text("SELECT count(*) FROM sqlite_master WHERE name = 'chat_sessions'")) == 1


def test_card_released_beats_column_is_added_to_old_databases(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE cards DROP COLUMN released_beats"))
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_card_released_beats) + 1}"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)  # 跑两遍一样
    with engine.connect() as conn:
        assert "released_beats" in {c["name"] for c in inspect(conn).get_columns("cards")}
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1


def test_upgrade_releases_beats_still_pointing_at_an_already_rejected_card(tmp_path, nid, vol):
    a = beats.add_beat(tmp_path, nid, vol, {"goal": "甲"})["id"]
    b = beats.add_beat(tmp_path, nid, vol, {"goal": "乙"})["id"]
    card_id = beats.compose_card(tmp_path, nid, vol, [a, b])
    cardplan.reject_card(tmp_path, nid, card_id, volume=vol)
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:  # 还原成旧库的样子：卡已拒绝，节拍还指着它，卡上没有记录
        conn.execute(text("UPDATE cards SET released_beats = '[]' WHERE id = :c"), {"c": card_id})
        conn.execute(text("UPDATE beats SET card_id = :c"), {"c": card_id})
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_card_released_beats) + 1}"))
    db.ensure_schema(engine)
    with db.session(tmp_path, nid) as s:
        assert [s.get(Beat, x).card_id for x in (a, b)] == [None, None]
        assert s.get(Card, card_id).released_beats == [a, b]
    cardplan.restore_rejected(tmp_path, nid, card_id, volume=vol)
    assert [x["card"]["id"] for x in beats.list_beats(tmp_path, nid, vol)] == [card_id, card_id]


def _downgrade_before_tension_and_ledger(engine) -> None:
    """还原成加张力分和信息账本之前的旧库：没有 tension 列，没有 facts、knowings 两张表。"""
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE knowings"))
        conn.execute(text("DROP TABLE facts"))
        conn.execute(text("ALTER TABLE chapters DROP COLUMN tension"))
        conn.execute(text(f"UPDATE schema_info SET version = {db._UPGRADES.index(db._add_tension_and_ledger) + 1}"))


def test_tension_and_ledger_are_added_to_old_databases_and_the_upgrade_is_idempotent(tmp_path, nid):
    vol = plan.first_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, fake_id("abc"), volume=vol, task="旧章")["id"]
    engine = unarmed_engine(tmp_path, nid)
    _downgrade_before_tension_and_ledger(engine)
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert "tension" in {c["name"] for c in inspect(conn).get_columns("chapters")}
        assert {"facts", "knowings"} <= set(inspect(conn).get_table_names())
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert conn.scalar(text("SELECT tension FROM chapters WHERE id = :c"), {"c": chapter}) == 0


def test_ledger_tables_are_registered_for_ids_and_have_the_expected_columns(tmp_path, nid):
    from novel_platform.storage.models import Fact, Knowing

    assert Fact in ids._MODELS and Knowing in ids._MODELS
    assert [c.name for c in Fact.__table__.columns] == ["id", "text", "created"]
    assert [c.name for c in Knowing.__table__.columns] == ["id", "fact_id", "who", "chapter_id", "done"]


def test_pitch_step_column_is_added_to_old_databases_as_empty_and_the_upgrade_is_idempotent(tmp_path, nid):
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE books DROP COLUMN pitch_step"))
        conn.execute(text("UPDATE schema_info SET version = 20"))
    db.ensure_schema(engine)
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT pitch_step FROM books")) == ""
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
