"""存储：一本小说一个目录，里面全是文件（novel.json、设定/*.md、规划/卷01/故事卡/<编号>/*.md），外加一个 LangGraph 的断点库。

对应施工图 2.1。只测 storage.py 自己，不依赖别的模块，写完 storage.py 就可以单独跑：
  python -m pytest tests/test_storage.py -q
"""

import json
import re
import sqlite3

import pytest

from novel_platform import storage
from novel_platform.errors import InvalidInput, NotFound

NAMES = ["总纲", "主角卡", "世界观"]  # 文件名清单由调用方传入，storage 不认识具体名字
BAD_IDS = ["../x", "a/b", "A" * 32, "x" * 31, "0" * 32 + "\n", "", "C:\\x"]
MISSING = "0" * 32  # 形状合法但不存在


def make_novel_json(root, novel_id, title, created_at):
    d = root / novel_id
    d.mkdir(parents=True)
    (d / "novel.json").write_text(json.dumps({"title": title, "created_at": created_at}), encoding="utf-8")


# ---- 小说本身 ----


def test_create_writes_novel_json_and_no_database(tmp_path):
    nid = storage.create(tmp_path, "甲")
    data = json.loads((tmp_path / nid / "novel.json").read_text(encoding="utf-8"))
    assert data["title"] == "甲" and data["created_at"]
    assert storage.get_meta(tmp_path, nid) == {"title": "甲", "created_at": data["created_at"]}
    assert not (tmp_path / nid / "novel.db").exists()


@pytest.mark.parametrize("bad", BAD_IDS)
def test_invalid_id_rejected_everywhere(tmp_path, bad):
    for call in (
        lambda: storage.get_meta(tmp_path, bad),
        lambda: storage.read_docs(tmp_path, bad, NAMES),
        lambda: storage.write_docs(tmp_path, bad, {"总纲": "x"}, NAMES),
        lambda: storage.add_card_chapter(tmp_path, bad, "abc", "T", "B"),
        lambda: storage.read_card_chapters(tmp_path, bad, "abc"),
        lambda: storage.checkpoints(tmp_path, bad).__enter__(),
    ):
        with pytest.raises(InvalidInput):
            call()
    assert list(tmp_path.iterdir()) == []


def test_missing_novel_is_not_found_and_creates_nothing(tmp_path):
    for call in (
        lambda: storage.get_meta(tmp_path, MISSING),
        lambda: storage.read_docs(tmp_path, MISSING, NAMES),
        lambda: storage.write_docs(tmp_path, MISSING, {"总纲": "x"}, NAMES),
        lambda: storage.add_card_chapter(tmp_path, MISSING, "abc", "T", "B"),
        lambda: storage.read_card_chapters(tmp_path, MISSING, "abc"),
        lambda: storage.set_card_status(tmp_path, MISSING, "abc", "已完成"),
        lambda: storage.checkpoints(tmp_path, MISSING).__enter__(),
    ):
        with pytest.raises(NotFound):
            call()
    assert list(tmp_path.iterdir()) == []


def test_list_all_sorted_by_created_at_and_skips_anything_broken(tmp_path):
    make_novel_json(tmp_path, "b" * 32, "乙", "2026-10-02T00:00:00+00:00")
    make_novel_json(tmp_path, "a" * 32, "甲", "2026-10-01T00:00:00+00:00")
    (tmp_path / "junk").mkdir()  # 名字不是 id
    (tmp_path / ("1" * 32)).mkdir()  # 没有 novel.json
    bad_json = tmp_path / ("2" * 32)
    bad_json.mkdir()
    (bad_json / "novel.json").write_text("not json", encoding="utf-8")
    not_object = tmp_path / ("3" * 32)
    not_object.mkdir()
    (not_object / "novel.json").write_text("[1, 2]", encoding="utf-8")
    bad_utf8 = tmp_path / ("4" * 32)
    bad_utf8.mkdir()
    (bad_utf8 / "novel.json").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "stray.txt").write_text("x", encoding="utf-8")  # 根目录里的普通文件

    got = storage.list_all(tmp_path)

    assert [n["novel_id"] for n in got] == ["a" * 32, "b" * 32]
    assert got[0] == {"novel_id": "a" * 32, "title": "甲", "created_at": "2026-10-01T00:00:00+00:00"}


