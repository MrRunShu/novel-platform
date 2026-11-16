"""存储：一本小说一个目录（业务库 book.db、chapters/<章id>.md、LangGraph 的断点库）。

卷、故事卡、章的记录在 test_storage_plan.py 里细测；这里测目录层面的行为和几处输入校验。
"""

import re
import shutil
import sqlite3

import pytest
from pathlib import Path

from conftest import fake_id
from novel_platform.storage import db, docs, files, ids, novels, plan
from novel_platform.storage.models import Book
from novel_platform.errors import InvalidInput, NotFound

BAD_IDS = ["../x", "a/b", "A" * 32, "x" * 31, "0" * 32 + "\n", "", "C:\\x"]
MISSING = "0" * 32  # 形状合法但不存在


def make_book(root, novel_id, title, created):
    """直接在库里放一本指定书名和创建时间的书。"""
    (root / novel_id).mkdir(parents=True)
    with db.session(root, novel_id) as s:
        s.add(Book(id=novel_id, title=title, created=created))


# ---- 小说本身 ----


def test_create_puts_the_book_row_in_book_db_and_writes_no_json(tmp_path):
    nid = novels.create(tmp_path, "甲")
    assert (tmp_path / nid / "book.db").is_file()
    meta = novels.get_meta(tmp_path, nid)
    assert meta["title"] == "甲" and meta["created_at"]
    with db.session(tmp_path, nid) as s:
        book = s.get(Book, nid)
        assert (book.title, book.created, book.world_done, book.last_position) == ("甲", meta["created_at"], [], None)
    assert not list((tmp_path / nid).glob("*.json"))


@pytest.mark.parametrize("bad", BAD_IDS)
def test_invalid_id_rejected_everywhere(tmp_path, bad):
    for call in (
        lambda: novels.get_meta(tmp_path, bad),
        lambda: plan.add_card_chapter(tmp_path, bad, fake_id("abc"), "T", "B", volume=fake_id("aaaa")),
        lambda: plan.read_card_chapters(tmp_path, bad, fake_id("abc"), volume=fake_id("aaaa")),
        lambda: plan.list_volumes(tmp_path, bad),
        lambda: novels.checkpoints(tmp_path, bad).__enter__(),
    ):
        with pytest.raises(InvalidInput):
            call()
    assert list(tmp_path.iterdir()) == []


def test_missing_novel_is_not_found_and_creates_nothing(tmp_path):
    for call in (
        lambda: novels.get_meta(tmp_path, MISSING),
        lambda: plan.add_card_chapter(tmp_path, MISSING, fake_id("abc"), "T", "B", volume=fake_id("aaaa")),
        lambda: plan.read_card_chapters(tmp_path, MISSING, fake_id("abc"), volume=fake_id("aaaa")),
        lambda: plan.set_card_status(tmp_path, MISSING, fake_id("abc"), "已完成", volume=fake_id("aaaa")),
        lambda: plan.list_volumes(tmp_path, MISSING),
        lambda: novels.checkpoints(tmp_path, MISSING).__enter__(),
    ):
        with pytest.raises(NotFound):
            call()
    assert list(tmp_path.iterdir()) == []


def test_list_all_sorted_by_created_at_and_skips_anything_broken(tmp_path):
    make_book(tmp_path, "b" * 32, "乙", "2026-10-02T00:00:00+00:00")
    make_book(tmp_path, "a" * 32, "甲", "2026-10-01T00:00:00+00:00")
    (tmp_path / "junk").mkdir()  # 名字不是 id
    (tmp_path / ("1" * 32)).mkdir()  # 没有 book.db：当作不存在
    (tmp_path / ("1" * 32) / "chapters").mkdir()
    garbage = tmp_path / ("2" * 32)
    garbage.mkdir()
    (garbage / "book.db").write_bytes(b"not a database" * 100)  # 不是 SQLite 文件
    no_row = tmp_path / ("3" * 32)
    no_row.mkdir()
    db.engine_for(tmp_path, "3" * 32)  # 有库、没有书对象那一行
    (tmp_path / "stray.txt").write_text("x", encoding="utf-8")  # 根目录里的普通文件

    got = novels.list_all(tmp_path)

    assert [n["novel_id"] for n in got] == ["a" * 32, "b" * 32]
    assert got[0] == {"novel_id": "a" * 32, "title": "甲", "created_at": "2026-10-01T00:00:00+00:00"}
    assert str(garbage / "book.db") not in db._engines  # 坏库的连接没有留着


