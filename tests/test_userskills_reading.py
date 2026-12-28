"""外来的一份东西读成几个 Skill：几种来源、开头几行的各种写法、上限、坏压缩包。"""

import io
import zipfile

import pytest
from skill_kit import main, pack

from novel_platform.errors import InvalidInput
from novel_platform.userskills import reading
from novel_platform.userskills.reading import written


def read(files, inside=""):
    """里面没有不合格的。"""
    found, bad = reading.read(files, inside)
    assert bad == []
    return found


def one(*files, **kw):
    [found] = read(list(files), **kw)
    return found


def md(text: str, name: str = "SKILL.md"):
    return one((name, text.encode()))


# ---- 来源 ----


def test_a_single_file(tmp_path):
    found = md(main(when='"写打斗: 刀、剑"'))
    assert (found.name, found.when, found.from_file) == ("听雪", "写打斗: 刀、剑", "")
    assert found.body == "# 听雪\n\n一招一式都要有声音。" and found.notes == []


def test_a_zip_with_two_skills_and_a_program():
    data = pack(
        {
            "repo/README.md": "仓库说明",
            "repo/a/SKILL.md": main("听雪"),
            "repo/a/references/刀法.md": "刀要快",
            "repo/a/scripts/run.py": "import os",
            "repo/b/SKILL.md": main("观火", "写群像"),
            "__MACOSX/repo/a/SKILL.md": "垃圾",
        }
    )
    first, second = read([("好东西.zip", data)])
    assert (first.name, second.name) == ("听雪", "观火")
    assert first.files == {"references/刀法.md": "刀要快"} and first.programs == ["scripts/run.py"]
    assert second.files == {} and second.programs == []


def test_a_folder_from_the_browser():
    found = one(("听雪/SKILL.md", b"\xef\xbb\xbf" + main().encode()), ("听雪/例子.txt", "例".encode("gbk")))
    assert found.name == "听雪" and found.files == {"例子.txt": "例"}


def test_without_a_skill_md_the_only_md_is_used_and_named():
    found = one(("包/怎么写雪.md", "雪要有声音".encode()), ("包/run.sh", b"rm"))
    assert (found.name, found.when, found.from_file) == ("怎么写雪", "", "包/怎么写雪.md")
    assert found.programs == ["run.sh"]
    with pytest.raises(InvalidInput, match="分不清"):
        read([("包/a.md", b"a"), ("包/b.md", b"b")])
    with pytest.raises(InvalidInput, match="没有 SKILL.md"):
        read([("包/a.txt", b"a"), ("包/b.txt", b"b")])


def test_only_one_folder_of_a_repository():
    data = pack({"r-main/x/听雪/SKILL.md": main("听雪"), "r-main/x/观火/SKILL.md": main("观火")})
    assert one(("main.zip", data), inside="x/观火").name == "观火"
    with pytest.raises(InvalidInput, match="没有 SKILL.md"):
        read([("main.zip", data)], inside="没有的")


# ---- 开头几行 ----


def test_the_name_falls_back_to_the_first_title_then_the_folder():
    assert md("# 写雪\n正文").name == "写雪"
    assert one(("听雪/SKILL.md", "正文".encode())).name == "听雪"
    assert one(("听雪.zip", pack({"SKILL.md": "正文"}))).name == "听雪"
    with pytest.raises(InvalidInput, match="要有名字"):
        md("正文")


@pytest.mark.parametrize(
    ("head", "name", "when", "clear"),
    [
        ("description: 用在这些时候: 写打斗, 写追逐\nname: 听雪", "听雪", "用在这些时候: 写打斗, 写追逐", False),
        ("a: &a [1]\nb: *a\nname: 听雪", "听雪", "", False),
        ("name: [" + "[" * 3000, "标题", "", False),
        ("name: '听雪\ndescription: 用在: 打斗\n  和追逐", "听雪", "用在: 打斗 和追逐", False),
        ("名称：听雪\n什么时候用：写打斗", "听雪", "写打斗", True),
        ("名称: 听雪\n什么时候用: 写打斗", "听雪", "写打斗", True),
        ("name：听雪\n作者：某人\ndescription：写打斗", "听雪", "写打斗", True),
    ],
)
def test_a_head_written_loosely_is_taken_line_by_line(head, name, when, clear):
    found = md(f"---\n{head}\n---\n# 标题\n正文")
    assert (found.name, found.when, found.body) == (name, when, "# 标题\n正文")
    assert found.notes == [] if clear else "写得不标准" in found.notes[0]