def test_list_all_on_missing_root_is_empty(tmp_path):
    assert storage.list_all(tmp_path / "nope") == []


# ---- 设定文件 ----


def test_read_docs_gives_empty_string_for_missing_files_in_names_order(tmp_path):
    nid = storage.create(tmp_path, "书")
    docs = storage.read_docs(tmp_path, nid, NAMES)
    assert list(docs) == NAMES and set(docs.values()) == {""}


def test_write_then_read_docs_roundtrip_overwrite_and_untouched_others(tmp_path):
    nid = storage.create(tmp_path, "书")
    storage.write_docs(tmp_path, nid, {"总纲": "旧总纲", "世界观": "世界观 v1"}, NAMES)
    storage.write_docs(tmp_path, nid, {"总纲": "新总纲"}, NAMES)
    assert storage.read_docs(tmp_path, nid, NAMES) == {"总纲": "新总纲", "主角卡": "", "世界观": "世界观 v1"}
    assert (tmp_path / nid / "设定" / "总纲.md").is_file()


def test_write_docs_rejects_unknown_name_before_writing_anything(tmp_path):
    nid = storage.create(tmp_path, "书")
    with pytest.raises(InvalidInput):
        storage.write_docs(tmp_path, nid, {"总纲": "x", "不存在": "y"}, NAMES)
    assert storage.read_docs(tmp_path, nid, NAMES)["总纲"] == ""  # 合法的那份也没写
    assert not list((tmp_path / nid).glob("设定/*"))


def test_write_docs_uses_utf8_and_unix_newlines(tmp_path):
    nid = storage.create(tmp_path, "书")
    storage.write_docs(tmp_path, nid, {"总纲": "第一行\n第二行"}, NAMES)
    assert (tmp_path / nid / "设定" / "总纲.md").read_bytes() == "第一行\n第二行".encode("utf-8")


def test_read_docs_ignores_a_utf8_bom_added_by_notepad(tmp_path):
    nid = storage.create(tmp_path, "书")
    (tmp_path / nid / "设定").mkdir()
    (tmp_path / nid / "设定" / "总纲.md").write_bytes("﻿总纲正文".encode("utf-8"))
    assert storage.read_docs(tmp_path, nid, NAMES)["总纲"] == "总纲正文"


def test_write_docs_leaves_no_temporary_files(tmp_path):
    nid = storage.create(tmp_path, "书")
    storage.write_docs(tmp_path, nid, {"总纲": "a", "主角卡": "b"}, NAMES)
    storage.write_docs(tmp_path, nid, {"总纲": "c"}, NAMES)
    assert sorted(p.name for p in (tmp_path / nid / "设定").iterdir()) == ["主角卡.md", "总纲.md"]


# ---- 断点库（仍是 SQLite，不是作品内容）----


def test_checkpoints_opens_a_sqlite_connection_in_the_novel_directory_and_closes_it(tmp_path):
    nid = storage.create(tmp_path, "书")
    with storage.checkpoints(tmp_path, nid) as cp:
        assert isinstance(cp, sqlite3.Connection)
        cp.execute("CREATE TABLE t (x)")
    assert (tmp_path / nid / "checkpoints.db").is_file()
    assert not (tmp_path / nid / "novel.db").exists()
    with pytest.raises(sqlite3.ProgrammingError):  # 用完已关闭
        cp.execute("SELECT 1")


# ---- 排他写入 ----