def test_directory_without_book_db_is_not_a_novel(tmp_path):
    d = tmp_path / ("1" * 32)
    d.mkdir()
    with pytest.raises(NotFound):
        novels.get_meta(tmp_path, "1" * 32)
    with pytest.raises(NotFound):
        novels.delete(tmp_path, "1" * 32)
    assert d.is_dir() and not (d / "book.db").exists()  # 没有被顺手建出库


def test_list_all_on_missing_root_is_empty(tmp_path):
    assert novels.list_all(tmp_path / "nope") == []


def test_checkpoints_opens_a_sqlite_connection_in_the_novel_directory_and_closes_it(tmp_path):
    nid = novels.create(tmp_path, "书")
    with novels.checkpoints(tmp_path, nid) as cp:
        assert isinstance(cp, sqlite3.Connection)
        cp.execute("CREATE TABLE t (x)")
    assert (tmp_path / nid / "checkpoints.db").is_file()
    assert (tmp_path / nid / "book.db").is_file()  # 业务库是另一个文件
    with pytest.raises(sqlite3.ProgrammingError):  # 用完已关闭
        cp.execute("SELECT 1")


# ---- 排他写入 ----


def test_write_text_exclusive_refuses_to_overwrite_but_creates_new_files(tmp_path):
    existing = tmp_path / "a.md"
    existing.write_text("旧内容", encoding="utf-8")
    with pytest.raises(FileExistsError):
        files.write_text(existing, "x", exclusive=True)
    assert existing.read_text(encoding="utf-8") == "旧内容"
    fresh = tmp_path / "b.md"
    files.write_text(fresh, "新内容", exclusive=True)
    assert fresh.read_text(encoding="utf-8") == "新内容"


# ---- 手改后的文件：编码不对、JSON 坏了 ----


def test_read_card_chapters_gbk_file_raises_invalid_input(tmp_path):
    nid = novels.create(tmp_path, "甲")
    vol = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "卡", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]
    (tmp_path / nid / "chapters" / f"{chapter_id}.md").write_bytes("# 标题\n\n正文内容".encode("gbk"))
    with pytest.raises(InvalidInput, match="UTF-8"):
        plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)


def test_get_meta_of_a_database_without_the_book_row_is_not_found(tmp_path):
    nid = novels.create(tmp_path, "甲")
    with db.session(tmp_path, nid) as s:
        s.delete(s.get(Book, nid))
    with pytest.raises(NotFound):
        novels.get_meta(tmp_path, nid)
    with pytest.raises(NotFound):
        novels.rename(tmp_path, nid, "乙")


# ---- 规划：输入校验 ----


@pytest.fixture
def book(tmp_path):
    nid = novels.create(tmp_path, "甲")
    return nid, plan.create_volume(tmp_path, nid)


@pytest.mark.parametrize("pos", ["中间", "开头 ", "None"])
def test_invalid_position_rejected(tmp_path, book, pos):
    nid, vol = book
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("abc"), pos, "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    with pytest.raises(InvalidInput):
        plan.write_card(tmp_path, nid, fake_id("abc"), pos, "y", volume=vol)


@pytest.mark.parametrize("body", ["", " \n "])
def test_empty_body_rejected(tmp_path, book, body):
    nid, vol = book
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("abc"), "", body, volume=vol)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    with pytest.raises(InvalidInput):
        plan.write_card(tmp_path, nid, fake_id("abc"), "", body, volume=vol)


@pytest.mark.parametrize("bad", ["../x", "ABC", "ab", "a" * 9, "a/b", "", "ab.", "ａｂｃ"])
def test_invalid_card_id_rejected(tmp_path, book, bad):
    nid, vol = book
    for call in (
        lambda: plan.add_card(tmp_path, nid, bad, "", "x", volume=vol),
        lambda: plan.write_card(tmp_path, nid, bad, "", "x", volume=vol),
        lambda: plan.read_card(tmp_path, nid, bad, volume=vol),
        lambda: plan.delete_card(tmp_path, nid, bad, volume=vol),
    ):
        with pytest.raises(InvalidInput):
            call()


def test_add_card_twice_is_invalid_input_and_keeps_original(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "原", volume=vol)
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("abc"), "", "新", volume=vol)
    assert plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)["body"] == "原"