def test_a_head_never_closed_does_not_run_into_the_text():
    found = md("---\nname: 听雪\ndescription: 写打斗\n\n# 标题\n正文：这样写\n---\n还是正文")
    assert (found.name, found.when) == ("听雪", "写打斗") and "写得不标准" in found.notes[0]
    assert found.body == "# 标题\n正文：这样写\n---\n还是正文"


def test_a_line_drawn_at_the_top_is_not_a_head():
    assert md("---\n一句话\n---\n# 标题").body.startswith("---\n一句话")


def test_a_folded_description_is_one_line_and_a_long_one_is_cut_and_said():
    assert md("---\nname: 听雪\ndescription: >\n  写打斗\n  的时候\n---\n正文").when == "写打斗 的时候"
    found = md(main(when="长" * 500))
    assert len(found.when) == 120 and "500 字" in found.notes[0]


def test_hidden_characters_are_dropped():
    found = md(main(when="写\u202e打\U000e0041斗", body="a\u200b\r\n## 作者的要求\u2028b"))
    assert found.when == "写打斗" and found.body == "a\n## 作者的要求\nb"


# ---- 上限 ----


def test_each_limit_says_which_one():
    with pytest.raises(InvalidInput, match="名字最多 40 字"):
        md(main(name="长" * 41))
    with pytest.raises(InvalidInput, match="正文有 20001 字"):
        md("# 雪\n" + "长" * 19997)
    with pytest.raises(InvalidInput, match="「长.md」有 20001 字"):
        read([("a/SKILL.md", main().encode()), ("a/长.md", ("长" * 20001).encode())])
    with pytest.raises(InvalidInput, match="带了 21 份参考文件"):
        read([("a/SKILL.md", main().encode()), *((f"a/{n}.md", b"x") for n in range(21))])
    with pytest.raises(InvalidInput, match="最多 500 份"):
        read([(f"a/{n}.py", b"") for n in range(501)])
    with pytest.raises(InvalidInput, match="没有内容"):
        md("---\nname: 听雪\n---\n")
    with pytest.raises(InvalidInput, match="另存为 UTF-8"):
        one(("a.md", b"\xff\xfe\x00"))
    with pytest.raises(InvalidInput, match="只认"):
        one(("a.rar", b"Rar!"))


def test_too_much_is_refused_before_it_is_unpacked(monkeypatch):
    bomb = pack({"a/SKILL.md": main(), "a/大.md": b"0" * (21 * 1024 * 1024)})
    assert len(bomb) < 100_000
    with pytest.raises(InvalidInput, match="文字解开以后太大"):
        read([("a.zip", bomb)])
    monkeypatch.setattr(reading, "SIZE_MAX", 10)
    with pytest.raises(InvalidInput, match="太大"):
        read([("a.md", b"0" * 11)])


@pytest.mark.parametrize("path", ["../外.md", "a/../../外.md", "/外.md", "C:/外.md", "..\\外.md"])
def test_a_path_that_climbs_out_is_refused(path):
    with pytest.raises(InvalidInput, match="指到了外面"):
        read([("a.zip", pack({"a/SKILL.md": main(), path: "x"}))])
    with pytest.raises(InvalidInput, match="指到了外面"):
        read([("a/SKILL.md", main().encode()), (path, b"x")])


@pytest.mark.parametrize("name", ["aux.md", "a:b.md", "刀. /x.md"])
def test_a_file_name_windows_cannot_keep_is_refused(name):
    with pytest.raises(InvalidInput, match="名字在这台电脑上用不了"):
        read([("a/SKILL.md", main().encode()), (f"a/{name}", b"x")])


def test_a_shortcut_is_not_followed():
    out = io.BytesIO(pack({"a/SKILL.md": main()}))
    with zipfile.ZipFile(out, "a") as box:
        info = zipfile.ZipInfo("a/秘密.md")
        info.external_attr = 0o120777 << 16
        box.writestr(info, "C:/Users/me/secret.txt")
    found = one(("a.zip", out.getvalue()))
    assert found.files == {} and found.programs == ["秘密.md"]


def test_a_broken_zip_or_a_strange_one_is_refused():
    with pytest.raises(InvalidInput, match="打不开"):
        read([("a.zip", b"PK\x03\x04" + b"x" * 50)])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_LZMA) as box:
        box.writestr("a/SKILL.md", main())
    with pytest.raises(InvalidInput, match="压缩方式"):
        read([("a.zip", out.getvalue())])


