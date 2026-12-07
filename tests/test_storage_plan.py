"""storage/plan.py：卷、故事卡、章的记录（book.db）与章正文文件、预览与章节安排纯函数、章 id 与 partial 状态。"""

import re
import threading

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select

from conftest import fake_id
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import db, ids, novels, plan
from novel_platform.storage.models import AuthorMarks, Card, Chapter, Doc, SeenChapter


def chapter_file(root, nid, chapter_id):
    return root / nid / "chapters" / f"{chapter_id}.md"


def positions(root, nid, model):
    with db.session(root, nid) as s:
        return sorted(s.scalars(select(model.position)))


_PLAN_KEYS = (
    "status",
    "task",
    "end_state",
    "needs",
    "withheld",
    "summary",
    "check",
    "ai_touched",
    "unit_id",
    "lines",
    "update_error",
    "switches",
    "tension",
)


def _core(chapter):
    """章字典去掉计划相关的键：这些测试只关心正文那几项（计划字段在专门的测试里）"""
    if isinstance(chapter, list):
        return [_core(c) for c in chapter]
    return {k: v for k, v in chapter.items() if k not in _PLAN_KEYS}


@pytest.fixture
def nid(tmp_path):
    novel_id = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, novel_id)
    return novel_id


@pytest.fixture
def vol(tmp_path, nid):
    return plan.first_volume(tmp_path, nid)


# ---- 卷 ----


def test_volume_ids_are_random_id_len_ids_and_positions_start_at_one(tmp_path, nid, vol):
    second = plan.create_volume(tmp_path, nid)
    assert re.fullmatch(ids.ID_PATTERN, vol) and re.fullmatch(ids.ID_PATTERN, second) and vol != second
    assert plan.list_volumes(tmp_path, nid) == [
        {"id": vol, "name": "", "position": 1},
        {"id": second, "name": "", "position": 2},
    ]
    assert plan.first_volume(tmp_path, nid) == vol


def test_first_volume_of_a_book_without_volumes_is_not_found(tmp_path):
    empty = novels.create(tmp_path, "空")
    assert plan.list_volumes(tmp_path, empty) == []
    with pytest.raises(NotFound):
        plan.first_volume(tmp_path, empty)


def test_list_volumes_on_missing_novel_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        plan.list_volumes(tmp_path, "0" * 32)


def test_read_volume_checks_shape_then_existence(tmp_path, nid, vol):
    assert plan.read_volume(tmp_path, nid, vol) == {"id": vol, "name": "", "position": 1}
    with pytest.raises(NotFound):
        plan.read_volume(tmp_path, nid, fake_id("zzzz"))
    for bad in ("01", "abc", "abcde", "ABCD", "../ab", "０１０１", "", None, 1):
        with pytest.raises(InvalidInput):
            plan.read_volume(tmp_path, nid, bad)


def test_volume_name_roundtrip_strip_and_clear(tmp_path, nid, vol):
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""
    plan.set_volume_name(tmp_path, nid, "  风起  ", volume=vol)
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "风起"
    assert plan.list_volumes(tmp_path, nid) == [{"id": vol, "name": "风起", "position": 1}]
    plan.set_volume_name(tmp_path, nid, "  ", volume=vol)
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == ""
    plan.set_volume_name(tmp_path, nid, "", volume=vol)  # 本来就没有也不报错


def test_volume_name_limits(tmp_path, nid, vol):
    plan.set_volume_name(tmp_path, nid, "字" * 30, volume=vol)
    for bad in ["字" * 31, "a\nb", "a\rb", 5]:
        with pytest.raises(InvalidInput):
            plan.set_volume_name(tmp_path, nid, bad, volume=vol)
    assert plan.read_volume_name(tmp_path, nid, volume=vol) == "字" * 30


@pytest.mark.parametrize("bad", ["01", "abc", "abcde", "ABCD", "../ab", "０１０１", "", None, 1])
def test_bad_volume_id_rejected_everywhere(tmp_path, nid, bad):
    calls = [
        lambda: plan.read_volume_name(tmp_path, nid, volume=bad),
        lambda: plan.set_volume_name(tmp_path, nid, "x", volume=bad),
        lambda: plan.read_outline(tmp_path, nid, volume=bad),
        lambda: plan.write_outline(tmp_path, nid, "x", volume=bad),
        lambda: plan.read_cards(tmp_path, nid, volume=bad),
        lambda: plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=bad),
        lambda: plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=bad),
    ]
    for call in calls:
        with pytest.raises(InvalidInput):
            call()


def test_unknown_volume_is_not_found_everywhere(tmp_path, nid):
    for call in (
        lambda: plan.read_outline(tmp_path, nid, volume=fake_id("zzzz")),
        lambda: plan.write_outline(tmp_path, nid, "卷纲", volume=fake_id("zzzz")),
        lambda: plan.delete_outline(tmp_path, nid, volume=fake_id("zzzz")),
        lambda: plan.add_card(tmp_path, nid, fake_id("abc"), "", "卡", volume=fake_id("zzzz")),
        lambda: plan.read_cards(tmp_path, nid, volume=fake_id("zzzz")),
        lambda: plan.latest_card(tmp_path, nid, volume=fake_id("zzzz")),
        lambda: plan.set_volume_name(tmp_path, nid, "名", volume=fake_id("zzzz")),
        lambda: plan.read_volume_name(tmp_path, nid, volume=fake_id("zzzz")),
    ):
        with pytest.raises(NotFound):
            call()


def test_concurrent_create_volume_gives_distinct_ids_and_contiguous_positions(tmp_path, nid):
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
    assert errors == [] and len(set(got)) == 10
    assert [v["position"] for v in plan.list_volumes(tmp_path, nid)] == list(range(1, 12))


# ---- 卷纲 ----


def test_outline_roundtrip_empty_default_and_delete(tmp_path, nid, vol):
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""
    plan.write_outline(tmp_path, nid, "# 纲\n正文\n", volume=vol)
    assert plan.read_outline(tmp_path, nid, volume=vol) == "# 纲\n正文\n"  # 原样存，不改动
    for bad in ("", "  \n", 5):
        with pytest.raises(InvalidInput):
            plan.write_outline(tmp_path, nid, bad, volume=vol)
    plan.delete_outline(tmp_path, nid, volume=vol)
    plan.delete_outline(tmp_path, nid, volume=vol)  # 本来就没有不算错
    assert plan.read_outline(tmp_path, nid, volume=vol) == ""