def test_planning_on_missing_novel_is_not_found(tmp_path):
    for call in (
        lambda: plan.read_outline(tmp_path, MISSING, volume=fake_id("aaaa")),
        lambda: plan.write_outline(tmp_path, MISSING, "x", volume=fake_id("aaaa")),
        lambda: plan.new_card_id(tmp_path, MISSING),
        lambda: plan.add_card(tmp_path, MISSING, fake_id("abc"), "", "x", volume=fake_id("aaaa")),
        lambda: plan.write_card(tmp_path, MISSING, fake_id("abc"), "", "x", volume=fake_id("aaaa")),
        lambda: plan.delete_card(tmp_path, MISSING, fake_id("abc"), volume=fake_id("aaaa")),
        lambda: plan.read_card(tmp_path, MISSING, fake_id("abc"), volume=fake_id("aaaa")),
        lambda: plan.read_cards(tmp_path, MISSING, volume=fake_id("aaaa")),
        lambda: plan.create_volume(tmp_path, MISSING),
        lambda: plan.first_volume(tmp_path, MISSING),
    ):
        with pytest.raises(NotFound):
            call()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "body, title",
    [
        ("主角出场", "主角出场"),
        ("# 第一章", "第一章"),
        ("## 二级", "二级"),
        ("###标题", "标题"),
        ("\n  \n \t\n# 前面有空行\n正文", "前面有空行"),
        ("  \n \t\n ", ""),
        ("", ""),
        ("第一行\n第二行\n# 第三行", "第一行"),
        ("# 第1章 #号", "第1章 #号"),
    ],
)
def test_card_title(body, title):
    assert plan.card_title(body) == title


def test_card_title_in_add_read_card_and_read_cards(tmp_path, book):
    nid, vol = book
    assert plan.add_card(tmp_path, nid, fake_id("abc"), "开头", "\n## 标题行\n细节", volume=vol)["title"] == "标题行"
    assert plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)["title"] == "标题行"
    plan.add_card(tmp_path, nid, fake_id("bcd"), "", "无井号\n细节", volume=vol)
    titles = {c["id"]: c["title"] for c in plan.read_cards(tmp_path, nid, volume=vol)}
    assert titles == {fake_id("abc"): "标题行", fake_id("bcd"): "无井号"}


def test_new_card_id_shape(tmp_path, book):
    nid, _ = book
    for _ in range(50):
        assert re.fullmatch(ids.ID_PATTERN, plan.new_card_id(tmp_path, nid))


def test_card_chapter_positions_follow_order_and_body_roundtrips_exactly(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    body = "第一段\n\n第二段\n"
    first = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", body, volume=vol)
    second = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "二", "# 小标题开头的正文", volume=vol)
    third = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "空章", "", volume=vol)
    assert [first["position"], second["position"], third["position"]] == [1, 2, 3]
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [(c["id"], c["position"], c["title"], c["body"]) for c in got] == [
        (first["id"], 1, "一", body),
        (second["id"], 2, "二", "# 小标题开头的正文"),
        (third["id"], 3, "空章", ""),
    ]


def test_card_chapters_are_per_card(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "y", volume=vol)
    plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)
    assert plan.add_card_chapter(tmp_path, nid, fake_id("def"), "一", "b", volume=vol)["position"] == 1
    assert [c["body"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("def"), volume=vol)] == ["b"]


def test_newline_in_card_chapter_title_becomes_a_space(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    ch = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "第一行\n第二行", "正文", volume=vol)
    assert ch["title"] == "第一行 第二行"
    assert plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]["title"] == "第一行 第二行"


def test_hand_edited_card_chapter_without_title_line_is_all_body_and_does_not_raise(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]
    (tmp_path / nid / "chapters" / f"{chapter_id}.md").write_text("没有标题行的正文\n第二行", encoding="utf-8")
    [got] = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert (got["title"], got["body"]) == ("", "没有标题行的正文\n第二行")


def test_card_chapter_blank_line_after_title_is_not_body(tmp_path, book):
    nid, vol = book
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    a = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]
    b = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)["id"]
    (tmp_path / nid / "chapters" / f"{a}.md").write_text("# 标题\n\n正文", encoding="utf-8")
    (tmp_path / nid / "chapters" / f"{b}.md").write_text("# 无空行\n正文", encoding="utf-8")
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [(c["title"], c["body"]) for c in got] == [("标题", "正文"), ("无空行", "正文")]


# ---- 改名 / 删除 ----


def test_rename_changes_title_only_and_keeps_created_at(tmp_path):
    nid = novels.create(tmp_path, "旧名")
    before = novels.get_meta(tmp_path, nid)
    novels.rename(tmp_path, nid, "  新名  ")
    after = novels.get_meta(tmp_path, nid)
    assert after == {"title": "新名", "created_at": before["created_at"]}
    assert [n["title"] for n in novels.list_all(tmp_path)] == ["新名"]


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_rename_blank_title_is_invalid_and_keeps_old(tmp_path, blank):
    nid = novels.create(tmp_path, "旧名")
    with pytest.raises(InvalidInput):
        novels.rename(tmp_path, nid, blank)
    assert novels.get_meta(tmp_path, nid)["title"] == "旧名"


