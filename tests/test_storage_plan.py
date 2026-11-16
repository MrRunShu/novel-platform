"""storage/plan.py：多卷、卡的来源和创建日期、预览与章节安排纯函数、章的"未写完"状态。"""

import os
import threading

import pytest

from novel_platform.storage import novels, plan
from novel_platform.errors import InvalidInput, NotFound


def vol_dir(root, nid, vol="01"):
    return root / nid / "规划" / f"卷{vol}"


def chapter_dir(root, nid, card_id, vol="01"):
    return vol_dir(root, nid, vol) / "故事卡" / card_id


@pytest.fixture
def nid(tmp_path):
    return novels.create(tmp_path, "甲")


# ---- 卷 ----


def test_new_novel_has_volume_01_without_directory(tmp_path, nid):
    assert plan.list_volumes(tmp_path, nid) == [{"id": "01", "name": ""}]
    assert not vol_dir(tmp_path, nid).exists()


def test_create_volume_takes_max_plus_one_and_makes_empty_dir(tmp_path, nid):
    assert plan.create_volume(tmp_path, nid) == "02"
    assert vol_dir(tmp_path, nid, "02").is_dir()
    (vol_dir(tmp_path, nid, "07")).mkdir()
    assert plan.create_volume(tmp_path, nid) == "08"
    assert [v["id"] for v in plan.list_volumes(tmp_path, nid)] == ["01", "02", "07", "08"]


def test_create_volume_limit_is_99(tmp_path, nid):
    vol_dir(tmp_path, nid, "99").mkdir(parents=True)
    with pytest.raises(InvalidInput):
        plan.create_volume(tmp_path, nid)


def test_list_volumes_ignores_other_entries(tmp_path, nid):
    d = tmp_path / nid / "规划"
    (d / "卷03").mkdir(parents=True)
    (d / "卷3").mkdir()
    (d / "卷ab").mkdir()
    (d / "卷０５").mkdir()  # 全角数字
    (d / "卷09").write_text("是文件", encoding="utf-8")
    (d / "杂物").mkdir()
    assert [v["id"] for v in plan.list_volumes(tmp_path, nid)] == ["01", "03"]


def test_list_volumes_on_missing_novel_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        plan.list_volumes(tmp_path, "0" * 32)


def test_volume_name_roundtrip_strip_and_clear(tmp_path, nid):
    assert plan.read_volume_name(tmp_path, nid, volume="01") == ""
    plan.set_volume_name(tmp_path, nid, "  风起  ", volume="01")
    assert plan.read_volume_name(tmp_path, nid, volume="01") == "风起"
    assert plan.list_volumes(tmp_path, nid) == [{"id": "01", "name": "风起"}]
    plan.set_volume_name(tmp_path, nid, "  ", volume="01")
    assert plan.read_volume_name(tmp_path, nid, volume="01") == ""
    assert not (vol_dir(tmp_path, nid) / "卷名.txt").exists()
    plan.set_volume_name(tmp_path, nid, "", volume="01")  # 本来就没有也不报错


def test_volume_name_limits(tmp_path, nid):
    plan.set_volume_name(tmp_path, nid, "字" * 30, volume="01")
    for bad in ["字" * 31, "a\nb", "a\rb", 5]:
        with pytest.raises(InvalidInput):
            plan.set_volume_name(tmp_path, nid, bad, volume="01")
    assert plan.read_volume_name(tmp_path, nid, volume="01") == "字" * 30
    assert [p.name for p in vol_dir(tmp_path, nid).iterdir()] == ["卷名.txt"]  # 没有临时文件残留


@pytest.mark.parametrize("bad", ["1", "001", "ab", "../1", "０１", "", None, 1])
def test_bad_volume_rejected_everywhere(tmp_path, nid, bad):
    calls = [
        lambda: plan.read_volume_name(tmp_path, nid, volume=bad),
        lambda: plan.set_volume_name(tmp_path, nid, "x", volume=bad),
        lambda: plan.read_outline(tmp_path, nid, volume=bad),
        lambda: plan.write_outline(tmp_path, nid, "x", volume=bad),
        lambda: plan.read_cards(tmp_path, nid, volume=bad),
        lambda: plan.add_card(tmp_path, nid, "abc", "", "x", volume=bad),
        lambda: plan.read_card_chapters(tmp_path, nid, "abc", volume=bad),
    ]
    for call in calls:
        with pytest.raises(InvalidInput):
            call()
    assert not (tmp_path / nid / "规划").exists()