def test_volumes_are_independent(tmp_path, nid, vol):
    other = plan.create_volume(tmp_path, nid)
    plan.write_outline(tmp_path, nid, "一卷纲", volume=vol)
    plan.write_outline(tmp_path, nid, "二卷纲", volume=other)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "卡一", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "开头", "卡二", volume=other)
    plan.add_card_chapter(tmp_path, nid, fake_id("def"), "章", "文", volume=other)
    assert plan.read_outline(tmp_path, nid, volume=vol) == "一卷纲"
    assert plan.read_outline(tmp_path, nid, volume=other) == "二卷纲"
    assert [c["body"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == ["卡一"]
    assert [c["body"] for c in plan.read_cards(tmp_path, nid, volume=other)] == ["卡二"]
    plan.delete_card(tmp_path, nid, fake_id("def"), volume=other)
    assert [c["body"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == ["卡一"]
    with pytest.raises(NotFound):
        plan.read_card(tmp_path, nid, fake_id("def"), volume=other)


# ---- 故事卡 ----


def test_card_ids_are_unique_across_the_whole_book(tmp_path, nid, vol):
    other = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "卡", volume=vol)
    with pytest.raises(InvalidInput):  # 别的卷也不能再用这个 id
        plan.add_card(tmp_path, nid, fake_id("abc"), "", "又一张", volume=other)
    assert plan.card_volume(tmp_path, nid, fake_id("abc")) == vol
    with pytest.raises(NotFound):
        plan.read_card(tmp_path, nid, fake_id("abc"), volume=other)  # 卡在别的卷里：找不到
    with pytest.raises(NotFound):
        plan.card_volume(tmp_path, nid, fake_id("zzz"))
    with pytest.raises(InvalidInput):
        plan.card_volume(tmp_path, nid, "../x")


def test_new_card_id_is_id_len_and_skips_taken_ids(tmp_path, nid, vol, monkeypatch):
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "卡", volume=vol)
    letters = iter(fake_id("aaa") + "b" * ids.ID_LEN)  # 第一次抽到已被占用的，第二次是空的

    class Fake:
        @staticmethod
        def choice(_chars):
            return next(letters)

    monkeypatch.setattr(ids, "secrets", Fake)
    assert plan.new_card_id(tmp_path, nid) == "b" * ids.ID_LEN


def test_add_card_stores_source_and_today_and_returns_the_dict(tmp_path, nid, vol, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    card = plan.add_card(tmp_path, nid, fake_id("abc"), "开头", "# 标题\n正文", source="ai", volume=vol)
    assert card == {
        "id": fake_id("abc"),
        "position": "开头",
        "status": "施工中",
        "source": "ai",
        "created": "2026-11-15",
        "endpoint": "",
        "pending": "",
        "entered": False,
        "ai_touched": False,
        "title": "标题",
        "body": "# 标题\n正文",
        "preview": "正文",
        "core": "正文",
        "story": "",
        "why": "",
        "idea": "",
        "people": [],
        "attached_lines": [],
        "questions": [],
        "planned_inputs": "",
        "planned_at": "",
    }
    assert plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol) == card


def test_add_card_default_source_is_self_and_bad_input_rejected(tmp_path, nid, vol):
    assert plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)["source"] == "self"
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("def"), "", "x", source="robot", volume=vol)
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("def"), "乱写", "x", volume=vol)
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, fake_id("def"), "", "  ", volume=vol)
    with pytest.raises(InvalidInput):
        plan.add_card(tmp_path, nid, "../x", "", "x", volume=vol)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("abc")]


def test_body_is_stored_without_surrounding_whitespace(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "\n  正文  \n\n", volume=vol)
    assert plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)["body"] == "正文"