def test_write_text_exclusive_refuses_to_overwrite_but_creates_new_files(tmp_path):
    existing = tmp_path / "a.md"
    existing.write_text("旧内容", encoding="utf-8")
    with pytest.raises(FileExistsError):
        storage._write_text(existing, "x", exclusive=True)
    assert existing.read_text(encoding="utf-8") == "旧内容"
    fresh = tmp_path / "b.md"
    storage._write_text(fresh, "新内容", exclusive=True)
    assert fresh.read_text(encoding="utf-8") == "新内容"


# ---- 手改后的文件：编码不对、JSON 坏了 ----


def test_read_docs_gbk_file_raises_invalid_input(tmp_path):
    nid = storage.create(tmp_path, "甲")
    d = tmp_path / nid / "设定"
    d.mkdir()
    (d / "总纲.md").write_bytes("中文设定".encode("gbk"))
    with pytest.raises(InvalidInput, match="UTF-8"):
        storage.read_docs(tmp_path, nid, NAMES)


def test_read_card_chapters_gbk_file_raises_invalid_input(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "卡")
    d = chapter_dir(tmp_path, nid, "abc")
    d.mkdir()
    (d / "0001.md").write_bytes("# 标题\n\n正文内容".encode("gbk"))
    with pytest.raises(InvalidInput, match="UTF-8"):
        storage.read_card_chapters(tmp_path, nid, "abc")


def test_get_meta_missing_title_gives_empty_string(tmp_path):
    nid = storage.create(tmp_path, "甲")
    (tmp_path / nid / "novel.json").write_text("{}", encoding="utf-8")
    assert storage.get_meta(tmp_path, nid) == {"title": "", "created_at": ""}


@pytest.mark.parametrize("content", [b"[1, 2]", b"{bad json", '{"title": "中文"}'.encode("gbk")])
def test_get_meta_non_object_or_broken_json_raises_invalid_input(tmp_path, content):
    nid = storage.create(tmp_path, "甲")
    (tmp_path / nid / "novel.json").write_bytes(content)
    with pytest.raises(InvalidInput):
        storage.get_meta(tmp_path, nid)


def test_list_all_skips_broken_novel_json(tmp_path):
    good = storage.create(tmp_path, "好")
    for i, content in enumerate([b"[1, 2]", b"{bad json", '{"title": "中文"}'.encode("gbk")]):
        bad = f"{i + 1:032x}"
        (tmp_path / bad).mkdir()
        (tmp_path / bad / "novel.json").write_bytes(content)
    assert [n["novel_id"] for n in storage.list_all(tmp_path)] == [good]


# ---- 规划：卷纲与故事卡 ----


def card_dir(root, nid):
    return root / nid / "规划" / "卷01" / "故事卡"


def chapter_dir(root, nid, card_id):
    return card_dir(root, nid) / card_id


def test_outline_missing_is_empty_string(tmp_path):
    nid = storage.create(tmp_path, "甲")
    assert storage.read_outline(tmp_path, nid) == ""


def test_outline_roundtrip_overwrite_and_location(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.write_outline(tmp_path, nid, "# 第一卷\n\n主线")
    assert storage.read_outline(tmp_path, nid) == "# 第一卷\n\n主线"
    assert (tmp_path / nid / "规划" / "卷01" / "卷纲.md").is_file()
    storage.write_outline(tmp_path, nid, "新的")
    assert storage.read_outline(tmp_path, nid) == "新的"


@pytest.mark.parametrize("blank", ["", "  \n\t "])
def test_outline_blank_rejected(tmp_path, blank):
    nid = storage.create(tmp_path, "甲")
    with pytest.raises(InvalidInput):
        storage.write_outline(tmp_path, nid, blank)
    assert storage.read_outline(tmp_path, nid) == ""


def test_card_roundtrip_with_position(tmp_path):
    nid = storage.create(tmp_path, "甲")
    assert storage.add_card(tmp_path, nid, "abc", "开头", "  主角出场\n") == {
        "id": "abc",
        "position": "开头",
        "title": "主角出场",
        "body": "主角出场",
        "status": "施工中",
    }
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "开头",
        "title": "主角出场",
        "body": "主角出场",
        "status": "施工中",
    }
    assert storage.read_cards(tmp_path, nid) == [
        {"id": "abc", "position": "开头", "title": "主角出场", "body": "主角出场", "status": "施工中"}
    ]
    text = (card_dir(tmp_path, nid) / "abc.md").read_text(encoding="utf-8")
    assert "position: 开头" in text