def test_default_volume_keeps_old_layout(tmp_path, nid):
    plan.write_outline(tmp_path, nid, "纲")
    assert (vol_dir(tmp_path, nid) / "卷纲.md").is_file()


def test_volumes_are_independent(tmp_path, nid):
    vol = plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "一卷纲")
    plan.write_outline(tmp_path, nid, "二卷纲", volume=vol)
    plan.add_card(tmp_path, nid, "abc", "", "卡一")
    plan.add_card(tmp_path, nid, "abc", "开头", "卡二", volume=vol)  # 不同卷可以用同一个编号
    plan.add_card_chapter(tmp_path, nid, "abc", "章", "文", volume=vol)
    assert plan.read_outline(tmp_path, nid) == "一卷纲"
    assert plan.read_outline(tmp_path, nid, volume=vol) == "二卷纲"
    assert plan.read_card(tmp_path, nid, "abc")["body"] == "卡一"
    assert plan.read_card(tmp_path, nid, "abc", volume=vol)["body"] == "卡二"
    assert plan.read_card_chapters(tmp_path, nid, "abc") == []
    assert len(plan.read_card_chapters(tmp_path, nid, "abc", volume=vol)) == 1
    plan.set_card_status(tmp_path, nid, "abc", "已完成", volume=vol)
    assert plan.read_card(tmp_path, nid, "abc")["status"] == "施工中"
    plan.delete_card(tmp_path, nid, "abc", volume=vol)
    assert [c["body"] for c in plan.read_cards(tmp_path, nid)] == ["卡一"]
    assert not chapter_dir(tmp_path, nid, "abc", "02").exists()
    with pytest.raises(NotFound):
        plan.read_card(tmp_path, nid, "abc", volume=vol)


# ---- 卡的来源和创建日期 ----


def test_add_card_writes_source_and_today(tmp_path, nid, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    card = plan.add_card(tmp_path, nid, "abc", "开头", "# 标题\n正文", source="ai")
    assert card["source"] == "ai" and card["created"] == "2026-11-15"
    assert plan.read_card(tmp_path, nid, "abc") == card
    text = (vol_dir(tmp_path, nid) / "故事卡" / "abc.md").read_text(encoding="utf-8")
    assert "source: ai" in text and "created: '2026-11-15'" in text


def test_add_card_default_source_is_self_and_bad_source_rejected(tmp_path, nid):
    assert plan.add_card(tmp_path, nid, "abc", "", "x")["source"] == "self"
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, "def", "", "x", source="robot")
    assert not (vol_dir(tmp_path, nid) / "故事卡" / "def.md").exists()


