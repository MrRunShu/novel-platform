"""设定按类别文件夹存储：设定/<类别>/<名字>.md；派系是"角色设计"里的一份，人物是文件里的 "## 人名" 小节。"""

import os
import threading

import pytest

from novel_platform.storage import docs, novels
from novel_platform.errors import InvalidInput, NotFound

CATS = {"总纲": "故事基础", "主角派系": "角色设计", "敌对派系": "角色设计", "世界观": "世界设定"}


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "书")


def docs_dir(tmp_path, nid):
    return tmp_path / nid / "设定"


def put(tmp_path, nid, cat, name, text="x"):
    d = docs_dir(tmp_path, nid) / cat
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(text, encoding="utf-8")


# ---- has_content ----


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", False),
        ("  \n\t\n", False),
        ("# 主角派系", False),
        ("# 标题\n\n## 人名\n  \n", False),
        ("# 标题\n正文", True),
        ("只有一行", True),
        ("#不是标题也算标题行", False),
    ],
)
def test_has_content(text, expected):
    assert docs.has_content(text) is expected


# ---- list_docs ----


def test_list_docs_without_any_file_lists_registered_in_order_with_empty_text(tmp_path, nid):
    listed = docs.list_docs(tmp_path, nid, CATS)
    assert [(d["name"], d["category"], d["text"]) for d in listed] == [
        ("总纲", "故事基础", ""),
        ("主角派系", "角色设计", ""),
        ("敌对派系", "角色设计", ""),
        ("世界观", "世界设定", ""),
    ]


def test_list_docs_reads_text_and_adds_unregistered_files_after_registered_in_same_category(tmp_path, nid):
    put(tmp_path, nid, "角色设计", "主角派系", "主角")
    put(tmp_path, nid, "角色设计", "乙派", "b")
    put(tmp_path, nid, "角色设计", "甲派", "a")
    listed = docs.list_docs(tmp_path, nid, CATS)
    assert [d["name"] for d in listed] == ["总纲", "主角派系", "敌对派系", "乙派", "甲派", "世界观"]
    assert listed[1]["text"] == "主角" and listed[3]["category"] == "角色设计"


def test_list_docs_new_categories_after_registered_ordered_by_creation_time_then_name(tmp_path, nid):
    put(tmp_path, nid, "乙类", "乙1")
    put(tmp_path, nid, "甲类", "甲1")
    put(tmp_path, nid, "丙类", "丙1")
    names = [d["name"] for d in docs.list_docs(tmp_path, nid, CATS)]
    assert names[:4] == ["总纲", "主角派系", "敌对派系", "世界观"]
    extra = names[4:]
    assert sorted(extra) == ["丙1", "乙1", "甲1"]
    ctimes = {c: (docs_dir(tmp_path, nid) / c).stat().st_ctime for c in ("乙类", "甲类", "丙类")}
    expected = [f"{c[0]}1" for c in sorted(ctimes, key=lambda c: (ctimes[c], c))]
    assert extra == expected


def test_list_docs_skips_invalid_names_and_non_md(tmp_path, nid):
    put(tmp_path, nid, "角色设计", "好派")
    d = docs_dir(tmp_path, nid) / "角色设计"
    (d / "笔记.txt").write_text("x", encoding="utf-8")
    (d / ("长" * 31 + ".md")).write_text("x", encoding="utf-8")
    (d / "子目录.md").mkdir()
    (docs_dir(tmp_path, nid) / ("长" * 31)).mkdir()
    (docs_dir(tmp_path, nid) / ("长" * 31) / "x.md").write_text("x", encoding="utf-8")
    (docs_dir(tmp_path, nid) / "散落.md").write_text("x", encoding="utf-8")  # 不在类别文件夹里：不是设定
    names = [d["name"] for d in docs.list_docs(tmp_path, nid, CATS)]
    assert "好派" in names
    assert not {"笔记", "子目录", "x", "散落"} & set(names) and len(names) == 5


def test_list_docs_non_utf8_file_is_invalid_input(tmp_path, nid):
    d = docs_dir(tmp_path, nid) / "角色设计"
    d.mkdir(parents=True)
    (d / "主角派系.md").write_bytes("中文".encode("gbk"))
    with pytest.raises(InvalidInput):
        docs.list_docs(tmp_path, nid, CATS)