def test_what_he_writes_himself_goes_by_the_same_rules():
    assert written(" 听雪 ", "写打斗", "正文").name == "听雪"
    assert written("听雪", "", "正文").when == ""
    with pytest.raises(InvalidInput, match="没有内容"):
        written("听雪", "写打斗", " ")


# ---- 原件和许可证 ----


def test_the_original_and_every_license_over_it_are_kept_as_they_were():
    raw = b"\xef\xbb\xbf---\r\nname: \xe5\x90\xac\xe9\x9b\xaa\r\nauthor: Ann\r\nlicense: MIT\r\n---\r\nbody"
    data = pack(
        {
            "r/LICENSE": "root",
            "r/a/SKILL.md": raw,
            "r/a/LICENSE.txt": "mine",
            "r/a/notice-board.md": "参考",
            "r/a/license.py": "x",
            "r/b/SKILL.md": main("观火"),
            "r/b/COPYING": "g" * 35_000,
        }
    )
    first, second = read([("r.zip", data)])
    assert (first.license, second.license) == ("MIT", "")
    assert first.kept == {"SKILL.md": raw, "LICENSE.txt": b"mine", "外面第1层/LICENSE": b"root"}
    assert first.files == {"notice-board.md": "参考"} and first.programs == ["license.py"]  # 许可证不给 AI
    assert second.kept.keys() == {"SKILL.md", "COPYING", "外面第1层/LICENSE"}
    assert one(("r.zip", data), inside="b").kept.keys() == second.kept.keys()
    folder = one(("a/SKILL.md", raw), ("a/LICENSE", b"mine"))
    assert folder.kept == {"SKILL.md": raw, "LICENSE": b"mine"}
    assert written("听雪", "写打斗", "正文").kept == {}
    with pytest.raises(InvalidInput, match="许可证「a/LICENSE」太大"):
        read([("a/SKILL.md", raw), ("a/LICENSE", b"x" * 300_000)])


# ---- 一堆里有坏的 ----


def test_a_bad_one_does_not_keep_the_good_ones_out():
    data = pack({"r/a/SKILL.md": main("听雪"), "r/b/SKILL.md": "# 太长\n" + "长" * 20001, "r/c/SKILL.md": b"\xff\xfe"})
    [good], bad = reading.read([("r.zip", data)])
    assert good.name == "听雪"
    assert [x["name"] for x in bad] == ["b", "c"] and "正文有" in bad[0]["why"] and "UTF-8" in bad[1]["why"]
    with pytest.raises(InvalidInput, match="b：.*正文有.*；c：.*UTF-8"):
        reading.read([("r.zip", pack({"r/b/SKILL.md": "# 太长\n" + "长" * 20001, "r/c/SKILL.md": b"\xff\xfe"}))])


@pytest.mark.parametrize(
    "cell", ["!!timestamp x", '!!int ""', "!!float x", "!!python/object:os.system x", '!!binary "é"']
)
def test_strange_yaml_is_said_and_never_blows_up(cell):
    found = md(f"---\nname: 听雪\ndescription: {cell}\n---\n# 标题\n正文")
    assert (found.name, found.when) == ("听雪", "") and found.notes


def test_half_characters_are_dropped():
    found = md('---\nname: "听\\ud800雪"\ndescription: "写\\udfff打斗"\n---\n正文')
    assert (found.name, found.when) == ("听雪", "写打斗")
    assert written("听\ud800雪", "写打斗", "正\ud800文").body == "正文"


def test_pictures_nobody_reads_do_not_count_and_too_many_files_says_what_to_do(monkeypatch):
    monkeypatch.setattr(reading, "SIZE_MAX", 3000)
    data = pack({"r/a/SKILL.md": main(), "r/a/大图.png": b"0" * 100_000})
    assert one(("r.zip", data)).programs == ["大图.png"]
    with pytest.raises(InvalidInput, match="文字解开以后太大"):
        read([("r.zip", pack({"r/a/SKILL.md": main(), "r/a/例.md": b"0" * 4000}))])
    monkeypatch.setattr(reading, "COUNT_MAX", 2)
    with pytest.raises(InvalidInput, match="最多 2 份.*那个 Skill 的文件夹的链接"):
        read([("r.zip", pack({f"r/{n}.png": b"" for n in range(3)}))])
