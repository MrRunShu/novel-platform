"""在设置里更改放书的文件夹：能选哪些、复制和核对、当场生效、下次启动、找不到时怎么说。选文件夹的窗口一律用假的。"""

import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import FakeChat, chat_session
from fake_keys import MemoryKeys
from fake_models import FakeModels
from fastapi.testclient import TestClient
from test_old_books import OLD, PROBLEM, _files, _old_book

from novel_platform import app as app_module
from novel_platform import bookplace, folder_dialog
from novel_platform.app import create_app
from novel_platform.service import Service
from novel_platform.storage import activity, db, novels, relocate
from novel_platform.storage.app_settings import SettingsStore


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


class World:
    """一台电脑：home 是启动时所在的文件夹，new 是要换去的。start() 照真的启动路子起一次软件，只有模型是假的。"""

    def __init__(self, root: Path, monkeypatch):
        self.home, self.new, self.file = root / "软件", root / "新地方", root / "设置" / "app_settings.json"
        self.home.mkdir()
        self.new.mkdir()
        self.old = self.home / "data" / "novels"
        self.model = FakeChat(responses=["好"])
        monkeypatch.chdir(self.home)
        monkeypatch.delenv("DATA_DIR", raising=False)
        monkeypatch.setenv("SETTINGS_DIR", str(self.file.parent))
        monkeypatch.setattr(app_module, "KeyringStore", MemoryKeys)
        monkeypatch.setattr("novel_platform.config.load_dotenv", lambda: None)
        monkeypatch.setattr(folder_dialog, "ask", lambda start: pytest.fail("测试里不许弹窗"))
        monkeypatch.setattr(app_module, "Service", self._service)
        self.start()

    def _service(self, root, models):
        fake = FakeModels(lambda: self.model)
        fake.store = models.store
        return Service(root, fake)

    def start(self):
        self.asgi = create_app()
        self.http = TestClient(self.asgi, raise_server_exceptions=False)
        return self.http

    @property
    def svc(self) -> Service:
        return self.asgi.state.service

    def book(self, title: str) -> str:
        return self.http.post("/api/novels", json={"title": title}).json()["novel_id"]

    def titles(self) -> list[str]:
        return [x["title"] for x in self.http.get("/api/novels").json()]

    def move(self, copy: bool, to: Path | None = None):
        return self.http.post("/api/storage/move", json={"dir": str(to or self.new), "copy_books": copy})

    def look(self, to: Path | str):
        return self.http.post("/api/storage/look", json={"dir": str(to)})


def _stored(folder: Path, novel_id: str) -> str:
    conn = sqlite3.connect(folder / novel_id / "book.db")
    try:
        return conn.execute("SELECT title FROM books").fetchone()[0]
    finally:
        conn.close()


# ---- 换过去 ----


def test_copied_books_open_in_the_new_place_and_the_old_ones_stay_as_they_were(world):
    nid = world.book("夜航船")
    folder = world.old / nid
    (folder / "chapters").mkdir(exist_ok=True)
    (folder / "chapters" / "多出来的.md").write_text("# 一章\n\n正文", encoding="utf-8")
    (world.old / "world_templates").mkdir()
    (world.old / "world_templates" / "我的.json").write_text("{}", encoding="utf-8")
    assert world.look(world.new).json() == {"dir": str(world.new), "books": 1}

    made = world.move(copy=True)
    assert made.json() == {"dir": str(world.new), "old": str(world.old)}
    assert world.http.get("/api/storage").json() == {"dir": str(world.new), "fixed": False, "problem": ""}
    assert (world.new / nid / "chapters" / "多出来的.md").read_text(encoding="utf-8") == "# 一章\n\n正文"
    assert (world.new / "world_templates" / "我的.json").is_file()
    assert not list(world.new.glob(".copying-*"))

    before = _files(world.old)
    assert world.titles() == ["夜航船"]
    assert world.http.put(f"/api/novels/{nid}", json={"title": "改过了"}, headers={"X-Window": "w"}).status_code == 200
    assert world.http.post(f"/api/novels/{nid}/chat-sessions", json={"started_on": "world"}).status_code == 200
    another = world.book("新书")
    assert (world.new / another).is_dir() and not (world.old / another).exists()
    assert _files(world.old) == before  # 换了以后，一个字节都没往旧地方写
    assert (_stored(world.new, nid), _stored(world.old, nid)) == ("改过了", "夜航船")


