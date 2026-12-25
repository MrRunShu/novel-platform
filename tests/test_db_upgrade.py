"""storage/db.py 的升级框架：版本怎么对、升级前备份、整次升级一个事务、外键查过才提交、同时打开只升一次。

真的升级步后面接上假升级步来测（_add_steps），旧书用 builders.book_v27 造。每个真的升级步搬了什么，在文件末尾测。
"""

import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import builders
import pytest
import this_copy
from conftest import GUIDE
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import BookVersionError
from novel_platform.service import Service
from novel_platform.storage import (
    booktext,
    cardstore,
    chapterstore,
    chat_sessions,
    db,
    novels,
    shelf,
    timeline,
    turns,
    upgrades,
    volumestore,
)

REAL_STEPS = list(upgrades.STEPS)
LATEST = 27 + len(REAL_STEPS)


def _add_steps(monkeypatch, *steps) -> None:
    """在真的升级步后面接上这几个假的：模型对应的是真的那几步跑完之后的结构，少了它们存储函数读不了书。"""
    monkeypatch.setattr(upgrades, "STEPS", [*REAL_STEPS, *steps])


def _path(root, nid) -> Path:
    return Path(root) / nid / "book.db"


def _sql(path, statement):
    """直接用 sqlite3 查一句，不经过被测的代码。"""
    conn = sqlite3.connect(path)
    try:
        return conn.execute(statement).fetchall()
    finally:
        conn.close()


def _counts(path) -> tuple[int, int, int]:
    """(卷数, 卡数, 章数)。"""
    return tuple(_sql(path, f"SELECT count(*) FROM {table}")[0][0] for table in ("volumes", "cards", "chapters"))


def _set_version(root, nid, version) -> None:
    conn = sqlite3.connect(_path(root, nid))
    conn.execute("UPDATE schema_info SET version = ?", (version,))
    conn.commit()
    conn.close()


def _backups(root, nid) -> list[str]:
    return sorted(p.name for p in (Path(root) / nid).glob("book.v*"))


def _rebuild_cards(conn) -> None:
    """假升级步：重建 cards（建新表、搬数据、删旧表、改名）。
    chapters 靠外键级联挂在 cards 下面，所以这一步最能看出外键有没有关好。"""
    (ddl,) = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'cards'").fetchone()
    # 表改过名以后，库里记的建表语句会给表名加上引号
    ddl = re.sub(r'CREATE TABLE "?cards"?', "CREATE TABLE cards_new", ddl, count=1)
    ddl = ddl.replace("volume_id TEXT NOT NULL", "volume_id TEXT")
    conn.execute(ddl)
    columns = ", ".join(f'"{row[1]}"' for row in conn.execute("PRAGMA table_info(cards)"))
    conn.execute(f"INSERT INTO cards_new ({columns}) SELECT {columns} FROM cards")
    conn.execute("DROP TABLE cards")
    conn.execute("ALTER TABLE cards_new RENAME TO cards")
    conn.execute("CREATE INDEX ix_cards_volume_position ON cards (volume_id, position)")


def _boom(conn) -> None:
    raise RuntimeError("假升级步出错")


@pytest.fixture(params=[False, True], ids=["made-at-27", "upgraded-to-27"])
def old(tmp_path, request):
    """一本 27 版的旧书：2 卷 3 卡 5 章。两种结构各跑一遍：27 版时新建的，和从更早的版本升上来的。"""
    return builders.book_v27(tmp_path, volumes=2, cards=3, chapters=5, upgraded=request.param)


# ---- 新库、版本号 ----


def test_new_book_has_the_latest_version_and_grows_with_each_upgrade_step(tmp_path, monkeypatch):
    first = builders.book(tmp_path)
    assert _sql(_path(tmp_path, first), "SELECT version FROM schema_info") == [(LATEST,)]
    assert _backups(tmp_path, first) == []
    ran = []
    _add_steps(monkeypatch, ran.append, ran.append)
    second = builders.book(tmp_path)
    assert _sql(_path(tmp_path, second), "SELECT version FROM schema_info") == [(LATEST + 2,)]
    assert ran == []  # 新库按模型直接建，不跑升级步