def test_write_card_and_set_status_keep_source_and_created(tmp_path, nid, vol, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    plan.add_card(tmp_path, nid, fake_id("abc"), "开头", "旧", source="ai", volume=vol)
    monkeypatch.setattr(plan, "now", lambda: "2030-01-01T00:00:00+00:00")
    plan.write_card(tmp_path, nid, fake_id("abc"), "卷末尾", "新", volume=vol)
    plan.set_card_status(tmp_path, nid, fake_id("abc"), "已完成", volume=vol)
    card = plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert (card["source"], card["created"], card["status"], card["body"]) == ("ai", "2026-11-15", "已完成", "新")
    plan.set_card_status(tmp_path, nid, fake_id("abc"), "施工中", volume=vol)
    plan.write_card(tmp_path, nid, fake_id("abc"), "", "更新", volume=vol)
    card = plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert (card["source"], card["created"], card["status"], card["body"]) == ("ai", "2026-11-15", "施工中", "更新")


def test_card_write_and_status_errors(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    with pytest.raises(NotFound):
        plan.write_card(tmp_path, nid, fake_id("zzz"), "", "x", volume=vol)
    with pytest.raises(NotFound):
        plan.set_card_status(tmp_path, nid, fake_id("zzz"), "已完成", volume=vol)
    with pytest.raises(InvalidInput):
        plan.set_card_status(tmp_path, nid, fake_id("abc"), "乱写", volume=vol)
    with pytest.raises(InvalidInput):
        plan.write_card(tmp_path, nid, fake_id("abc"), "乱写", "x", volume=vol)
    with pytest.raises(InvalidInput):
        plan.write_card(tmp_path, nid, fake_id("abc"), "", " ", volume=vol)
    assert plan.read_card(tmp_path, nid, fake_id("abc"), volume=vol)["body"] == "x"


def test_new_cards_join_the_end_of_their_position_group_and_orders_stay_contiguous(tmp_path, nid, vol):
    for card_id, slot in (
        (fake_id("bbb"), ""),
        (fake_id("aaa"), "卷末尾"),
        (fake_id("ccc"), "开头"),
        (fake_id("ddd"), ""),
        (fake_id("eee"), "开头"),
    ):
        plan.add_card(tmp_path, nid, card_id, slot, card_id, volume=vol)
    ids = lambda: [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)]  # noqa: E731
    assert ids() == [fake_id("ccc"), fake_id("eee"), fake_id("aaa"), fake_id("bbb"), fake_id("ddd")]
    plan.write_card(tmp_path, nid, fake_id("ddd"), "", "ddd 改", volume=vol)  # 位置没变：排位不动
    assert ids() == [fake_id("ccc"), fake_id("eee"), fake_id("aaa"), fake_id("bbb"), fake_id("ddd")]
    plan.write_card(tmp_path, nid, fake_id("bbb"), "开头", "bbb 改", volume=vol)  # 换了位置：排到新组末尾
    assert ids() == [fake_id("ccc"), fake_id("eee"), fake_id("bbb"), fake_id("aaa"), fake_id("ddd")]
    assert positions(tmp_path, nid, Card) == [1, 2, 3, 4, 5]
    plan.delete_card(tmp_path, nid, fake_id("eee"), volume=vol)
    assert ids() == [fake_id("ccc"), fake_id("bbb"), fake_id("aaa"), fake_id("ddd")] and positions(
        tmp_path, nid, Card
    ) == [1, 2, 3, 4]


def test_delete_card_removes_its_chapters_and_their_files(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "甲", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "乙", volume=vol)
    chapter = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "章", "文", volume=vol)["id"]
    partial = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "半", "半截", volume=vol)
    backup = plan.backup_chapter(tmp_path, nid, fake_id("abc"), chapter, volume=vol)
    keep = plan.add_card_chapter(tmp_path, nid, fake_id("def"), "留", "留", volume=vol)["id"]
    assert backup.is_file()
    plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [c["id"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [fake_id("def")]
    for gone in (chapter, partial):
        assert not chapter_file(tmp_path, nid, gone).exists()
        with pytest.raises(NotFound):
            plan.find_chapter(tmp_path, nid, gone)
    assert not backup.exists()
    assert chapter_file(tmp_path, nid, keep).is_file()
    assert positions(tmp_path, nid, Chapter) == [1]
    with pytest.raises(NotFound):
        plan.delete_card(tmp_path, nid, fake_id("abc"), volume=vol)


def test_card_dict_has_preview_and_only_the_documented_fields(tmp_path, nid, vol):
    card = plan.add_card(tmp_path, nid, fake_id("abc"), "", "# 标题\n核心句。\n\n## 小节\n别的", volume=vol)
    assert card["preview"] == "核心句。"
    assert plan.read_cards(tmp_path, nid, volume=vol)[0]["preview"] == "核心句。"
    assert set(card) == {
        "id",
        "position",
        "title",
        "body",
        "status",
        "source",
        "created",
        "endpoint",
        "pending",
        "entered",
        "ai_touched",
        "preview",
        "core",
        "story",
        "why",
        "idea",
        "people",
        "attached_lines",
        "questions",
        "planned_inputs",
        "planned_at",
    }


def test_latest_card_picks_the_most_recently_written_and_ties_go_to_larger_id(tmp_path, nid, vol, monkeypatch):
    assert plan.latest_card(tmp_path, nid, volume=vol) is None
    stamps = iter(f"2026-01-01T00:00:{n:02d}.000000+00:00" for n in range(1, 30))
    monkeypatch.setattr(plan, "_stamp", lambda: next(stamps))
    for card_id in (fake_id("aaa"), fake_id("bbb"), fake_id("ccc")):
        plan.add_card(tmp_path, nid, card_id, "", f"# 卡{card_id}\n正文", volume=vol)
    assert plan.latest_card(tmp_path, nid, volume=vol)["id"] == fake_id("ccc")
    plan.write_card(tmp_path, nid, fake_id("aaa"), "", "# 改过\n新正文", volume=vol)  # 写正文才算更新
    assert plan.latest_card(tmp_path, nid, volume=vol)["id"] == fake_id("aaa")
    plan.set_card_status(tmp_path, nid, fake_id("ccc"), "已完成", volume=vol)  # 改状态不算
    assert plan.latest_card(tmp_path, nid, volume=vol)["id"] == fake_id("aaa")
    monkeypatch.setattr(plan, "_stamp", lambda: "2030-01-01T00:00:00.000000+00:00")
    plan.write_card(tmp_path, nid, fake_id("bbb"), "", "同一时刻", volume=vol)
    plan.write_card(tmp_path, nid, fake_id("ccc"), "", "同一时刻", volume=vol)
    assert plan.latest_card(tmp_path, nid, volume=vol)["id"] == fake_id("ccc")


def test_latest_card_is_per_volume(tmp_path, nid, vol):
    other = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("aaa"), "", "# 甲\n正文", volume=other)
    assert plan.latest_card(tmp_path, nid, volume=vol) is None
    assert plan.latest_card(tmp_path, nid, volume=other)["id"] == fake_id("aaa")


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


# ---- 卡纲的节：故事介绍、为什么这样写 ----

NEW_BODY = (
    "# 初到小镇\n## 核心\n主角只想躺平。\n\n## 故事介绍\n他穿越到异世界，\n只想找个地方躺平。\n\n"
    "## 这张卡的作用\n引入。\n\n## 冲突\n- 热情过头\n\n## 为什么这样写\n先让读者看清处境。\n"
)


def test_story_and_why_from_the_new_format():
    assert plan.core_preview(NEW_BODY) == "主角只想躺平。"  # 核心是第一节，预览取它
    assert plan.story_preview(NEW_BODY) == "他穿越到异世界， 只想找个地方躺平。"
    assert plan.section_text(NEW_BODY, plan.WHY_SECTION) == "先让读者看清处境。"


def test_story_and_why_are_empty_for_old_cards():
    for body in (
        "# 标题\n只有一段文字",
        "# 标题\n## 这几章想讲什么问题\n老写法\n\n## 拦着他们的\n阻碍",
        "# 只有标题",
        "",
    ):
        assert plan.story_preview(body) == ""
        assert plan.section_text(body, plan.WHY_SECTION) == ""
        assert plan.without_section(body, plan.WHY_SECTION) == body


def test_card_with_only_a_core_section():
    body = "# 标题\n## 核心\n只有核心。"
    assert plan.core_preview(body) == "只有核心。"
    assert plan.story_preview(body) == ""


def test_story_preview_is_not_cut_at_core_length_but_has_its_own_limit():
    story = "字" * 300
    assert plan.story_preview(f"## 核心\n甲\n## 故事介绍\n{story}") == story
    assert plan.story_preview(f"## 核心\n甲\n## 故事介绍\n{'字' * 401}") == "字" * 400 + "…"


def test_without_section_removes_only_that_section():
    shown = plan.without_section(NEW_BODY, plan.WHY_SECTION)
    assert "为什么这样写" not in shown and "先让读者看清处境" not in shown
    assert shown.startswith("# 初到小镇\n## 核心") and shown.endswith("- 热情过头")
    assert (
        plan.without_section("## 核心\n甲\n## 为什么这样写\n乙\n## 冲突\n丙", plan.WHY_SECTION)
        == "## 核心\n甲\n## 冲突\n丙"
    )


def test_card_dict_carries_story_and_why(tmp_path, nid, vol):
    card = plan.add_card(tmp_path, nid, fake_id("abc"), "", NEW_BODY, source="ai", volume=vol)
    assert card["story"] == "他穿越到异世界， 只想找个地方躺平。" and card["why"] == "先让读者看清处境。"
    assert plan.read_cards(tmp_path, nid, volume=vol)[0]["why"] == card["why"]


# ---- 章：id、记录、partial 状态 ----


def test_chapter_id_shape_and_bad_ids():
    for ok in (fake_id("abcd"), fake_id("0a1b"), "z" * ids.ID_LEN):
        plan.check_chapter_id(ok)
    for bad in (
        "abcd",
        "a" * (ids.ID_LEN - 1),
        "a" * (ids.ID_LEN + 1),
        "A" * ids.ID_LEN,
        "a" * 11 + " ",
        "a" * 11 + ":",
        "../ab",
        "",
        None,
        1234,
        "１" * ids.ID_LEN,
    ):
        with pytest.raises(InvalidInput):
            plan.check_chapter_id(bad)


def test_partial_chapter_is_plain_md_and_recorded_as_partial(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "初入山门", "林风走进", volume=vol)
    assert re.fullmatch(ids.ID_PATTERN, chapter_id)
    assert chapter_file(tmp_path, nid, chapter_id).read_bytes() == "# 初入山门\n\n林风走进".encode()
    with db.session(tmp_path, nid) as s:
        row = s.get(Chapter, chapter_id)
        assert (row.card_id, row.status, row.source, row.position) == (fake_id("abc"), "partial", "ai", 1)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row.created)
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)) == [
        {"id": chapter_id, "position": 1, "title": "初入山门", "body": "林风走进", "partial": True}
    ]


