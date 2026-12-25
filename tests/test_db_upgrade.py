"""storage/db.py 的升级框架：版本怎么对、升级前备份、整次升级一个事务、外键查过才提交、同时打开只升一次。

升级步列表现在是空的，所以这里往 db._UPGRADES 里注入假升级步来测。旧书用 builders.book_v27 造。
"""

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
from novel_platform.storage import db, novels, plan, turns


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
    """假升级步：重建 cards，把 volume_id 改成可空。SQLite 去不掉 NOT NULL，只能建新表、搬数据、删旧表、改名；
    chapters 靠外键级联挂在 cards 下面，所以这一步最能看出外键有没有关好。"""
    (ddl,) = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'cards'").fetchone()
    ddl = ddl.replace("CREATE TABLE cards", "CREATE TABLE cards_new").replace(
        "volume_id TEXT NOT NULL", "volume_id TEXT"
    )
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


def test_new_book_is_version_27_and_grows_with_each_upgrade_step(tmp_path, monkeypatch):
    first = builders.book(tmp_path)
    assert _sql(_path(tmp_path, first), "SELECT version FROM schema_info") == [(27,)]
    assert _backups(tmp_path, first) == []
    ran = []
    monkeypatch.setattr(db, "_UPGRADES", [ran.append, ran.append])
    second = builders.book(tmp_path)
    assert _sql(_path(tmp_path, second), "SELECT version FROM schema_info") == [(29,)]
    assert ran == []  # 新库按模型直接建，不跑升级步


def test_new_book_has_exactly_the_tables_and_indexes_of_the_frozen_v27_schema(tmp_path):
    """模型和固定的 27 版建表语句对得上。以后哪一批改了模型，就要同时加升级步，并把这条测试换成「升级后和新库一致」。"""
    old = builders.book_v27(tmp_path)
    fresh = builders.book(tmp_path)
    db.dispose(tmp_path, fresh)
    shape = "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
    assert _sql(_path(tmp_path, fresh), shape) == _sql(_path(tmp_path, old), shape)


def test_a_27_book_made_from_the_frozen_schema_opens_without_upgrade_or_backup(tmp_path, old):
    assert len(plan.list_volumes(tmp_path, old)) == 2
    assert plan.read_chapter(tmp_path, old, "chap00000004")["body"] == "第 4 章的正文。"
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

    monkeypatch.setattr(db, "_UPGRADES", [rebuild])

    assert len(plan.list_volumes(tmp_path, old)) == 2  # 第一次打开：升级

    path = _path(tmp_path, old)
    assert foreign_keys_during_upgrade == [0]
    assert _sql(path, "SELECT version FROM schema_info") == [(28,)]
    assert _counts(path) == (2, 3, 5)
    assert _sql(path, "SELECT \"notnull\" FROM pragma_table_info('cards') WHERE name = 'volume_id'") == [(0,)]
    for number in range(1, 6):
        chapter = plan.read_chapter(tmp_path, old, f"chap{number:08d}")
        assert plan.chapter_text(chapter["title"], chapter["body"]) == builders.v27_chapter_text(number)
    for number in range(1, 4):
        body = _sql(path, f"SELECT body FROM cards WHERE id = 'card{number:08d}'")
        assert body == [(f"# 第 {number} 张卡\n卡纲",)]
    with db.session(tmp_path, old) as s:  # 升级完，平时用的连接照旧开着外键
        assert s.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert s.connection().exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_leaves_a_backup_of_the_old_version_that_opens_on_its_own(tmp_path, old, monkeypatch):
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])
    plan.list_volumes(tmp_path, old)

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
    late = builders.card(tmp_path, old)
    db.dispose(tmp_path, old)
    assert path.with_name("book.db-wal").stat().st_size > 0
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])

    plan.list_volumes(tmp_path, old)

    backup = path.with_name("book.v27.db")
    assert _sql(backup, f"SELECT count(*) FROM cards WHERE id = '{late}'") == [(1,)]
    holder.close()


def test_an_existing_backup_is_never_overwritten(tmp_path, old, monkeypatch):
    earlier = Path(tmp_path) / old / "book.v27.db"
    earlier.write_bytes(b"an earlier backup")
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])

    plan.list_volumes(tmp_path, old)

    assert earlier.read_bytes() == b"an earlier backup"
    assert _backups(tmp_path, old) == ["book.v27.2.db", "book.v27.db"]
    assert _counts(earlier.with_name("book.v27.2.db")) == (2, 3, 5)


def test_upgrade_runs_only_the_steps_the_book_has_not_had(tmp_path, old, monkeypatch):
    ran = []
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: ran.append(28)])
    plan.list_volumes(tmp_path, old)
    db.dispose(tmp_path, old)
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: ran.append(28), lambda conn: ran.append(29)])
    plan.list_volumes(tmp_path, old)
    db.dispose(tmp_path, old)
    plan.list_volumes(tmp_path, old)

    assert ran == [28, 29]
    assert _sql(_path(tmp_path, old), "SELECT version FROM schema_info") == [(29,)]
    assert _backups(tmp_path, old) == ["book.v27.db", "book.v28.db"]