def test_write_card_and_set_status_keep_source_and_created(tmp_path, nid, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    plan.add_card(tmp_path, nid, "abc", "开头", "旧", source="auto")
    monkeypatch.setattr(plan, "now", lambda: "2030-01-01T00:00:00+00:00")
    plan.write_card(tmp_path, nid, "abc", "卷末尾", "新")
    plan.set_card_status(tmp_path, nid, "abc", "已完成")
    card = plan.read_card(tmp_path, nid, "abc")
    assert (card["source"], card["created"], card["status"], card["body"]) == ("auto", "2026-11-15", "已完成", "新")
    plan.set_card_status(tmp_path, nid, "abc", "施工中")
    plan.write_card(tmp_path, nid, "abc", "", "更新")
    card = plan.read_card(tmp_path, nid, "abc")
    assert (card["source"], card["created"], card["status"]) == ("auto", "2026-11-15", "施工中")
    assert "status" not in (vol_dir(tmp_path, nid) / "故事卡" / "abc.md").read_text(encoding="utf-8")


def test_hand_edited_card_source_and_created_fall_back(tmp_path, nid):
    d = vol_dir(tmp_path, nid) / "故事卡"
    d.mkdir(parents=True)
    (d / "abc.md").write_text("---\nsource: 随便\ncreated: 昨天\n---\n正文\n", encoding="utf-8")
    (d / "def.md").write_text("只有正文\n", encoding="utf-8")
    (d / "ghi.md").write_text("---\nsource: ai\ncreated: 2026-11-15\n---\n正文\n", encoding="utf-8")  # 未加引号的日期
    (d / "jkl.md").write_text("---\ncreated: 2026-13-45\n---\n正文\n", encoding="utf-8")
    cards = {c["id"]: c for c in plan.read_cards(tmp_path, nid)}
    assert (cards["abc"]["source"], cards["abc"]["created"]) == ("self", "")
    assert (cards["def"]["source"], cards["def"]["created"]) == ("self", "")
    assert (cards["ghi"]["source"], cards["ghi"]["created"]) == ("ai", "2026-11-15")
    assert cards["jkl"]["created"] == ""  # 形状对但不是真日期


def test_card_dict_has_preview(tmp_path, nid):
    card = plan.add_card(tmp_path, nid, "abc", "", "# 标题\n核心句。\n\n## 小节\n别的")
    assert card["preview"] == "核心句。"
    assert plan.read_cards(tmp_path, nid)[0]["preview"] == "核心句。"
    assert set(card) == {"id", "position", "title", "body", "status", "source", "created", "preview"}


# ---- core_preview ----


@pytest.mark.parametrize(
    "body, expected",
    [
        ("# 标题\n核心句。\n\n## 小节\n别的", "核心句。"),
        ("# 标题\n\n## 这几章想讲什么\n  第一行\n第二行\n\n## 另一节\n不要", "第一行 第二行"),
        ("# 标题\n## 唯一一节\n内容", "内容"),
        ("核心在这里\n\n第二段", "核心在这里"),  # 卷纲：没有标题行也没有 ##，取第一段
        ("核心在这里\n仍是第一段\n\n第二段", "核心在这里 仍是第一段"),
        ("开场白\n\n第二段\n## 小节\n内容", "开场白 第二段"),  # 有 ## 时，之前的文字都算
        ("  \n\n# 标题\n\n 内容 \n", "内容"),
        ("# 只有标题", ""),
        ("# 标题\n\n## 空小节\n\n## 下一节\n有字", ""),  # 第一节为空就是空，不往后找
        ("", ""),
        ("   \n  ", ""),
        ("#没有空格不是标题\n正文", "#没有空格不是标题 正文"),
        ("# 标题\n内容\n### 三级\n仍是内容", "内容 ### 三级 仍是内容"),
    ],
)
def test_core_preview(body, expected):
    assert plan.core_preview(body) == expected


def test_core_preview_truncates_with_ellipsis():
    assert plan.core_preview("字" * 120) == "字" * 120
    assert plan.core_preview("字" * 121) == "字" * 120 + "…"
    assert plan.core_preview("# 标题\n" + "a b " * 100) == "a b " * 30 + "…"
    assert plan.core_preview("# 标题\n" + "x\n" * 200).endswith("…")


# ---- chapter_plan ----


def test_chapter_plan_prefixes_and_blank_lines():
    body = "# 卡\n\n## 章节安排（建议）\n1. 入席：村长设宴\n\n2、出事：主角发现\n- 破局\n* 收尾\n  4) 无关括号\n裸行\n\n## 后面\n不要"
    assert plan.chapter_plan(body) == ["入席：村长设宴", "出事：主角发现", "破局", "收尾", "无关括号", "裸行"]


def test_chapter_plan_heading_variants():
    assert plan.chapter_plan("## 章节安排\n- a") == ["a"]
    assert plan.chapter_plan("##  章节安排（建议）\n- a") == ["a"]
    assert plan.chapter_plan("## 章节安排\n") == []
    assert plan.chapter_plan("## 章节安排") == []


def test_chapter_plan_tolerates_h3_and_ends_at_next_h2():
    body = "## 章节安排\n### 第一幕\n- a\n### 第二幕\n- b\n## 结尾\n- c"
    assert plan.chapter_plan(body) == ["a", "b"]


def test_chapter_plan_absent_or_not_h2():
    assert plan.chapter_plan("") == []
    assert plan.chapter_plan("# 卡\n## 其它\n- a") == []
    assert plan.chapter_plan("### 章节安排\n- a") == []
    assert plan.chapter_plan("## 非章节安排\n- a") == []
    assert plan.chapter_plan("正文里提到章节安排\n- a") == []


def test_chapter_plan_only_first_matching_section():
    assert plan.chapter_plan("## 章节安排\n- a\n## 章节安排（补）\n- b") == ["a"]


def test_chapter_plan_works_on_card_roundtrip(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "# 卡\n\n## 章节安排\n1. 甲\n2. 乙")
    assert plan.chapter_plan(plan.read_card(tmp_path, nid, "abc")["body"]) == ["甲", "乙"]


# ---- 章的"未写完"状态 ----


def test_partial_chapter_is_written_with_front_matter_and_marked(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    assert plan.write_chapter_partial(tmp_path, nid, "abc", "初入山门", "林风走进") == 1
    path = chapter_dir(tmp_path, nid, "abc") / "0001.md"
    assert path.read_bytes() == "---\nstatus: 未写完\n---\n# 初入山门\n\n林风走进".encode()
    assert plan.read_card_chapters(tmp_path, nid, "abc") == [
        {"no": 1, "title": "初入山门", "body": "林风走进", "partial": True}
    ]


def test_partial_chapter_overwrites_same_no_and_allocates_next_without_no(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    assert plan.write_chapter_partial(tmp_path, nid, "abc", "二", "半") == 2
    assert plan.write_chapter_partial(tmp_path, nid, "abc", "二", "半截更长", no=2) == 2
    assert plan.write_chapter_partial(tmp_path, nid, "abc", "三", "又一章") == 3
    chapters = plan.read_card_chapters(tmp_path, nid, "abc")
    assert [(c["no"], c["body"], c["partial"]) for c in chapters] == [
        (1, "a", False),
        (2, "半截更长", True),
        (3, "又一章", True),
    ]
    assert not [p for p in chapter_dir(tmp_path, nid, "abc").iterdir() if p.suffix == ".tmp"]


def test_partial_chapter_title_newline_and_empty_body(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.write_chapter_partial(tmp_path, nid, "abc", "甲\n乙", "")
    assert plan.read_card_chapters(tmp_path, nid, "abc") == [{"no": 1, "title": "甲 乙", "body": "", "partial": True}]


def test_partial_chapter_errors(tmp_path, nid):
    with pytest.raises(NotFound):
        plan.write_chapter_partial(tmp_path, nid, "zzz", "T", "B")
    assert not chapter_dir(tmp_path, nid, "zzz").exists()
    plan.add_card(tmp_path, nid, "abc", "", "x")
    for bad in [0, -1, 10000, "1", 1.5, True]:
        with pytest.raises(InvalidInput):
            plan.write_chapter_partial(tmp_path, nid, "abc", "T", "B", no=bad)
    with pytest.raises(InvalidInput):
        plan.write_chapter_partial(tmp_path, nid, "../x", "T", "B")
    assert not chapter_dir(tmp_path, nid, "abc").exists()


def test_partial_chapter_creates_no_other_files(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    before = {p for p in (tmp_path / nid).rglob("*")}
    plan.write_chapter_partial(tmp_path, nid, "abc", "T", "B")
    added = {p.relative_to(tmp_path / nid).as_posix() for p in (tmp_path / nid).rglob("*")} - {
        p.relative_to(tmp_path / nid).as_posix() for p in before
    }
    assert added == {"规划/卷01/故事卡/abc", "规划/卷01/故事卡/abc/0001.md"}


def test_finish_chapter_replaces_partial_with_plain_chapter(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.write_chapter_partial(tmp_path, nid, "abc", "标", "半")
    plan.finish_chapter(tmp_path, nid, "abc", 1, "新标", "完整正文\n\n第二段\n")
    path = chapter_dir(tmp_path, nid, "abc") / "0001.md"
    assert path.read_bytes() == "# 新标\n\n完整正文\n\n第二段\n".encode()
    assert plan.read_card_chapters(tmp_path, nid, "abc") == [
        {"no": 1, "title": "新标", "body": "完整正文\n\n第二段\n", "partial": False}
    ]


def test_finish_chapter_also_edits_a_finished_chapter(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.add_card_chapter(tmp_path, nid, "abc", "旧", "旧文")
    plan.finish_chapter(tmp_path, nid, "abc", 1, "新\n标", "新文")
    assert plan.read_card_chapters(tmp_path, nid, "abc")[0] == {
        "no": 1,
        "title": "新 标",
        "body": "新文",
        "partial": False,
    }


def test_finish_chapter_errors(tmp_path, nid):
    with pytest.raises(NotFound):
        plan.finish_chapter(tmp_path, nid, "zzz", 1, "T", "B")
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    for no in [2, 0, -1]:
        with pytest.raises(NotFound):
            plan.finish_chapter(tmp_path, nid, "abc", no, "T", "B")
    assert plan.read_card_chapters(tmp_path, nid, "abc")[0]["body"] == "a"


def test_read_card_chapters_include_partial_and_before(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.add_card_chapter(tmp_path, nid, "abc", "一", "a")
    plan.add_card_chapter(tmp_path, nid, "abc", "二", "b")
    plan.write_chapter_partial(tmp_path, nid, "abc", "三", "c")
    plan.add_card_chapter(tmp_path, nid, "abc", "四", "d")

    def nos(**kw):
        return [c["no"] for c in plan.read_card_chapters(tmp_path, nid, "abc", **kw)]

    assert nos() == [1, 2, 3, 4]
    assert nos(include_partial=False) == [1, 2, 4]
    assert nos(before=3) == [1, 2]
    assert nos(before=1) == []
    assert nos(before=99) == [1, 2, 3, 4]
    assert nos(before=4, include_partial=False) == [1, 2]
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, "zzz", before=2)


def test_hand_edited_chapter_front_matter_cases(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    d = chapter_dir(tmp_path, nid, "abc")
    d.mkdir()
    (d / "0001.md").write_text("---\nstatus: 别的\n---\n# 标\n\n文", encoding="utf-8")  # 不认识的状态不算未写完
    (d / "0002.md").write_text("---\n: : [\n---\n# 标\n\n文", encoding="utf-8")  # 文件头坏了：整篇当正文
    (d / "0003.md").write_text("---\n没有收尾的横线\n# 标\n文", encoding="utf-8")
    (d / "0004.md").write_text("---\nstatus: 未写完\n---\n没有标题行的半成品", encoding="utf-8")
    got = plan.read_card_chapters(tmp_path, nid, "abc")
    assert [(c["title"], c["partial"]) for c in got] == [("标", False), ("", False), ("", False), ("", True)]
    assert got[1]["body"] == "---\n: : [\n---\n# 标\n\n文"
    assert got[3]["body"] == "没有标题行的半成品"


def test_chapter_body_starting_with_dashes_after_title_is_untouched(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "x")
    plan.add_card_chapter(tmp_path, nid, "abc", "标", "---\n分隔线开头\n---\n")
    assert plan.read_card_chapters(tmp_path, nid, "abc")[0] == {
        "no": 1,
        "title": "标",
        "body": "---\n分隔线开头\n---\n",
        "partial": False,
    }


# ---- latest_card ----


def test_latest_card_picks_most_recently_modified_file(tmp_path, nid):
    assert plan.latest_card(tmp_path, nid) is None
    for card_id in ("aaa", "bbb", "ccc"):
        plan.add_card(tmp_path, nid, card_id, "", f"# 卡{card_id}\n正文")
    for card_id, mtime in (("aaa", 300), ("bbb", 100), ("ccc", 200)):
        path = tmp_path / nid / "规划" / "卷01" / "故事卡" / f"{card_id}.md"
        os.utime(path, (mtime, mtime))
    assert plan.latest_card(tmp_path, nid)["id"] == "aaa"
    plan.write_card(tmp_path, nid, "bbb", "", "# 改过\n新正文")  # 写入后修改时间变成现在
    assert plan.latest_card(tmp_path, nid)["id"] == "bbb"


def test_latest_card_is_per_volume_and_ties_go_to_larger_id(tmp_path, nid):
    plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, "aaa", "", "# 甲\n正文", volume="02")
    assert plan.latest_card(tmp_path, nid) is None
    assert plan.latest_card(tmp_path, nid, volume="02")["id"] == "aaa"
    for card_id in ("bbb", "ccc"):
        plan.add_card(tmp_path, nid, card_id, "", "# 乙\n正文")
        os.utime(tmp_path / nid / "规划" / "卷01" / "故事卡" / f"{card_id}.md", (500, 500))
    assert plan.latest_card(tmp_path, nid)["id"] == "ccc"


# ---- 卷必须已存在 ----


def test_volume_00_and_out_of_range_are_invalid(tmp_path, nid):
    for bad in ("00", "100", "1", "１２", "ab", 1, None):
        with pytest.raises(InvalidInput):
            plan.read_outline(tmp_path, nid, volume=bad)
    (vol_dir(tmp_path, nid, "00")).mkdir(parents=True)  # 手建的 卷00 不算卷
    assert [v["id"] for v in plan.list_volumes(tmp_path, nid)] == ["01"]


def test_unknown_volume_is_not_found_for_reads_and_writes_and_creates_nothing(tmp_path, nid):
    for call in (
        lambda: plan.read_outline(tmp_path, nid, volume="02"),
        lambda: plan.write_outline(tmp_path, nid, "卷纲", volume="02"),
        lambda: plan.delete_outline(tmp_path, nid, volume="02"),
        lambda: plan.add_card(tmp_path, nid, "abc", "", "卡", volume="02"),
        lambda: plan.read_cards(tmp_path, nid, volume="02"),
        lambda: plan.new_card_id(tmp_path, nid, volume="02"),
        lambda: plan.set_volume_name(tmp_path, nid, "名", volume="02"),
        lambda: plan.read_volume_name(tmp_path, nid, volume="02"),
        lambda: plan.outline_path(tmp_path, nid, volume="02"),
    ):
        with pytest.raises(NotFound):
            call()
    assert not (tmp_path / nid / "规划").exists()


def test_default_volume_reads_empty_and_writes_create_its_directory(tmp_path, nid):
    assert plan.read_outline(tmp_path, nid) == ""
    assert plan.read_cards(tmp_path, nid) == []
    assert plan.read_volume_name(tmp_path, nid) == ""
    plan.write_outline(tmp_path, nid, "卷纲")
    assert vol_dir(tmp_path, nid).is_dir()


def test_created_volume_accepts_writes(tmp_path, nid):
    volume = plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "二卷纲", volume=volume)
    plan.add_card(tmp_path, nid, "abc", "", "卡", volume=volume)
    assert plan.read_outline(tmp_path, nid, volume=volume) == "二卷纲"
    assert plan.outline_path(tmp_path, nid, volume=volume) == vol_dir(tmp_path, nid, volume) / "卷纲.md"


def test_concurrent_create_volume_gives_distinct_numbers(tmp_path, nid):
    got, errors = [], []

    def work():
        try:
            got.append(plan.create_volume(tmp_path, nid))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(got) == [f"{n:02d}" for n in range(2, 12)]


def test_create_volume_retries_when_the_directory_appears_in_between(tmp_path, nid, monkeypatch):
    real = plan.list_volumes
    calls = []

    def racing(root, novel_id):
        result = real(root, novel_id)
        if not calls:  # 第一次取号后、建目录前，别处抢先建了卷 02
            calls.append(1)
            vol_dir(root, novel_id, "02").mkdir(parents=True)
        return result

    monkeypatch.setattr(plan, "list_volumes", racing)
    assert plan.create_volume(tmp_path, nid) == "03"


# ---- 章文本与章节安排的小细节 ----


def test_chapter_plan_does_not_eat_bold_markers_but_eats_real_bullets():
    body = "## 章节安排\n**粗体**开头\n* 星号项\n- 短横项\n• 圆点项\n*斜体*也留着\n-不带空格也留着"
    assert plan.chapter_plan(body) == ["**粗体**开头", "星号项", "短横项", "圆点项", "*斜体*也留着", "-不带空格也留着"]


def test_chapter_text_and_parse_chapter_text_are_inverse(tmp_path):
    assert plan.parse_chapter_text(plan.chapter_text("标题", "正文\n第二行")) == ("标题", "正文\n第二行", False)
    assert plan.parse_chapter_text(plan.chapter_text("标题", "半截", partial=True)) == ("标题", "半截", True)
    assert plan.parse_chapter_text("没有标题行") == ("", "没有标题行", False)


def test_empty_partial_chapter_reads_back_empty(tmp_path, nid):
    plan.add_card(tmp_path, nid, "abc", "", "# 卡")
    plan.write_chapter_partial(tmp_path, nid, "abc", "", "")
    assert plan.read_card_chapters(tmp_path, nid, "abc") == [{"no": 1, "title": "", "body": "", "partial": True}]
    assert plan.parse_chapter_text(plan.chapter_text("", "", partial=True)) == ("", "", True)
