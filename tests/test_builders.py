"""tests/builders.py：公共搭书函数搭出来的书，存储函数读得到。"""

import builders

from novel_platform.storage import cardstore, chapterstore, docs, lines, seeds, shelf, volumestore


def test_builders_make_a_book_with_volumes_cards_chapters_people_lines_and_seeds(tmp_path):
    nid = builders.book(tmp_path)
    assert volumestore.list_volumes(tmp_path, nid) == []

    first_card = builders.card(tmp_path, nid)  # 不说哪一卷：不属于任何卷，也不会顺手建出一卷
    assert volumestore.list_volumes(tmp_path, nid) == []
    volume = builders.volume(tmp_path, nid, "风起")
    second_card = builders.card(tmp_path, nid)
    third_card = builders.card(tmp_path, nid, volume, body="# 潜入\n卡纲")
    written = builders.chapter(tmp_path, nid, first_card, body="他推开门。")
    planned = builders.planned_chapter(tmp_path, nid, first_card, task="逃出去")
    who = builders.person(tmp_path, nid, "林默")
    other = builders.person(tmp_path, nid, "周岚")  # 同一个默认派系，不重复建
    line = builders.line(tmp_path, nid, "求生")
    seed = builders.seed(tmp_path, nid)

    assert cardstore.card_volume(tmp_path, nid, first_card) is None
    assert cardstore.card_volume(tmp_path, nid, second_card) is None
    assert cardstore.card_volume(tmp_path, nid, third_card) == volume
    assert [x["id"] for x in shelf.story_order(tmp_path, nid)] == [first_card, volume, second_card]
    assert chapterstore.read_chapter(tmp_path, nid, written)["body"] == "他推开门。"
    assert chapterstore.read_chapter(tmp_path, nid, planned)["task"] == "逃出去"
    [faction] = [d for d in docs.list_docs(tmp_path, nid, {}) if d["kind"] == docs.FACTION]
    assert [p["id"] for p in faction["people"]] == [who, other]
    assert [x["id"] for x in lines.list_lines(tmp_path, nid)] == [line]
    assert [x["id"] for x in seeds.list_seeds(tmp_path, nid)] == [seed]


def test_book_v27_spreads_cards_over_volumes_and_chapters_over_cards(tmp_path):
    nid = builders.book_v27(tmp_path, volumes=2, cards=3, chapters=5)

    volumes = [v["id"] for v in volumestore.list_volumes(tmp_path, nid)]
    assert volumes == ["vol000000001", "vol000000002"]
    cards = {c: cardstore.card_volume(tmp_path, nid, c) for c in ("card00000001", "card00000002", "card00000003")}
    assert list(cards.values()) == [volumes[0], volumes[1], volumes[0]]
    chapters = [chapterstore.read_chapter(tmp_path, nid, f"chap{n:08d}") for n in range(1, 6)]
    assert [c["card_id"] for c in chapters] == [*cards, "card00000001", "card00000002"]
    assert [c["position"] for c in chapters] == [1, 1, 1, 2, 2]
    assert chapters[4]["body"] == "第 5 章的正文。"