def test_list_docs_duplicate_name_in_two_folders_listed_once(tmp_path, nid):
    put(tmp_path, nid, "角色设计", "甲派")
    put(tmp_path, nid, "别处", "甲派")
    assert [d["name"] for d in docs.list_docs(tmp_path, nid, CATS)].count("甲派") == 1


def test_list_docs_missing_novel_and_bad_id(tmp_path):
    with pytest.raises(NotFound):
        docs.list_docs(tmp_path, "0" * 32, CATS)
    with pytest.raises(InvalidInput):
        docs.list_docs(tmp_path, "../x", CATS)


# ---- doc_path / read_doc / write_doc ----


def test_doc_path_registered_does_not_need_the_file(tmp_path, nid):
    assert docs.doc_path(tmp_path, nid, "总纲", CATS) == docs_dir(tmp_path, nid) / "故事基础" / "总纲.md"


def test_doc_path_finds_unregistered_in_any_category_and_not_found_otherwise(tmp_path, nid):
    put(tmp_path, nid, "新类", "新设定")
    assert docs.doc_path(tmp_path, nid, "新设定", CATS) == docs_dir(tmp_path, nid) / "新类" / "新设定.md"
    with pytest.raises(NotFound):
        docs.doc_path(tmp_path, nid, "没有这份", CATS)


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "", " ", "a?b", "长" * 31, "CON"])
def test_doc_path_rejects_bad_names(tmp_path, nid, bad):
    with pytest.raises(InvalidInput):
        docs.doc_path(tmp_path, nid, bad, CATS)


def test_read_doc_missing_registered_is_empty_and_roundtrip_overwrites(tmp_path, nid):
    assert docs.read_doc(tmp_path, nid, "总纲", CATS) == ""
    docs.write_doc(tmp_path, nid, "总纲", "v1\n第二行", CATS)
    docs.write_doc(tmp_path, nid, "总纲", "v2", CATS)
    assert docs.read_doc(tmp_path, nid, "总纲", CATS) == "v2"
    assert (docs_dir(tmp_path, nid) / "故事基础" / "总纲.md").read_bytes() == b"v2"


def test_write_doc_unregistered_overwrites_existing_and_rejects_unknown(tmp_path, nid):
    put(tmp_path, nid, "新类", "新设定", "旧")
    docs.write_doc(tmp_path, nid, "新设定", "新", CATS)
    assert docs.read_doc(tmp_path, nid, "新设定", CATS) == "新"
    with pytest.raises(NotFound):
        docs.write_doc(tmp_path, nid, "不存在", "x", CATS)
    assert not (docs_dir(tmp_path, nid) / "不存在.md").exists()


def test_write_doc_leaves_no_temp_files(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "总纲", "a", CATS)
    docs.write_doc(tmp_path, nid, "总纲", "b", CATS)
    assert os.listdir(docs_dir(tmp_path, nid) / "故事基础") == ["总纲.md"]


def test_read_doc_non_utf8_is_invalid_input(tmp_path, nid):
    put(tmp_path, nid, "故事基础", "总纲")
    (docs_dir(tmp_path, nid) / "故事基础" / "总纲.md").write_bytes("中文".encode("gbk"))
    with pytest.raises(InvalidInput):
        docs.read_doc(tmp_path, nid, "总纲", CATS)


# ---- create_doc ----


def test_create_doc_makes_category_folder_and_file(tmp_path, nid):
    docs.create_doc(tmp_path, nid, "魔法", "火系", "# 火系\n内容", CATS)
    assert (docs_dir(tmp_path, nid) / "魔法" / "火系.md").read_text(encoding="utf-8") == "# 火系\n内容"
    assert docs.read_doc(tmp_path, nid, "火系", CATS) == "# 火系\n内容"


def test_create_doc_duplicate_name_any_category_is_invalid_and_keeps_original(tmp_path, nid):
    docs.create_doc(tmp_path, nid, "魔法", "火系", "原", CATS)
    with pytest.raises(InvalidInput):
        docs.create_doc(tmp_path, nid, "魔法", "火系", "新", CATS)
    with pytest.raises(InvalidInput):
        docs.create_doc(tmp_path, nid, "别类", "火系", "新", CATS)
    assert docs.read_doc(tmp_path, nid, "火系", CATS) == "原"
    assert not (docs_dir(tmp_path, nid) / "别类").exists()