def test_add_card_chapter_registers_a_done_chapter(tmp_path, nid, vol, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    first = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", source="ai", volume=vol)
    second = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "二", "b", volume=vol)
    assert (first["position"], second["position"]) == (1, 2)
    with db.session(tmp_path, nid) as s:
        rows = [(c.id, c.status, c.source, c.created) for c in s.get(Card, fake_id("abc")).chapters]
    assert rows == [
        (first["id"], "done", "ai", "2026-11-15"),
        (second["id"], "done", "self", "2026-11-15"),
    ]
    with pytest.raises(InvalidInput):
        plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "三", "c", source="robot", volume=vol)
    with pytest.raises(NotFound):
        plan.add_card_chapter(tmp_path, nid, fake_id("zzz"), "三", "c", volume=vol)


def test_partial_chapter_overwrites_same_id_and_new_ids_append(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    first = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    second = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "二", "半", volume=vol)
    assert (
        plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "二", "半截更长", chapter_id=second, volume=vol)
        == second
    )
    third = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "三", "又一章", volume=vol)
    chapters = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [(c["id"], c["position"], c["body"], c["partial"]) for c in chapters] == [
        (first, 1, "a", False),
        (second, 2, "半截更长", True),
        (third, 3, "又一章", True),
    ]
    assert not [p for p in chapter_file(tmp_path, nid, first).parent.iterdir() if p.suffix == ".tmp"]
    pre_made = plan.new_chapter_id(tmp_path, nid)  # 先取 id、写第一笔时才登记（写章 new 模式的用法）
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)] == [
        first,
        second,
        third,
    ]
    plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "四", "新", chapter_id=pre_made, volume=vol)
    ids = [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)]
    assert ids == [first, second, third, pre_made]


def test_partial_chapter_title_newline_and_empty_body(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "甲\n乙", "", volume=vol)
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)) == [
        {"id": chapter_id, "position": 1, "title": "甲 乙", "body": "", "partial": True}
    ]


def test_partial_chapter_errors_leave_nothing_behind(tmp_path, nid, vol):
    with pytest.raises(NotFound):
        plan.write_chapter_partial(tmp_path, nid, fake_id("zzz"), "T", "B", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    for bad in [0, "1", "ABCD", "abcde", "../ab", 1.5, True]:
        with pytest.raises(InvalidInput):
            plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "T", "B", chapter_id=bad, volume=vol)
    with pytest.raises(InvalidInput):
        plan.write_chapter_partial(tmp_path, nid, "../x", "T", "B", volume=vol)
    assert positions(tmp_path, nid, Chapter) == []
    assert not (tmp_path / nid / "chapters").exists()


def test_chapter_id_of_another_card_is_rejected(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    with pytest.raises(InvalidInput):
        plan.write_chapter_partial(tmp_path, nid, fake_id("def"), "T", "B", chapter_id=chapter_id, volume=vol)
    assert plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]["body"] == "a"


def test_finish_chapter_replaces_partial_with_plain_chapter(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "标", "半", volume=vol)
    plan.finish_chapter(tmp_path, nid, fake_id("abc"), chapter_id, "新标", "完整正文\n\n第二段\n", volume=vol)
    assert chapter_file(tmp_path, nid, chapter_id).read_bytes() == "# 新标\n\n完整正文\n\n第二段\n".encode()
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)) == [
        {"id": chapter_id, "position": 1, "title": "新标", "body": "完整正文\n\n第二段\n", "partial": False}
    ]


def test_finish_chapter_also_edits_a_finished_chapter_and_keeps_source_and_created(tmp_path, nid, vol, monkeypatch):
    monkeypatch.setattr(plan, "now", lambda: "2026-11-15T08:00:00+00:00")
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "旧", "旧文", source="ai", volume=vol)["id"]
    monkeypatch.setattr(plan, "now", lambda: "2030-01-01T00:00:00+00:00")
    plan.finish_chapter(tmp_path, nid, fake_id("abc"), chapter_id, "新\n标", "新文", volume=vol)
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]) == {
        "id": chapter_id,
        "position": 1,
        "title": "新 标",
        "body": "新文",
        "partial": False,
    }
    with db.session(tmp_path, nid) as s:
        row = s.get(Chapter, chapter_id)
        assert (row.source, row.created) == ("ai", "2026-11-15")


def test_finish_chapter_errors(tmp_path, nid, vol):
    with pytest.raises(NotFound):
        plan.finish_chapter(tmp_path, nid, fake_id("zzz"), "abcd", "T", "B", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    with pytest.raises(NotFound):
        plan.finish_chapter(
            tmp_path, nid, fake_id("abc"), fake_id("zzzz"), "T", "B", volume=vol
        )  # 没有这一章：不凭空建
    with pytest.raises(InvalidInput):
        plan.finish_chapter(tmp_path, nid, fake_id("abc"), "1", "T", "B", volume=vol)
    assert [c["id"] for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)] == [chapter_id]
    assert plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]["body"] == "a"


def test_read_card_chapters_include_partial_and_before_id(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    a = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    b = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "二", "b", volume=vol)["id"]
    c = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "三", "c", volume=vol)
    d = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "四", "d", volume=vol)["id"]

    def ids(**kw):
        return [x["id"] for x in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol, **kw)]

    assert ids() == [a, b, c, d]
    assert ids(statuses=(plan.DONE,)) == [a, b, d]
    assert ids(before_id=c) == [a, b]
    assert ids(before_id=a) == []
    assert ids(before_id=d, statuses=(plan.DONE,)) == [a, b]
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, fake_id("abc"), before_id=fake_id("zzzz"), volume=vol)
    with pytest.raises(InvalidInput):
        plan.read_card_chapters(tmp_path, nid, fake_id("abc"), before_id=3, volume=vol)
    with pytest.raises(NotFound):
        plan.read_card_chapters(tmp_path, nid, fake_id("zzz"), before_id=a, volume=vol)
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), statuses=(plan.DONE,), volume=vol)
    assert [x["position"] for x in got] == [1, 2, 4]  # 位置是真实位置，过滤掉未写完的也不变