def test_writes_still_waiting_in_the_wal_are_copied_too(world):
    nid = world.book("夜航船")
    held = sqlite3.connect(world.old / nid / "book.db")  # 别的程序也开着它：写入会留在 -wal 里
    try:
        held.execute("SELECT * FROM books").fetchall()
        world.http.put(f"/api/novels/{nid}", json={"title": "刚改的"})
        assert (world.old / nid / "book.db-wal").stat().st_size
        assert world.move(copy=True).status_code == 200
    finally:
        held.close()
    assert world.titles() == ["刚改的"]


def test_only_changing_the_place_leaves_the_books_and_going_back_finds_them(world):
    nid = world.book("夜航船")
    assert world.move(copy=False).status_code == 200
    assert world.titles() == [] and list(world.new.iterdir()) == []
    assert world.http.get(f"/api/novels/{nid}").status_code == 404
    assert world.move(copy=False, to=world.old).status_code == 200
    assert world.titles() == ["夜航船"]


def test_the_next_start_uses_the_new_place(world):
    nid = world.book("夜航船")
    world.move(copy=True)
    world.start()
    assert world.svc.root == world.new and world.titles() == ["夜航船"]
    assert world.http.get(f"/api/novels/{nid}").json()["title"] == "夜航船"


def test_a_place_given_at_start_wins_and_cannot_be_changed(world, monkeypatch, tmp_path):
    world.move(copy=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "指定的"))
    world.start()
    world.book("夜航船")
    assert world.http.get("/api/storage").json() == {"dir": str(tmp_path / "指定的"), "fixed": True, "problem": ""}
    for answer in (world.http.post("/api/storage/pick"), world.look(world.old.parent), world.move(copy=False)):
        assert answer.status_code == 400 and "启动时指定了位置" in answer.json()["detail"]


def test_a_settings_file_nobody_moved_books_in_has_no_new_field(world):
    """这台电脑上旧一点的软件不认识新格子，会把整份设置当成坏的。"""
    SettingsStore(world.file, MemoryKeys()).set_compact_at(40)
    assert "books_dir" not in world.file.read_text(encoding="utf-8")


# ---- 复制没成 ----


def _nothing_changed(world, answer, *said):
    assert answer.status_code in (400, 409), answer.text
    assert all(x in answer.json()["detail"] for x in said), answer.text
    assert world.svc.root.resolve() == world.old and world.titles() == ["夜航船"]
    assert world.http.get("/api/storage").json()["dir"] == str(world.old)
    assert "books_dir" not in (world.file.read_text(encoding="utf-8") if world.file.exists() else "")


def test_a_book_already_there_is_never_overwritten(world):
    nid = world.book("夜航船")
    (world.new / nid).mkdir()
    (world.new / nid / "别动我.txt").write_text("x", encoding="utf-8")
    before = _files(world.new)
    _nothing_changed(world, world.move(copy=True), "已经有同一本书", "《夜航船》")
    assert _files(world.new) == before


