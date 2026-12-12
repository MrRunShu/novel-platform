"""storage/db.py 的 _drop_line_kinds（22 -> 23）：去掉节拍、挂线、线上记录的「伏笔／进展／收束」种类，埋下、回收的内容不丢。"""

import json

import pytest
from conftest import fake_id, unarmed_engine
from sqlalchemy import text

from novel_platform.storage import beats, db, lines, novels, plan, seeds
from novel_platform.storage.models import Seed

CA, CB = fake_id("carda"), fake_id("cardb")


@pytest.fixture
def old_book(tmp_path):
    """按当前模型建一本书，再用原生 SQL 退回库版本 22 的样子：line_entries 没有 closes_line、有 kind，beats 有 kind，
    卡、章、快照里的挂线带 kind，规划输入指纹按旧算法算。返回 {nid, 各对象 id}。"""
    nid = novels.create(tmp_path, "甲")
    plan.create_volume(tmp_path, nid)
    vol = plan.first_volume(tmp_path, nid)
    chapters = {}
    for card, body in ((CA, "# 甲卡\n正文"), (CB, "# 乙卡\n正文")):
        plan.add_card(tmp_path, nid, card, "", body, volume=vol)
        chapters[card] = [plan.add_planned_chapter(tmp_path, nid, card, volume=vol)["id"] for _ in range(3)]
    c0, c1, c2 = chapters[CA]
    d0, d1, d2 = chapters[CB]
    m = lines.create_line(tmp_path, nid, "主线", "作用", is_main=True)
    long_ = lines.create_line(tmp_path, nid, "长线", "作用", is_long=True)
    ref = lines.create_line(tmp_path, nid, "参照线", "作用", is_reference=True)
    s1, s2 = (seeds.add_seed(tmp_path, nid, what) for what in ("猎枪", "怀表"))
    with db.session(tmp_path, nid) as s:
        for seed in (s1, s2):
            s.get(Seed, seed["id"]).planted = True

    def rec(line, chapter, words, **kw):
        return lines.add_record(tmp_path, nid, line["id"], words, chapter_id=chapter, **kw)["id"]

    made = {
        "A": rec(m, c0, "主线开头"),
        "B": rec(m, c1, "埋下的那句话"),
        "C": rec(m, c2, "主线到这里收了"),
        "D": rec(m, d0, "收了猎枪", closes_seed_id=s1["id"]),
        "E": rec(m, d0, "待确认的伏笔", state=lines.PENDING),
        "F": rec(m, d1, "脏数据", closes_seed_id=s2["id"]),
        "G": rec(m, d2, "两条线上的伏笔"),
        "H0": rec(ref, c0, "参照线开头"),
        "H": rec(ref, c1, "参照线上的伏笔"),
    }
    lines.set_entries(tmp_path, nid, made["G"], [(m["id"],), (long_["id"],)])
    beat = beats.add_beat(
        tmp_path, nid, vol, {"goal": "进城", "line_id": m["id"], "plant": "旧钥匙", "close_seed_id": s1["id"]}
    )
    kinds = {"A": "伏笔", "B": "伏笔", "C": "收束", "D": "收束", "E": "伏笔", "F": "进展", "G": "伏笔"}
    kinds |= {"H0": "进展", "H": "伏笔"}
    old_attached = [{"line_id": m["id"], "kind": "伏笔"}]
    old_uses = [{"line_id": m["id"], "kind": "进展", "note": "裂缝"}]
    card = plan.read_card(tmp_path, nid, CA, volume=vol)
    legacy = db._legacy_fingerprint(card["body"], card["idea"], card["questions"], old_attached, card["people"])
    snapshot = {"planned_inputs": legacy, "chapters": [{"id": c0, "lines": old_uses}], "units": []}
    engine = unarmed_engine(tmp_path, nid)
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE line_entries DROP COLUMN closes_line")
        conn.exec_driver_sql("ALTER TABLE line_entries ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
        conn.exec_driver_sql("ALTER TABLE beats ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
        for name, kind in kinds.items():
            conn.exec_driver_sql("UPDATE line_entries SET kind = ? WHERE record_id = ?", (kind, made[name]))
        conn.exec_driver_sql("UPDATE beats SET kind = '进展'")
        conn.exec_driver_sql(
            "UPDATE cards SET attached_lines = ?, planned_inputs = ?, snapshot = ? WHERE id = ?",
            (json.dumps(old_attached), legacy, json.dumps(snapshot), CA),
        )
        conn.exec_driver_sql("UPDATE chapters SET lines = ? WHERE id = ?", (json.dumps(old_uses), c0))
        conn.exec_driver_sql("UPDATE schema_info SET version = 22")
    db.dispose(tmp_path, nid)
    return {
        "root": tmp_path,
        "nid": nid,
        "vol": vol,
        "c0": c0,
        "M": m["id"],
        "L": long_["id"],
        "s1": s1["id"],
        "s2": s2["id"],
        "beat": beat["id"],
        **made,
    }


def _rows(book, sql, *args):
    with db.engine_for(book["root"], book["nid"]).connect() as conn:
        return conn.exec_driver_sql(sql, args).fetchall()


def _snapshot_of_everything(book):
    tables = ("line_entries", "seeds", "beats", "cards", "chapters", "units")
    return {t: sorted(map(tuple, _rows(book, f"SELECT * FROM {t}"))) for t in tables}


def test_upgrading_an_old_book_keeps_what_was_planted_and_closed(old_book):
    book = old_book
    assert _rows(book, "SELECT version FROM schema_info")[0][0] == len(db._UPGRADES) + 1
    with db.engine_for(book["root"], book["nid"]).connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM pragma_table_info('beats') WHERE name = 'kind'")) == 0
        columns = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(line_entries)")}
    assert "kind" not in columns and "closes_line" in columns

    entry = {r[0]: r[1:] for r in _rows(book, "SELECT record_id, closes_line, closes_seed_id FROM line_entries")}
    assert entry[book["C"]][0] == 1
    assert entry[book["D"]] == (0, book["s1"])
    assert entry[book["F"]][1] is None  # 不是收束却指着伏笔：清掉

    planted = {r[0]: r[1:] for r in _rows(book, "SELECT record_id, what, planted, line_id FROM seeds")}
    assert planted[book["B"]] == ("埋下的那句话", 1, book["M"])
    assert planted[book["G"]][2] == book["M"]  # 在长线上是开头，取它不是开头的那条
    for absent in ("A", "E", "H"):  # 主线开头、待确认的、参照线上的：不转
        assert book[absent] not in planted
    assert len(_rows(book, "SELECT id FROM seeds WHERE record_id = ?", book["G"])) == 1

    beat = _rows(book, "SELECT plant, close_seed_id FROM beats WHERE id = ?", book["beat"])[0]
    assert tuple(beat) == ("旧钥匙", book["s1"])

    card = plan.read_card(book["root"], book["nid"], CA, volume=book["vol"])
    assert card["attached_lines"] == [book["M"]]
    assert plan.read_chapter(book["root"], book["nid"], book["c0"])["lines"] == [{"line_id": book["M"], "note": "裂缝"}]
    snapshot, planned = _rows(book, "SELECT snapshot, planned_inputs FROM cards WHERE id = ?", CA)[0]
    assert '"kind"' not in snapshot
    fresh = plan.card_fingerprint(card)
    assert planned == fresh and json.loads(snapshot)["planned_inputs"] == fresh


def test_running_the_upgrade_again_changes_nothing(old_book):
    book = old_book
    before = _snapshot_of_everything(book)
    with db.engine_for(book["root"], book["nid"]).begin() as conn:
        db._drop_line_kinds(conn)
    assert _snapshot_of_everything(book) == before


def test_old_attached_items_missing_keys_do_not_stop_the_upgrade(old_book):
    book = old_book
    engine = db.engine_for(book["root"], book["nid"])
    broken = [{"line_id": book["M"]}, {"kind": "伏笔"}]  # 缺 kind、缺 line_id 的老项
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE cards SET attached_lines = ? WHERE id = ?", (json.dumps(broken), CA))
        db._drop_line_kinds(conn)
    assert plan.read_card(book["root"], book["nid"], CA, volume=book["vol"])["attached_lines"] == [book["M"]]