def _shape(path) -> dict:
    """每张表的列、外键和索引；列和外键按名字排，不看先后。默认值不比：老书后加的列带默认值，模型不一定有。"""
    out = {}
    for (table,) in _sql(path, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
        columns = {
            (name, kind, notnull, pk) for _, name, kind, notnull, _, pk in _sql(path, f"PRAGMA table_info({table})")
        }
        links = {(r[2], r[3], r[4], r[6]) for r in _sql(path, f"PRAGMA foreign_key_list({table})")}
        indexes = {
            (name, unique, tuple(c for _, _, c in _sql(path, f"PRAGMA index_info('{name}')")))
            for _, name, unique, *_ in _sql(path, f"PRAGMA index_list({table})")
        }
        out[table] = (columns, links, {i for i in indexes if not i[0].startswith("sqlite_")})
    return out


def test_an_upgraded_book_has_the_same_tables_columns_and_indexes_as_a_new_one(tmp_path, old):
    volumestore.list_volumes(tmp_path, old)
    new = _shape(_path(tmp_path, builders.book(tmp_path)))
    new.pop("jobs")  # 这张表只加在模型里：旧书不搬进新版（用户 2026-12-25 定），没有给它写升级步
    assert _shape(_path(tmp_path, old)) == new


def test_an_up_to_date_book_opens_without_upgrade_or_backup(tmp_path, old, monkeypatch):
    volumestore.list_volumes(tmp_path, old)  # 升到最新
    db.dispose(tmp_path, old)
    (Path(tmp_path) / old / "book.v27.db").unlink()
    ran = []
    monkeypatch.setattr(upgrades, "STEPS", [ran.append for _ in REAL_STEPS])
    assert len(volumestore.list_volumes(tmp_path, old)) == 2
    assert chapterstore.read_chapter(tmp_path, old, "chap00000004")["body"] == "第 4 章的正文。"
    assert ran == []
    assert _backups(tmp_path, old) == []


# ---- B1：升级不丢章 ----


def test_rebuilding_cards_with_foreign_keys_on_would_delete_every_chapter(tmp_path, old):
    """对照：同一个假升级步放在开着外键的连接上跑，章被级联删光。升级框架要挡的就是这个。"""
    conn = sqlite3.connect(_path(tmp_path, old), isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN")
    _rebuild_cards(conn)
    assert conn.execute("SELECT count(*) FROM chapters").fetchone() == (0,)
    conn.execute("ROLLBACK")
    conn.close()


def test_upgrade_that_rebuilds_cards_keeps_every_volume_card_and_chapter(tmp_path, old, monkeypatch):
    foreign_keys_during_upgrade = []

    def rebuild(conn):
        foreign_keys_during_upgrade.append(conn.execute("PRAGMA foreign_keys").fetchone()[0])
        _rebuild_cards(conn)

    _add_steps(monkeypatch, rebuild)

    assert len(volumestore.list_volumes(tmp_path, old)) == 2  # 第一次打开：升级

    path = _path(tmp_path, old)
    assert foreign_keys_during_upgrade == [0]
    assert _sql(path, "SELECT version FROM schema_info") == [(LATEST + 1,)]
    assert _counts(path) == (2, 3, 5)
    assert _sql(path, "SELECT \"notnull\" FROM pragma_table_info('cards') WHERE name = 'volume_id'") == [(0,)]
    for number in range(1, 6):
        chapter = chapterstore.read_chapter(tmp_path, old, f"chap{number:08d}")
        assert chapterstore.chapter_text(chapter["title"], chapter["body"]) == builders.v27_chapter_text(number)
    for number in range(1, 4):
        body = _sql(path, f"SELECT body FROM cards WHERE id = 'card{number:08d}'")
        assert body == [(f"# 第 {number} 张卡\n卡纲",)]
    with db.session(tmp_path, old) as s:  # 升级完，平时用的连接照旧开着外键
        assert s.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert s.connection().exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_leaves_a_backup_of_the_old_version_that_opens_on_its_own(tmp_path, old, monkeypatch):
    _add_steps(monkeypatch, _rebuild_cards)
    volumestore.list_volumes(tmp_path, old)

    assert _backups(tmp_path, old) == ["book.v27.db"]
    backup = Path(tmp_path) / old / "book.v27.db"
    assert _sql(backup, "PRAGMA integrity_check") == [("ok",)]
    assert _sql(backup, "SELECT version FROM schema_info") == [(27,)]
    assert _counts(backup) == (2, 3, 5)
    assert _sql(backup, "SELECT \"notnull\" FROM pragma_table_info('cards') WHERE name = 'volume_id'") == [(1,)]


def test_backup_contains_writes_that_are_still_only_in_the_wal_file(tmp_path, old, monkeypatch):
    """库是 WAL 模式：有别的连接开着时，最近的写入只在 book.db-wal 里，直接复制 book.db 会漏掉。"""
    path = _path(tmp_path, old)
    holder = sqlite3.connect(path)  # 一直开着：别的连接关掉时不会把 -wal 并回主文件
    holder.execute("SELECT count(*) FROM books").fetchall()
    late = "card99999999"
    writer = sqlite3.connect(path)
    writer.execute(
        "INSERT INTO cards (id, volume_id, position, slot, status, source, created, body, updated_at)"
        " VALUES (?, 'vol000000001', 9, '', '', 'self', '', '# 刚写的', '')",
        (late,),
    )
    writer.commit()
    writer.close()
    assert path.with_name("book.db-wal").stat().st_size > 0
    _add_steps(monkeypatch, _rebuild_cards)

    volumestore.list_volumes(tmp_path, old)

    backup = path.with_name("book.v27.db")
    assert _sql(backup, f"SELECT count(*) FROM cards WHERE id = '{late}'") == [(1,)]
    holder.close()


def test_an_existing_backup_is_never_overwritten(tmp_path, old, monkeypatch):
    earlier = Path(tmp_path) / old / "book.v27.db"
    earlier.write_bytes(b"an earlier backup")
    _add_steps(monkeypatch, _rebuild_cards)

    volumestore.list_volumes(tmp_path, old)

    assert earlier.read_bytes() == b"an earlier backup"
    assert _backups(tmp_path, old) == ["book.v27.2.db", "book.v27.db"]
    assert _counts(earlier.with_name("book.v27.2.db")) == (2, 3, 5)


def test_upgrade_runs_only_the_steps_the_book_has_not_had(tmp_path, old, monkeypatch):
    ran = []
    _add_steps(monkeypatch, lambda conn: ran.append("first"))
    volumestore.list_volumes(tmp_path, old)
    db.dispose(tmp_path, old)
    _add_steps(monkeypatch, lambda conn: ran.append("first"), lambda conn: ran.append("second"))
    volumestore.list_volumes(tmp_path, old)
    db.dispose(tmp_path, old)
    volumestore.list_volumes(tmp_path, old)

    assert ran == ["first", "second"]
    assert _sql(_path(tmp_path, old), "SELECT version FROM schema_info") == [(LATEST + 2,)]
    assert _backups(tmp_path, old) == ["book.v27.db", f"book.v{LATEST + 1}.db"]


# ---- 失败：整个退回，原书不变 ----


def _snapshot(path):
    return _sql(path, "SELECT type, name, sql FROM sqlite_master ORDER BY name"), _counts(path)


def test_a_failing_step_rolls_everything_back_and_the_book_opens_again_later(tmp_path, old, monkeypatch):
    path = _path(tmp_path, old)
    before = _snapshot(path)
    _add_steps(monkeypatch, _rebuild_cards, _boom)

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        volumestore.list_volumes(tmp_path, old)

    assert "假升级步出错" in str(failure.value.__cause__)
    assert _snapshot(path) == before  # 第一步重建过的 cards 也退回去了
    assert _sql(path, "SELECT version FROM schema_info") == [(27,)]
    assert _backups(tmp_path, old) == []  # 书没动，不留备份：否则每打开一次多一份
    assert str(path) not in db._engines

    _add_steps(monkeypatch, _rebuild_cards)  # 升级步修好以后，同一本书照常升级
    assert len(volumestore.list_volumes(tmp_path, old)) == 2
    assert _counts(path) == (2, 3, 5)


_ORPHAN = (
    "INSERT INTO chapters (id, card_id, position, status, source, created)"
    " VALUES ('{id}', 'nosuchcard00', 1, 'done', 'self', '')"
)


def _unchanged_at_27(tmp_path, old) -> None:
    path = _path(tmp_path, old)
    assert _counts(path) == (2, 3, 5)
    assert _sql(path, "SELECT version FROM schema_info") == [(27,)]
    assert _sql(path, "SELECT count(*) FROM sqlite_master WHERE name IN ('cards_new', 'filler')") == [(0,)]
    assert str(path) not in db._engines


def test_upgrade_is_refused_when_it_adds_a_dangling_foreign_key(tmp_path, old, monkeypatch):
    _add_steps(monkeypatch, lambda conn: conn.execute(_ORPHAN.format(id="chap99999999")))

    with pytest.raises(BookVersionError, match="检查外键时出错.*chapters 指向 cards 的 1 行.*书没有被改动"):
        volumestore.list_volumes(tmp_path, old)

    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_a_book_that_already_had_a_dangling_foreign_key_still_upgrades(tmp_path, old, monkeypatch):
    conn = sqlite3.connect(_path(tmp_path, old))  # 这样的连接默认不查外键
    conn.execute(_ORPHAN.format(id="chap99999999"))
    conn.commit()
    conn.close()
    _add_steps(monkeypatch, _rebuild_cards)

    assert len(volumestore.list_volumes(tmp_path, old)) == 2

    path = _path(tmp_path, old)
    assert _sql(path, "SELECT version FROM schema_info") == [(LATEST + 1,)]
    assert _counts(path) == (2, 3, 6)  # 原有的悬空行原样留着，不替用户删


def test_a_book_with_an_old_dangling_row_is_refused_when_the_upgrade_adds_another(tmp_path, old, monkeypatch):
    conn = sqlite3.connect(_path(tmp_path, old))
    conn.execute(_ORPHAN.format(id="chap99999999"))
    conn.commit()
    conn.close()
    _add_steps(monkeypatch, lambda conn: conn.execute(_ORPHAN.format(id="chap99999998")))

    with pytest.raises(BookVersionError, match="chapters 指向 cards 的 2 行"):
        volumestore.list_volumes(tmp_path, old)

    assert _counts(_path(tmp_path, old)) == (2, 3, 6)


@pytest.mark.parametrize("statement", ["COMMIT", "ROLLBACK", "END"], ids=["commit", "rollback", "end"])
def test_a_step_cannot_end_the_transaction_itself(tmp_path, old, monkeypatch, statement):
    def step(conn):
        _rebuild_cards(conn)
        conn.execute(statement)

    _add_steps(monkeypatch, step)

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        volumestore.list_volumes(tmp_path, old)

    assert "not authorized" in str(failure.value.__cause__)
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_a_step_cannot_use_executescript_because_it_commits_first(tmp_path, old, monkeypatch):
    def step(conn):
        _rebuild_cards(conn)
        conn.executescript("ALTER TABLE books ADD COLUMN half TEXT;")

    _add_steps(monkeypatch, step)

    with pytest.raises(BookVersionError, match="书没有被改动"):
        volumestore.list_volumes(tmp_path, old)

    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_running_out_of_disk_space_during_a_step_leaves_the_book_as_it_was(tmp_path, old, monkeypatch):
    """真的让 SQLite 报「磁盘满」：把库能长到的页数卡在现在的大小，再往里塞 5MB。"""

    def fill(conn):
        _rebuild_cards(conn)
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        conn.execute(f"PRAGMA max_page_count = {pages}")
        conn.execute("CREATE TABLE filler (x)")
        conn.execute("INSERT INTO filler VALUES (zeroblob(5000000))")

    _add_steps(monkeypatch, fill)

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        volumestore.list_volumes(tmp_path, old)

    assert "full" in str(failure.value.__cause__)
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []

    _add_steps(monkeypatch, _rebuild_cards)  # 腾出地方以后照常升级
    assert len(volumestore.list_volumes(tmp_path, old)) == 2


def test_an_error_after_sqlite_rolled_back_by_itself_is_still_reported_as_unchanged(tmp_path, old, monkeypatch):
    """磁盘满、读写出错时 SQLite 可能自己把整个事务退掉。这里仿出那个状态：出错时已经不在事务里。"""

    def step(conn):
        _rebuild_cards(conn)
        conn.set_authorizer(lambda *details: sqlite3.SQLITE_OK)  # 仿 SQLite 自己退：正常的升级步做不到
        conn.execute("ROLLBACK")
        raise sqlite3.OperationalError("database or disk is full")

    _add_steps(monkeypatch, step)

    with pytest.raises(BookVersionError, match="database or disk is full。书没有被改动"):
        volumestore.list_volumes(tmp_path, old)

    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_failing_to_write_the_backup_stops_the_upgrade_before_any_step_runs(tmp_path, old, monkeypatch):
    ran = []
    _add_steps(monkeypatch, ran.append)
    in_the_way = Path(tmp_path) / old / "book.v27.db.part"
    in_the_way.mkdir()  # 备份先写到这个名字：是个文件夹，写不进去
    (in_the_way / "x").write_text("x", encoding="utf-8")

    with pytest.raises(BookVersionError, match="存备份时出错.*书没有被改动") as failure:
        volumestore.list_volumes(tmp_path, old)

    assert isinstance(failure.value.__cause__, (OSError, sqlite3.Error))
    assert ran == []
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == ["book.v27.db.part"]  # 挡路的东西原样在，没有多出备份


def test_a_backup_that_cannot_be_deleted_does_not_hide_the_real_error(tmp_path, old, monkeypatch, caplog):
    _add_steps(monkeypatch, _boom)
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == "book.v27.db":
            raise PermissionError("备份被别的程序占着")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    with pytest.raises(BookVersionError, match="假升级步出错。书没有被改动"):
        volumestore.list_volumes(tmp_path, old)

    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert "没用的备份删不掉" in caplog.text
    _unchanged_at_27(tmp_path, old)


class _CommitFails:
    """包住升级用的连接：COMMIT 这一句报错，别的照常。sqlite3 的连接是 C 写的，方法换不掉，只能包一层。"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        if sql == "COMMIT":
            raise sqlite3.OperationalError("disk I/O error")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_the_backup_is_kept_when_the_final_commit_itself_fails(tmp_path, old, monkeypatch):
    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        upgrading = "isolation_level" in kwargs and not kwargs.get("uri")  # 只有升级的连接这样开
        return _CommitFails(conn) if upgrading else conn

    monkeypatch.setattr(db.sqlite3, "connect", connect)
    _add_steps(monkeypatch, _rebuild_cards)

    with pytest.raises(BookVersionError, match=r"最后保存时出错：disk I/O error.*book\.v27\.db"):
        volumestore.list_volumes(tmp_path, old)

    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert _counts(Path(tmp_path) / old / "book.v27.db") == (2, 3, 5)
    assert str(_path(tmp_path, old)) not in db._engines


# ---- 升级完，AI 的改动照常记得下、退得回 ----


def test_changes_made_by_ai_after_an_upgrade_are_logged_and_can_be_rewound(tmp_path, old, monkeypatch):
    """记改动的触发器是按表装在连接上的；cards 在升级里被整张重建过，装的时机错了就记不到。"""
    _add_steps(monkeypatch, _rebuild_cards)
    card = "card00000001"
    cardstore.card_volume(tmp_path, old, card)  # 第一次打开：升级

    with turns.during(old, "s", "t1"):
        cardstore.write_card(tmp_path, old, card, "# AI 改的\n新卡纲")
    assert cardstore.read_card(tmp_path, old, card)["body"] == "# AI 改的\n新卡纲"

    assert turns.rewind(tmp_path, old, ["t1"]) == []
    assert cardstore.read_card(tmp_path, old, card)["body"] == "# 第 1 张卡\n卡纲"


# ---- B2：版本对不上的书 ----


def test_a_book_older_than_27_is_refused_with_a_clear_message_and_not_touched(tmp_path, old, monkeypatch):
    _set_version(tmp_path, old, 22)
    path = _path(tmp_path, old)
    before = path.read_bytes()
    _add_steps(monkeypatch, _rebuild_cards)  # 有待跑的升级步也不许碰它

    for _ in range(2):
        with pytest.raises(BookVersionError, match="版本太旧.*要先用旧版软件打开一次"):
            volumestore.list_volumes(tmp_path, old)

    assert path.read_bytes() == before
    assert _backups(tmp_path, old) == []
    assert str(path) not in db._engines


def test_a_book_from_newer_software_is_refused_and_not_touched(tmp_path, old):
    _set_version(tmp_path, old, LATEST + 1)
    before = _path(tmp_path, old).read_bytes()

    with pytest.raises(BookVersionError, match=f"更新的软件.*第 {LATEST + 1} 版"):
        volumestore.list_volumes(tmp_path, old)

    assert _path(tmp_path, old).read_bytes() == before


def test_a_book_without_a_version_number_is_refused_not_rebuilt_as_new(tmp_path, old):
    conn = sqlite3.connect(_path(tmp_path, old))
    conn.execute("DELETE FROM schema_info")
    conn.commit()
    conn.close()
    before = _path(tmp_path, old).read_bytes()

    with pytest.raises(BookVersionError, match="没有记版本号"):
        volumestore.list_volumes(tmp_path, old)

    assert _path(tmp_path, old).read_bytes() == before
    assert _backups(tmp_path, old) == []


def test_bookshelf_lists_the_other_books_when_one_is_too_old(tmp_path, caplog):
    svc = Service(tmp_path, lambda: None, GUIDE)
    client = TestClient(create_app(svc))
    good = svc.create_novel("新书")
    current = builders.book_v27(tmp_path)
    too_old = builders.book_v27(tmp_path)
    _set_version(tmp_path, too_old, 22)

    assert {n["novel_id"] for n in novels.list_all(tmp_path)} == {good, current}
    assert too_old in caplog.text and "版本太旧" in caplog.text  # 跳过了哪本、为什么，日志里查得到
    shelf = client.get("/api/novels")
    assert shelf.status_code == 200
    assert {b["novel_id"] for b in shelf.json()} == {good, current}

    opened = client.get(f"/api/novels/{too_old}/volumes")
    assert opened.status_code == 409
    assert "版本太旧" in opened.json()["detail"]


# ---- 同时第一次打开同一本书：只升一次 ----


def test_two_threads_opening_the_same_old_book_upgrade_it_once(tmp_path, old, monkeypatch):
    ran, results = [], []

    def slow(conn):
        ran.append(1)
        time.sleep(0.2)
        _rebuild_cards(conn)

    _add_steps(monkeypatch, slow)
    start = threading.Barrier(2)

    def open_book():
        start.wait()
        results.append(len(volumestore.list_volumes(tmp_path, old)))

    threads = [threading.Thread(target=open_book) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results == [2, 2]
    assert ran == [1]
    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert _counts(_path(tmp_path, old)) == (2, 3, 5)


# 子进程：装一个慢的假升级步，等父进程喊开始，再第一次打开这本书。这一步跑两遍会报「列已存在」
_OPEN_IN_ANOTHER_PROCESS = """
import sys, time
from pathlib import Path
from novel_platform.storage import upgrades, volumestore

def slow(conn):
    time.sleep(0.5)
    conn.execute("ALTER TABLE books ADD COLUMN added_once TEXT")

upgrades.STEPS.append(slow)
print("ready", flush=True)
sys.stdin.readline()
print(len(volumestore.list_volumes(Path(sys.argv[1]), sys.argv[2])), flush=True)
"""


def test_two_processes_opening_the_same_old_book_upgrade_it_once(tmp_path, old, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(this_copy.SRC))  # 子进程不经过 pytest，要自己指到这一份代码
    children = [
        subprocess.Popen(
            [sys.executable, "-c", _OPEN_IN_ANOTHER_PROCESS, str(tmp_path), old],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    try:
        for child in children:
            assert child.stdout.readline().strip() == "ready", child.stderr.read()
        for child in children:  # 两个都导入完了再一起放行
            child.stdin.write("\n")
            child.stdin.flush()
        finished = [child.communicate(timeout=60) for child in children]
    finally:
        for child in children:
            child.kill()

    assert [(child.returncode, out.strip()) for child, (out, _) in zip(children, finished)] == [(0, "2"), (0, "2")], [
        err for _, err in finished
    ]
    path = _path(tmp_path, old)
    assert _sql(path, "SELECT version FROM schema_info") == [(LATEST + 1,)]
    assert _sql(path, "SELECT count(*) FROM pragma_table_info('books') WHERE name = 'added_once'") == [(1,)]
    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert _counts(path) == (2, 3, 5)


# ---- 27 → 28：去掉作废的功能留下的表和列 ----


def _fill(root, nid, *statements) -> None:
    conn = sqlite3.connect(_path(root, nid))
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    conn.close()


def _beat(number: int, volume: str, position: int, **fields) -> str:
    row = {"id": f"beat{number:08d}", "volume_id": volume, "position": position, "created": "2026-12-01", **fields}
    values = ", ".join(repr(v).replace("\\n", "' || char(10) || '") for v in row.values())
    return f"INSERT INTO beats ({', '.join(row)}) VALUES ({values})"


V1, V2 = "vol000000001", "vol000000002"


def test_beats_become_numbered_lines_at_the_end_of_their_volume_outline(tmp_path, old):
    _fill(
        tmp_path,
        old,
        f"UPDATE volumes SET outline = '## 这一卷讲什么' || char(10) || char(10) || '进山找人。' || char(10) WHERE id = '{V1}'",
        "INSERT INTO lines (id, name, role, serial, state, created) VALUES ('line00000001', '求生', '', 1, '', '')",
        "INSERT INTO seeds (id, what, created) VALUES ('seed00000001', '墙上的猎枪', '')",
        _beat(1, V1, 2, goal="找到入口", who="林默", place="后山", conflict="大雾", outcome="迷路", change="开始怕"),
        _beat(2, V1, 1, goal="出发", plant="半张地图", why="开场", note="第一段\n第二段", line_id="line00000001"),
        _beat(3, V1, 3, goal="AI 提的，没采纳", state="pending"),
        _beat(5, V1, 4, goal="", who="老周", close_seed_id="seed00000001", card_id="card00000001"),
        _beat(4, V2, 1, goal="回村"),
    )

    assert volumestore.read_outline(tmp_path, old, V1) == (
        "## 这一卷讲什么\n\n进山找人。\n\n## 旧的节拍表\n\n"
        "1. 出发；埋下：半张地图；理由：开场；备注：第一段\n   第二段；线：求生\n"
        "2. 找到入口；谁：林默；地点：后山；冲突：大雾；结果：迷路；主角变化：开始怕\n"
        "3. 谁：老周；收伏笔：墙上的猎枪；故事卡：第 1 张卡\n"
    )
    assert volumestore.read_outline(tmp_path, old, V2) == "## 旧的节拍表\n\n1. 回村\n"  # 原来没有卷纲


def test_a_volume_without_beats_of_the_author_keeps_its_outline_unchanged(tmp_path, old):
    _fill(
        tmp_path,
        old,
        f"UPDATE volumes SET outline = '  原样  ' WHERE id = '{V1}'",
        _beat(1, V1, 1, goal="AI 提的，没采纳", state="pending"),
    )
    assert volumestore.read_outline(tmp_path, old, V1) == "  原样  "


def test_the_log_of_ai_changes_is_emptied_because_its_rows_no_longer_fit(tmp_path, old):
    conn = sqlite3.connect(_path(tmp_path, old))
    conn.execute("INSERT INTO turn_log (turn_id, session_id, tbl, op, key) VALUES ('t1', 's', 'cards', 'd', '{}')")
    conn.commit()
    conn.close()
    assert turns.rewind(tmp_path, old, ["t1"]) == []
    assert _sql(_path(tmp_path, old), "SELECT count(*) FROM turn_log") == [(0,)]


def test_a_deduce_conversation_becomes_an_ordinary_one_with_every_message_kept(tmp_path, old):
    rows = [{"type": "user", "uuid": "u1", "parentUuid": None, "content": "想清楚她的结局"}]
    path = Path(tmp_path) / old / "会话" / "sess00000001.jsonl"
    path.parent.mkdir()
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    before = path.read_bytes()
    _fill(
        tmp_path,
        old,
        "INSERT INTO chat_sessions (id, title, deduce, started_on, created, last_used)"
        " VALUES ('sess00000001', '她的结局', 1, 'world', '2026-12-01', '2026-12-02')",
    )
    assert chat_sessions.list_sessions(tmp_path, old) == [
        {
            "id": "sess00000001",
            "title": "她的结局",
            "started_on": "world",
            "created": "2026-12-01",
            "last_used": "2026-12-02",
        }
    ]
    assert path.read_bytes() == before


def test_a_card_that_was_merged_still_shows_its_chapters_in_the_book(tmp_path, old):
    _fill(tmp_path, old, "UPDATE cards SET status = '已并入正文', was_merged = 1 WHERE id = 'card00000001'")
    book = booktext.read_book(tmp_path, old)
    chapters = [x["body"] for group in book["groups"] for x in group["items"]]
    assert sorted(chapters) == [f"第 {n} 章的正文。" for n in range(1, 6)]  # 并没并入过都读得到


# ---- 28 → 29：故事卡可以不属于任何卷 ----


def _card_places(path) -> list[tuple]:
    return _sql(path, "SELECT id, volume_id, position FROM cards ORDER BY id")


def test_cards_stay_in_their_volumes_and_every_chapter_is_kept_when_the_volume_becomes_optional(tmp_path, old):
    path = _path(tmp_path, old)
    places = _card_places(path)

    order = timeline.chapter_numbers(tmp_path, old)  # 第一次打开：升级

    assert _counts(path) == (2, 3, 5)
    assert _card_places(path) == places
    for number in range(1, 6):
        chapter = chapterstore.read_chapter(tmp_path, old, f"chap{number:08d}")
        assert chapterstore.chapter_text(chapter["title"], chapter["body"]) == builders.v27_chapter_text(number)
    # 全书章的先后和升级前一样：第 1 卷的卡 1（章 1、4）、卡 3（章 3），第 2 卷的卡 2（章 2、5）
    assert order == {"chap00000001": 1, "chap00000004": 2, "chap00000003": 3, "chap00000002": 4, "chap00000005": 5}


def test_after_the_upgrade_chapters_still_point_at_cards_and_deleting_a_volume_no_longer_cascades(tmp_path, old):
    volumestore.list_volumes(tmp_path, old)
    path = _path(tmp_path, old)

    links = {row[3]: row[2] for row in _sql(path, "PRAGMA foreign_key_list(chapters)")}  # 列 -> 指向的表
    assert links["card_id"] == "cards"  # 没有跟着改名指到旧表上
    [link] = _sql(path, "PRAGMA foreign_key_list(cards)")
    assert (link[2], link[3], link[6]) == ("volumes", "volume_id", "RESTRICT")
    columns = {row[1]: row[3] for row in _sql(path, "PRAGMA table_info(cards)")}  # 列名 -> 是否 NOT NULL
    assert columns["volume_id"] == 0 and "slot" not in columns


def test_an_upgraded_book_takes_a_card_without_a_volume(tmp_path, old):
    loose = builders.card(tmp_path, old)
    chapter = builders.planned_chapter(tmp_path, old, loose)

    assert cardstore.read_card(tmp_path, old, loose)["volume_id"] is None
    assert [x["id"] for x in shelf.story_order(tmp_path, old)] == ["vol000000001", "vol000000002", loose]
    assert timeline.chapter_numbers(tmp_path, old)[chapter] == 6
    assert _sql(_path(tmp_path, old), "SELECT position FROM volumes ORDER BY position") == [(1,), (2,)]
    assert _sql(_path(tmp_path, old), f"SELECT position FROM cards WHERE id = '{loose}'") == [(3,)]


def _snapshot_row(table: str, row_id: str, place: tuple[int, int, int], **fields) -> str:
    row = {
        "id": row_id,
        "created": "2026-12-01",
        "vol_no": place[0],
        "card_no": place[1],
        "chap_no": place[2],
        **fields,
    }
    values = ", ".join("NULL" if v is None else repr(v) for v in row.values())
    return f"INSERT INTO {table} ({', '.join(row)}) VALUES ({values})"


def test_stored_volume_card_chapter_snapshots_become_one_book_chapter_number(tmp_path, old):
    """线记录和伏笔上存的 (卷号, 卡号, 章号) 换成「全书第几章」；没挂在章上的是 0。"""
    record = {"text": "原文", "note": ""}
    _fill(
        tmp_path,
        old,
        # 章还在：第 1 卷第 2 张卡第 1 章就是 chap00000003，全书第 3 章
        _snapshot_row("line_records", "rec000000001", (1, 2, 1), chapter_id="chap00000003", **record),
        # 章和卡都已经被删：只剩快照。第 2 卷第 1 张卡第 2 章，全书第 5 章
        _snapshot_row("line_records", "rec000000002", (2, 1, 2), chapter_id=None, card_id=None, **record),
        # 只挂在卡上，没有章号
        _snapshot_row("line_records", "rec000000003", (1, 1, 0), card_id="card00000001", **record),
        _snapshot_row("seeds", "seed00000001", (2, 1, 1), what="墙上的猎枪", planted=1),
        _snapshot_row("seeds", "seed00000002", (0, 0, 0), what="还没埋的"),
    )

    volumestore.list_volumes(tmp_path, old)

    path = _path(tmp_path, old)
    assert _sql(path, "SELECT id, book_chapter FROM line_records ORDER BY id") == [
        ("rec000000001", 3),
        ("rec000000002", 5),
        ("rec000000003", 0),
    ]
    assert _sql(path, "SELECT id, book_chapter FROM seeds ORDER BY id") == [("seed00000001", 4), ("seed00000002", 0)]
    for table in ("line_records", "seeds"):
        columns = {row[1] for row in _sql(path, f"PRAGMA table_info({table})")}
        assert not columns & {"vol_no", "card_no", "chap_no"}


def test_the_unread_last_page_column_is_dropped(tmp_path, old):
    _fill(tmp_path, old, """UPDATE books SET last_position = '{"route": "#/n/x", "label": "总览"}'""")
    volumestore.list_volumes(tmp_path, old)
    assert "last_position" not in {row[1] for row in _sql(_path(tmp_path, old), "PRAGMA table_info(books)")}