@pytest.mark.parametrize("breaks", ["抄一半", "少了字", "库坏了", "放一半", "存不下设置"])
def test_a_copy_that_fails_halfway_is_cleaned_up_and_nothing_switches(world, monkeypatch, breaks):
    world.book("夜航船")
    (world.new / "别人的.txt").write_text("x", encoding="utf-8")
    real_copy, real_rename = shutil.copytree, Path.rename

    def fail(*args, **kw):
        raise OSError(28, "磁盘满了")

    def half(source, copy, **kw):
        real_copy(source, copy, **kw)
        fail()

    def short(source, copy, **kw):
        real_copy(source, copy, **kw)
        (copy / "多的.txt").write_text("x", encoding="utf-8")

    def placed_then_fails(self, final):
        real_rename(self, final)
        if self.parent.name.startswith(".copying-") and self.suffix == ".json":
            fail()

    if breaks == "抄一半":
        monkeypatch.setattr(relocate.shutil, "copytree", half)
    elif breaks == "少了字":
        monkeypatch.setattr(relocate.shutil, "copytree", short)
    elif breaks == "库坏了":
        monkeypatch.setattr(db, "copy_to", lambda *a: (_ for _ in ()).throw(sqlite3.DatabaseError("坏了")))
    elif breaks == "放一半":
        (world.old / "world_templates").mkdir()
        (world.old / "world_templates" / "我的.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(Path, "rename", placed_then_fails)
    else:
        monkeypatch.setattr(SettingsStore, "set_books_dir", fail)
    _nothing_changed(world, world.move(copy=True), "没有复制成功", "原来的书没有动")
    assert [x.name for x in world.new.iterdir()] == ["别人的.txt"]


def test_too_little_room_is_said_before_copying(world, monkeypatch):
    world.book("夜航船")
    monkeypatch.setattr(relocate.shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(10, 10, 0))
    _nothing_changed(world, world.move(copy=True), "空间不够")


# ---- 有事在做时 ----


def test_a_running_job_and_a_talking_ai_both_hold_the_books_in_place(world, monkeypatch):
    nid = world.book("夜航船")
    release = threading.Event()
    job = world.svc.jobs.start(nid, nid, "write", "写第 1 章", lambda job: release.wait(10) and None)
    for answer in (world.http.post("/api/storage/pick"), world.move(copy=False)):
        _nothing_changed(world, answer, "写第 1 章", "《夜航船》", "先停止")
    release.set()
    assert world.svc.jobs.wait(job["id"], 5)

    session = chat_session(world.svc, nid)
    entered, talking = threading.Event(), threading.Event()

    def slow(*args, **kw):
        entered.set()
        talking.wait(10)
        raise OSError("断了")

    monkeypatch.setattr(world.svc.models, "get", slow)
    events = world.svc.chat.send(nid, session, "world", "你好")
    reader = threading.Thread(target=lambda: list(events), daemon=True)
    reader.start()
    assert entered.wait(5)
    _nothing_changed(world, world.move(copy=False), "《夜航船》里回话", "先停止")
    talking.set()
    reader.join(5)
    _until(lambda: not activity.at_work())
    assert world.move(copy=False).status_code == 200


def _until(done, seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_a_thread_counts_from_the_moment_it_is_asked_for_until_it_is_gone():
    release = threading.Event()
    activity.start("某本书", lambda: release.wait(5), "x")
    assert "某本书" in activity.at_work()
    release.set()
    _until(lambda: "某本书" not in activity.at_work())


def test_requests_are_held_off_while_the_books_move(world, monkeypatch):
    nid = world.book("夜航船")
    copying, release = threading.Event(), threading.Event()
    real = db.copy_to

    def slow(*args):
        copying.set()
        release.wait(10)
        real(*args)

    monkeypatch.setattr(db, "copy_to", slow)
    answers = []
    mover = threading.Thread(target=lambda: answers.append(world.move(copy=True)))
    mover.start()
    assert copying.wait(5)
    for held in (world.http.put(f"/api/novels/{nid}", json={"title": "趁乱改"}), world.move(copy=False)):
        assert held.status_code == 409 and held.json()["detail"] == bookplace.MOVING
    assert world.http.get("/api/storage").status_code == 200  # 设置窗口照常
    release.set()
    mover.join(10)
    assert answers[0].status_code == 200 and world.titles() == ["夜航船"]


def test_a_request_that_does_not_finish_keeps_the_place(world, monkeypatch):
    world.book("夜航船")
    monkeypatch.setattr(bookplace, "_PATIENCE", 0.05)
    assert world.asgi.state.place.enter()
    answer = world.move(copy=False)
    world.asgi.state.place.leave()
    _nothing_changed(world, answer, "还有事没做完")


def test_open_pages_hear_that_the_books_moved(world):
    nid = world.book("夜航船")
    feed = world.svc.jobs.feed(nid)
    start, _ = feed.snapshot(lambda: None)
    world.move(copy=True)
    assert [name for _, name, _ in feed.since(start)] == ["moved"]
    assert feed._closed


# ---- 找不到了 ----


def test_a_missing_folder_is_said_and_never_made_again(world):
    world.book("夜航船")
    world.move(copy=True)
    away = world.new.with_name("拔掉的硬盘")
    db.dispose_all(world.new)
    world.new.rename(away)
    world.start()
    for answer in (world.http.get("/api/novels"), world.http.post("/api/novels", json={"title": "新的"})):
        assert answer.status_code == 404
        assert "找不到放书的文件夹" in answer.json()["detail"] and str(world.new) in answer.json()["detail"]
    view = world.http.get("/api/storage").json()
    assert view["dir"] == str(world.new) and "找不到" in view["problem"]
    assert world.http.post("/api/storage/open", json={}).status_code == 404
    assert not world.new.exists()
    away.rename(world.new)  # 插回来，不用重启
    assert world.titles() == ["夜航船"]


def test_a_missing_folder_can_be_replaced_by_another(world, tmp_path):
    world.move(copy=False)
    world.new.rmdir()
    (tmp_path / "再换").mkdir()
    assert world.look(tmp_path / "再换").json()["books"] == 0
    assert world.move(copy=False, to=tmp_path / "再换").status_code == 200
    assert world.titles() == []


def test_unreadable_settings_do_not_pass_off_the_default_as_his_folder(world):
    world.move(copy=False)
    world.file.write_text("{", encoding="utf-8")
    answer = world.start().get("/api/novels")
    assert answer.status_code == 404 and "设置文件已损坏" in answer.json()["detail"]


# ---- 哪些不能选 ----


def test_places_that_cannot_hold_books(world, monkeypatch, tmp_path):
    nid = world.book("夜航船")
    source = Path(bookplace.__file__).resolve().parent
    for place, why in (
        (source, "软件自己的"),
        (source / "storage", "软件自己的"),
        (world.old / nid, "某一本书"),
        (world.old / nid / "chapters", "某一本书"),
        (world.old, "现在就放在"),
        (tmp_path / "没有这个", "找不到这个文件夹"),
        ("相对的", "完整的路径"),
    ):
        if place == world.old / nid / "chapters":
            place.mkdir(exist_ok=True)
        assert why in world.look(place).json()["detail"], place
        _nothing_changed(world, world.move(copy=True, to=place), why)

    def refuse(**kw):
        raise PermissionError(13, "不行")

    monkeypatch.setattr(bookplace.tempfile, "TemporaryFile", refuse)
    _nothing_changed(world, world.move(copy=True), "不让写入")


def test_a_pasted_path_may_come_with_quotes(world):
    assert world.look(f' "{world.new}" ').json()["dir"] == str(world.new)


def test_old_books_are_listed_there_and_copied_byte_for_byte(world, tmp_path):
    folder = _old_book(world.new)
    before = _files(folder)
    assert world.move(copy=False).status_code == 200
    assert world.http.get("/api/novels").json()[0]["problem"] == PROBLEM
    (tmp_path / "再换").mkdir()
    assert world.move(copy=True, to=tmp_path / "再换").status_code == 200
    assert _files(folder) == before
    contents = {p.name: p.read_bytes() for p in (tmp_path / "再换" / OLD).rglob("*") if p.is_file()}
    assert contents == {p.name: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


# ---- 选文件夹的窗口：子进程换成假的 ----


def _child(monkeypatch, code: str) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(folder_dialog, "_COMMAND", [sys.executable, "-c", code])


@pytest.mark.parametrize(
    ("code", "answer"),
    [
        ("import sys; sys.stdout.buffer.write(('D:/小说' + sys.argv[1][-1]).encode())", "D:/小说x"),
        ("pass", ""),
        ("raise SystemExit(1)", None),
    ],
)
def test_the_window_gives_a_folder_nothing_or_cannot_open(monkeypatch, code, answer):
    _child(monkeypatch, code)
    assert folder_dialog.ask(Path("x")) == answer


def test_a_newer_window_and_closing_both_end_the_one_left_open(monkeypatch):
    _child(monkeypatch, "import time; time.sleep(30)")
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(folder_dialog.ask(Path("x")))) for _ in range(2)]
    threads[0].start()
    _until(lambda: folder_dialog._open is not None)
    threads[1].start()
    threads[0].join(5)
    assert answers == [""]
    folder_dialog.close()
    threads[1].join(5)
    assert answers == ["", ""]


def test_picking_does_not_hold_up_other_requests(world, monkeypatch):
    opened, release = threading.Event(), threading.Event()
    monkeypatch.setattr(folder_dialog, "ask", lambda start: (opened.set(), release.wait(10), "D:/x")[-1])
    answers = []
    picking = threading.Thread(target=lambda: answers.append(world.http.post("/api/storage/pick").json()))
    picking.start()
    assert opened.wait(5)
    assert world.titles() == []
    release.set()
    picking.join(5)
    assert answers == [{"dir": "D:/x"}]


def test_every_book_is_still_found_after_two_moves(world, tmp_path):
    ids = {world.book(x) for x in ("一", "二", "三")}
    world.move(copy=True)
    (tmp_path / "再换").mkdir()
    assert world.move(copy=True, to=tmp_path / "再换").status_code == 200
    assert {x["novel_id"] for x in novels.list_all(world.svc.root)} == ids
    assert sorted(world.titles()) == sorted("一二三")