def test_rename_missing_or_bad_id(tmp_path):
    with pytest.raises(NotFound):
        novels.rename(tmp_path, "0" * 32, "名")
    with pytest.raises(InvalidInput):
        novels.rename(tmp_path, "../x", "名")


def test_delete_removes_whole_novel_dir_only(tmp_path):
    a = novels.create(tmp_path, "甲")
    b = novels.create(tmp_path, "乙")
    vol = plan.create_volume(tmp_path, a)
    plan.add_card(tmp_path, a, fake_id("abc"), "", "卡", volume=vol)
    plan.add_card_chapter(tmp_path, a, fake_id("abc"), "章", "正文", volume=vol)
    docs.create_doc(tmp_path, a, "世界", "总纲", "x", {})
    with novels.checkpoints(tmp_path, a):
        pass
    (tmp_path / "other.txt").write_text("别动", encoding="utf-8")
    novels.delete(tmp_path, a)
    assert not (tmp_path / a).exists()
    assert [n["novel_id"] for n in novels.list_all(tmp_path)] == [b]
    assert (tmp_path / "other.txt").read_text(encoding="utf-8") == "别动"
    assert novels.get_meta(tmp_path, b)["title"] == "乙"
    with pytest.raises(NotFound):
        novels.delete(tmp_path, a)


def test_delete_renames_first_so_a_failed_rename_leaves_the_book_untouched(tmp_path, monkeypatch):
    nid = novels.create(tmp_path, "甲")

    def refuse(self, target):
        raise PermissionError("文件被占用")

    monkeypatch.setattr(Path, "rename", refuse)
    with pytest.raises(PermissionError):
        novels.delete(tmp_path, nid)
    monkeypatch.undo()
    assert novels.get_meta(tmp_path, nid)["title"] == "甲"  # 书原样还在，能照常打开


def test_delete_leftover_directory_is_not_listed_as_a_novel(tmp_path, monkeypatch):
    nid = novels.create(tmp_path, "甲")
    keep = novels.create(tmp_path, "乙")
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: None)  # 清理没做完：目录还在
    novels.delete(tmp_path, nid)
    leftovers = [d for d in tmp_path.iterdir() if d.name.startswith(".deleting-")]
    assert len(leftovers) == 1 and not (tmp_path / nid).exists()
    assert [n["novel_id"] for n in novels.list_all(tmp_path)] == [keep]
    shutil.copytree(tmp_path / keep, tmp_path / (".deleting-" + "0" * 32))  # 带 book.db 的残留也不算书
    assert [n["novel_id"] for n in novels.list_all(tmp_path)] == [keep]


def test_delete_bad_id_touches_nothing(tmp_path):
    nid = novels.create(tmp_path, "甲")
    for bad in ("..", "../" + nid, nid.upper(), ""):
        with pytest.raises(InvalidInput):
            novels.delete(tmp_path, bad)
    assert (tmp_path / nid / "book.db").is_file()


# ---- 页面选的模型：root/settings.json ----


def test_model_choice_roundtrip_and_missing(tmp_path):
    assert novels.read_model_choice(tmp_path) is None
    novels.write_model_choice(tmp_path, "google", "gem-1")
    assert novels.read_model_choice(tmp_path) == {"provider": "google", "model": "gem-1"}
    novels.write_model_choice(tmp_path, "deepseek", "deepseek-chat")
    assert novels.read_model_choice(tmp_path) == {"provider": "deepseek", "model": "deepseek-chat"}


@pytest.mark.parametrize(
    "text",
    [
        "{坏了",
        "[]",
        '"x"',
        "{}",
        '{"provider": "google"}',
        '{"model": "m"}',
        '{"provider": 1, "model": "m"}',
        '{"provider": "google", "model": null}',
        '{"provider": "", "model": "m"}',
    ],
)
def test_model_choice_broken_file_is_none(tmp_path, text):
    (tmp_path / "settings.json").write_text(text, encoding="utf-8")
    assert novels.read_model_choice(tmp_path) is None


def test_model_choice_write_creates_missing_root(tmp_path):
    root = tmp_path / "a" / "b"
    novels.write_model_choice(root, "google", "m")
    assert novels.read_model_choice(root) == {"provider": "google", "model": "m"}


def test_list_all_ignores_settings_json(tmp_path):
    novels.write_model_choice(tmp_path, "google", "m")
    assert novels.list_all(tmp_path) == []
    nid = novels.create(tmp_path, "书")
    assert [n["novel_id"] for n in novels.list_all(tmp_path)] == [nid]