def test_create_doc_name_of_a_registered_doc_is_taken_even_without_file(tmp_path, nid):
    with pytest.raises(InvalidInput):
        docs.create_doc(tmp_path, nid, "别类", "总纲", "x", CATS)


@pytest.mark.parametrize(("category", "name"), [("../x", "a"), ("魔法", "a/b"), ("a?b", "x"), ("魔法", ""), ("", "x")])
def test_create_doc_rejects_bad_category_or_name(tmp_path, nid, category, name):
    with pytest.raises(InvalidInput):
        docs.create_doc(tmp_path, nid, category, name, "x", CATS)
    assert not list(docs_dir(tmp_path, nid).glob("**/*.md")) if docs_dir(tmp_path, nid).exists() else True


def test_create_doc_missing_novel(tmp_path):
    with pytest.raises(NotFound):
        docs.create_doc(tmp_path, "0" * 32, "魔法", "火系", "x", CATS)


# ---- create_faction / ensure_default_factions ----


def test_create_faction_makes_zero_byte_file_in_character_category(tmp_path, nid):
    docs.create_faction(tmp_path, nid, "第三派", CATS)
    path = docs_dir(tmp_path, nid) / "角色设计" / "第三派.md"
    assert path.read_bytes() == b""
    assert not docs.has_content(docs.read_doc(tmp_path, nid, "第三派", CATS))
    assert {"name": "第三派", "category": "角色设计", "text": ""} in docs.list_docs(tmp_path, nid, CATS)


def test_create_faction_duplicates_and_bad_names(tmp_path, nid):
    docs.create_faction(tmp_path, nid, "第三派", CATS)
    for dup in ("第三派", "主角派系", "总纲"):  # 重名、与指导文件重名、与别类重名
        with pytest.raises(InvalidInput):
            docs.create_faction(tmp_path, nid, dup, CATS)
    for bad in ("a/b", "", "x" * 31, "a:b"):
        with pytest.raises(InvalidInput):
            docs.create_faction(tmp_path, nid, bad, CATS)


def test_ensure_default_factions_creates_only_character_docs_and_keeps_existing(tmp_path, nid):
    put(tmp_path, nid, "角色设计", "主角派系", "已有内容")
    docs.ensure_default_factions(tmp_path, nid, CATS)
    docs.ensure_default_factions(tmp_path, nid, CATS)  # 重复调用无害
    d = docs_dir(tmp_path, nid)
    assert (d / "角色设计" / "主角派系.md").read_text(encoding="utf-8") == "已有内容"
    assert (d / "角色设计" / "敌对派系.md").read_bytes() == b""
    assert not (d / "故事基础").exists() and not (d / "世界设定").exists()


def test_ensure_default_factions_on_missing_novel(tmp_path):
    with pytest.raises(NotFound):
        docs.ensure_default_factions(tmp_path, "0" * 32, CATS)


# ---- split_doc / join_doc ----


def test_split_doc_empty_and_no_sections_is_all_intro():
    assert docs.split_doc("") == ("", [])
    assert docs.split_doc("\n\n只有前言\n第二行\n\n") == ("只有前言\n第二行", [])


def test_split_doc_intro_people_tags_and_bodies():
    text = "# 主角派系\n\n介绍一\n\n## 林风\n标签：主角、主角团, 剑修，\n\n少年。\n\n他很倔。\n\n## 陈玄\n没有标签行\n"
    intro, people = docs.split_doc(text)
    assert intro == "# 主角派系\n\n介绍一"
    assert people == [
        {"name": "林风", "tags": ["主角", "主角团", "剑修"], "body": "少年。\n\n他很倔。"},
        {"name": "陈玄", "tags": [], "body": "没有标签行"},
    ]


def test_split_doc_h3_does_not_split_and_name_only_section():
    intro, people = docs.split_doc("## 甲\n正文\n### 小节\n更多\n## 乙")
    assert intro == ""
    assert people == [
        {"name": "甲", "tags": [], "body": "正文\n### 小节\n更多"},
        {"name": "乙", "tags": [], "body": ""},
    ]


