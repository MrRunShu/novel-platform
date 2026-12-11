"""开关 skills/switches.py：A 类名单来自 skill_switches.json 的 A 列表，B 类由程序按章的位置判断；题材名单在 novels 里。"""

import json

import pytest
from conftest import make_service
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import InvalidInput
from novel_platform.skills import library, switches
from novel_platform.storage import novels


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
    assert switches.derived_switches(ctx(volume_no=1, card_no=1, chapter_no=1)) == ["全书第一章", "一张卡的第一章"]
    assert switches.derived_switches(ctx(chapter_no=1)) == ["一张卡的第一章"]
    assert switches.derived_switches(ctx(volume_no=1, card_no=2, chapter_no=1)) == ["一张卡的第一章"]


def test_derived_last_chapter_of_card():
    assert switches.derived_switches(ctx(is_last=True)) == ["一张卡的最后一章"]


def test_derived_switches_follow_the_chapters_seeds_and_line_closes():
    assert switches.derived_switches(ctx(plants=True, genres=["悬疑"])) == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(closes=True)) == ["这一章收伏笔"]
    assert switches.derived_switches(ctx(closes_line=True)) == ["这一章收线"]


def test_derived_mystery_book_adds_misdirection_only_with_foreshadow():
    got = switches.derived_switches(ctx(plants=True, genres=["悬疑", "升级流"]))
    assert got == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert switches.derived_switches(ctx(genres=["悬疑"])) == []


# ---- 题材名单：从 switches.py 搬到了 novels ----


def test_genres_whitelist_is_the_json_list_and_each_call_returns_a_new_list():
    path = library.PROMPTS_DIR / "genres.json"
    genres = novels.read_genres_whitelist()
    assert genres == json.loads(path.read_text(encoding="utf-8")) and "悬疑" in genres
    genres.append("乱加的")
    assert "乱加的" not in novels.read_genres_whitelist()


def test_genres_endpoint_serves_the_whitelist(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, ())[0]))
    assert client.get("/api/genres").json() == novels.read_genres_whitelist()


def test_a_genre_outside_the_whitelist_is_still_rejected_and_one_inside_is_kept(tmp_path):
    client = TestClient(create_app(make_service(tmp_path, ())[0]))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]
    with pytest.raises(InvalidInput):
        novels.set_genres(tmp_path, nid, ["不存在的词"])
    assert client.put(f"/api/novels/{nid}/genres", json={"genres": ["不存在的词"]}).status_code == 400
    novels.set_genres(tmp_path, nid, ["悬疑"])
    assert client.get(f"/api/novels/{nid}").json()["genres"] == ["悬疑"]
