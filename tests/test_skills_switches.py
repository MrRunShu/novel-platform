"""开关 skills/switches.py：A 类名单来自 skill_switches.json 的 A 列表，B 类由程序按章的位置和这一章的伏笔、收线判断。"""

import json

from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.skills import library, switches


def ctx(**over):
    base = {
        "book_chapter_no": 9,
        "chapter_no": 2,
        "is_last": False,
        "tags": [],
        "plants": False,
        "closes": False,
        "closes_line": False,
    }
    return {**base, **over}


def _table() -> dict:
    return json.loads((library.PROMPTS_DIR / "skill_switches.json").read_text(encoding="utf-8"))


def test_switch_names_are_the_a_list_of_the_json_in_the_same_order():
    table = _table()
    assert isinstance(table["A"], list) and "B" not in table
    names = switches.switch_names()
    assert names == table["A"] and len(names) == len(set(names)) > 0
    assert "打斗戏" in names and "全书第一章" not in names  # 全书第一章是程序判断的，不在勾选名单里
    assert "回忆怎么插进剧情" not in json.dumps(table, ensure_ascii=False)  # 旧的技巧名已不在文件里


def test_switch_names_returns_a_new_list_each_time():
    switches.switch_names().append("乱加的")
    assert "乱加的" not in switches.switch_names()


def test_skill_switches_endpoint_serves_the_same_list(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, ())[0]))
    assert client.get("/api/skill-switches").json() == switches.switch_names()


def test_derived_first_chapter_of_book_and_of_card():
    assert switches.derived_switches(ctx(book_chapter_no=1, chapter_no=1)) == ["全书第一章", "一张卡的第一章"]
    assert switches.derived_switches(ctx(chapter_no=1)) == ["一张卡的第一章"]
    assert switches.derived_switches(ctx(book_chapter_no=0, chapter_no=1)) == ["一张卡的第一章"]  # 不占章号的章


def test_derived_last_chapter_of_card():
    assert switches.derived_switches(ctx(is_last=True)) == ["一张卡的最后一章"]


def test_derived_switches_follow_the_chapters_seeds_and_line_closes():
    assert switches.derived_switches(ctx(plants=True, tags=["悬疑"])) == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(closes=True)) == ["这一章收伏笔"]
    assert switches.derived_switches(ctx(closes_line=True)) == ["这一章收线"]


def test_derived_mystery_book_adds_misdirection_only_with_foreshadow():
    got = switches.derived_switches(ctx(plants=True, tags=["悬疑", "升级流"]))
    assert got == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(tags=["悬疑"])) == []