def test_split_doc_accepts_ascii_colon_and_tags_line_after_blank_line():
    _, people = docs.split_doc("## 甲\n\n标签:a、b\n正文")
    assert people[0]["tags"] == ["a", "b"] and people[0]["body"] == "正文"


def test_split_doc_handles_crlf():
    intro, people = docs.split_doc("前言\r\n## 甲\r\n标签：x\r\n正文\r\n")
    assert intro == "前言" and people == [{"name": "甲", "tags": ["x"], "body": "正文"}]


CANONICAL = "# 派系\n\n介绍\n\n## 林风\n标签：主角、主角团\n\n少年。\n\n他很倔。\n\n## 陈玄\n\n没有标签\n\n## 空人\n"


def test_join_doc_is_inverse_and_idempotent_on_canonical_text():
    assert docs.join_doc(*docs.split_doc(CANONICAL)) == CANONICAL
    messy = "介绍\n\n\n## 甲\n标签： a ，b\n\n\n正文\n\n\n"
    once = docs.join_doc(*docs.split_doc(messy))
    assert docs.join_doc(*docs.split_doc(once)) == once
    assert docs.split_doc(once) == docs.split_doc(messy)


def test_join_doc_empty_and_intro_only_and_people_only():
    assert docs.join_doc("", []) == ""
    assert docs.join_doc("\n介绍\n", []) == "介绍\n"
    assert docs.join_doc("", [{"name": "甲", "tags": [], "body": "x"}]) == "## 甲\n\nx\n"


# ---- add_person / set_person / set_faction_intro ----


def test_add_person_appends_to_end_keeping_intro_and_people(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "主角派系", CANONICAL, CATS)
    docs.add_person(tmp_path, nid, "主角派系", {"name": "新人", "tags": ["配角"], "body": "刚来"}, CATS)
    intro, people = docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))
    assert intro == "# 派系\n\n介绍"
    assert [p["name"] for p in people] == ["林风", "陈玄", "空人", "新人"]
    assert people[-1] == {"name": "新人", "tags": ["配角"], "body": "刚来"}


def test_add_person_to_empty_faction_file_and_defaults(tmp_path, nid):
    docs.create_faction(tmp_path, nid, "新派", CATS)
    docs.add_person(tmp_path, nid, "新派", {"name": "甲"}, CATS)
    assert docs.split_doc(docs.read_doc(tmp_path, nid, "新派", CATS)) == (
        "",
        [{"name": "甲", "tags": [], "body": ""}],
    )


def test_add_person_duplicate_in_same_faction_rejected_but_other_faction_allowed(tmp_path, nid):
    docs.add_person(tmp_path, nid, "主角派系", {"name": "甲", "tags": [], "body": "a"}, CATS)
    with pytest.raises(InvalidInput):
        docs.add_person(tmp_path, nid, "主角派系", {"name": "甲", "tags": [], "body": "b"}, CATS)
    assert docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))[1][0]["body"] == "a"
    docs.add_person(tmp_path, nid, "敌对派系", {"name": "甲", "tags": [], "body": "c"}, CATS)


@pytest.mark.parametrize(
    "person",
    [
        {"name": ""},
        {"name": "  "},
        {"name": "两\n行"},
        {"name": "带#号"},
        {"name": "长" * 31},
        {"name": "甲", "tags": ["a、b"]},
        {"name": "甲", "tags": [""]},
        {"name": "甲", "tags": ["a\nb"]},
        {"name": "甲", "body": "前\n## 乙\n后"},
        {"tags": ["a"]},
    ],
)
def test_add_person_rejects_bad_person_and_writes_nothing(tmp_path, nid, person):
    with pytest.raises(InvalidInput):
        docs.add_person(tmp_path, nid, "主角派系", person, CATS)
    assert docs.read_doc(tmp_path, nid, "主角派系", CATS) == ""


def test_add_person_to_unknown_faction_is_not_found(tmp_path, nid):
    with pytest.raises(NotFound):
        docs.add_person(tmp_path, nid, "没有派系", {"name": "甲"}, CATS)


def test_add_person_to_author_created_faction_in_unregistered_category(tmp_path, nid):
    put(tmp_path, nid, "自建类", "自建派", "")
    docs.add_person(tmp_path, nid, "自建派", {"name": "甲", "tags": ["t"]}, CATS)
    assert docs.split_doc(docs.read_doc(tmp_path, nid, "自建派", CATS))[1][0]["tags"] == ["t"]