def test_card_roundtrip_without_position_has_no_front_matter(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "随便一张")
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "",
        "title": "随便一张",
        "body": "随便一张",
        "status": "施工中",
    }
    assert "---" not in (card_dir(tmp_path, nid) / "abc.md").read_text(encoding="utf-8")


def test_read_cards_without_directory_is_empty(tmp_path):
    nid = storage.create(tmp_path, "甲")
    assert storage.read_cards(tmp_path, nid) == []


def test_new_card_id_shape(tmp_path):
    nid = storage.create(tmp_path, "甲")
    for _ in range(50):
        cid = storage.new_card_id(tmp_path, nid)
        assert re.fullmatch(r"[0-9a-z]{3}", cid)


def test_new_card_id_retries_on_collision(tmp_path, monkeypatch):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "aaa", "", "x")
    chars = iter("aaabbb")  # 第一轮撞上 aaa，第二轮 bbb
    monkeypatch.setattr(storage.secrets, "choice", lambda seq: next(chars))
    assert storage.new_card_id(tmp_path, nid) == "bbb"


def test_read_cards_order_by_position_then_id(tmp_path):
    nid = storage.create(tmp_path, "甲")
    for cid, pos in [("e55", ""), ("d44", "卷末尾"), ("c33", "卷中部"), ("b22", "开头"), ("a11", "")]:
        storage.add_card(tmp_path, nid, cid, pos, "内容" + cid)
    storage.add_card(tmp_path, nid, "a00", "开头", "x")
    assert [c["id"] for c in storage.read_cards(tmp_path, nid)] == ["a00", "b22", "c33", "d44", "a11", "e55"]


@pytest.mark.parametrize("pos", ["中间", "开头 ", "None"])
def test_invalid_position_rejected(tmp_path, pos):
    nid = storage.create(tmp_path, "甲")
    with pytest.raises(InvalidInput):
        storage.add_card(tmp_path, nid, "abc", pos, "x")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    with pytest.raises(InvalidInput):
        storage.write_card(tmp_path, nid, "abc", pos, "y")


@pytest.mark.parametrize("body", ["", " \n "])
def test_empty_body_rejected(tmp_path, body):
    nid = storage.create(tmp_path, "甲")
    with pytest.raises(InvalidInput):
        storage.add_card(tmp_path, nid, "abc", "", body)
    storage.add_card(tmp_path, nid, "abc", "", "x")
    with pytest.raises(InvalidInput):
        storage.write_card(tmp_path, nid, "abc", "", body)


@pytest.mark.parametrize("bad", ["../x", "ABC", "ab", "a" * 9, "a/b", "", "ab.", "ａｂｃ"])
def test_invalid_card_id_rejected(tmp_path, bad):
    nid = storage.create(tmp_path, "甲")
    for call in (
        lambda: storage.add_card(tmp_path, nid, bad, "", "x"),
        lambda: storage.write_card(tmp_path, nid, bad, "", "x"),
        lambda: storage.read_card(tmp_path, nid, bad),
        lambda: storage.delete_card(tmp_path, nid, bad),
    ):
        with pytest.raises(InvalidInput):
            call()


def test_add_card_twice_is_invalid_input_and_keeps_original(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "原")
    with pytest.raises(InvalidInput):
        storage.add_card(tmp_path, nid, "abc", "", "新")
    assert storage.read_card(tmp_path, nid, "abc")["body"] == "原"