def test_chapter_md_is_pure_text_a_status_header_is_just_body(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    a = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "占位", "占位", volume=vol)["id"]
    b = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "占位", "占位", volume=vol)["id"]
    chapter_file(tmp_path, nid, a).write_text("---\nstatus: 未写完\n---\n# 标\n\n文", encoding="utf-8")
    chapter_file(tmp_path, nid, b).write_text("---\n没有收尾的横线\n# 标\n文", encoding="utf-8")
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [(c["title"], c["partial"]) for c in got] == [("", False), ("", False)]  # 状态只认库里的
    assert got[0]["body"] == "---\nstatus: 未写完\n---\n# 标\n\n文"


def test_chapter_body_starting_with_dashes_after_title_is_untouched(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "标", "---\n分隔线开头\n---\n", volume=vol)
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]) == {
        "id": chapter["id"],
        "position": 1,
        "title": "标",
        "body": "---\n分隔线开头\n---\n",
        "partial": False,
    }


def test_chapter_without_a_file_is_skipped_and_does_not_take_a_position(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    first = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    second = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "二", "b", volume=vol)["id"]
    chapter_file(tmp_path, nid, first).unlink()
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert [(c["id"], c["position"]) for c in got] == [(second, 1)]
    with pytest.raises(NotFound):
        plan.find_chapter(tmp_path, nid, first)
    with pytest.raises(NotFound):
        plan.read_chapter(tmp_path, nid, first)
    with pytest.raises(NotFound):
        plan.finish_chapter(tmp_path, nid, fake_id("abc"), first, "T", "B", volume=vol)
    third = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "三", "c", volume=vol)
    assert third["position"] == 2
    assert positions(tmp_path, nid, Chapter) == [1, 2, 3]  # 库里的记录还在
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), first)  # 记录能删：不留删不掉的孤儿记录
    assert positions(tmp_path, nid, Chapter) == [1, 2]


def test_hand_editing_chapter_md_leaves_the_status_alone(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "标", "半", volume=vol)
    chapter_file(tmp_path, nid, chapter_id).write_text("# 手改的标题\n\n手改的正文", encoding="utf-8")
    got = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)[0]
    assert (got["title"], got["body"], got["partial"]) == ("手改的标题", "手改的正文", True)


def test_new_chapter_id_is_unique_across_the_whole_book(tmp_path, nid, vol, monkeypatch):
    other = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "x", volume=other)
    plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "T", "B", chapter_id=fake_id("aaaa"), volume=vol)
    plan.write_chapter_partial(tmp_path, nid, fake_id("def"), "T", "B", chapter_id=fake_id("aaab"), volume=other)
    letters = iter(
        fake_id("aaaa") + fake_id("aaab") + "c" * ids.ID_LEN
    )  # 先抽到两个已被别的卷、别的卡占用的 id，才轮到空的

    class Fake:
        @staticmethod
        def choice(_chars):
            return next(letters)

    monkeypatch.setattr(ids, "secrets", Fake)
    assert plan.new_chapter_id(tmp_path, nid) == "c" * ids.ID_LEN


def test_chapter_ids_and_positions_are_unique_when_many_are_added_concurrently(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    errors = []

    def work():
        try:
            plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "T", "B", volume=vol)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    chapters = plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    assert len({c["id"] for c in chapters}) == 20
    assert [c["position"] for c in chapters] == list(range(1, 21))
    assert positions(tmp_path, nid, Chapter) == list(range(1, 21))


def test_writes_to_different_cards_from_many_threads_all_land(tmp_path, nid, vol):
    for n in range(5):
        plan.add_card(tmp_path, nid, fake_id(f"c{n}x"), "", f"卡{n}", volume=vol)
    errors = []

    def work(n):
        try:
            for i in range(5):
                plan.write_card(tmp_path, nid, fake_id(f"c{n}x"), "", f"卡{n} 第{i}版", volume=vol)
                plan.write_chapter_partial(tmp_path, nid, fake_id(f"c{n}x"), "T", f"{n}-{i}", volume=vol)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert [c["body"] for c in plan.read_cards(tmp_path, nid, volume=vol)] == [f"卡{n} 第4版" for n in range(5)]
    for n in range(5):
        chapters = plan.read_card_chapters(tmp_path, nid, fake_id(f"c{n}x"), volume=vol)
        assert [c["position"] for c in chapters] == [1, 2, 3, 4, 5]


def test_delete_middle_chapter_shifts_positions_and_keeps_other_ids(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    ids = [plan.add_card_chapter(tmp_path, nid, fake_id("abc"), t, t, volume=vol)["id"] for t in "一二三"]
    backup = plan.backup_chapter(tmp_path, nid, fake_id("abc"), ids[1], volume=vol)
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), ids[1])
    assert [
        (c["id"], c["position"], c["title"]) for c in plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)
    ] == [
        (ids[0], 1, "一"),
        (ids[2], 2, "三"),
    ]
    assert positions(tmp_path, nid, Chapter) == [1, 2]
    assert not chapter_file(tmp_path, nid, ids[1]).exists() and not backup.exists()  # 章文件和 .bak 都清了
    assert plan.find_chapter(tmp_path, nid, ids[2]) == (vol, fake_id("abc"), 2)


def test_delete_chapter_errors(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "一", "a", volume=vol)["id"]
    for call in (
        lambda: plan.delete_chapter(tmp_path, nid, vol, fake_id("def"), chapter_id),  # 章不属于这张卡
        lambda: plan.delete_chapter(tmp_path, nid, vol, fake_id("zzz"), chapter_id),  # 卡不存在
        lambda: plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), fake_id("zzzz")),  # 没有这一章
    ):
        with pytest.raises(NotFound):
            call()
    assert chapter_file(tmp_path, nid, chapter_id).is_file()
    plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), chapter_id)
    with pytest.raises(NotFound):
        plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), chapter_id)  # 删过了
    with pytest.raises(InvalidInput):
        plan.delete_chapter(tmp_path, nid, vol, fake_id("abc"), "1")
    with pytest.raises(InvalidInput):
        plan.delete_chapter(tmp_path, nid, "1", fake_id("abc"), chapter_id)


