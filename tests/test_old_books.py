"""旧版软件的书：不搬过来。书架上看得到名字和原因，点不开，文件夹里一个字节都不变。"""

import sqlite3

import pytest
from fake_models import FakeModels
from fastapi.testclient import TestClient
from sqlalchemy import text

from novel_platform.app import create_app
from novel_platform.errors import BookVersionError
from novel_platform.service import Service
from novel_platform.storage import db, volumestore

OLD = "0123456789abcdef0123456789abcdef"
PROBLEM = "这是旧版的书，请用旧版软件打开"


def _old_book(root, version=27):
    """旧版的一本书，只有认得出它所需要的几张表。写完照旧版软件正常退出时的样子：WAL 模式，没有 -wal、-shm。"""
    folder = root / OLD
    (folder / "chapters").mkdir(parents=True)
    (folder / "会话").mkdir()
    (folder / "chapters" / "chap00000001.md").write_text("# 第一章\n\n正文", encoding="utf-8")
    (folder / "会话" / "sess00000001.jsonl").write_text('{"type": "user"}\n', encoding="utf-8")
    (folder / "改动记录.jsonl").write_text("{}\n", encoding="utf-8")
    sqlite3.connect(folder / "flow.db").close()
    conn = sqlite3.connect(folder / "book.db")
    conn.executescript(
        f"""
        PRAGMA journal_mode=WAL;
        CREATE TABLE schema_info (version INTEGER NOT NULL PRIMARY KEY);
        INSERT INTO schema_info VALUES ({version});
        CREATE TABLE books (id TEXT NOT NULL PRIMARY KEY, title TEXT NOT NULL, created TEXT NOT NULL,
            world_done JSON NOT NULL, review_on BOOLEAN DEFAULT '1' NOT NULL);
        INSERT INTO books VALUES ('{OLD}', '夜行记', '2026-11-01T00:00:00+00:00', '[]', 1);
        CREATE TABLE volumes (id TEXT NOT NULL PRIMARY KEY, position INTEGER NOT NULL, outline TEXT NOT NULL);
        CREATE TABLE cards (id TEXT NOT NULL PRIMARY KEY, volume_id TEXT NOT NULL REFERENCES volumes (id));
        CREATE TABLE turn_log (seq INTEGER NOT NULL PRIMARY KEY, turn_id TEXT NOT NULL);
        """
    )
    conn.close()
    return folder


def _files(folder):
    return {
        p.relative_to(folder).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, p.is_file() and p.read_bytes())
        for p in folder.rglob("*")
    }


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(Service(tmp_path, FakeModels(lambda: None))))


def test_nothing_in_an_old_book_changes_whatever_the_new_software_does(tmp_path, client):
    folder = _old_book(tmp_path)
    before = _files(folder)
    other = client.post("/api/novels", json={"title": "新书"}).json()["novel_id"]
    url, head = f"/api/novels/{OLD}", {"X-Chat-Session": "sess00000001"}

    listed = client.get("/api/novels").json()
    assert [b["title"] for b in listed] == ["夜行记", "新书"]
    assert listed[0] == {"novel_id": OLD, "title": "夜行记", "created_at": "", "problem": PROBLEM}
    for method, path, body in (
        ("GET", "", None),
        ("GET", "/overview", None),
        ("GET", "/shelf", None),
        ("GET", "/requests", None),
        ("GET", "/chat-sessions", None),
        ("GET", "/chat/sess00000001?scope=world", None),
        ("POST", "/opened", None),
        ("POST", "/chat-sessions", {"started_on": "world"}),
        ("POST", "/chat/sess00000001", {"page_scope": "world", "text": "你好"}),
        (
            "POST",
            "/world/decide",
            {"verb": "reject", "refs": ["entry:aaaaaaaaaaaa"]},
        ),  # AI 动手的请求，中间件要先认对话、再记一行
        ("POST", "/changes/aaaaaaaaaaaa/undo", None),
        ("PUT", "", {"title": "改名"}),
        ("DELETE", "", None),
    ):
        got = client.request(method, url + path, json=body, headers=head)
        assert (got.status_code, got.json()["detail"]) == (409, PROBLEM), (method, path)
    assert client.delete(f"/api/novels/{other}").status_code == 200
    client.close()

    assert _files(folder) == before
    assert not [key for key in db._engines if OLD in key]


def test_a_write_the_old_software_left_in_the_wal_file_is_seen_and_left_alone(tmp_path, client):
    folder = _old_book(tmp_path)
    holder = sqlite3.connect(folder / "book.db")  # 旧版软件还开着
    holder.execute("UPDATE books SET title = '刚改的名'")
    holder.commit()
    assert (folder / "book.db-wal").stat().st_size
    before = _files(folder)
    assert client.get("/api/novels").json()[0]["title"] == "刚改的名"
    assert _files(folder) == before
    holder.close()


def test_an_old_book_whose_title_cannot_be_read_is_listed_by_its_folder(tmp_path, client):
    folder = _old_book(tmp_path)
    conn = sqlite3.connect(folder / "book.db")
    conn.execute("DELETE FROM books")
    conn.commit()
    conn.close()
    assert client.get("/api/novels").json()[0]["title"] == OLD


@pytest.mark.parametrize("version", [1, db.BASE_VERSION - 1])
def test_every_version_before_this_one_is_an_old_book(tmp_path, version):
    _old_book(tmp_path, version)
    with pytest.raises(BookVersionError, match=PROBLEM):
        volumestore.list_volumes(tmp_path, OLD)


def test_a_book_of_version_31_is_only_listed_and_a_new_one_is_version_35(tmp_path, client):
    folder = _old_book(tmp_path, 31)
    before = _files(folder)
    [listed] = client.get("/api/novels").json()
    assert (listed["title"], listed["problem"]) == ("夜行记", PROBLEM)
    got = client.get(f"/api/novels/{OLD}")
    assert (got.status_code, got.json()["detail"]) == (409, PROBLEM)
    assert _files(folder) == before

    made = client.post("/api/novels", json={"title": "新书"}).json()["novel_id"]
    with db.session(tmp_path, made) as s:
        assert s.scalar(text("SELECT version FROM schema_info")) == 35


@pytest.mark.parametrize("content", [b"", b"garbage" * 999], ids=["empty", "broken"])
def test_an_empty_or_broken_book_is_listed_with_the_reason_and_never_rebuilt(tmp_path, client, content):
    folder = tmp_path / OLD
    folder.mkdir()
    (folder / "book.db").write_bytes(content)
    before = _files(folder)
    [listed] = client.get("/api/novels").json()
    assert listed["title"] == OLD and "书没有被改动" in listed["problem"]
    for method, path in (("GET", ""), ("GET", "/overview"), ("POST", "/opened"), ("DELETE", "")):
        got = client.request(method, f"/api/novels/{OLD}{path}")
        assert (got.status_code, got.json()["detail"]) == (409, listed["problem"])
    assert _files(folder) == before


def test_a_book_found_broken_only_while_reading_says_so(tmp_path, client):
    novel_id = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    db.dispose(tmp_path, novel_id)
    path = tmp_path / novel_id / "book.db"
    conn = sqlite3.connect(path)
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    [(page,)] = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'volumes'").fetchall()
    conn.close()
    data = bytearray(path.read_bytes())
    data[(page - 1) * size : page * size] = b"\xff" * size
    path.write_bytes(data)
    got = client.get(f"/api/novels/{novel_id}/shelf")
    assert got.status_code == 409 and "库坏了" in got.json()["detail"]