# ---- 失败：整个退回，原书不变 ----


def _snapshot(path):
    return _sql(path, "SELECT type, name, sql FROM sqlite_master ORDER BY name"), _counts(path)


def test_a_failing_step_rolls_everything_back_and_the_book_opens_again_later(tmp_path, old, monkeypatch):
    path = _path(tmp_path, old)
    before = _snapshot(path)
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards, _boom])

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        plan.list_volumes(tmp_path, old)

    assert "假升级步出错" in str(failure.value.__cause__)
    assert _snapshot(path) == before  # 第一步重建过的 cards 也退回去了
    assert _sql(path, "SELECT version FROM schema_info") == [(27,)]
    assert _backups(tmp_path, old) == []  # 书没动，不留备份：否则每打开一次多一份
    assert str(path) not in db._engines

    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])  # 升级步修好以后，同一本书照常升级
    assert len(plan.list_volumes(tmp_path, old)) == 2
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
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: conn.execute(_ORPHAN.format(id="chap99999999"))])

    with pytest.raises(BookVersionError, match="检查外键时出错.*chapters 指向 cards 的 1 行.*书没有被改动"):
        plan.list_volumes(tmp_path, old)

    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_a_book_that_already_had_a_dangling_foreign_key_still_upgrades(tmp_path, old, monkeypatch):
    conn = sqlite3.connect(_path(tmp_path, old))  # 这样的连接默认不查外键
    conn.execute(_ORPHAN.format(id="chap99999999"))
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])

    assert len(plan.list_volumes(tmp_path, old)) == 2

    path = _path(tmp_path, old)
    assert _sql(path, "SELECT version FROM schema_info") == [(28,)]
    assert _counts(path) == (2, 3, 6)  # 原有的悬空行原样留着，不替用户删


def test_a_book_with_an_old_dangling_row_is_refused_when_the_upgrade_adds_another(tmp_path, old, monkeypatch):
    conn = sqlite3.connect(_path(tmp_path, old))
    conn.execute(_ORPHAN.format(id="chap99999999"))
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "_UPGRADES", [lambda conn: conn.execute(_ORPHAN.format(id="chap99999998"))])

    with pytest.raises(BookVersionError, match="chapters 指向 cards 的 2 行"):
        plan.list_volumes(tmp_path, old)

    assert _counts(_path(tmp_path, old)) == (2, 3, 6)


@pytest.mark.parametrize("statement", ["COMMIT", "ROLLBACK", "END"], ids=["commit", "rollback", "end"])
def test_a_step_cannot_end_the_transaction_itself(tmp_path, old, monkeypatch, statement):
    def step(conn):
        _rebuild_cards(conn)
        conn.execute(statement)

    monkeypatch.setattr(db, "_UPGRADES", [step])

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        plan.list_volumes(tmp_path, old)

    assert "not authorized" in str(failure.value.__cause__)
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_a_step_cannot_use_executescript_because_it_commits_first(tmp_path, old, monkeypatch):
    def step(conn):
        _rebuild_cards(conn)
        conn.executescript("ALTER TABLE books ADD COLUMN half TEXT;")

    monkeypatch.setattr(db, "_UPGRADES", [step])

    with pytest.raises(BookVersionError, match="书没有被改动"):
        plan.list_volumes(tmp_path, old)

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

    monkeypatch.setattr(db, "_UPGRADES", [fill])

    with pytest.raises(BookVersionError, match="书没有被改动") as failure:
        plan.list_volumes(tmp_path, old)

    assert "full" in str(failure.value.__cause__)
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []

    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])  # 腾出地方以后照常升级
    assert len(plan.list_volumes(tmp_path, old)) == 2


def test_an_error_after_sqlite_rolled_back_by_itself_is_still_reported_as_unchanged(tmp_path, old, monkeypatch):
    """磁盘满、读写出错时 SQLite 可能自己把整个事务退掉。这里仿出那个状态：出错时已经不在事务里。"""

    def step(conn):
        _rebuild_cards(conn)
        conn.set_authorizer(lambda *details: sqlite3.SQLITE_OK)  # 仿 SQLite 自己退：正常的升级步做不到
        conn.execute("ROLLBACK")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(db, "_UPGRADES", [step])

    with pytest.raises(BookVersionError, match="database or disk is full。书没有被改动"):
        plan.list_volumes(tmp_path, old)

    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == []


