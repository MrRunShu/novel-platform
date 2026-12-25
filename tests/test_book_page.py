"""从头读到尾的正文页和导出：写完的章都在、章号顺延、没写完的卡留一行、建议卡不占号、txt 内容。"""

from types import SimpleNamespace
from urllib.parse import quote

import builders
import pytest
from conftest import make_service
from fastapi.testclient import TestClient
from sqlalchemy import text

from novel_platform.app import create_app
from novel_platform.storage import booktext, cardstore, chapterstore, db, shelf


@pytest.fixture
def env(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = svc.create_novel("夜航记")
    vol = builders.volume(tmp_path, nid)
    return SimpleNamespace(nid=nid, vol=vol, root=tmp_path, client=TestClient(create_app(svc)))


def _card(env, title, *, chapters=3, **kwargs) -> str:
    card_id = cardstore.new_card_id(env.root, env.nid)
    shelf.add_card(env.root, env.nid, card_id, f"# {title}\n正文", volume_id=env.vol, **kwargs)
    for n in range(1, chapters + 1):
        chapterstore.add_card_chapter(env.root, env.nid, card_id, f"{title}{n}", f"{title}的正文{n}")
    return card_id


def _items(env) -> list[dict]:
    got = env.client.get(f"/api/novels/{env.nid}/book").json()
    return [x for group in got["groups"] for x in group["items"]]


def _numbers(env, card_id) -> list[int]:
    return [x["number"] for x in _items(env) if x["card_id"] == card_id and x["kind"] == "chapter"]


def test_numbers_shift_when_a_card_is_inserted(env):
    first = _card(env, "甲")
    second = _card(env, "乙")
    assert _numbers(env, second) == [4, 5, 6]
    inserted = _card(env, "丙")
    # 建卡排在末尾，挪到甲、乙之间（页面上拖不动卡，直接改库里的顺序）
    with db.session(env.root, env.nid) as s:
        for position, card_id in enumerate((first, inserted, second), 1):
            s.execute(text("UPDATE cards SET position = :p WHERE id = :id"), {"p": position, "id": card_id})
    assert _numbers(env, inserted) == [4, 5, 6]
    assert _numbers(env, second) == [7, 8, 9]


def test_every_finished_chapter_is_listed_and_an_unfinished_card_leaves_one_line(env):
    first = _card(env, "甲", chapters=1)
    for task in ("二", "三"):
        chapterstore.add_planned_chapter(env.root, env.nid, first, task=task)
    chapterstore.write_chapter_partial(env.root, env.nid, first, "甲4", "半截")
    chapterstore.add_card_chapter(env.root, env.nid, first, "甲5", "后写的先写完了")
    empty = _card(env, "乙", chapters=0)
    last = _card(env, "丙", chapters=1)
    chapterstore.add_planned_chapter(env.root, env.nid, last, task="还没写")  # 最后一章正文之后不放说明
    _card(env, "丁", chapters=0)
    got = [(x["kind"], x["card_id"], x.get("number"), x.get("left")) for x in _items(env)]
    assert got == [
        ("chapter", first, 1, None),
        ("gap", first, None, 3),
        ("chapter", first, 5, None),
        ("gap", empty, None, 0),
        ("chapter", last, 6, None),
    ]
    assert "半截" not in str(_items(env))


def test_a_chapter_edited_afterwards_shows_its_new_text(env):
    card = _card(env, "甲", chapters=1)
    chapter = _items(env)[0]["chapter_id"]
    chapterstore.finish_chapter(env.root, env.nid, card, chapter, "甲1", "改过的正文")
    assert _items(env)[0]["body"] == "改过的正文"


def test_suggested_card_takes_no_number(env):
    first = _card(env, "甲", chapters=1)
    suggested = _card(env, "建议", chapters=2, source="ai", pending=cardstore.PENDING_NEW)
    second = _card(env, "乙", chapters=1)
    assert _numbers(env, suggested) == []
    assert (_numbers(env, first), _numbers(env, second)) == ([1], [2])


def test_book_txt(env):
    _card(env, "甲", chapters=1)
    middle = _card(env, "乙", chapters=0)
    chapterstore.add_planned_chapter(env.root, env.nid, middle)
    _card(env, "空", chapters=0)
    _card(env, "丙", chapters=1)
    res = env.client.get(f"/api/novels/{env.nid}/book.txt")
    assert res.status_code == 200
    assert f"filename*=UTF-8''{quote('夜航记.txt')}" in res.headers["content-disposition"]
    assert res.text == (
        "第 1 章 甲1\n\n甲的正文1\n\n（故事卡「乙」还有 1 章未写完）\n\n（故事卡「空」未写）\n\n第 3 章 丙1\n\n丙的正文1\n\n"
    )
    env.client.put(f"/api/novels/{env.nid}", json={"title": ""})
    res = env.client.get(f"/api/novels/{env.nid}/book.txt")
    assert quote("未命名.txt") in res.headers["content-disposition"]


def test_empty_book(env):
    _card(env, "甲", chapters=0)
    assert booktext.read_book(env.root, env.nid) == {"title": "夜航记", "groups": []}