def test_find_chapter_and_read_chapter_look_across_volumes_and_cards(tmp_path, nid, vol):
    other = plan.create_volume(tmp_path, nid)
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    plan.add_card(tmp_path, nid, fake_id("def"), "", "x", volume=other)
    plan.add_card_chapter(tmp_path, nid, fake_id("def"), "一", "a", volume=other)
    target = plan.add_card_chapter(tmp_path, nid, fake_id("def"), "二", "b", volume=other)["id"]
    first = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "甲", "c", volume=vol)["id"]
    assert plan.find_chapter(tmp_path, nid, target) == (other, fake_id("def"), 2)
    assert plan.find_chapter(tmp_path, nid, first) == (vol, fake_id("abc"), 1)
    assert _core(plan.read_chapter(tmp_path, nid, target)) == {
        "id": target,
        "position": 2,
        "title": "二",
        "body": "b",
        "partial": False,
        "volume": other,
        "card_id": fake_id("def"),
    }
    with pytest.raises(NotFound):
        plan.find_chapter(tmp_path, nid, fake_id("zzzz"))
    with pytest.raises(NotFound):
        plan.read_chapter(tmp_path, nid, fake_id("zzzz"))
    with pytest.raises(InvalidInput):
        plan.find_chapter(tmp_path, nid, "02:def:2")


def test_backup_chapter_uses_the_chapter_id_and_never_overwrites_an_older_backup(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "x", volume=vol)
    chapter_id = plan.add_card_chapter(tmp_path, nid, fake_id("abc"), "旧", "旧文", volume=vol)["id"]
    backup = plan.backup_chapter(tmp_path, nid, fake_id("abc"), chapter_id, volume=vol)
    assert backup == chapter_file(tmp_path, nid, chapter_id).with_name(f"{chapter_id}.md.bak")
    assert backup.read_text(encoding="utf-8") == "# 旧\n\n旧文"
    plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "半", "半截", chapter_id=chapter_id, volume=vol)
    assert plan.backup_chapter(tmp_path, nid, fake_id("abc"), chapter_id, volume=vol) is None  # 已有的 .bak 里才是原章
    assert backup.read_text(encoding="utf-8") == "# 旧\n\n旧文"
    with pytest.raises(NotFound):
        plan.backup_chapter(tmp_path, nid, fake_id("abc"), fake_id("zzzz"), volume=vol)


def test_chapter_text_and_parse_chapter_text_are_inverse(tmp_path):
    assert plan.parse_chapter_text(plan.chapter_text("标题", "正文\n第二行")) == ("标题", "正文\n第二行")
    assert plan.parse_chapter_text("没有标题行") == ("", "没有标题行")
    assert plan.parse_chapter_text("---\nstatus: 未写完\n---\n# 标") == ("", "---\nstatus: 未写完\n---\n# 标")


def test_empty_partial_chapter_reads_back_empty(tmp_path, nid, vol):
    plan.add_card(tmp_path, nid, fake_id("abc"), "", "# 卡", volume=vol)
    chapter_id = plan.write_chapter_partial(tmp_path, nid, fake_id("abc"), "", "", volume=vol)
    assert _core(plan.read_card_chapters(tmp_path, nid, fake_id("abc"), volume=vol)) == [
        {"id": chapter_id, "position": 1, "title": "", "body": "", "partial": True}
    ]
    assert plan.parse_chapter_text(plan.chapter_text("", "")) == ("", "")


# ---- 待写章（planned）与章计划 ----


def _doc(tmp_path, nid, doc_id, name="魔法"):
    with db.session(tmp_path, nid) as s:
        s.add(Doc(id=doc_id, name=name, category="世界设定"))
    return f"doc:{doc_id}"


def _card(tmp_path, nid, vol, card_id=None):
    card_id = card_id or fake_id("abc")
    plan.add_card(tmp_path, nid, card_id, "", "# 卡\n正文", volume=vol)
    return card_id


def test_a_planned_chapter_has_no_file_but_counts_as_a_chapter(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    done = plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)["id"]
    planned = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="入席")
    assert (planned["status"], planned["position"], planned["task"], planned["title"], planned["body"]) == (
        "planned",
        2,
        "入席",
        "",
        "",
    )
    assert not chapter_file(tmp_path, nid, planned["id"]).exists()
    assert plan.chapter_index(tmp_path, nid, card, volume=vol) == [
        {"id": done, "status": "done"},
        {"id": planned["id"], "status": "planned"},
    ]
    assert plan.find_chapter(tmp_path, nid, planned["id"]) == (vol, card, 2)
    assert plan.read_chapter(tmp_path, nid, planned["id"])["status"] == "planned"


def test_adding_a_chapter_keeps_the_endpoint_as_the_old_last_chapters_end_and_reopens_a_finished_card(
    tmp_path, nid, vol
):
    card = _card(tmp_path, nid, vol)
    first = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="一")["id"]
    plan.update_chapter(tmp_path, nid, card, first, {"end_state": "自己的章末"}, volume=vol)
    # 终点还空着：原最后一章自己的章末不动
    second = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="二")["id"]
    assert (
        plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)[0]["end_state"]
        == "自己的章末"
    )
    plan.set_card_endpoint(tmp_path, nid, card, "逃进黑森林", volume=vol)
    plan.set_card_status(tmp_path, nid, card, "已完成", volume=vol)
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="三")
    rows = plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)
    assert [(c["id"], c["end_state"]) for c in rows[:2]] == [(first, "自己的章末"), (second, "逃进黑森林")]
    assert rows[2]["end_state"] == "" and plan.read_card(tmp_path, nid, card, volume=vol)["endpoint"] == "逃进黑森林"
    assert plan.read_card(tmp_path, nid, card, volume=vol)["status"] == "施工中"  # 有了没写的章，自动回到施工中


def test_clear_ai_touched_clears_the_card_and_all_its_chapters(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    a = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="一")["id"]
    plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="二")
    with novels.session(tmp_path, nid) as s:
        s.get(Card, card).ai_touched = True
        s.get(Chapter, a).ai_touched = True
    assert plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)[0]["ai_touched"]
    plan.clear_ai_touched(tmp_path, nid, card, volume=vol)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["ai_touched"] is False
    assert not any(
        c["ai_touched"]
        for c in plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)
    )