def test_write_card_overwrites_keeping_id(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "开头", "旧")
    storage.write_card(tmp_path, nid, "abc", "卷末尾", "新")
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "卷末尾",
        "title": "新",
        "body": "新",
        "status": "施工中",
    }
    storage.write_card(tmp_path, nid, "abc", "", "无位置")
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "",
        "title": "无位置",
        "body": "无位置",
        "status": "施工中",
    }
    assert len(storage.read_cards(tmp_path, nid)) == 1


def test_missing_card_is_not_found(tmp_path):
    nid = storage.create(tmp_path, "甲")
    with pytest.raises(NotFound):
        storage.write_card(tmp_path, nid, "abc", "", "x")
    with pytest.raises(NotFound):
        storage.read_card(tmp_path, nid, "abc")
    assert not card_dir(tmp_path, nid).exists()


def test_delete_card(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    storage.delete_card(tmp_path, nid, "abc")
    with pytest.raises(NotFound):
        storage.read_card(tmp_path, nid, "abc")
    assert storage.read_cards(tmp_path, nid) == []
    with pytest.raises(NotFound):
        storage.delete_card(tmp_path, nid, "abc")


def test_delete_card_also_deletes_its_chapter_folder(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    storage.add_card(tmp_path, nid, "def", "", "y")
    storage.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    storage.add_card_chapter(tmp_path, nid, "def", "一", "b")
    storage.delete_card(tmp_path, nid, "abc")
    assert not chapter_dir(tmp_path, nid, "abc").exists()
    assert [c["no"] for c in storage.read_card_chapters(tmp_path, nid, "def")] == [1]  # 别的卡的章不受影响


def test_read_cards_does_not_treat_chapter_folder_as_a_card(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    storage.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    assert [c["id"] for c in storage.read_cards(tmp_path, nid)] == ["abc"]


def test_read_cards_ignores_non_ascii_and_badly_shaped_names(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    d = card_dir(tmp_path, nid)
    for name in ["笔记.md", "ａｂｃ.md", "ABC.md", "ab.md", "abc.txt", "abcdefghi.md"]:
        (d / name).write_text("杂", encoding="utf-8")
    assert [c["id"] for c in storage.read_cards(tmp_path, nid)] == ["abc"]


def test_hand_edited_card_without_position_or_with_bad_position(tmp_path):
    nid = storage.create(tmp_path, "甲")
    d = card_dir(tmp_path, nid)
    d.mkdir(parents=True)
    (d / "aaa.md").write_text("---\ntitle: 手写\n---\n只有别的字段\n", encoding="utf-8")
    (d / "bbb.md").write_text("---\nposition: 随便\n---\n位置乱写\n", encoding="utf-8")
    assert storage.read_card(tmp_path, nid, "aaa") == {
        "id": "aaa",
        "position": "",
        "title": "只有别的字段",
        "body": "只有别的字段",
        "status": "施工中",
    }
    assert storage.read_card(tmp_path, nid, "bbb") == {
        "id": "bbb",
        "position": "",
        "title": "位置乱写",
        "body": "位置乱写",
        "status": "施工中",
    }


def test_hand_edited_card_with_broken_front_matter_is_all_body(tmp_path):
    nid = storage.create(tmp_path, "甲")
    d = card_dir(tmp_path, nid)
    d.mkdir(parents=True)
    raw = "---\nposition: [\n---\n正文"
    (d / "abc.md").write_text(raw, encoding="utf-8")
    card = storage.read_card(tmp_path, nid, "abc")
    assert card["position"] == "" and card["body"] == raw
    assert len(storage.read_cards(tmp_path, nid)) == 1


def test_planning_on_missing_novel_is_not_found(tmp_path):
    for call in (
        lambda: storage.read_outline(tmp_path, MISSING),
        lambda: storage.write_outline(tmp_path, MISSING, "x"),
        lambda: storage.new_card_id(tmp_path, MISSING),
        lambda: storage.add_card(tmp_path, MISSING, "abc", "", "x"),
        lambda: storage.write_card(tmp_path, MISSING, "abc", "", "x"),
        lambda: storage.delete_card(tmp_path, MISSING, "abc"),
        lambda: storage.read_card(tmp_path, MISSING, "abc"),
        lambda: storage.read_cards(tmp_path, MISSING),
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
    assert storage.card_title(body) == title


def test_card_title_in_add_read_card_and_read_cards(tmp_path):
    nid = storage.create(tmp_path, "甲")
    assert storage.add_card(tmp_path, nid, "abc", "开头", "\n## 标题行\n细节")["title"] == "标题行"
    assert storage.read_card(tmp_path, nid, "abc")["title"] == "标题行"
    storage.add_card(tmp_path, nid, "bcd", "", "无井号\n细节")
    assert {c["id"]: c["title"] for c in storage.read_cards(tmp_path, nid)} == {"abc": "标题行", "bcd": "无井号"}


# ---- 改名 / 删除 ----


def test_rename_changes_title_only_and_keeps_created_at(tmp_path):
    nid = storage.create(tmp_path, "旧名")
    before = storage.get_meta(tmp_path, nid)
    storage.rename(tmp_path, nid, "  新名  ")
    after = storage.get_meta(tmp_path, nid)
    assert after == {"title": "新名", "created_at": before["created_at"]}
    assert [n["title"] for n in storage.list_all(tmp_path)] == ["新名"]
    assert [p.name for p in (tmp_path / nid).iterdir()] == ["novel.json"]  # 没留下临时文件


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_rename_blank_title_is_invalid_and_keeps_old(tmp_path, blank):
    nid = storage.create(tmp_path, "旧名")
    with pytest.raises(InvalidInput):
        storage.rename(tmp_path, nid, blank)
    assert storage.get_meta(tmp_path, nid)["title"] == "旧名"


def test_rename_missing_or_bad_id(tmp_path):
    with pytest.raises(NotFound):
        storage.rename(tmp_path, "0" * 32, "名")
    with pytest.raises(InvalidInput):
        storage.rename(tmp_path, "../x", "名")


def test_delete_removes_whole_novel_dir_only(tmp_path):
    a = storage.create(tmp_path, "甲")
    b = storage.create(tmp_path, "乙")
    storage.add_card(tmp_path, a, "abc", "", "卡")
    storage.add_card_chapter(tmp_path, a, "abc", "章", "正文")
    storage.write_docs(tmp_path, a, {"总纲": "x"}, ["总纲"])
    with storage.checkpoints(tmp_path, a):
        pass
    (tmp_path / "other.txt").write_text("别动", encoding="utf-8")
    storage.delete(tmp_path, a)
    assert not (tmp_path / a).exists()
    assert [n["novel_id"] for n in storage.list_all(tmp_path)] == [b]
    assert (tmp_path / "other.txt").read_text(encoding="utf-8") == "别动"
    assert storage.get_meta(tmp_path, b)["title"] == "乙"
    with pytest.raises(NotFound):
        storage.delete(tmp_path, a)


def test_delete_bad_id_touches_nothing(tmp_path):
    nid = storage.create(tmp_path, "甲")
    for bad in ("..", "../" + nid, nid.upper(), ""):
        with pytest.raises(InvalidInput):
            storage.delete(tmp_path, bad)
    assert (tmp_path / nid / "novel.json").is_file()


# ---- 页面选的模型：root/settings.json ----


def test_model_choice_roundtrip_and_missing(tmp_path):
    assert storage.read_model_choice(tmp_path) is None
    storage.write_model_choice(tmp_path, "google", "gem-1")
    assert storage.read_model_choice(tmp_path) == {"provider": "google", "model": "gem-1"}
    storage.write_model_choice(tmp_path, "deepseek", "deepseek-chat")
    assert storage.read_model_choice(tmp_path) == {"provider": "deepseek", "model": "deepseek-chat"}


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
    assert storage.read_model_choice(tmp_path) is None


def test_model_choice_write_creates_missing_root(tmp_path):
    root = tmp_path / "a" / "b"
    storage.write_model_choice(root, "google", "m")
    assert storage.read_model_choice(root) == {"provider": "google", "model": "m"}


def test_list_all_ignores_settings_json(tmp_path):
    storage.write_model_choice(tmp_path, "google", "m")
    assert storage.list_all(tmp_path) == []
    nid = storage.create(tmp_path, "书")
    assert [n["novel_id"] for n in storage.list_all(tmp_path)] == [nid]


# ---- 卡的状态 ----


def test_card_status_defaults_to_in_progress_and_is_not_written(tmp_path):
    nid = storage.create(tmp_path, "甲")
    assert storage.add_card(tmp_path, nid, "abc", "开头", "x")["status"] == "施工中"
    assert "status" not in (card_dir(tmp_path, nid) / "abc.md").read_text(encoding="utf-8")
    assert storage.read_card(tmp_path, nid, "abc")["status"] == "施工中"


def test_set_card_status_roundtrip_with_and_without_position(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "开头", "x")
    storage.add_card(tmp_path, nid, "def", "", "y")
    for cid in ("abc", "def"):
        storage.set_card_status(tmp_path, nid, cid, "已完成")
        assert storage.read_card(tmp_path, nid, cid)["status"] == "已完成"
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "开头",
        "title": "x",
        "body": "x",
        "status": "已完成",
    }
    assert {c["id"]: c["status"] for c in storage.read_cards(tmp_path, nid)} == {"abc": "已完成", "def": "已完成"}
    storage.set_card_status(tmp_path, nid, "def", "施工中")
    assert storage.read_card(tmp_path, nid, "def") == {
        "id": "def",
        "position": "",
        "title": "y",
        "body": "y",
        "status": "施工中",
    }
    assert "---" not in (card_dir(tmp_path, nid) / "def.md").read_text(encoding="utf-8")  # 改回默认值就不再落盘


def test_set_card_status_rejects_bad_value_and_missing_card(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    with pytest.raises(InvalidInput):
        storage.set_card_status(tmp_path, nid, "abc", "进行中")
    assert storage.read_card(tmp_path, nid, "abc")["status"] == "施工中"
    with pytest.raises(NotFound):
        storage.set_card_status(tmp_path, nid, "zzz", "已完成")


def test_write_card_keeps_status(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "开头", "旧")
    storage.set_card_status(tmp_path, nid, "abc", "已完成")
    storage.write_card(tmp_path, nid, "abc", "卷末尾", "新")
    assert storage.read_card(tmp_path, nid, "abc") == {
        "id": "abc",
        "position": "卷末尾",
        "title": "新",
        "body": "新",
        "status": "已完成",
    }


def test_hand_edited_card_with_bad_status_is_in_progress(tmp_path):
    nid = storage.create(tmp_path, "甲")
    d = card_dir(tmp_path, nid)
    d.mkdir(parents=True)
    (d / "abc.md").write_text("---\nstatus: 随便\n---\n正文\n", encoding="utf-8")
    assert storage.read_card(tmp_path, nid, "abc")["status"] == "施工中"


# ---- 卡下的章 ----


def test_card_without_chapters_reads_empty_and_missing_card_is_not_found(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    assert storage.read_card_chapters(tmp_path, nid, "abc") == []
    with pytest.raises(NotFound):
        storage.read_card_chapters(tmp_path, nid, "zzz")
    with pytest.raises(NotFound):
        storage.add_card_chapter(tmp_path, nid, "zzz", "T", "B")
    assert not chapter_dir(tmp_path, nid, "zzz").exists()


def test_add_card_chapter_writes_a_numbered_file_with_title_on_the_first_line(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    ch = storage.add_card_chapter(tmp_path, nid, "abc", "初入山门", "林风走进青云山。")
    assert ch == {"no": 1, "title": "初入山门", "body": "林风走进青云山。"}
    assert (chapter_dir(tmp_path, nid, "abc") / "0001.md").read_bytes() == "# 初入山门\n\n林风走进青云山。".encode(
        "utf-8"
    )
    assert [p.name for p in chapter_dir(tmp_path, nid, "abc").iterdir()] == ["0001.md"]


def test_card_chapter_numbers_are_max_plus_one_and_body_roundtrips_exactly(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    body = "第一段\n\n第二段\n"
    storage.add_card_chapter(tmp_path, nid, "abc", "一", body)
    assert storage.add_card_chapter(tmp_path, nid, "abc", "二", "# 小标题开头的正文")["no"] == 2
    assert storage.add_card_chapter(tmp_path, nid, "abc", "空章", "")["no"] == 3
    assert storage.read_card_chapters(tmp_path, nid, "abc") == [
        {"no": 1, "title": "一", "body": body},
        {"no": 2, "title": "二", "body": "# 小标题开头的正文"},
        {"no": 3, "title": "空章", "body": ""},
    ]


def test_card_chapter_no_ignores_other_files_and_survives_manual_deletion(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    storage.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    storage.add_card_chapter(tmp_path, nid, "abc", "二", "b")
    d = chapter_dir(tmp_path, nid, "abc")
    (d / "notes.md").write_text("x", encoding="utf-8")
    (d / "0009.tmp").write_text("x", encoding="utf-8")
    (d / "0001.md").unlink()  # 用户手动删了第一章：仍然是最大值加一
    assert storage.add_card_chapter(tmp_path, nid, "abc", "三", "c")["no"] == 3
    assert [c["no"] for c in storage.read_card_chapters(tmp_path, nid, "abc")] == [2, 3]


def test_card_chapters_are_per_card(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    storage.add_card(tmp_path, nid, "def", "", "y")
    storage.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    assert storage.add_card_chapter(tmp_path, nid, "def", "一", "b")["no"] == 1
    assert [c["body"] for c in storage.read_card_chapters(tmp_path, nid, "def")] == ["b"]


def test_newline_in_card_chapter_title_becomes_a_space(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    ch = storage.add_card_chapter(tmp_path, nid, "abc", "第一行\n第二行", "正文")
    assert (
        ch["title"] == "第一行 第二行"
        and storage.read_card_chapters(tmp_path, nid, "abc")[0]["title"] == "第一行 第二行"
    )


def test_hand_edited_card_chapter_without_title_line_is_all_body_and_does_not_raise(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    d = chapter_dir(tmp_path, nid, "abc")
    d.mkdir()
    (d / "0001.md").write_text("没有标题行的正文\n第二行", encoding="utf-8")
    assert storage.read_card_chapters(tmp_path, nid, "abc") == [
        {"no": 1, "title": "", "body": "没有标题行的正文\n第二行"}
    ]


def test_card_chapter_blank_line_after_title_is_not_body(tmp_path):
    nid = storage.create(tmp_path, "甲")
    storage.add_card(tmp_path, nid, "abc", "", "x")
    d = chapter_dir(tmp_path, nid, "abc")
    d.mkdir()
    (d / "0001.md").write_text("# 标题\n\n正文", encoding="utf-8")
    (d / "0002.md").write_text("# 无空行\n正文", encoding="utf-8")
    assert storage.read_card_chapters(tmp_path, nid, "abc") == [
        {"no": 1, "title": "标题", "body": "正文"},
        {"no": 2, "title": "无空行", "body": "正文"},
    ]