def test_failing_to_write_the_backup_stops_the_upgrade_before_any_step_runs(tmp_path, old, monkeypatch):
    ran = []
    monkeypatch.setattr(db, "_UPGRADES", [ran.append])
    in_the_way = Path(tmp_path) / old / "book.v27.db.part"
    in_the_way.mkdir()  # 备份先写到这个名字：是个文件夹，写不进去
    (in_the_way / "x").write_text("x", encoding="utf-8")

    with pytest.raises(BookVersionError, match="存备份时出错.*书没有被改动") as failure:
        plan.list_volumes(tmp_path, old)

    assert isinstance(failure.value.__cause__, (OSError, sqlite3.Error))
    assert ran == []
    _unchanged_at_27(tmp_path, old)
    assert _backups(tmp_path, old) == ["book.v27.db.part"]  # 挡路的东西原样在，没有多出备份


def test_a_backup_that_cannot_be_deleted_does_not_hide_the_real_error(tmp_path, old, monkeypatch, caplog):
    monkeypatch.setattr(db, "_UPGRADES", [_boom])
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == "book.v27.db":
            raise PermissionError("备份被别的程序占着")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    with pytest.raises(BookVersionError, match="假升级步出错。书没有被改动"):
        plan.list_volumes(tmp_path, old)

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
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])

    with pytest.raises(BookVersionError, match=r"最后保存时出错：disk I/O error.*book\.v27\.db"):
        plan.list_volumes(tmp_path, old)

    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert _counts(Path(tmp_path) / old / "book.v27.db") == (2, 3, 5)
    assert str(_path(tmp_path, old)) not in db._engines


# ---- 升级完，AI 的改动照常记得下、退得回 ----


def test_changes_made_by_ai_after_an_upgrade_are_logged_and_can_be_rewound(tmp_path, old, monkeypatch):
    """记改动的触发器是按表装在连接上的；cards 在升级里被整张重建过，装的时机错了就记不到。"""
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])
    card = "card00000001"
    volume = plan.card_volume(tmp_path, old, card)  # 第一次打开：升级

    with turns.during(old, "s", "t1"):
        plan.write_card(tmp_path, old, card, "", "# AI 改的\n新卡纲", volume=volume)
    assert plan.read_card(tmp_path, old, card, volume=volume)["body"] == "# AI 改的\n新卡纲"

    assert turns.rewind(tmp_path, old, ["t1"]) == []
    assert plan.read_card(tmp_path, old, card, volume=volume)["body"] == "# 第 1 张卡\n卡纲"


# ---- B2：版本对不上的书 ----


def test_a_book_older_than_27_is_refused_with_a_clear_message_and_not_touched(tmp_path, old, monkeypatch):
    _set_version(tmp_path, old, 22)
    path = _path(tmp_path, old)
    before = path.read_bytes()
    monkeypatch.setattr(db, "_UPGRADES", [_rebuild_cards])  # 有待跑的升级步也不许碰它

    for _ in range(2):
        with pytest.raises(BookVersionError, match="版本太旧.*要先用旧版软件打开一次"):
            plan.list_volumes(tmp_path, old)

    assert path.read_bytes() == before
    assert _backups(tmp_path, old) == []
    assert str(path) not in db._engines


def test_a_book_from_newer_software_is_refused_and_not_touched(tmp_path, old):
    _set_version(tmp_path, old, 28)
    before = _path(tmp_path, old).read_bytes()

    with pytest.raises(BookVersionError, match="更新的软件.*第 28 版"):
        plan.list_volumes(tmp_path, old)

    assert _path(tmp_path, old).read_bytes() == before


def test_a_book_without_a_version_number_is_refused_not_rebuilt_as_new(tmp_path, old):
    conn = sqlite3.connect(_path(tmp_path, old))
    conn.execute("DELETE FROM schema_info")
    conn.commit()
    conn.close()
    before = _path(tmp_path, old).read_bytes()

    with pytest.raises(BookVersionError, match="没有记版本号"):
        plan.list_volumes(tmp_path, old)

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

    monkeypatch.setattr(db, "_UPGRADES", [slow])
    start = threading.Barrier(2)

    def open_book():
        start.wait()
        results.append(len(plan.list_volumes(tmp_path, old)))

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
from novel_platform.storage import db, plan

def slow(conn):
    time.sleep(0.5)
    conn.execute("ALTER TABLE books ADD COLUMN added_once TEXT")

db._UPGRADES.append(slow)
print("ready", flush=True)
sys.stdin.readline()
print(len(plan.list_volumes(Path(sys.argv[1]), sys.argv[2])), flush=True)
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
    assert _sql(path, "SELECT version FROM schema_info") == [(28,)]
    assert _sql(path, "SELECT count(*) FROM pragma_table_info('books') WHERE name = 'added_once'") == [(1,)]
    assert _backups(tmp_path, old) == ["book.v27.db"]
    assert _counts(path) == (2, 3, 5)