def test_set_person_replaces_in_place_and_can_rename(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "主角派系", CANONICAL, CATS)
    docs.set_person(tmp_path, nid, "主角派系", "陈玄", {"name": "陈玄子", "tags": ["师父"], "body": "新"}, CATS)
    _, people = docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))
    assert [p["name"] for p in people] == ["林风", "陈玄子", "空人"]
    assert people[1] == {"name": "陈玄子", "tags": ["师父"], "body": "新"}
    assert people[0]["body"] == "少年。\n\n他很倔。"


def test_set_person_missing_is_not_found_and_rename_collision_rejected(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "主角派系", CANONICAL, CATS)
    with pytest.raises(NotFound):
        docs.set_person(tmp_path, nid, "主角派系", "没这人", {"name": "x"}, CATS)
    with pytest.raises(InvalidInput):
        docs.set_person(tmp_path, nid, "主角派系", "陈玄", {"name": "林风"}, CATS)
    docs.set_person(tmp_path, nid, "主角派系", "陈玄", {"name": "陈玄", "body": "同名自改"}, CATS)  # 保持原名可以
    with pytest.raises(InvalidInput):
        docs.set_person(tmp_path, nid, "主角派系", "陈玄", {"name": "坏#名"}, CATS)
    assert [p["name"] for p in docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))[1]] == [
        "林风",
        "陈玄",
        "空人",
    ]


def test_set_faction_intro_replaces_intro_and_keeps_people(tmp_path, nid):
    docs.write_doc(tmp_path, nid, "主角派系", CANONICAL, CATS)
    docs.set_faction_intro(tmp_path, nid, "主角派系", "全新介绍\n第二行", CATS)
    intro, people = docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))
    assert intro == "全新介绍\n第二行" and [p["name"] for p in people] == ["林风", "陈玄", "空人"]


def test_set_faction_intro_on_empty_file_and_clearing_and_h2_rejected(tmp_path, nid):
    docs.set_faction_intro(tmp_path, nid, "主角派系", "介绍", CATS)
    assert docs.read_doc(tmp_path, nid, "主角派系", CATS) == "介绍\n"
    docs.set_faction_intro(tmp_path, nid, "主角派系", "", CATS)
    assert docs.read_doc(tmp_path, nid, "主角派系", CATS) == ""
    with pytest.raises(InvalidInput):
        docs.set_faction_intro(tmp_path, nid, "主角派系", "介绍\n## 偷渡的人物", CATS)
    with pytest.raises(NotFound):
        docs.set_faction_intro(tmp_path, nid, "没有", "x", CATS)


# ---- check_name：设定名和类别名共用 ----


@pytest.mark.parametrize("bad", [".", "..", ".hidden", "a/b", "a\b", "", "  ", "总纲 ", "x" * 31, "CON", "a?b"])
def test_check_name_rejects_unsafe_names(bad):
    with pytest.raises(InvalidInput):
        docs.check_name(bad)


@pytest.mark.parametrize("good", ["总纲", "a.b", "x" * 30, "主角 派系"])
def test_check_name_returns_good_names_unchanged(good):
    assert docs.check_name(good) == good


def test_dot_names_cannot_be_created_as_docs_or_categories(tmp_path, nid):
    for category, name in (("..", "总纲2"), ("设定", ".."), (".git", "x"), ("设定", ".x")):
        with pytest.raises(InvalidInput):
            docs.create_doc(tmp_path, nid, category, name, "x", CATS)


# ---- 并发：派系文件的读—改—写在锁里 ----


def test_concurrent_add_person_keeps_every_person(tmp_path, nid):
    docs.ensure_default_factions(tmp_path, nid, CATS)
    errors = []

    def work(i):
        try:
            docs.add_person(tmp_path, nid, "主角派系", {"name": f"人{i}", "tags": [], "body": f"介绍{i}"}, CATS)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    _, people = docs.split_doc(docs.read_doc(tmp_path, nid, "主角派系", CATS))
    assert sorted(p["name"] for p in people) == sorted(f"人{i}" for i in range(12))
