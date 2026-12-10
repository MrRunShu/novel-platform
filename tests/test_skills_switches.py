import json

from conftest import write_skill

from novel_platform.skills import library, switches


def ctx(**over):
    base = {
        "volume_no": 2,
        "card_no": 3,
        "chapter_no": 2,
        "is_last": False,
        "genres": [],
        "plants": False,
        "closes": False,
        "closes_line": False,
    }
    return {**base, **over}


def test_switch_names_lists_a_class_from_json():
    table = json.loads((library.PROMPTS_DIR / "skill_switches.json").read_text(encoding="utf-8"))
    names = switches.switch_names()
    assert names == list(table["A"]) and len(names) == 33
    assert "打斗戏" in names and "全书第一章" not in names


def test_derived_first_chapter_of_book_and_of_card():
    assert switches.derived_switches(ctx(volume_no=1, card_no=1, chapter_no=1)) == ["全书第一章", "一张卡的第一章"]
    assert switches.derived_switches(ctx(chapter_no=1)) == ["一张卡的第一章"]
    assert switches.derived_switches(ctx(volume_no=1, card_no=2, chapter_no=1)) == ["一张卡的第一章"]


def test_derived_last_chapter_of_card():
    assert switches.derived_switches(ctx(is_last=True)) == ["一张卡的最后一章"]


def test_switches_follow_the_chapters_seeds_and_line_closes(tmp_path):
    first = switches.derived_switches(ctx(plants=True, genres=["悬疑"]))
    assert first == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(closes=True)) == ["这一章收伏笔"]
    third = switches.derived_switches(ctx(closes_line=True))
    assert third == ["这一章收线"]
    write_skill(tmp_path, "线收束时怎么写", cell="05_写章_按开关")
    names = [s.name for s in switches.switched_skills(tmp_path, [], third + ["这一章收伏笔"])]
    assert names.count("线收束时怎么写") == 1


def test_derived_mystery_book_adds_misdirection_only_with_foreshadow():
    got = switches.derived_switches(ctx(plants=True, genres=["悬疑", "升级流"]))
    assert got == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(genres=["悬疑"])) == []


def _loaded(root, selected, derived):
    return library.render(switches.switched_skills(root, selected, derived))


def test_load_switched_loads_selected_and_derived_entries_and_skips_missing(tmp_path):
    write_skill(tmp_path, "打戏先想局面怎么翻", cell="05_写章_按开关", 正文="打戏标志")
    write_skill(tmp_path, "第一章写主角要干什么", cell="05_写章_按开关", 正文="第一章标志")
    write_skill(tmp_path, "无关条", cell="05_写章_按开关", 正文="无关标志")
    text = _loaded(tmp_path, ["打斗戏"], ["一张卡的第一章"])
    assert "打戏标志" in text and "第一章标志" in text
    assert "无关标志" not in text
    assert text.index("打戏标志") < text.index("第一章标志")  # 勾选的在前
    assert "打斗写反馈不写招式" not in text  # 库里没有的条目名跳过，不报错


def test_load_switched_dedups_entries_shared_by_two_switches(tmp_path):
    write_skill(tmp_path, "第一章写主角要干什么", cell="05_写章_按开关")
    text = _loaded(tmp_path, [], ["全书第一章", "一张卡的第一章"])
    assert text.count("### 第一章写主角要干什么") == 1


def test_load_switched_nothing_selected_returns_empty(tmp_path):
    assert _loaded(tmp_path, [], []) == ""
    assert _loaded(tmp_path / "不存在", ["打斗戏"], []) == ""


def test_genres_whitelist_has_short_list():
    genres = switches.read_genres_whitelist()
    assert len(genres) == 16 and "悬疑" in genres