def test_read_card_chapters_filters_by_statuses_and_keeps_the_real_position(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    planned = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    partial = plan.write_chapter_partial(tmp_path, nid, card, "二", "半", volume=vol)
    done = plan.add_card_chapter(tmp_path, nid, card, "三", "正文", volume=vol)["id"]

    def got(**kw):
        return [(c["id"], c["position"]) for c in plan.read_card_chapters(tmp_path, nid, card, volume=vol, **kw)]

    assert got() == [(partial, 2), (done, 3)]  # 默认只要有正文的：待写章不会混进写章取前文
    assert got(statuses=plan.CHAPTER_STATUSES) == [(planned, 1), (partial, 2), (done, 3)]
    assert got(statuses=(plan.PLANNED,)) == [(planned, 1)]
    assert got(statuses=(plan.DONE,)) == [(done, 3)]


def test_add_planned_chapter_stops_at_the_limit_counting_every_record(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    plan.add_card_chapter(tmp_path, nid, card, "旧章", "正文", volume=vol)
    for _ in range(plan.MAX_CHAPTERS - 1):
        plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    with pytest.raises(InvalidInput, match="最多"):
        plan.add_planned_chapter(tmp_path, nid, card, volume=vol)
    assert len(plan.chapter_index(tmp_path, nid, card, volume=vol)) == plan.MAX_CHAPTERS
    with pytest.raises(InvalidInput):
        plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="字" * (plan.TEXT_MAX + 1))


def test_check_chapter_count_is_the_one_range_check():
    plan.check_chapter_count(plan.MIN_CHAPTERS)
    plan.check_chapter_count(plan.MAX_CHAPTERS)
    for bad in (0, 1, plan.MAX_CHAPTERS + 1):
        with pytest.raises(InvalidInput):
            plan.check_chapter_count(bad)
    plan.check_chapter_count(1, floor=1)  # 加一章只管上限


def test_update_chapter_saves_plan_fields_and_normalises_them(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    ref = _doc(tmp_path, nid, fake_id("d1"))
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    plan.update_chapter(
        tmp_path,
        nid,
        card,
        chapter,
        {
            "task": "  入席  ",
            "end_state": "被赶出门",
            "needs": [ref, ref],
            "withheld": [{"name": " 叛徒 ", "type": "情节", "keywords": [" 内鬼 "]}],
        },
        volume=vol,
    )
    got = plan.read_card_chapters(tmp_path, nid, card, statuses=plan.CHAPTER_STATUSES, volume=vol)[0]
    assert (got["task"], got["end_state"], got["needs"]) == ("入席", "被赶出门", [ref])  # 去空白、去重
    assert got["withheld"] == [{"name": "叛徒", "type": "情节", "keywords": ["内鬼"]}]


@pytest.mark.parametrize(
    "fields",
    [
        {"nope": "x"},
        {"task": 5},
        {"task": "字" * (plan.TEXT_MAX + 1)},
        {"summary": "字" * (plan.CHAPTER_SUMMARY_MAX + 1)},
        {"needs": "doc:x"},
        {"needs": ["not-a-ref"]},
        {"needs": ["doc:短"]},
        {"needs": [f"card:{fake_id('abc')}"]},  # 种类只能是设定、派系、人物
        {"withheld": [{"name": "甲"}]},
        {"withheld": [{"name": "甲", "type": "人物", "keywords": [1]}]},
        {"check": "ok"},
    ],
)
def test_update_chapter_rejects_bad_fields_and_changes_nothing(tmp_path, nid, vol, fields):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="原任务")["id"]
    with pytest.raises(InvalidInput):
        plan.update_chapter(tmp_path, nid, card, chapter, {"task": "新任务", **fields}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["task"] == "原任务"


def test_update_chapter_needs_must_exist(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    with pytest.raises(NotFound):
        plan.update_chapter(tmp_path, nid, card, chapter, {"needs": [f"person:{fake_id('zzz')}"]}, volume=vol)


def test_a_finished_chapter_only_accepts_summary_check_and_bundle(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_card_chapter(tmp_path, nid, card, "一", "正文", volume=vol)["id"]
    for field, value in (("task", "x"), ("end_state", "x"), ("needs", []), ("withheld", [])):
        with pytest.raises(InvalidInput, match="写完"):
            plan.update_chapter(tmp_path, nid, card, chapter, {field: value}, volume=vol)
    fields = {"summary": "摘要", "check": {"words": 3}, "bundle": {"sections": []}}
    plan.update_chapter(tmp_path, nid, card, chapter, fields, volume=vol)
    got = plan.read_chapter(tmp_path, nid, chapter)
    assert (got["summary"], got["check"]) == ("摘要", {"words": 3})
    assert plan.read_bundle(tmp_path, nid, card, chapter, volume=vol) == {"sections": []}


def test_bundle_is_not_loaded_with_chapter_records(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    plan.update_chapter(tmp_path, nid, card, chapter, {"bundle": {"big": "x" * 100}}, volume=vol)
    assert "bundle" not in plan.read_chapter(tmp_path, nid, chapter)
    assert "bundle" not in plan.chapter_index(tmp_path, nid, card, volume=vol)[0]
    with db.session(tmp_path, nid) as s:
        row = s.scalars(select(Chapter)).one()
        assert "bundle" in sa_inspect(row).unloaded  # deferred：没人要就不读出来


def test_writing_into_a_planned_chapter_keeps_the_plan_and_takes_the_writers_source(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="入席")["id"]
    assert plan.write_chapter_partial(tmp_path, nid, card, "标题", "半截", chapter_id=chapter, volume=vol) == chapter
    got = plan.read_chapter(tmp_path, nid, chapter)
    assert (got["status"], got["position"], got["task"], got["body"]) == ("partial", 1, "入席", "半截")
    with db.session(tmp_path, nid) as s:
        assert s.get(Chapter, chapter).source == "ai"  # 待写章是作者建的行，第一次落笔的是 AI
    plan.finish_chapter(tmp_path, nid, card, chapter, "标题", "全文", volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["status"] == "done"


def test_reset_to_planned_removes_the_text_but_keeps_the_plan(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol, task="入席")["id"]
    plan.update_chapter(tmp_path, nid, card, chapter, {"end_state": "出门"}, volume=vol)
    plan.write_chapter_partial(tmp_path, nid, card, "标题", "正文", chapter_id=chapter, volume=vol)
    plan.finish_chapter(tmp_path, nid, card, chapter, "标题", "正文", volume=vol)
    fields = {"summary": "摘要", "check": {"w": 1}, "bundle": {"b": 1}}
    plan.update_chapter(tmp_path, nid, card, chapter, fields, volume=vol)
    backup = chapter_file(tmp_path, nid, chapter).with_name(f"{chapter}.md.bak")
    backup.write_text("旧", encoding="utf-8")
    with db.session(tmp_path, nid) as s:
        s.add(AuthorMarks(ref=f"chapter:{chapter}", marks=[{"h": "x", "a": "ai"}]))
        s.add(SeenChapter(card_id=card, chapter_id=chapter))

    plan.reset_to_planned(tmp_path, nid, card, chapter, volume=vol)

    assert not chapter_file(tmp_path, nid, chapter).exists() and not backup.exists()
    got = plan.read_chapter(tmp_path, nid, chapter)
    assert (got["status"], got["task"], got["end_state"]) == ("planned", "入席", "出门")  # 计划留着
    assert (got["summary"], got["check"], got["body"]) == ("", None, "")
    assert plan.read_bundle(tmp_path, nid, card, chapter, volume=vol) is None
    with db.session(tmp_path, nid) as s:
        assert s.get(AuthorMarks, f"chapter:{chapter}") is None
        assert s.get(SeenChapter, (card, chapter)) is None  # 再写出来时要重新算"新章"


def test_restore_chapter_puts_the_old_bundle_back(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    chapter = plan.add_card_chapter(tmp_path, nid, card, "一", "旧文", volume=vol)["id"]
    plan.update_chapter(tmp_path, nid, card, chapter, {"bundle": {"old": 1}}, volume=vol)
    plan.update_chapter(tmp_path, nid, card, chapter, {"bundle": {"new": 1}}, volume=vol)  # 重写开写时换了新快照
    plan.restore_chapter(
        tmp_path, nid, card, chapter, plan.chapter_text("一", "旧文"), partial=False, bundle={"old": 1}, volume=vol
    )
    assert plan.read_bundle(tmp_path, nid, card, chapter, volume=vol) == {"old": 1}
    assert plan.read_chapter(tmp_path, nid, chapter)["body"] == "旧文"


def test_card_endpoint_roundtrip_and_validation(tmp_path, nid, vol):
    card = _card(tmp_path, nid, vol)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["endpoint"] == ""
    plan.set_card_endpoint(tmp_path, nid, card, "  主角逃进黑森林  ", volume=vol)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["endpoint"] == "主角逃进黑森林"
    plan.set_card_endpoint(tmp_path, nid, card, "", volume=vol)
    assert plan.read_card(tmp_path, nid, card, volume=vol)["endpoint"] == ""
    for bad in (5, "字" * (plan.TEXT_MAX + 1)):
        with pytest.raises(InvalidInput):
            plan.set_card_endpoint(tmp_path, nid, card, bad, volume=vol)
    with pytest.raises(NotFound):
        plan.set_card_endpoint(tmp_path, nid, fake_id("zzz"), "x", volume=vol)


# ---- 卷纲的节：AI 建议后缀 ----

OUTLINE_SECTIONS = """## 这一卷讲什么

主角入山拜师。

## 所用框架：起承转合（✦ AI 建议）

1. **起**（初到小镇）：入山。

## 关键故事卡（✦ AI 建议）

AI 为这一卷放了几张点子。

1. **初到小镇**（开头）：引入，不推进主线。
2. 村长的晚宴：推进主线，开头要看清村子的态度
- 《第一次回溯》（卷中部）：转折。
* 女骑士的剑 (卷中部): 副线，主角第一次站出来。
- 反杀村长：收束
- 初到小镇（卷末尾）：同名只取第一个
- 没有冒号的一行
- 一个名字特别特别特别特别特别特别特别特别长长长长长长长长长长长的点子：不要
- 第六张（卷末尾）：超出上限的不要
"""


def test_section_text_ignores_the_ai_suggested_suffix():
    assert plan.section_text(OUTLINE_SECTIONS, "关键故事卡").startswith("AI 为这一卷放了几张点子")
    assert plan.section_text(OUTLINE_SECTIONS, "这一卷讲什么") == "主角入山拜师。"
    assert plan.section_text(OUTLINE_SECTIONS, "不存在的节") == ""


def test_core_preview_is_the_first_section_even_when_later_headings_carry_the_suffix():
    assert plan.core_preview(OUTLINE_SECTIONS) == "主角入山拜师。"


def test_idea_card_body_is_only_a_title_and_a_core():
    body = plan.idea_card_body("初到小镇", "引入。")
    assert body == "# 初到小镇\n\n## 核心\n\n引入。"
    assert plan.card_title(body) == "初到小镇" and plan.core_preview(body) == "引入。"
    assert plan.idea_card_body("初到小镇", "") == "# 初到小镇"


_CORE_BODIES = [
    "# 卡\n\n核心第一行\n续行\n\n## 故事介绍\n\n介绍",  # ## 之前有文字
    "# 卡\n\n## 核心\n\n核心第一行 续行\n\n## 故事介绍\n\n介绍",  # 第一节
    "# 卡\n\n核心第一行\n\n第二段",  # 没有 ## 小节
]


def test_core_text_is_whole_and_not_truncated():
    long = "长" * 300
    assert plan.core_text(f"# 卡\n\n## 核心\n\n{long}") == long
    assert len(plan.core_preview(f"# 卡\n\n## 核心\n\n{long}")) < 300
    assert plan.core_text(_CORE_BODIES[0]) == "核心第一行 续行"


@pytest.mark.parametrize("body", _CORE_BODIES)
def test_with_core_replaces_only_the_core(body):
    new = plan.with_core(body, "新的\n\n核心 ## 别切节")
    assert plan.core_text(new) == "新的 核心 ## 别切节"
    assert new.startswith("# 卡")
    assert ("介绍" in new) == ("介绍" in body) and ("第二段" in new) == ("第二段" in body)


def test_with_core_rejects_empty():
    with pytest.raises(InvalidInput):
        plan.with_core(_CORE_BODIES[0], "  ")


def test_update_chapter_saves_switches_dedupes_them_and_rejects_bad_ones(tmp_path, nid, vol):
    card = fake_id("card")
    plan.add_card(tmp_path, nid, card, "", "# 卡\n正文", volume=vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    plan.update_chapter(tmp_path, nid, card, chapter, {"switches": ["打斗戏", "打斗戏", "谈判戏"]}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["switches"] == ["打斗戏", "谈判戏"]
    for bad in (["没有这种戏"], "打斗戏", [1], [f"x{n}" for n in range(9)]):
        with pytest.raises(InvalidInput):
            plan.update_chapter(tmp_path, nid, card, chapter, {"switches": bad}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["switches"] == ["打斗戏", "谈判戏"]


def test_update_chapter_saves_a_tension_score_from_0_to_5_and_a_done_chapter_can_change_it(tmp_path, nid, vol):
    card = fake_id("card")
    plan.add_card(tmp_path, nid, card, "", "# 卡\n正文", volume=vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    assert plan.read_chapter(tmp_path, nid, chapter)["tension"] == 0
    for score in (5, 1, 0):
        plan.update_chapter(tmp_path, nid, card, chapter, {"tension": score}, volume=vol)
        assert plan.read_chapter(tmp_path, nid, chapter)["tension"] == score
    done = plan.add_card_chapter(tmp_path, nid, card, "写完的", "正文", volume=vol)["id"]
    plan.update_chapter(tmp_path, nid, card, done, {"tension": 4}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, done)["tension"] == 4


@pytest.mark.parametrize("bad", [True, False, 6, -1, "高", "3", 3.0, None])
def test_update_chapter_rejects_a_bad_tension_score_and_keeps_the_old_one(tmp_path, nid, vol, bad):
    card = fake_id("card")
    plan.add_card(tmp_path, nid, card, "", "# 卡\n正文", volume=vol)
    chapter = plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"]
    plan.update_chapter(tmp_path, nid, card, chapter, {"tension": 3}, volume=vol)
    with pytest.raises(InvalidInput):
        plan.update_chapter(tmp_path, nid, card, chapter, {"tension": bad}, volume=vol)
    assert plan.read_chapter(tmp_path, nid, chapter)["tension"] == 3
