"""从头读到尾的正文页和导出：章号顺延、占位、改过标记、建议卡不占号、txt 内容、老书升级回填。"""

from types import SimpleNamespace
from urllib.parse import quote

import pytest
from conftest import make_service, unarmed_engine
from fastapi.testclient import TestClient
from sqlalchemy import text

from novel_platform.app import create_app
from novel_platform.storage import booktext, db, plan


@pytest.fixture
def env(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = svc.create_novel("夜航记")
    vol = plan.first_volume(tmp_path, nid)
    return SimpleNamespace(nid=nid, vol=vol, root=tmp_path, client=TestClient(create_app(svc)))


def _card(env, title, *, chapters=3, merged=False, **kwargs) -> str:
    card_id = plan.new_card_id(env.root, env.nid)
    plan.add_card(env.root, env.nid, card_id, "", f"# {title}\n正文", volume=env.vol, **kwargs)
    for n in range(1, chapters + 1):
        plan.add_card_chapter(env.root, env.nid, card_id, f"{title}{n}", f"{title}的正文{n}", volume=env.vol)
    if merged:
        plan.merge_card(env.root, env.nid, card_id, volume=env.vol)
    return card_id


def _items(env) -> list[dict]:
    got = env.client.get(f"/api/novels/{env.nid}/book").json()
    return [x for v in got["volumes"] for x in v["items"]]


def _numbers(env, card_id) -> list[int]:
    return [x["number"] for x in _items(env) if x["card_id"] == card_id]


def test_numbers_shift_when_a_card_is_inserted(env):
    first = _card(env, "甲", merged=True)
    second = _card(env, "乙", merged=True)
    assert _numbers(env, second) == [4, 5, 6]
    inserted = _card(env, "丙", merged=True)
    # 建卡排在末尾，挪到甲、乙之间（页面上拖不动卡，直接改库里的顺序）
    with db.session(env.root, env.nid) as s:
        for position, card_id in enumerate((first, inserted, second), 1):
            s.execute(text("UPDATE cards SET position = :p WHERE id = :id"), {"p": position, "id": card_id})
    assert _numbers(env, inserted) == [4, 5, 6]
    assert _numbers(env, second) == [7, 8, 9]


def test_placeholders_and_changed_mark(env):
    first = _card(env, "甲", chapters=2, merged=True)
    middle = _card(env, "乙", chapters=2)
    last = _card(env, "丙", chapters=1, merged=True)
    _card(env, "丁", chapters=1)  # 最后一张并入的卡之后，不放占位
    chapter = plan.read_card_chapters(env.root, env.nid, first, volume=env.vol)[0]["id"]
    plan.finish_chapter(env.root, env.nid, first, chapter, "甲1", "改过的正文", volume=env.vol)
    plan.add_planned_chapter(env.root, env.nid, last, volume=env.vol, task="还没写")
    got = [(x["kind"], x["number"], x["card_id"], x["changed"]) for x in _items(env)]
    assert got == [
        ("chapter", 1, first, True),
        ("chapter", 2, first, True),
        ("card", 0, middle, False),
        ("chapter", 5, last, True),
        ("unwritten", 6, last, True),
    ]
    assert _items(env)[0]["body"] == "改过的正文"
    assert _items(env)[2]["card_title"] == "乙"


def test_suggested_card_takes_no_number(env):
    first = _card(env, "甲", chapters=1, merged=True)
    suggested = _card(env, "建议", chapters=2, source="ai", pending=plan.PENDING_NEW)
    second = _card(env, "乙", chapters=1, merged=True)
    assert _numbers(env, suggested) == []
    assert (_numbers(env, first), _numbers(env, second)) == ([1], [2])


def test_book_txt(env):
    _card(env, "甲", chapters=1, merged=True)
    _card(env, "乙", chapters=1)
    _card(env, "丙", chapters=1, merged=True)
    res = env.client.get(f"/api/novels/{env.nid}/book.txt")
    assert res.status_code == 200
    assert f"filename*=UTF-8''{quote('夜航记.txt')}" in res.headers["content-disposition"]
    assert res.text == (
        "第 1 章 甲1\n\n甲的正文1\n\n（这里还有一张没并入的故事卡：乙）\n\n第 3 章 丙1\n\n丙的正文1\n\n"
    )
    env.client.put(f"/api/novels/{env.nid}", json={"title": ""})
    res = env.client.get(f"/api/novels/{env.nid}/book.txt")
    assert quote("未命名.txt") in res.headers["content-disposition"]


def test_empty_book(env):
    _card(env, "甲")
    assert booktext.read_book(env.root, env.nid) == {"title": "夜航记", "volumes": []}


def test_upgrade_backfills_was_merged(env):
    merged = _card(env, "甲", merged=True)
    working = _card(env, "乙")
    engine = unarmed_engine(env.root, env.nid)
    with engine.begin() as conn:  # 退回到加这两列之前
        conn.execute(text("ALTER TABLE cards DROP COLUMN was_merged"))
        conn.execute(text("ALTER TABLE books DROP COLUMN review_on"))
        conn.execute(text("UPDATE schema_info SET version = :v"), {"v": db._UPGRADES.index(db._add_merge_review) + 1})
    db.ensure_schema(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version FROM schema_info")) == len(db._UPGRADES) + 1
        assert conn.scalar(text("SELECT review_on FROM books")) == 1
    engine.dispose()
    assert plan.read_card(env.root, env.nid, merged, volume=env.vol)["was_merged"] is True
    assert plan.read_card(env.root, env.nid, working, volume=env.vol)["was_merged"] is False
